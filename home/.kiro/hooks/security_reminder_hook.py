#!/usr/bin/env python3
"""
Security Reminder Hook for Kiro CLI.
Ported from .claude/hooks/security_reminder_hook.py — adapted for Kiro's
hook event schema (tool_name=write, tool_input.path/content/oldStr/newStr).

Checks file writes for security anti-patterns and blocks (exit 2) with a
reminder the first time each pattern is seen per session.

Disable: ENABLE_SECURITY_REMINDER=0
"""

import json
import os
import random
import sys
from datetime import datetime

DEBUG_LOG_FILE = "/tmp/security-warnings-log.txt"  # nosec B108


def debug_log(message):
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        with open(DEBUG_LOG_FILE, "a") as f:
            f.write(f"[{ts}] {message}\n")
    except Exception:
        pass


SECURITY_PATTERNS = [
    {
        "ruleName": "github_actions_workflow",
        "path_check": lambda p: ".github/workflows/" in p
        and (p.endswith(".yml") or p.endswith(".yaml")),
        "reminder": (
            "You are editing a GitHub Actions workflow file. Be aware of these security risks:\n"
            "1. Command Injection: Never use untrusted input directly in run: commands\n"
            "2. Use environment variables instead of ${{ github.event.* }} in run:\n"
            "3. Review: https://github.blog/security/vulnerability-research/"
            "how-to-catch-github-actions-workflow-injections-before-attackers-do/"
        ),
    },
    {
        "ruleName": "child_process_exec",
        "substrings": ["child_process.exec", "exec(", "execSync("],
        "reminder": (
            "Security Warning: child_process.exec() can lead to command injection. "
            "Prefer execFile() or spawn() with argument arrays."
        ),
    },
    {
        "ruleName": "new_function_injection",
        "substrings": ["new Function"],
        "reminder": (
            "Security Warning: new Function() with dynamic strings can lead to code injection. "
            "Consider alternative approaches."
        ),
    },
    {
        "ruleName": "eval_injection",
        "substrings": ["eval("],
        "reminder": (
            "Security Warning: eval() executes arbitrary code and is a major security risk. "
            "Consider JSON.parse() for data or alternative patterns."
        ),
    },
    {
        "ruleName": "react_dangerously_set_html",
        "substrings": ["dangerouslySetInnerHTML"],
        "reminder": (
            "Security Warning: dangerouslySetInnerHTML can lead to XSS. "
            "Ensure content is sanitized with DOMPurify or use safe alternatives."
        ),
    },
    {
        "ruleName": "document_write_xss",
        "substrings": ["document.write"],
        "reminder": (
            "Security Warning: document.write() can be exploited for XSS. "
            "Use DOM manipulation methods instead."
        ),
    },
    {
        "ruleName": "innerHTML_xss",
        "substrings": [".innerHTML =", ".innerHTML="],
        "reminder": (
            "Security Warning: Setting innerHTML with untrusted content can lead to XSS. "
            "Use textContent or sanitize with DOMPurify."
        ),
    },
    {
        "ruleName": "pickle_deserialization",
        "substrings": ["pickle"],
        "reminder": (
            "Security Warning: pickle with untrusted content can lead to arbitrary code execution. "
            "Consider JSON or other safe serialization formats."
        ),
    },
    {
        "ruleName": "os_system_injection",
        "substrings": ["os.system", "from os import system"],
        "reminder": (
            "Security Warning: os.system can lead to command injection. "
            "Use subprocess.run() with argument lists instead."
        ),
    },
]


def get_state_file(session_id):
    return os.path.expanduser(f"~/.kiro/security_warnings_state_{session_id}.json")


def cleanup_old_state_files():
    state_dir = os.path.expanduser("~/.kiro")
    if not os.path.exists(state_dir):
        return
    try:
        cutoff = datetime.now().timestamp() - (30 * 24 * 60 * 60)
        for fn in os.listdir(state_dir):
            if fn.startswith("security_warnings_state_") and fn.endswith(".json"):
                fp = os.path.join(state_dir, fn)
                if os.path.getmtime(fp) < cutoff:
                    os.remove(fp)
    except Exception:
        pass


def load_state(session_id):
    sf = get_state_file(session_id)
    if os.path.exists(sf):
        try:
            with open(sf) as f:
                return set(json.load(f))
        except (OSError, json.JSONDecodeError):
            return set()
    return set()


def save_state(session_id, shown):
    sf = get_state_file(session_id)
    try:
        os.makedirs(os.path.dirname(sf), exist_ok=True)
        with open(sf, "w") as f:
            json.dump(list(shown), f)
    except OSError as e:
        debug_log(f"Failed to save state: {e}")


def check_patterns(file_path, content):
    normalized = file_path.lstrip("/")
    for pat in SECURITY_PATTERNS:
        if "path_check" in pat and pat["path_check"](normalized):
            return pat["ruleName"], pat["reminder"]
        if "substrings" in pat and content:
            for sub in pat["substrings"]:
                if sub in content:
                    return pat["ruleName"], pat["reminder"]
    return None, None


def extract_content(tool_input):
    """Extract writable content from Kiro write tool input."""
    parts = []
    # create command
    c = tool_input.get("content", "")
    if c:
        parts.append(c)
    # strReplace command
    ns = tool_input.get("newStr", "")
    if ns:
        parts.append(ns)
    return " ".join(parts)


def main():
    if os.environ.get("ENABLE_SECURITY_REMINDER", "1") == "0":
        sys.exit(0)

    if random.random() < 0.1:  # noqa: S311
        cleanup_old_state_files()

    try:
        event = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, Exception) as e:
        debug_log(f"Parse error: {e}")
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    # Kiro write tool aliases
    if tool_name not in ("write", "fs_write", "fsWrite"):
        sys.exit(0)

    # Extract file path
    file_path = tool_input.get("path", "")
    if not file_path:
        sys.exit(0)

    # Skip hook files themselves
    if ".kiro/hooks/" in file_path:
        sys.exit(0)

    content = extract_content(tool_input)
    rule_name, reminder = check_patterns(file_path, content)

    if rule_name and reminder:
        session_id = os.environ.get("KIRO_SESSION_ID", "default")
        warning_key = f"{file_path}-{rule_name}"
        shown = load_state(session_id)

        if warning_key not in shown:
            shown.add(warning_key)
            save_state(session_id, shown)
            print(reminder, file=sys.stderr)
            sys.exit(2)

    sys.exit(0)


if __name__ == "__main__":
    main()
