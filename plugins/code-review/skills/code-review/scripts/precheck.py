#!/usr/bin/env python3
"""Deterministic, language-agnostic precheck that runs before the code-review agents.

Diffs the branch against a base, classifies the changed files, sizes the change, picks the
reviewer agents (an upper bound; the orchestrator may only drop agents), adds mechanical flags
and writes a JSON result. Standard library only. Never modifies the working tree.

Requires Python 3.9+.
Usage: precheck.py [--base REF] [--out PATH] [--include-uncommitted | --no-include-uncommitted]
Exit codes: 0 ok, 2 error (never to be read as a pass).
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

DEFAULT_BASES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")
ALL_AGENTS = (
    "architecture-reviewer",
    "code-quality-reviewer",
    "security-reviewer",
    "performance-reviewer",
    "test-coverage-reviewer",
    "documentation-reviewer",
)
SIZE_BANDS = ((50, "small"), (400, "medium"))  # changed lines up to the limit; above the last is large
SOURCE_ROWS = {
    "small": ("code-quality-reviewer", "security-reviewer", "test-coverage-reviewer"),
    "medium": ("architecture-reviewer", "code-quality-reviewer", "security-reviewer", "performance-reviewer", "test-coverage-reviewer"),
    "large": ALL_AGENTS,
}
TYPE_ROWS = {
    "docs-only": ("documentation-reviewer",),
    "tests-only": ("test-coverage-reviewer", "code-quality-reviewer"),
    "config-only": ("security-reviewer", "architecture-reviewer"),
}
# (glob, agents it adds); matched case-insensitively against source and config files
RISK_PATHS = (
    ("**/auth*/**", ("security-reviewer",)),
    ("**/*auth*", ("security-reviewer",)),
    ("**/*{secret,crypto,password,token,session,permission}*", ("security-reviewer",)),
    ("**/{routes,controllers,handlers,endpoints,api}/**", ("security-reviewer",)),
    ("**/migrations/**", ("security-reviewer", "architecture-reviewer")),
    ("**/Dockerfile*", ("security-reviewer",)),
    (".github/workflows/**", ("security-reviewer",)),
    ("**/*.tf", ("security-reviewer", "architecture-reviewer")),
    ("**/{repositories,repository,dao,db,database,queries}/**", ("performance-reviewer",)),
    ("**/{tasks,jobs,workers}/**", ("performance-reviewer",)),
)
DOCS_EXTENSIONS = (".md", ".mdx", ".rst", ".txt", ".adoc")
CONFIG_EXTENSIONS = (".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".lock", ".properties", ".gitignore", ".gitattributes")
LOCK_FILES = (
    "uv.lock", "poetry.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock",
    "Gemfile.lock", "composer.lock", "go.sum", "Pipfile.lock",
)  # fmt: skip
# manifest -> lock file in the same directory
MANIFEST_LOCKS = {
    "pyproject.toml": ("uv.lock", "poetry.lock"),
    "package.json": ("package-lock.json", "yarn.lock", "pnpm-lock.yaml"),
    "Cargo.toml": ("Cargo.lock",),
    "Gemfile": ("Gemfile.lock",),
    "composer.json": ("composer.lock",),
    "go.mod": ("go.sum",),
}
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "fixtures", "testdata", "e2e"}
TEST_MARKERS = (".test.", ".spec.", "_test.", "_spec.", "Test.", "Tests.")
GIT_TIMEOUT_SECONDS = 120
CHUNK = 1 << 20


class PrecheckError(Exception):
    """The precheck itself could not examine the repository."""


def _git(root, *args, check=True):
    """Run git and return stdout bytes."""
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args], cwd=root, capture_output=True, check=False, timeout=GIT_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired as exc:
        raise PrecheckError(f"git {' '.join(args)} timed out") from exc
    if check and proc.returncode != 0:
        raise PrecheckError(f"git {' '.join(args)} failed: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _git_text(root, *args):
    return _git(root, *args).decode("utf-8", "replace").strip()


def default_base(root):
    """Return the first existing ref of DEFAULT_BASES that is not HEAD itself."""
    head = _git_text(root, "rev-parse", "HEAD")
    for ref in DEFAULT_BASES:
        sha = _git(root, "rev-parse", "--verify", "--quiet", ref, check=False).decode().strip()
        if sha and sha != head:
            return ref
    raise PrecheckError("no base branch found (tried " + ", ".join(DEFAULT_BASES) + "); pass --base")


def _count_lines(path):
    """Count lines like a diff would; binary files count 0."""
    lines, last, first = 0, b"", True
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            if first and b"\0" in chunk[:8192]:
                return 0
            first = False
            lines += chunk.count(b"\n")
            last = chunk[-1:]
    return lines + (1 if last and last != b"\n" else 0)


def _numstat(root, diff_args):
    """Map path -> (added, removed) from git diff --numstat; binary files count 0."""
    out = _git(root, "diff", "--numstat", "-z", "-M", *diff_args).decode("utf-8", "replace").split("\0")
    stats, i = {}, 0
    while i < len(out) and out[i]:
        added, removed, rest = out[i].split("\t", 2)
        if rest == "":  # rename: old and new path follow as separate tokens
            path, i = out[i + 2], i + 3
        else:
            path, i = rest, i + 1
        stats[path] = (int(added) if added.isdigit() else 0, int(removed) if removed.isdigit() else 0)
    return stats


def _name_status(root, diff_args):
    tokens = _git(root, "diff", "--name-status", "-z", "-M", *diff_args).decode("utf-8", "replace").split("\0")
    entries, i = [], 0
    while i < len(tokens) and tokens[i]:
        if tokens[i][0] in "RC":
            entries.append((tokens[i][0], tokens[i + 2]))
            i += 3
        else:
            entries.append((tokens[i][0], tokens[i + 1]))
            i += 2
    return entries


def classify_file(path):
    """Return the domain of a repository-relative path: tests, docs, config or source."""
    parts = path.split("/")
    name = parts[-1]
    lower = name.lower()
    if TEST_DIRS & {p.lower() for p in parts[:-1]} or name.startswith(("test_", "conftest")) or any(m in name for m in TEST_MARKERS):
        return "tests"
    if lower.endswith(DOCS_EXTENSIONS) or lower.startswith(("readme", "changelog", "license")):
        return "docs"
    if lower.endswith(CONFIG_EXTENSIONS) or name in LOCK_FILES or name.startswith(".") or name in MANIFEST_LOCKS:
        return "config"
    return "source"


def project_of(path):
    """Top-level directory of a path, or '.' for a root file."""
    parts = path.split("/")
    return parts[0] if len(parts) > 1 else "."


def collect_changes(root, base, include_uncommitted=True):
    """Return (base_sha, head_sha, files) for everything that differs from the merge base."""
    if base.startswith("-"):
        raise PrecheckError(f"refusing --base {base!r}: a ref cannot start with a dash")
    base_sha = _git_text(root, "merge-base", base, "HEAD")
    head_sha = _git_text(root, "rev-parse", "HEAD")
    diff_args = [base_sha] if include_uncommitted else [base_sha, "HEAD"]
    stats = _numstat(root, diff_args)
    files = []
    for letter, path in _name_status(root, diff_args):
        added, removed = stats.get(path, (0, 0))
        status = {"A": "added", "D": "deleted", "R": "renamed"}.get(letter, "modified")
        files.append({"path": path, "status": status, "domain": classify_file(path), "project": project_of(path), "added": added, "removed": removed})
    if include_uncommitted:
        names = _git(root, "ls-files", "--others", "--exclude-standard", "-z").decode("utf-8", "replace").split("\0")
        for path in sorted(n for n in names if n):
            full = Path(root) / path
            if full.is_file() and not full.is_symlink():
                files.append(
                    {"path": path, "status": "added", "domain": classify_file(path), "project": project_of(path), "added": _count_lines(full), "removed": 0}
                )
    return base_sha, head_sha, sorted(files, key=lambda f: f["path"])


def snapshot_fingerprint(root, base_sha, include_uncommitted=True):
    """Hash the merge base, the head tree and (locally) the working-tree diff and untracked files."""
    digest = hashlib.sha256(base_sha.encode())
    digest.update(_git_text(root, "rev-parse", "HEAD^{tree}").encode())
    if include_uncommitted:
        digest.update(_git(root, "diff", "--binary", "--no-ext-diff", "HEAD"))
        for path in _git(root, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
            if path:
                digest.update(path)
                full = Path(root) / path.decode("utf-8", "replace")
                if full.is_file() and not full.is_symlink():
                    with open(full, "rb") as handle:
                        while chunk := handle.read(CHUNK):
                            digest.update(chunk)
    return digest.hexdigest()[:32]


def _matches(path, pattern):
    """Case-insensitive glob where {a,b} alternates and a leading **/ also matches the top level."""
    path = path.lower()
    pattern = pattern.lower()
    options = [pattern]
    while any("{" in p for p in options):
        expanded = []
        for p in options:
            if "{" in p:
                head, rest = p.split("{", 1)
                body, tail = rest.split("}", 1)
                expanded += [head + alt + tail for alt in body.split(",")]
            else:
                expanded.append(p)
        options = expanded
    candidates = options + [p[3:] for p in options if p.startswith("**/")]
    return any(fnmatch.fnmatchcase(path, c) for c in candidates)


def _change_type(files):
    domains = {f["domain"] for f in files}
    if not domains:
        return "none"
    if len(domains) > 1:
        return "mixed"
    return {"docs": "docs-only", "tests": "tests-only", "config": "config-only", "source": "source"}[domains.pop()]


def choose_dispatch(files):
    """Pick agents from change type, size and risk paths. The orchestrator may only drop agents."""
    change_type = _change_type(files)
    counted = [f for f in files if PurePosixPath(f["path"]).name not in LOCK_FILES]
    code = [f for f in counted if f["domain"] in ("source", "config")]
    sizing = code if change_type in ("source", "mixed") and code else counted or files
    changed_lines = sum(f["added"] + f["removed"] for f in sizing)
    size = next((name for limit, name in SIZE_BANDS if changed_lines <= limit), "large")
    chosen = {}
    if change_type in TYPE_ROWS:
        chosen = {name: f"{change_type} change" for name in TYPE_ROWS[change_type]}
    elif change_type != "none":
        chosen = {name: f"{change_type} change, {size} ({changed_lines} lines)" for name in SOURCE_ROWS[size]}
    hits = []
    for f in files:
        if f["domain"] in ("source", "config"):
            for pattern, agents in RISK_PATHS:
                if _matches(f["path"], pattern):
                    for name in agents:
                        hit = {"pattern": pattern, "adds_agent": name}
                        if hit not in hits:
                            hits.append(hit)
                        chosen.setdefault(name, f"risk path {pattern}")
        elif f["domain"] == "docs" and change_type != "docs-only":
            chosen.setdefault("documentation-reviewer", "documentation changed")
    agents = [{"name": n, "reason": chosen[n]} for n in ALL_AGENTS if n in chosen]
    skipped = [{"name": n, "reason": f"not needed for a {change_type} change"} for n in ALL_AGENTS if n not in chosen]
    return {"change_type": change_type, "size": size, "changed_lines": changed_lines, "risk_paths_hit": hits, "agents": agents, "skipped": skipped}


def compute_flags(files, root="."):
    """Mechanical observations for the reviewers; advisory only."""
    flags = []
    changed = {f["path"] for f in files}
    tested = {f["project"] for f in files if f["domain"] == "tests"}
    untested = sorted({f["project"] for f in files if f["domain"] == "source" and f["status"] != "deleted"} - tested)
    if untested:
        flags.append({"id": "source_without_tests", "message": "source changed with no test changed in: " + ", ".join(untested)})
    unlocked = []
    for f in files:
        locks = MANIFEST_LOCKS.get(PurePosixPath(f["path"]).name)
        if locks and f["status"] != "deleted":
            parent = str(PurePosixPath(f["path"]).parent)
            siblings = [lock if parent == "." else f"{parent}/{lock}" for lock in locks]
            exists = [s for s in siblings if (Path(root) / s).exists()]
            if exists and not any(s in changed for s in siblings):
                unlocked.append(f["path"])
    if unlocked:
        flags.append({"id": "manifest_without_lock", "message": "dependency manifest changed without its lock file: " + ", ".join(sorted(unlocked))})
    migrations = sorted(f["path"] for f in files if f["status"] == "added" and _matches(f["path"], "**/migrations/**"))
    if migrations:
        flags.append({"id": "new_migration", "message": "new migration: " + ", ".join(migrations)})
    return flags


def examine(root, base=None, include_uncommitted=True):
    """Run the whole precheck and return the result dict."""
    base = base or default_base(root)
    base_sha, head_sha, files = collect_changes(root, base, include_uncommitted)
    return {
        "schema_version": 1,
        "snapshot_fingerprint": snapshot_fingerprint(root, base_sha, include_uncommitted),
        "includes_uncommitted": include_uncommitted,
        "base_ref": base,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "files": files,
        "dispatch": choose_dispatch(files),
        "flags": compute_flags(files, root),
    }


def render_text(result):
    """Human summary printed to the user."""
    d = result["dispatch"]
    out = [f"review-precheck: {len(result['files'])} files, {d['changed_lines']} changed lines, {d['change_type']}, {d['size']}"]
    out += [f"  flag  {flag['id']}  {' '.join(flag['message'].split())}" for flag in result["flags"]]
    out.append("agents that would run: " + (", ".join(a["name"] for a in d["agents"]) or "none"))
    return "\n".join(out)


def _default_out():
    """A private per-user directory under the system temp dir, so a shared /tmp name cannot be swapped."""
    directory = Path(tempfile.gettempdir()) / f"review-precheck-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PrecheckError(f"refusing to use {directory}: it must be a private directory owned by you")
    return directory / "review-precheck.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Deterministic precheck before the code-review agents.")
    parser.add_argument("--base", help="ref to compare against (default: first of origin/HEAD, origin/main, origin/master, main, master)")
    parser.add_argument("--out", help="where to write the JSON result (default: a private per-user temp directory)")
    parser.add_argument("--include-uncommitted", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args(argv)
    root = Path(_git_text(".", "rev-parse", "--show-toplevel"))
    out = Path(args.out) if args.out else _default_out()
    result = examine(root, args.base, args.include_uncommitted)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(render_text(result))
    print(f"result: {out}")
    return 0


def entry(argv=None):
    """Any failure exits 2 and is never read as a pass."""
    try:
        return main(argv)
    except Exception as exc:  # noqa: BLE001 - anything unexpected is an error
        print(f"review-precheck: ERROR {type(exc).__name__}: {' '.join(str(exc).split())}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(entry())
