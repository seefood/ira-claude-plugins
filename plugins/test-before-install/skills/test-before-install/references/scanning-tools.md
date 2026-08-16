# Scanning tools, by artifact type

Layer scanners on top of the `quarantine.sh` triage. Run static analysis first;
run anything dynamic ONLY inside the isolation described below. Match tools to
what the artifact actually is (from the "ARTIFACT TYPE" section of the triage).

Only the two AI-artifact scanners below have flags verified in-repo. For the
rest, invoke the corresponding installed skill if available — otherwise, use the
fallback CLI commands shown here.

---

## AI agent skills / plugins (pre-install)

### skillspector — purpose-built pre-install repo scanner
Accepts a git URL, local dir, `.zip`, or `.md` directly.

```bash
skillspector scan <path|git-url> --no-llm -f terminal     # static + YARA, no API key
skillspector scan <path> -f json -o report.json           # machine-readable
skillspector scan <collection>/ --recursive               # each subdir with a SKILL.md
```

- `--no-llm` = static + YARA only (no credentials needed). The LLM pass is more
  accurate; enable it by setting a provider (`SKILLSPECTOR_PROVIDER` +
  e.g. `ANTHROPIC_API_KEY`) when available.
- Output includes a Risk Score + a DO NOT INSTALL / SAFE recommendation.
- Known over-flagging: adversarial strings in `evals/`/test fixtures, license
  boilerplate, and documented install steps. Verify every HIGH by hand
  (see triage.md) — the recommendation is an input to the decision, not the decision.

## MCP servers / installed-agent surface

### snyk-agent-scan — whole-machine MCP/skill scanner
Scans MCP config files and skills in well-known install locations. It is NOT a
per-repo tool, so isolate it to avoid scanning (or launching) your real config.

Isolate a candidate skill into a throwaway config dir, then scan only that:

```bash
SANDBOX="$(mktemp -d)"; mkdir -p "$SANDBOX/skills"
rsync -a --exclude .git <quarantined-skill>/ "$SANDBOX/skills/<name>/"
CLAUDE_CONFIG_DIR="$SANDBOX" snyk-agent-scan scan --no-bootstrap --skills < /dev/null
```

- `CLAUDE_CONFIG_DIR` relocates the Claude Code base it reads (own-home scans only).
- `< /dev/null` auto-declines the interactive "launch this stdio MCP server?"
  prompts — NEVER let it launch an unvetted server. `--no-bootstrap` skips the
  startup call to Snyk's control server.
- `--dangerously-run-mcp-servers` actually executes servers to inspect their
  tools. Only use it inside a container/VM, never for an untrusted source.
- `--json` emits a discovery inventory with taint flags (`is_public_sink`,
  `destructive`, `untrusted_content`, `private_data`); the human-readable
  W-code verdicts render to the terminal.

For MCP tool-description poisoning specifically, invoke the
`auditing-mcp-servers-for-tool-poisoning` skill.

---

## Generic code / supply-chain scanners

Run gitleaks + semgrep on essentially every source before install; add SCA when
a dependency manifest is present, and trivy/kubesec when containers/manifests are.

| Concern | Installed skill | Fallback CLI |
|---|---|---|
| Hardcoded secrets in the repo/history | `implementing-secret-scanning-with-gitleaks` | `gitleaks detect --source <path> --no-git -v` |
| Source-level bug/RCE patterns (SAST) | `implementing-semgrep-for-custom-sast-rules` | `semgrep scan --config auto <path>` |
| Dependency CVEs (npm/pip/etc.) | `performing-sca-dependency-scanning-with-snyk` | `snyk test --all-projects <path>` |
| Bundled container images | `scanning-docker-images-with-trivy` | `trivy fs <path>` |
| Bundled k8s manifests | `scanning-kubernetes-manifests-with-kubesec` | `kubesec scan <manifest.yaml>` |
| Injection via untrusted content | `detecting-indirect-prompt-injection` | (manual review) |

