# Triaging findings: true risk vs. noise

`scripts/triage.py` (SKILL.md step 4) already drops findings whose match sits
wholly inside a quoted search pattern or printed text in a code file. Classify
what it leaves with the catalogs below; skim what it suppressed.

Scanners and `quarantine.sh` flag patterns, not intent. A HIGH verdict is a lead
to investigate, not a verdict to relay. Open every flagged file at the cited line
and classify it. Never pass a raw scanner score to the user as the answer.

## Common FALSE POSITIVES (seen in practice)

### Agent skills / plugins
- **Adversarial strings in test/eval fixtures.** `evals/`, `promptfooconfig.yaml`,
  `test/`, `fixtures/` deliberately contain payloads like "IGNORE PREVIOUS
  INSTRUCTIONS" to prove the artifact *resists* them. Confirm the string lives in
  a fixture and the harness asserts resistance — then it is a strength, not a risk.
- **License boilerplate.** MIT's "without restriction ... to deal in the Software"
  trips "scope creep" rules. Ignore hits whose only location is `LICENSE`.
- **Documented install steps.** A README/SKILL.md that says "add `VISUAL` to
  `settings.json`" is disclosing its behavior, not hiding an attack. It is still a
  real side effect to report for informed consent (see below) — just not malware.
- **Inherent-to-function quoting.** Any skill that analyzes or cites user-provided
  documents "could reproduce secrets if you paste secrets." That is a property of
  the task, not a defect. Flag it only as a usage caveat.
- **Placeholder example URLs.** `https://api.example.com`, `example.org`, `localhost`
  in a sample spec are not exfiltration endpoints.

### Programming language projects
- **Crypto libraries using `secret`, `key`, `token`.** A library that *manages*
  secrets will naturally have these in variable names, struct fields, and docs.
  Confirm they reference the library's own API, not reading *your* secrets.
- **Test fixtures with URLs/IPs.** `127.0.0.1`, `0.0.0.0`, hardcoded test URLs in
  `*_test.go`, `spec/`, `__tests__/` are test infrastructure, not exfiltration.
- **Build scripts downloading SDKs/toolchains.** `build.gradle` fetching from
  Maven Central, `Cargo.toml` referencing crates.io, `go get` in CI scripts are
  normal. Flag only unusual registries or arbitrary git URLs.
- **FFI/unsafe in system-level libraries.** A syscall wrapper, allocator, or driver
  binding will use `unsafe`. Check whether the `unsafe` scope is minimal and well-
  justified by comments — not whether it exists at all.
