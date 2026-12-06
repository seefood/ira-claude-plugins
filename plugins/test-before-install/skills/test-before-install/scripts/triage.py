#!/usr/bin/env python3
"""Post-process scanner findings into an agent-triageable report.

Recognizes narrow source-line shapes for quoted search patterns, pattern tables,
and printed text. Assembles each remaining finding with source context so the
agent can classify the set in one pass.

    triage.py <skillspector.json> [--root DIR] [--json]

Exits 2 when the report is unreadable, carries a scanner error, or lacks the
issues list or the scanner verdict: a report like that is not a clean scan.
"""
import argparse
import json
import pathlib
import re
import sys

# Placeholder for a quoted literal in a line's skeleton (the line with every
# quoted literal cut out). NUL cannot occur in the source text we compare.
LIT = "\x00"

# Each shape covers the entire source line. Search commands qualify only when
# the sole quoted argument is the search pattern.
# Outside CODE_SUFFIXES only the first shape (grep) may suppress: printed text in
# Markdown, .txt, README and the like is prose the agent reads, so a
# prompt-injection line behind `echo` must stay visible.
_TABLE_NAME = r"^\s*(?:declare\s+-A\s+)?[A-Z_]{p}(?:PATTERNS?|RULES?|REGEX(?:ES)?)"
# Suffixes where printed text and tables are code, not prose the agent reads.
CODE_SUFFIXES = {".sh", ".bash", ".zsh", ".py", ".js", ".ts", ".rb", ".pl"}
MATCHER_SKELETONS = [
    # grep -E 'pattern' file: allow only known switches without arguments,
    # followed by the quoted pattern and optional plain filenames.
    re.compile(r"^\s*(?:grep|egrep|fgrep)(?:\s+-[EFGHIcilnoqsuvwx]+)*"
               r"(?:\s+(?:-e|--))?\s+" + LIT + r"(?:\s+[\w./][\w./-]*)*\s*$"),
    # echo "text" / printf 'text': the literal must be the only argument.
    re.compile(r"^\s*(?:echo|printf)\s+" + LIT + r"\s*$"),
    # print("...") / console.log('...')
    re.compile(r"^\s*(?:print|console\.log)\(\s*r?" + LIT + r"(?:\s*,\s*r?" + LIT + r")*\s*\)\s*$"),
    # ["name"]='pattern'
    re.compile(r"^\s*\[\s*" + LIT + r"\s*\]\s*=\s*" + LIT + r"\s*$"),
    # FOO_PATTERNS = r"..." / declare -A RULES=( "..." "..." ) / REGEXES = ["...", "..."]
    # shortcut: the variable name is the only evidence the value is data, so a
    # later `eval "$X_RULE"` is not caught; such lines still print in the
    # suppressed list. Bare form takes one literal: `NAME='a' 'b'` is a command.
    re.compile(_TABLE_NAME.format(p="+") + r"\s*[:=]\s*r?" + LIT + r"\s*,?\s*$"),
    re.compile(
        _TABLE_NAME.format(p="*") + r"\s*[:=]\s*[(\[]\s*r?" + LIT + r"(?:(?:\s*,\s*|\s+)r?" + LIT + r")*\s*,?\s*[)\]]\s*,?\s*$"
    ),
]

# Shell control and substitution outside a literal mean the line does more than
# hand a literal to a matcher.
CONTROL_OUTSIDE = re.compile(r"[;&|<>`]|\$\(|\\\s*$")
# Inside double quotes, the shell still runs command substitutions.
SUBST_INSIDE_DQ = re.compile(r"\$\(|`")

