#!/usr/bin/env python3
"""Post-process scanner findings into an agent-triageable report.

Suppresses only what is provably noise (a pattern literal handed to a matcher),
then assembles the evidence every surviving finding needs so the agent reading
this can classify the whole set in one pass -- no per-finding file spelunking,
no LLM API call, no human.

    triage.py <skillspector.json> [--root DIR] [--json]
"""
import argparse
import json
import pathlib
import re
import sys

# A finding whose matched text sits in a pattern literal being handed to a
# matcher is describing what to search for, not doing it. This is the one class
# that can be suppressed without reading intent.
MATCHER_LINE = re.compile(
    r"""^\s*(scan|grep|egrep|rg|ag|awk|sed)\b        # invoked matcher
      | ^\s*\[\s*["'][\w_]+["']\s*\]\s*=             # ["name"]='pattern'
      | ^\s*(declare\s+-A\s+)?[A-Z_]{3,}(PATTERNS?|RULES?|REGEX(ES)?)\s*=
      | ^\s*["']?[\w_]+["']?\s*[:=]\s*r?["'].*[\\\[\|].*["']  # name = r"regex"
      | ^\s*(echo|printf|print|console\.log)\b       # emitted as text to the user
    """,
    re.VERBOSE,
)

# A match inside a comment is documentation that happens to live in a code file.
# Only whole-line comments qualify: a trailing comment can follow real code.
COMMENT_LINE = re.compile(r"^\s*(#|//|--)\s")

# Headings under which documentation catalogues attacks on purpose.
CATALOG_HEADING = re.compile(
    r"red[- ]flag|false[- ]positive|noise|what to look for|indicator"
    r"|triage|do not install|catalog|threat|risk|scan|detect",
    re.I,
)

# Categories that only matter in combination. A credential path alone is a
# mention; a credential path plus egress plus encoding is an exfiltration path.
CORRELATION_AXES = {
    "read": re.compile(r"credential|secret|key|token|file read|private data", re.I),
    "egress": re.compile(r"network|egress|exfil|http|url|sink", re.I),
    "obfuscation": re.compile(r"obfusc|encode|base64|eval|exec|dynamic", re.I),
}


def load_issues(path):
    data = json.loads(pathlib.Path(path).read_text())
    # A --recursive scan wraps one report per skill; flatten, tagging each
    # finding with the skill it came from so paths stay resolvable.
    reports = data.get("skills") if data.get("multi_skill") else [data]
    out = []
    for rep in reports or []:
        skill = (rep.get("skill") or {})
        base = skill.get("source") or skill.get("path") or ""
        for i in rep.get("issues", []):
            loc = i.get("location") or {}
            out.append(
                {
                    "skill": skill.get("name") or "?",
                    "base": base,
                    "id": i.get("id"),
                    "category": i.get("category") or "?",
                    "pattern": i.get("pattern") or "?",
                    "severity": i.get("severity") or "?",
                    "confidence": i.get("confidence"),
                    "file": loc.get("file") or "?",
                    "line": loc.get("start_line"),
                    "match": i.get("finding") or "",
                    "snippet": (i.get("code_snippet") or "").split("\n")[0],
                }
            )
    return data, out


def source_line(root, rel, line):
    """The exact source line a finding points at, or None if unreadable."""
    p = pathlib.Path(root) / rel
    if not p.is_file() or not line:
        return None
    try:
        text = p.read_text(errors="replace").split("\n")
    except OSError:
        return None
    return text[line - 1] if 0 < line <= len(text) else None


def context(root, rel, line, span=2):
    """Return (lines, nearest_heading, in_fence) for a finding's location."""
    p = pathlib.Path(root) / rel
    if not p.is_file() or not line:
        return [], None, False
    try:
        text = p.read_text(errors="replace").split("\n")
    except OSError:
        return [], None, False

    lo, hi = max(0, line - 1 - span), min(len(text), line + span)
    window = [(n + 1, text[n]) for n in range(lo, hi)]

    heading, fence = None, False
    if p.suffix == ".md":
        for n in range(0, min(line, len(text))):
            s = text[n].lstrip()
            if s.startswith("```"):
                fence = not fence
            elif s.startswith("#"):
                heading = s.lstrip("# ").strip()
    return window, heading, fence