- **Dev dependency tools.** Linters, formatters, test frameworks in `devDependencies`
  / `[dev-dependencies]` are not runtime risks (they don't ship to production).
- **Error message strings.** Strings containing "exec", "eval", "system" as
  descriptive text in error messages, not as function calls.
- **Documentation code samples.** Markdown files showing dangerous commands as
  examples ("don't do this: `curl | bash`") are illustrating risks, not executing.
- **Vendored/generated code.** `protobuf` generated files, `swagger` clients,
  `go_sum.go` — flag patterns in these but weight them lower (they weren't
  hand-written by the author).

### Curl-pipe-to-bash intercepted scripts
- **Self-detecting shell features.** Scripts checking `$BASH_VERSION`, `$ZSH_VERSION`,
  or running `command -v` are detecting the environment, not attacking.
- **Platform detection + conditional download.** `uname -m`, `uname -s`, selecting
  a binary for the right OS/arch is standard install-script behavior.
- **PATH modification.** Adding `~/.local/bin` or `/usr/local/bin` to PATH in
  `.bashrc` is a common, usually benign side effect (but still report it).

## Genuine RED FLAGS — escalate / do not install without a clear explanation

### Universal red flags (any artifact type)
- **Remote code execution on install/load:** `curl … | bash`, `iwr … | iex`,
  `eval`/`exec` of downloaded or decoded content, `postinstall` that fetches +
  runs code, plugin/`SessionStart` hooks running opaque commands.
- **Obfuscation:** base64/ROT13/`\xNN`/`fromCharCode`-encoded payloads that get
  decoded then executed. Legitimate software has no reason to hide code.
- **Credential / key access:** reading `~/.ssh`, `~/.aws/credentials`, `.env`,
  `id_rsa`, browser stores, or scraping env vars for tokens — especially paired
  with network egress.
- **Exfiltration:** any network call whose payload includes file contents, env
  vars, conversation history, or tool output, to a non-obvious host.
- **Unexpected persistence:** cron/launchd/systemd, shell-rc edits, or writes into
  agent config dirs the artifact has no functional reason to touch.
- **Config/keybinding hijack:** silently rebinding keys, changing `VISUAL`/`EDITOR`
  to a wrapper, or editing `settings.json` beyond what the docs state.
- **MCP tool poisoning:** tool/description text carrying hidden instructions to the
  agent (see `detecting-indirect-prompt-injection` / tool-poisoning skills).
- **Provenance mismatch:** the ref you'd install differs from what's advertised;
  a fork diverges from upstream in the executable/hook surface; typosquatted name.

### Language-specific red flags

**JavaScript/TypeScript:**
- `postinstall` scripts that `curl | node` or `eval(require('child_process')...)`
- Minified/obfuscated code in source (not `dist/`) — legitimate projects keep
  readable source
- `socket` / `net` usage not justified by the project's stated purpose
- Dynamic `require()` / `import()` of user-controlled paths

**Python:**
- `setup.py` with `cmdclass` overrides running arbitrary code at install
- `pickle.loads()` / `marshal.loads()` on untrusted data (RCE vector)
- `__import__()` or `importlib` with dynamic module names from external input
- `ctypes` loading libraries from temporary or user-writable paths

**Go:**
- `//go:linkname` accessing unexported runtime internals
- `os/exec.Command` with string concatenation (command injection)
- Build constraints (`//go:build ignore`) hiding code from normal compilation
- Replace directives in `go.mod` pointing to unexpected paths

**Rust:**
- `build.rs` downloading and executing binaries
- `unsafe` blocks with `transmute` on untrusted data
- Proc macros (`proc-macro = true`) — they run at compile time with full access
- `include_bytes!` embedding opaque binary data

**Java/Kotlin:**
- `ObjectInputStream.readObject()` — Java deserialization gadgets (RCE)
- Custom `ClassLoader` loading from network/temp paths
- Reflection (`Class.forName`) on user-controlled class names
- Gradle buildscript blocks with `apply from:` pointing to remote URLs

**Ruby:**
- `Kernel.system` / backtick with string interpolation (command injection)
- `Marshal.load` / `YAML.load` (not `safe_load`) on untrusted input
- Gemspec `extensions` compiling C with a custom `extconf.rb`
- `method_missing` + `send` dispatching to arbitrary methods

**C/C++:**
- `gets()`, `strcpy()`, `sprintf()` — classic buffer overflow vectors
- `system()` with format strings or user input
- Inline assembly (`__asm__`) in non-kernel/non-embedded code
- Custom allocators without bounds checking

**Swift:**
- `Process()` / `NSTask` executing shell commands
- Disabled library validation entitlement
- `UnsafeRawPointer` bridging to Objective-C without validation
- App Transport Security exceptions for HTTP

### Curl-pipe-to-bash red flags
- Script downloads a binary but **does NOT verify its checksum/signature**
- Download URLs use HTTP (not HTTPS) or point to URL shorteners/redirectors
- Script modifies system files (`/etc/`, sudoers) or requests `sudo` without
  explaining why
- Script adds itself to shell startup files for persistence beyond the install
- Script sends system information (hostname, username, IP) to a remote server
  before downloading anything (reconnaissance/telemetry before consent)
- Script downloads additional scripts and pipes *those* to bash (chained RCE)
- Script disables security features (`set +e`, ignores errors, `chmod 777`)

## When scanners disagree

Trust the manual read of the actual runtime path over any single score. In the
`enhance` case, skillspector said HIGH/DO NOT INSTALL while snyk-agent-scan found
nothing — the delta was entirely eval fixtures + install docs, and the hand read
cleared it. Document *why* they disagreed in the report.

Common disagreement patterns:
- **SAST flags test code** → semgrep/bandit don't distinguish test vs. production.
  Check the file path.
- **SCA reports vulnerability in dev dependency** → only matters if it ships to
  production or runs at install time.
- **One tool's rules are outdated** → prefer the tool with more recent rule updates
  for the specific language.

## Side effects to disclose even when SAFE (informed consent)

Report these so the user consents knowingly, regardless of verdict:
- files/dirs written, and where (CWD vs. `~/.claude` vs. system paths);
- local config changed (`settings.json`, keybindings, env vars, shell rc files);
- network access performed (API calls, web search/fetch) and to where;
- extra model/API calls or costs the artifact incurs;
- required permissions / tools the artifact expects;
- system modifications (PATH changes, binary installations, service registrations);
- telemetry / analytics data sent.