# Categories that only matter in combination. A credential path alone is a
# mention; a credential path plus egress plus encoding is an exfiltration path.
CORRELATION_AXES = {
    "read": re.compile(
        r"\bcredential|\bsecrets?\b|\b(?:api|private|ssh)[ _-]?keys?\b|\btokens?\b"
        r"|\bfile read\b|\bprivate data\b",
        re.I,
    ),
    "egress": re.compile(
        r"\bexfiltrat|\begress\b|\bnetwork (?:access|request|call)s?\b|\boutbound\b"
        r"|\bssrf\b|\bwebhooks?\b|\bexternal script fetching\b",
        re.I,
    ),
    "obfuscation": re.compile(
        r"\bobfuscat|\bbase64\b|\bencoded (?:payload|command)s?\b|\beval\b|\bexec\b"
        r"|\bdynamic (?:code|execution|import)\b|\bdeserializ",
        re.I,
    ),
}

FENCE = re.compile(r"^\s{0,3}(```|~~~)")
HEADING = re.compile(r"^\s{0,3}#{1,6}(\s|$)")


class ReportError(Exception):
    """The scanner report cannot be trusted as a scan result."""


def _check_report(rep, where, verdict_fallback=None):
    if not isinstance(rep, dict):
        raise ReportError(f"{where}: not a JSON object")
    if rep.get("error") or rep.get("execution_successful") is False:
        raise ReportError(f"{where}: scanner reported an error: {rep.get('error') or 'execution_successful=false'}")
    if not isinstance(rep.get("issues"), list):
        raise ReportError(f"{where}: no 'issues' list")
    ra = rep.get("risk_assessment") or verdict_fallback or {}
    if not isinstance(ra, dict) or not ra.get("recommendation"):
        raise ReportError(f"{where}: no scanner verdict (risk_assessment.recommendation)")


def load_issues(path):
    try:
        data = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError) as e:
        raise ReportError(f"cannot read report {path}: {e}") from e
    if not isinstance(data, dict):
        raise ReportError("report is not a JSON object")
    # A --recursive scan wraps one report per skill; flatten, tagging each
    # finding with the skill it came from so paths stay resolvable.
    if data.get("multi_skill"):
        reports = data.get("skills")
        if not isinstance(reports, list) or not reports:
            raise ReportError("multi-skill report has no 'skills'")
        if data.get("error"):
            raise ReportError(f"scanner reported an error: {data['error']}")
        for n, rep in enumerate(reports):
            _check_report(rep, f"skills[{n}]", data.get("risk_assessment"))
    else:
        reports = [data]
        _check_report(data, "report")
    out, verdicts = [], []
    for rep in reports:
        skill = rep.get("skill") or {}
        if not isinstance(skill, dict) or not isinstance(skill.get("name") or "", str):
            raise ReportError("malformed 'skill' entry")
        base = skill.get("source") or skill.get("path") or ""
        verdicts.append((skill.get("name") or "?", rep.get("risk_assessment") or data.get("risk_assessment")))
        for i in rep["issues"]:
            if not isinstance(i, dict):
                raise ReportError(f"issue is not a JSON object: {str(i)[:60]!r}")
            loc = i.get("location") or {}
            line = loc.get("start_line") if isinstance(loc, dict) else None
            if (not isinstance(loc, dict) or not isinstance(loc.get("file", ""), str)
                    or not isinstance(base, str) or isinstance(line, bool)
                    or not (line is None or isinstance(line, int))
                    or any(not isinstance(i.get(k) or "", str)
                           for k in ("finding", "category", "pattern", "severity", "code_snippet"))):
                raise ReportError(f"malformed issue location or finding: {str(i)[:60]!r}")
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
    return verdicts, out


def confined(root, rel):
    """root/rel resolved, or None if it is absolute or escapes root."""
    if not rel or rel == "?" or "\x00" in rel or pathlib.PurePath(rel).is_absolute() or rel.startswith("~"):
        return None
    base = pathlib.Path(root).resolve()
    try:
        p = (base / rel).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not p.is_relative_to(base) or not p.is_file():
        return None
    return p


def read_lines(root, rel):
    p = confined(root, rel)
    if p is None:
        return None, None
    try:
        return p, p.read_text(errors="replace").split("\n")
    except OSError:
        return None, None