def triage(issues, root):
    kept, suppressed, no_evidence = [], [], []
    for f in issues:
        # Judge the line the finding is actually on. The scanner's snippet may
        # start above it, which silently mis-scores otherwise identical lines.
        froot = f.get("base") or root
        f["snippet"] = source_line(froot, f["file"], f["line"]) or f["snippet"]
        if f["snippet"] and MATCHER_LINE.search(f["snippet"]):
            f["reason"] = "matched text is a literal handed to a matcher or printed, not executed"
            suppressed.append(f)
            continue
        if f["snippet"] and COMMENT_LINE.match(f["snippet"]) and not f["file"].endswith(".md"):
            f["reason"] = "match is inside a whole-line comment"
            suppressed.append(f)
            continue
        if not f["match"].strip():
            f["reason"] = "scanner reported no matched text -- nothing to classify"
            no_evidence.append(f)
            continue
        f["context"], f["heading"], f["in_fence"] = context(f.get("base") or root, f["file"], f["line"])
        kept.append(f)
    return kept, suppressed, no_evidence


def correlate(kept):
    """Files where several independent axes co-occur are the real signal."""
    per_file = {}
    for f in kept:
        axes = per_file.setdefault(f["file"], set())
        for axis, rx in CORRELATION_AXES.items():
            if rx.search(f["category"]) or rx.search(f["pattern"]):
                axes.add(axis)
    return {k: v for k, v in per_file.items() if len(v) >= 2}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--root", default=".", help="artifact root the paths are relative to")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data, issues = load_issues(args.report)
    kept, suppressed, no_evidence = triage(issues, args.root)
    correlated = correlate(kept)

    if args.json:
        json.dump(
            {"kept": kept, "suppressed": suppressed, "no_evidence": no_evidence, "correlated": {k: sorted(v) for k, v in correlated.items()}},
            sys.stdout,
            indent=2,
        )
        return

    ra = data.get("risk_assessment", {})
    print(f"scanner verdict : {ra.get('recommendation')} "
          f"(score {ra.get('score')}, {ra.get('severity')})")
    print(f"findings        : {len(issues)}  ->  {len(suppressed)} suppressed, "
          f"{len(no_evidence)} no-evidence, {len(kept)} to classify")

    if suppressed:
        print(f"\n--- suppressed ({len(suppressed)}) : pattern literals, not behaviour ---")
        for f in suppressed:
            print(f"  {f.get('skill','?')} :: {f['file']}:{f['line']}  [{f['severity']}] {f['category']} / {f['pattern']}")

    if no_evidence:
        print(f"\n--- no evidence ({len(no_evidence)}) : scanner gave no matched text ---")
        for f in no_evidence:
            print(f"  {f.get('skill','?')} :: {f['file']}:{f['line']}  [{f['severity']}] {f['category']}")

    if correlated:
        print("\n--- CORRELATED: multiple independent axes in one file ---")
        for fn, axes in correlated.items():
            print(f"  {fn}: {' + '.join(sorted(axes))}   <-- read this one first")

    if kept:
        print(f"\n--- classify ({len(kept)}) ---")
        for f in kept:
            where = "code-fence example" if f["in_fence"] else "prose"
            tag = f" [{where} under heading: {f['heading']}]" if f["file"].endswith(".md") else ""
            print(f"\n{f.get('skill','?')} :: {f['file']}:{f['line']}  [{f['severity']}] {f['category']} / {f['pattern']}{tag}")
            print(f"  matched: {f['match']!r}")
            for n, text in f["context"]:
                mark = ">>" if n == f["line"] else "  "
                print(f"  {mark} {n:>4}| {text[:150]}")
    else:
        print("\nNothing survives deterministic suppression.")


if __name__ == "__main__":
    main()