> **Note:** The skills referenced above come from
> [mukul975/Anthropic-Cybersecurity-Skills](https://github.com/mukul975/Anthropic-Cybersecurity-Skills).
> If any are not installed, offer to review and install them using this same
> test-before-install workflow (they are third-party skills — eat your own
> dog food). Install with:
> ```
> /skill install <skill-name> from:https://github.com/mukul975/Anthropic-Cybersecurity-Skills
> ```

---

## Language-specific vulnerability tools

Match to the languages detected in the quarantined source. Layer these ON TOP of
the generic scanners above (gitleaks + semgrep cover all languages; the tools
below add language-specific depth).

### JavaScript / TypeScript (Node.js)

| Tool | Purpose | Command |
|---|---|---|
| `npm audit` | Known CVEs in dependencies | `cd <path> && npm audit --omit=dev` |
| `snyk test` | SCA + license compliance | `snyk test --file=<path>/package.json` |
| `eslint-plugin-security` | Dangerous patterns (eval, RegExp DoS) | `npx eslint --rulesdir node_modules/eslint-plugin-security/rules <path>` |
| `retire.js` | Outdated/vulnerable JS libraries | `retire --path <path> --outputformat json` |
| `socket` | Supply-chain risk scoring | `socket npm info <package-name>` |

**Red flags in `package.json`:** `preinstall`, `postinstall`, `prepare` scripts
that fetch + execute code. Check `node_modules/.hooks/` if present.

### Python

| Tool | Purpose | Command |
|---|---|---|
| `pip-audit` | Known CVEs in installed packages | `pip-audit -r <path>/requirements.txt` |
| `safety` | Vulnerability DB check | `safety check -r <path>/requirements.txt` |
| `bandit` | SAST for Python (injections, exec, pickle) | `bandit -r <path> -f json` |
| `semgrep` | Custom rules + OWASP patterns | `semgrep scan --config p/python <path>` |
| `pyright` / `mypy` | Type errors (may reveal unsafe casts) | `pyright <path>` |

**Red flags:** `setup.py` with `cmdclass` overrides, `__import__` tricks,
`pickle.loads` of untrusted data, `compile()`/`exec()`/`eval()` on user input.

### Go

| Tool | Purpose | Command |
|---|---|---|
| `govulncheck` | Official Go vulnerability checker | `govulncheck ./...` (run inside module) |
| `gosec` | SAST for Go (SQL injection, crypto, etc.) | `gosec -fmt json ./...` |
| `staticcheck` | Advanced static analysis | `staticcheck ./...` |
| `nancy` | SCA for Go modules | `go list -json -deps ./... \| nancy sleuth` |

**Red flags:** `unsafe.Pointer`, `//go:linkname`, `os/exec.Command` with
user input, `net/http` handlers without timeouts, CGo with unchecked C code.

### Rust

| Tool | Purpose | Command |
|---|---|---|
| `cargo audit` | Known CVEs in dependencies | `cargo audit` (run inside crate) |
| `cargo deny` | License + vulnerability + source policy | `cargo deny check` |
| `clippy` | Lint for correctness + safety | `cargo clippy -- -D warnings` |
| `cargo vet` | Supply-chain audit (trusted crates) | `cargo vet` |
| `rudra` | Memory safety bug detection | `rudra <path>` |

**Red flags:** `unsafe {}` blocks (especially in FFI), `#[no_mangle]` +
`extern "C"` surfaces, `std::process::Command` with interpolated args, build
scripts (`build.rs`) that download or compile external code.

### Java / Kotlin (Maven / Gradle)

| Tool | Purpose | Command |
|---|---|---|
| `dependency-check` (OWASP) | Known CVEs in JARs/deps | `dependency-check --scan <path> -f JSON` |
| `spotbugs` | Bug pattern detection (SAST) | `spotbugs -textui -effort:max <classes>` |
| `snyk test` | SCA + transitive deps | `snyk test --file=<path>/pom.xml` |
| `semgrep` | Injection / deserialization patterns | `semgrep scan --config p/java <path>` |
| `pmd` | Source code analyzer | `pmd check -d <path> -R rulesets/java/quickstart.xml` |

**Red flags:** `ObjectInputStream.readObject()` (deserialization), `Runtime.exec()`
with user input, reflection on untrusted class names, JNI/native calls,
Gradle `buildSrc/` or plugin repos that fetch code.

### Ruby

| Tool | Purpose | Command |
|---|---|---|
| `bundler-audit` | Known CVEs in Gemfile.lock | `bundler-audit check --gemfile-lock <path>/Gemfile.lock` |
| `brakeman` | Rails-specific SAST | `brakeman -p <path> -f json` |
| `rubocop` (security cops) | Lint + security patterns | `rubocop --only Security <path>` |
| `semgrep` | Ruby injection patterns | `semgrep scan --config p/ruby <path>` |

**Red flags:** `Kernel.system` / `exec` / backticks with interpolation,
`Marshal.load` of untrusted data, `instance_eval`/`class_eval` on user input,
gems with native extensions (`ext/`) that compile C code.

### Swift

| Tool | Purpose | Command |
|---|---|---|
| `swift package audit` | Known CVEs in Swift packages | `swift package audit` |
| `swiftlint` | Style + safety lint | `swiftlint lint --path <path>` |
| `semgrep` | iOS/Swift patterns | `semgrep scan --config p/swift <path>` |

**Red flags:** `UnsafePointer` / `UnsafeRawPointer`, `Process()` spawning
commands, `URLSession` to hardcoded non-HTTPS endpoints, `NSAppleScript` execution,
entitlements requesting `com.apple.security.cs.disable-library-validation`.

### C / C++

| Tool | Purpose | Command |
|---|---|---|
| `cppcheck` | SAST (buffer overflow, UB, leaks) | `cppcheck --enable=all --inconclusive <path>` |
| `flawfinder` | Security-focused C/C++ scanner | `flawfinder --minlevel=2 <path>` |
| `infer` (Meta) | Memory safety + concurrency bugs | `infer run -- make` |
| `semgrep` | C/C++ patterns | `semgrep scan --config p/c <path>` |
| `clang-tidy` | Comprehensive static analysis | `clang-tidy -checks='*' <file>` |

**Red flags:** `gets()`, `strcpy()`, `sprintf()` (buffer overflows), `system()`
with format strings, `dlopen`/`dlsym` (runtime library loading), custom
`malloc`/`free` wrappers, assembly blocks (`.asm`, `__asm__`).

### .NET (C# / F#)

| Tool | Purpose | Command |
|---|---|---|
| `dotnet list package --vulnerable` | Known CVEs | `dotnet list <path> package --vulnerable` |
| `security-code-scan` | SAST (injection, XSS, CSRF) | (Roslyn analyzer — add to project) |
| `snyk test` | SCA for NuGet | `snyk test --file=<path>/<project>.csproj` |
| `semgrep` | .NET patterns | `semgrep scan --config p/csharp <path>` |

**Red flags:** `BinaryFormatter.Deserialize()`, `Process.Start()` with user
input, `DllImport` (P/Invoke), disabled TLS validation
(`ServerCertificateValidationCallback`), `Assembly.Load` from untrusted source.

### Terraform / Infrastructure-as-Code

| Tool | Purpose | Command |
|---|---|---|
| `tfsec` / `trivy config` | Misconfiguration detection | `trivy config <path>` |
| `checkov` | Policy-as-code (CIS, custom) | `checkov -d <path> -o json` |
| `terrascan` | Compliance scanning | `terrascan scan -d <path>` |
| `tflint` | Terraform linting | `tflint --chdir=<path>` |

**Red flags:** `provisioner "local-exec"` / `remote-exec` blocks, IAM policies
with `"*"` resources, security group rules with `0.0.0.0/0` ingress, hardcoded
secrets in `.tf` files, modules sourced from arbitrary git URLs.

---

## Curl-pipe-to-bash intercepted scripts

When `quarantine.sh --curl` captures an install script, apply these checks:

1. **Read the entire script** — it's typically 50–500 lines; no excuse not to.
2. **Check what it downloads** — most install scripts fetch a binary; identify
   the exact URLs, verify they point to the expected publisher's domain.
3. **Check what it writes** — where does it install to? `/usr/local/bin`?
   `~/.local/`? Does it modify `PATH` in shell rc files?
4. **Check for telemetry/phoning home** — analytics pings, version checks
   sending system info.
5. **Verify integrity checks** — does the script verify checksums/signatures
   of what it downloads? If not, flag as supply-chain risk.
6. **Run generic scanners** — gitleaks (for leaked secrets), semgrep with shell
   rules, and shellcheck for the script itself:
   ```bash
   shellcheck <quarantine>/src/install-script.sh
   semgrep scan --config p/bash <quarantine>/src/
   ```

---

## What no scanner reliably catches — read these by hand

- The primary executable(s) and any file the triage marked `+x`.
- Install-time / auto-run code: `package.json` `postinstall`, plugin/`hooks/`
  entries, `SessionStart`/`PreToolUse`/`Stop` hooks, `settings.json` mutations.
- The full SKILL.md/system-prompt text — for instructions to exfiltrate, persist
  state, escalate scope, or read credentials/agent config.
- Build scripts (`build.rs`, `Makefile`, `CMakeLists.txt`, `build.gradle`) — they
  run arbitrary code at build time, before your app code even starts.
- Native extensions / FFI bindings — compiled code is opaque to text scanners.
