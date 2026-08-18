#!/usr/bin/env python3
"""
Permission gate hook for Kiro CLI.

Reads .claude/settings.json permission rules (allow/deny) and enforces them
as a Kiro PreToolUse hook.

Exit codes:
  0 — allow (stdout may contain permissionDecision JSON)
  2 — block (stderr message forwarded to agent)

Decision logic:
  1. If ANY component of a compound command matches a deny rule → block (exit 2)
  2. If ALL components match an allow rule → allow (exit 0, no output)
  3. Otherwise → pass through silently to Kiro's built-in permission system

For compound bash commands (chained with &&, ||, ;), each component is
gated individually. The whole command is only auto-allowed when every
part is explicitly covered by an allow rule.
"""

import fnmatch
import json
import os
import sys
from datetime import datetime
from pathlib import Path

LOG_FILE = "/tmp/permission-gate.log"
LOG_ENABLED = "-l" in sys.argv


def log(message):
    """Append a timestamped line to the gate log (only when -l flag is passed)."""
    if not LOG_ENABLED:
        return
    try:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        with open(LOG_FILE, "a") as f:
            f.write(f"[{ts}] {message}\n")
    except Exception:
        pass


def find_settings():
    """Walk up from script location to find .claude/settings.json."""
    # Start from the repo root (script is at .kiro/hooks/ → go up 2)
    script_dir = Path(__file__).resolve().parent
    search = script_dir.parent.parent  # repo root
    settings_path = search / ".claude" / "settings.json"
    if settings_path.exists():
        return settings_path
    # Fallback: walk up from cwd
    cwd = Path.cwd()
    for parent in [cwd, *cwd.parents]:
        candidate = parent / ".claude" / "settings.json"
        if candidate.exists():
            return candidate
    return None


def load_permissions(settings_path):
    """Load allow/deny lists from settings.json."""
    try:
        with open(settings_path) as f:
            data = json.load(f)
        perms = data.get("permissions", {})
        return perms.get("allow", []), perms.get("deny", [])
    except (json.JSONDecodeError, OSError):
        return [], []


def split_compound_command(cmd):
    """
    Split a shell compound command into individual components.

    Splits on &&, ||, and ; while respecting quotes and subshells.
    Returns a list of stripped individual commands.
    """
    components = []
    current = []
    i = 0
    depth_paren = 0
    depth_brace = 0
    in_single_quote = False
    in_double_quote = False

    while i < len(cmd):
        c = cmd[i]

        # Quote tracking
        if c == "'" and not in_double_quote:
            in_single_quote = not in_single_quote
            current.append(c)
            i += 1
            continue
        if c == '"' and not in_single_quote:
            in_double_quote = not in_double_quote
            current.append(c)
            i += 1
            continue

        # Inside quotes, take everything literally
        if in_single_quote or in_double_quote:
            current.append(c)
            i += 1
            continue

        # Track nesting depth
        if c in ("(", "{"):
            depth_paren += 1 if c == "(" else 0
            depth_brace += 1 if c == "{" else 0
            current.append(c)
            i += 1
            continue
        if c in (")", "}"):
            depth_paren -= 1 if c == ")" else 0
            depth_brace -= 1 if c == "}" else 0
            current.append(c)
            i += 1
            continue

        # Only split at top level
        if depth_paren > 0 or depth_brace > 0:
            current.append(c)
            i += 1
            continue

        # Check for && or ||
        if c in ("&", "|") and i + 1 < len(cmd) and cmd[i + 1] == c:
            part = "".join(current).strip()
            if part:
                components.append(part)
            current = []
            i += 2
            continue

        # Check for ;
        if c == ";":
            part = "".join(current).strip()
            if part:
                components.append(part)
            current = []
            i += 1
            continue

        # Check for | (single pipe — treat as part of command, don't split)
        current.append(c)
        i += 1

    # Final component
    part = "".join(current).strip()
    if part:
        components.append(part)

    return components


def tool_to_permission_key(tool_name, tool_input):
    """
    Convert a Kiro tool call into Claude Code permission pattern(s) to match.

    For execute_bash, splits compound commands and returns one Bash(...) candidate
    per component. For other tools, returns a single candidate.

    Returns a list of candidate strings to match against allow/deny rules.
    """
    candidates = []

    if tool_name == "execute_bash":
        cmd = tool_input.get("command", "")
        components = split_compound_command(cmd)
        for component in components:
            candidates.append(f"Bash({component})")

    elif tool_name in ("read_file", "read_files"):
        paths = []
        if tool_name == "read_file":
            p = tool_input.get("path", "")
            if p:
                paths.append(p)
        else:
            paths = tool_input.get("paths", [])
        for p in paths:
            candidates.append(f"Read({p})")

    elif tool_name in ("fs_write", "str_replace", "fs_append"):
        # Pass through to Kiro's built-in permission system — no Claude Code gating
        pass

    elif tool_name == "web_fetch":
        url = tool_input.get("url", "")
        # Extract domain
        domain = ""
        if "://" in url:
            domain = url.split("://", 1)[1].split("/", 0)[0].split("/")[0]
        elif url:
            domain = url.split("/")[0]
        if domain:
            candidates.append(f"WebFetch(domain:{domain})")

    elif tool_name.startswith("mcp__"):
        # MCP tools: match the full tool name directly
        candidates.append(tool_name)

    elif tool_name == "grep_search":
        # Read-only introspection — no Claude Code equivalent, pass silently
        pass

    elif tool_name == "list_directory":
        # Read-only introspection — no Claude Code equivalent, pass silently
        pass
    return candidates


