---
name: test-before-install
description: >-
  Vet a third-party software package, agent artifact (Claude Code skill, plugin,
  MCP server), programming project, or curl-pipe-to-bash install command BEFORE
  running it locally. Fetches the source read-only into quarantine, runs static +
  type-appropriate scanners in isolation, triages findings (deterministic filter plus manual classification), and reports a
  verdict with the side effects to consent to. Use whenever asked to install / add /
  try / vet a skill, plugin, package, or project from a git URL, marketplace,
  ".skill"/zip/tarball, gist, or raw URL (e.g. "/plugin marketplace add ...",
  "install this skill", "is this repo safe to install", "add this MCP server",
  "vet this project", "is this curl command safe"), and BEFORE running any installer
  or writing to ~/.claude, ~/.codex, ~/.gemini, ~/.kiro or ~/.cursor.
---

# Test Before Install

Vet an untrusted artifact before it touches the local environment. The guiding
rule: **fetch and inspect in isolation; never install or execute the source until
the review clears and the user consents.**

## Golden rules

- **Never run the artifact or its installer first.** No `curl | bash`, no
  `postinstall`, no launching an MCP server to "see what it does" — until reviewed.
- **Work on a read-only copy in quarantine.** Leave the real `~/.claude`
  (and `~/.codex` / `~/.gemini` / `~/.cursor` / `~/.kiro`) untouched until the end.
- **Scanners give leads, humans give verdicts.** A DO NOT INSTALL score is an
  input; confirm the actual runtime path by reading it.

## Supported source types