def literals(line):
    """Split a line into (skeleton, [(start, end, quote)]) or None if a quote is unterminated.

    Spans cover a literal's contents, without the quotes.
    """
    skel, spans, i, n = [], [], 0, len(line)
    while i < n:
        c = line[i]
        if c in "'\"":
            j = i + 1
            while j < n and line[j] != c:
                j += 2 if (c == '"' and line[j] == "\\") else 1
            if j >= n:
                return None
            spans.append((i + 1, j, c))
            skel.append(LIT)
            i = j + 1
        else:
            skel.append(c)
            i += 1
    return "".join(skel), spans


def matcher_literal(line, match, code=False):
    """True only if every occurrence of match lies inside a quoted literal handed
    to a matcher or printed, with no shell control outside the literals."""
    if not line or not match or "\n" in match or LIT in line:
        return False
    parsed = literals(line)
    if parsed is None:
        return False
    skel, spans = parsed
    shapes = MATCHER_SKELETONS if code else MATCHER_SKELETONS[:1]
    if CONTROL_OUTSIDE.search(skel) or not any(rx.match(skel) for rx in shapes):
        return False
    if any(q == '"' and SUBST_INSIDE_DQ.search(line[s:e]) for s, e, q in spans):
        return False
    starts = [m.start() for m in re.finditer(re.escape(match), line)]
    if not starts:
        return False
    return all(any(s <= st and st + len(match) <= e for s, e, _ in spans) for st in starts)


def md_states(text):
    """states[k] = (nearest_heading, open_fence) before line k, in one pass."""
    states, heading, fence = [], None, None
    for s in text:
        states.append((heading, fence))
        m = FENCE.match(s)
        if m:
            if fence is None:
                fence = m.group(1)
            elif m.group(1) == fence:
                fence = None
        elif fence is None and HEADING.match(s):
            heading = s.strip().lstrip("#").strip()
    return states


def context(text, states, line, span=2):
    """Return (lines, nearest_heading, in_fence) for a finding's location.

    states is md_states(text) for Markdown, else None.
    """
    lo, hi = max(0, line - 1 - span), min(len(text), line + span)
    window = [(n + 1, text[n]) for n in range(lo, hi)]
    heading, fence = None, None
    if states is not None and line - 1 < len(text):
        heading, fence = states[line - 1]
        if fence is None and FENCE.match(text[line - 1]):
            fence = FENCE.match(text[line - 1]).group(1)
    return window, heading, fence is not None


def finding_root(root, base):
    """Directory a finding's file is relative to.

    An explicit root is authoritative: the report's skill source is honoured
    only as a location inside it (collection scans), otherwise the root is used.
    Without a root, the report's own source applies, else the cwd.
    """
    if not root:
        return base or "."
    rootp = pathlib.Path(root).resolve()
    if "\x00" in base:
        return rootp
    try:
        b = (rootp / base).resolve() if base else rootp
    except (OSError, RuntimeError):
        return rootp
    return b if b.is_dir() and b.is_relative_to(rootp) else rootp


def triage(issues, root):
    kept, suppressed, no_evidence = [], [], []
    cache = {}  # (froot, file) -> (path, lines, md states); many findings share a file
    for f in issues:
        froot = finding_root(root, f.get("base") or "")
        key = (str(froot), f["file"])
        if key not in cache:
            p, lines = read_lines(froot, f["file"])
            cache[key] = (p, lines, md_states(lines) if p is not None and p.suffix == ".md" else None)
        path, text, states = cache[key]
        line = f["line"]
        f["context"], f["heading"], f["in_fence"] = [], None, False
        if path is None or not line or not (0 < line <= len(text)):
            # Unreadable, outside the quarantine, or off the end of the file:
            # nothing local to judge it by, so it is never suppressed.
            f["unresolved"] = True
            f["reason"] = "source line not readable inside the root"
        else:
            # Judge the line the finding is actually on. The scanner's snippet
            # may start above it, which mis-scores otherwise identical lines.
            f["snippet"] = text[line - 1]
            f["context"], f["heading"], f["in_fence"] = context(text, states, line)
            if matcher_literal(f["snippet"], f["match"], code=path.suffix in CODE_SUFFIXES):
                f["reason"] = "match sits wholly inside a quoted literal handed to a matcher or printed"
                suppressed.append(f)
                continue
        if not f["match"].strip():
            f["reason"] = "scanner reported no matched text"
            no_evidence.append(f)
            continue
        kept.append(f)
    return kept, suppressed, no_evidence