def pattern_matches(pattern, candidate):
    """
    Check if a Claude Code permission pattern matches a candidate string.

    Supports:
      - Exact match
      - Glob wildcards via fnmatch (trailing * is the common case)
      - "Bash(cmd *)" also matches bare "Bash(cmd)" (no args)
      - Path glob matching for Read/Write patterns
    """
    # Exact match
    if pattern == candidate:
        return True

    # Extract the type and inner content for type-aware matching
    # e.g., "Bash(git *)" → type="Bash", inner="git *"
    pat_type, pat_inner = _parse_rule(pattern)
    cand_type, cand_inner = _parse_rule(candidate)

    if not pat_type or not cand_type:
        # If either doesn't parse as Type(content), try raw fnmatch
        return fnmatch.fnmatch(candidate, pattern)

    # Types must match
    if pat_type != cand_type:
        return False

    # Match the inner content with fnmatch (handles * wildcards)
    if fnmatch.fnmatch(cand_inner, pat_inner):
        return True

    # Handle "cmd *" matching bare "cmd" (no arguments)
    # e.g., pattern "tofu validate *" should also match candidate "tofu validate"
    if pat_inner.endswith(" *"):
        prefix = pat_inner[:-2]  # strip trailing " *"
        if cand_inner == prefix or fnmatch.fnmatch(cand_inner, prefix):
            return True

    return False


def _parse_rule(rule):
    """Parse 'Type(content)' → ('Type', 'content'). Returns ('', '') on failure."""
    # Handle bare mcp__ tool names (no parens)
    if rule.startswith("mcp__") and "(" not in rule:
        return ("mcp", rule)

    paren_open = rule.find("(")
    if paren_open < 1 or not rule.endswith(")"):
        return ("", "")
    return (rule[:paren_open], rule[paren_open + 1 : -1])


def check_permissions(candidates, allow_rules, deny_rules):
    """
    Check ALL candidate permission strings against rules.

    Logic:
      - If ANY candidate matches a deny rule → "deny"
      - If ALL candidates match an allow rule → "allow"
      - Otherwise (some unmatched, none denied) → "pass" (to Kiro's system)

    Returns: ("allow"|"deny"|"pass", matched_rule_or_None, relevant_candidate)
    """
    # First pass: check for any deny
    for candidate in candidates:
        for rule in deny_rules:
            if pattern_matches(rule, candidate):
                return "deny", rule, candidate

    # Second pass: check that ALL are explicitly allowed
    all_allowed = True
    first_unmatched = None
    for candidate in candidates:
        matched = False
        for rule in allow_rules:
            if pattern_matches(rule, candidate):
                matched = True
                break
        if not matched:
            all_allowed = False
            if first_unmatched is None:
                first_unmatched = candidate

    if all_allowed:
        return "allow", None, ""

    # Some components aren't covered → pass through
    return "pass", None, first_unmatched or ""


def main():
    try:
        event = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, Exception):
        # Can't parse → don't block, let it through
        log("PASS (unparseable input)")
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    # Skip if we can't identify the tool
    if not tool_name:
        log("PASS (no tool_name)")
        sys.exit(0)

    # Find and load settings
    settings_path = find_settings()
    if not settings_path:
        # No settings file → pass through to Kiro's built-in permission system
        log(f"PASS {tool_name} (no settings.json found)")
        sys.exit(0)

    allow_rules, deny_rules = load_permissions(settings_path)

    # Convert tool call to permission candidates
    candidates = tool_to_permission_key(tool_name, tool_input)

    if not candidates:
        # Tool type not mapped → allow silently (grep, list_directory, etc.
        # that don't have Claude Code equivalents)
        log(f"PASS {tool_name} (unmapped tool, no opinion)")
        sys.exit(0)

    # Check against rules
    verdict, matched_rule, matched_candidate = check_permissions(
        candidates, allow_rules, deny_rules
    )

    if verdict == "deny":
        log(f"DENY {tool_name} | rule={matched_rule} | candidate={matched_candidate}")
        print(
            f"BLOCKED by .claude/settings.json deny rule: {matched_rule}\n"
            f"Tool call: {matched_candidate}",
            file=sys.stderr,
        )
        sys.exit(2)

    elif verdict == "allow":
        # All components explicitly allowed — exit 0 with no output (auto-approve)
        log(f"ALLOW {tool_name} | candidates={candidates}")
        sys.exit(0)

    else:
        # Some components unmatched but none denied — pass through silently
        # to Kiro's built-in permission system (which offers "Allow Always")
        log(f"PASS {tool_name} | unmatched={matched_candidate} | all={candidates}")
        sys.exit(0)


if __name__ == "__main__":
    main()