| Source | How to quarantine |
|---|---|
| Git repository (HTTPS/SSH/git://) | `quarantine.sh <url> [ref]` |
| Local directory | `quarantine.sh <path/to/dir>` |
| ZIP archive | `quarantine.sh <path.zip>` |
| Tarball (.tar.gz, .tgz, .tar, .tar.bz2, .tar.xz) | `quarantine.sh <path.tar.gz>` |
| GitHub gist | `quarantine.sh <gist-url>` |
| Single raw file URL (.sh, .md, .py, etc.) | `quarantine.sh <raw-url>` |
| Curl-pipe-to-bash install command | `quarantine.sh --curl "<curl ... \| bash>"` |

## Workflow

### 1. Provenance
Confirm the source is what the user intends: exact org/user + repo name (guard
against typosquats/impersonation), repo age/reputation, and the exact ref to
install. Prefer a pinned tag/commit over a moving branch. Verify signatures when
available. See [references/best-practices.md](references/best-practices.md).

### 2. Quarantine + triage
Fetch read-only and get a first-pass risk inventory (never executes the source):

```bash
scripts/quarantine.sh <source> [ref]              # standard quarantine
scripts/quarantine.sh --curl "<curl cmd|URL>"     # intercept a curl|bash command
scripts/quarantine.sh --json <source>             # machine-readable output
scripts/quarantine.sh --diff <old-dir> <new-dir>  # compare versions (update review)
```

The script:
- Fetches into a temp dir and immediately makes it read-only (`chmod -R a-w`)
- Detects the **artifact type** (skill, plugin, MCP config, and/or programming
  language: Node.js, Python, Go, Rust, Ruby, Java/Kotlin, Swift, .NET, C/C++,
  Terraform)
- Warns about **submodules** (not fetched — may hide payloads), **symlinks
  pointing outside quarantine** (sandbox escape), and **binary blobs** (opaque
  to static review)
- Greps for install-time hooks, pipe-to-shell, network egress, obfuscation,
  credential access, config mutation, prompt injection, persistence mechanisms,
  runtime code fetching, dangerous language patterns, and file exfiltration

### 3. Scan (layer tools by artifact type)
Run static scanners in isolation. See
[references/scanning-tools.md](references/scanning-tools.md) for exact commands.

**For AI skills/plugins:**
- `skillspector scan <path> --no-llm` — purpose-built pre-install scanner
- `snyk-agent-scan` in a sandboxed `CLAUDE_CONFIG_DIR` (auto-decline server launches)

**For programming language projects** — layer language-specific tools:
- **Always:** gitleaks (secrets) + semgrep (SAST)
- **JS/TS:** npm audit, eslint-plugin-security, retire.js
- **Python:** pip-audit / safety, bandit
- **Go:** govulncheck, gosec
- **Rust:** cargo audit, cargo deny
- **Java/Kotlin:** OWASP dependency-check, spotbugs
- **Ruby:** bundler-audit, brakeman
- **Swift:** swift package audit
- **C/C++:** cppcheck, flawfinder
- **.NET:** dotnet list package --vulnerable
- **Terraform/IaC:** trivy config, checkov

**For curl-pipe-to-bash intercepted scripts:**
- Read the entire script (it's short — no excuse not to)
- Trace what it downloads and verify integrity checks
- Run shellcheck + semgrep bash rules
- Check for telemetry, persistence, and undisclosed system modifications

If a scanner or the user wants deeper coverage, add more tools from the reference
before deciding — do not stop at one tool when the source is high-value or the
first pass is ambiguous.

### 4. Classify the findings yourself -- never hand the raw scanner verdict to the user
Scanner scores are unreliable on security-adjacent artifacts: a tool whose docs
catalogue attacks gets flagged for containing the words. Run the findings through
triage first with Python 3.9 or later, then classify what survives:

```bash
scan="$(mktemp -d)/scan.json"
skillspector scan <quarantine> --no-llm -f json -o "$scan"
python3 "${CLAUDE_SKILL_DIR}/scripts/triage.py" "$scan" --root <quarantine>
```

`${CLAUDE_SKILL_DIR}` is the directory holding this SKILL.md; substitute its
absolute path if your agent does not expand it.

`triage.py` uses source-line heuristics to identify quoted search patterns,
pattern-table entries, and printed text. For `grep`, the quoted argument must
be the pattern and any switches must come from a small allowlist. Findings on
comment-shaped lines stay visible because those lines may be part of a heredoc
or multiline string. Paths that are absolute or resolve outside `--root` are
never read or suppressed. The report shows source context and the nearest
Markdown heading. Classify each remaining finding by reading what the artifact
describes and what it instructs the agent to do. Escalate to the user when the
evidence genuinely conflicts.

The report also has a "no evidence" section (the scanner gave no matched text;
review those by hand), a CORRELATED section (files where credential access,
egress and obfuscation findings co-occur; read those first) and one verdict
line per skill for `--recursive` scans. `--json` emits the same buckets
machine-readably, plus the scanner verdicts. In Markdown, only `grep` pattern lines are suppressed: printed
text there is prose the agent reads.

Skim the suppressed lines too: the report prints each one, and any that does
more than hold a pattern goes back on the classify list.

If `triage.py` exits non-zero, the report has no `issues` list or no verdict, or the scanner errored.
That is not a clean scan: fix and re-run the scanner, or open every flagged file
at the cited line by hand.
Read the primary executable(s), all install-time/hook code, build scripts, and the
full SKILL.md / system prompt regardless of scanner output.
See [references/triage.md](references/triage.md) for the false-positive and
red-flag catalogs (including language-specific patterns) and how to reconcile
disagreeing scanners.

### 5. Verdict + informed consent
Report using the structured format in
[references/verdict-template.md](references/verdict-template.md):

- **Verdict:** safe / safe-with-caveats / do-not-install, and the reasoning —
  including *why* scanners over- or under-flagged.
- **Side effects to consent to** even when safe: files/dirs written and where,
  local config changed, network access performed, extra API calls/cost,
  permissions/tools expected, telemetry sent.
- The exact ref reviewed and the quarantine path.
- For curl-pipe-to-bash: the original command, the intercepted URL, and a
  summary of what the script does step-by-step.

Present a short table when reviewing multiple sources at once.

### 6. Install only after approval
Install the **exact reviewed ref** into the real environment only after the user
approves. Then verify what landed matches quarantine. Delete the quarantine dir
(`rm -rf <QUARANTINE>` might be blocked by a hook; remove the files and directories
implicitly if needed; ask before removing anything outside quarantine).

For curl-pipe-to-bash scripts: after approval, **run the saved script directly**
(`chmod +x install-script.sh && ./install-script.sh`) rather than piping to bash,
so the user can interrupt or inspect mid-execution.

Re-run this whole process on any update — a safe version does not make the next
version safe. Use `quarantine.sh --diff` to focus the re-review on what changed.
