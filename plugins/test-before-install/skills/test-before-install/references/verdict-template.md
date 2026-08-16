# Verdict Template

Use this structure for consistent, comparable reports. Fill in all sections;
delete inapplicable sub-bullets but keep the headings. For multiple artifacts
reviewed together, use one report per artifact or a summary table + per-artifact
detail.

---

## Verdict: [ARTIFACT NAME]

**Source:** `<url or path>`
**Ref reviewed:** `<tag/commit/branch>` (or "curl-intercepted script from `<url>`")
**Quarantine path:** `<path>`
**Date:** `<YYYY-MM-DD>`

---

### Decision

| | |
|---|---|
| **Verdict** | 🟢 SAFE / 🟡 SAFE WITH CAVEATS / 🔴 DO NOT INSTALL |
| **Confidence** | High / Medium / Low |
| **Artifact type** | Skill / Plugin / MCP server / npm package / Python package / Go module / etc. |
| **Languages detected** | (e.g., TypeScript, Python, Rust) |

---

### Reasoning

Brief narrative explaining the verdict. Cover:
- What the artifact does (one sentence)
- Why it is / isn't safe (citing specific code paths)
- What scanners said and whether you agree
- If scanners disagreed, explain why

---

### Scanner Results

| Scanner | Result | Notes |
|---|---|---|
| quarantine.sh | (summary of hits) | (true risk vs. noise) |
| skillspector | (score / recommendation) | (agreement with hand review) |
| snyk-agent-scan | (findings) | |
| gitleaks | (# secrets found) | |
| semgrep | (# findings) | |
| (language-specific) | (results) | |

---

### Side Effects (informed consent)

Even when SAFE, the user must consent to these before install:

| Side effect | Details |
|---|---|
| Files/dirs written | (where, what) |
| Config modified | (which files, what changes) |
| Network access | (to where, what data sent) |
| Permissions required | (tools, filesystem, env) |
| API calls / cost | (extra model calls, services) |
| Telemetry | (what, to where) |
| PATH / env changes | (what's added/modified) |
| Services registered | (launchd, systemd, cron) |

---

### Findings Detail

#### True risks (if any)
- **File:line** — description of the risk and its impact

#### Dismissed findings (false positives)
- **File:line** — why it's safe (test fixture / license / docs / inherent)

---

### For curl-pipe-to-bash scripts (additional section)

| | |
|---|---|
| **Original command** | `curl ... \| bash` |
| **Intercepted URL** | `<url>` |
| **Script length** | N lines |
| **What it downloads** | (binary/package from where) |
| **Integrity verification** | ✅ checksum verified / ❌ no verification |
| **System modifications** | (PATH, binaries installed, rc files) |
| **Telemetry** | (yes/no, what's sent) |
| **Requires sudo** | (yes/no, why) |

**Step-by-step summary of what the script does:**
1. ...
2. ...
3. ...

---

### Recommendation

- [ ] Approve install of reviewed ref
- [ ] Approve with noted caveats
- [ ] Reject — do not install (reason: ...)
- [ ] Needs further review (what's needed: ...)

---

### Multi-artifact summary table (when reviewing several at once)

| Artifact | Verdict | Key caveat | Ref |
|---|---|---|---|
| artifact-a | 🟢 SAFE | writes to ~/.config | abc1234 |
| artifact-b | 🟡 CAVEATS | network egress to api.x.com | v1.2.0 |
| artifact-c | 🔴 DNI | obfuscated eval in postinstall | main |