def correlate(kept):
    """Files where several independent axes co-occur are the real signal."""
    per_file = {}
    for f in kept:
        axes = per_file.setdefault((f.get("base"), f.get("skill"), f["file"]), set())
        for axis, rx in CORRELATION_AXES.items():
            if rx.search(f["category"]) or rx.search(f["pattern"]):
                axes.add(axis)
    return {k: v for k, v in per_file.items() if len(v) >= 2}


def _src(f):
    return (f.get("snippet") or "")[:150]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--root", default=None, help="artifact root the paths are relative to; authoritative when given (default: each report's skill source, else .)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        verdicts, issues = load_issues(args.report)
    except ReportError as e:
        print(f"triage.py: WARNING: {e}", file=sys.stderr)
        print("triage.py: this is not a clean scan. Re-run the scanner, or open every flagged file by hand.", file=sys.stderr)
        return 2
    kept, suppressed, no_evidence = triage(issues, args.root)
    correlated = correlate(kept)

    if args.json:
        json.dump(
            {
                "kept": kept,
                "suppressed": suppressed,
                "no_evidence": no_evidence,
                "verdicts": [{"skill": n, "risk_assessment": ra} for n, ra in verdicts],
                "correlated": [{"skill": s, "base": b, "file": fn, "axes": sorted(v)} for (b, s, fn), v in correlated.items()],
            },
            sys.stdout,
            indent=2,
        )
        return 0

    for name, ra in verdicts:
        ra = ra or {}
        print(f"scanner verdict : {name}: {ra.get('recommendation')} (score {ra.get('score')}, {ra.get('severity')})")
    print(f"findings        : {len(issues)}  ->  {len(suppressed)} suppressed, "
          f"{len(no_evidence)} no-evidence, {len(kept)} to classify")

    if suppressed:
        print(f"\n--- suppressed ({len(suppressed)}) : skim these lines, they were not classified ---")
        for f in suppressed:
            print(f"  {f.get('skill','?')} :: {f['file']}:{f['line']}  [{f['severity']}] {f['category']} / {f['pattern']}")
            print(f"     | {_src(f)}")

    if no_evidence:
        print(f"\n--- no evidence ({len(no_evidence)}) : scanner gave no matched text ---")
        for f in no_evidence:
            print(f"  {f.get('skill','?')} :: {f['file']}:{f['line']}  [{f['severity']}] {f['category']}")
            if f.get("snippet"):
                print(f"     | {_src(f)}")

    if correlated:
        print("\n--- CORRELATED: multiple independent axes in one file ---")
        for (_, skill, fn), axes in correlated.items():
            print(f"  {skill} :: {fn}: {' + '.join(sorted(axes))}   <-- read this one first")

    if kept:
        print(f"\n--- classify ({len(kept)}) ---")
        for f in kept:
            tag = ""
            if f["file"].endswith(".md") and not f.get("unresolved"):
                where = "code-fence example" if f["in_fence"] else "prose"
                tag = f" [{where} under heading: {f['heading']}]"
            if f.get("unresolved"):
                tag = " [source not readable inside the root; scanner snippet shown]"
            print(f"\n{f.get('skill','?')} :: {f['file']}:{f['line']}  [{f['severity']}] {f['category']} / {f['pattern']}{tag}")
            print(f"  matched: {f['match']!r}")
            if f["context"]:
                for n, text in f["context"]:
                    mark = ">>" if n == f["line"] else "  "
                    print(f"  {mark} {n:>4}| {text[:150]}")
            elif f.get("snippet"):
                print(f"  snippet: {_src(f)}")
    else:
        print("\nNothing survives deterministic suppression.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
