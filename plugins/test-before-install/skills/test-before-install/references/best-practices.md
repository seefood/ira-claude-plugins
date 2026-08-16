# Test-before-install best practices (general supply-chain hygiene)

Distilled from widely-accepted software supply-chain guidance (OWASP, SLSA,
package-manager security advisories, "don't curl|bash" consensus). Apply the ones
relevant to the artifact; they complement the scanning workflow, not replace it.

## Before fetching
- **Check provenance & reputation.** Author, org, repo age, stars, open issues,
  release cadence, whether it's archived. A brand-new repo with no history that
  wants deep access is higher risk.
- **Watch for typosquatting / impersonation.** Confirm the exact org/user and name
  match what the user intended (`dannycohen/enhance`, not a look-alike).
- **Prefer a pinned ref.** Install a specific tag or commit you have reviewed, not
  a moving `main`. Record the ref in the report.
- **Check the publisher's signing practices.** Look for: signed commits (GPG/SSH),
  signed releases/tags, a SECURITY.md or SBOM, reproducible builds, Sigstore
  attestations, or npm/PyPI provenance metadata.

## Signature and checksum verification

When the publisher provides integrity artifacts, **verify before reviewing**:

### Git tag/commit signatures
```bash
# Verify a signed tag
git -C <quarantine>/src tag -v <tag>
# Verify the HEAD commit signature
git -C <quarantine>/src log --show-signature -1
```
If the signature doesn't verify or the key isn't associated with the claimed
publisher, treat the source as untrusted regardless of content.

### Release asset checksums
```bash
# If the publisher provides a SHA256SUMS or similar file:
cd <quarantine>/src
curl -fsSL <checksum-url> -o SHA256SUMS
sha256sum -c SHA256SUMS
# Or verify a single file:
echo "<expected-hash>  <filename>" | sha256sum -c -
```

### Sigstore / cosign (for container images and blobs)
```bash
cosign verify --certificate-identity <email> --certificate-oidc-issuer https://github.com/login/oauth <image>
cosign verify-blob --signature <sig-file> --certificate <cert-file> <blob>
```

### npm/PyPI provenance
```bash
# npm (v9.5+): verify build provenance attestation
npm audit signatures
# PyPI: check for Trusted Publisher attestations on the release page
```

If no signatures or checksums are provided, note this in the verdict as a
supply-chain risk factor (not a blocker, but a caveat).

## While reviewing
- **Read before you run.** Never execute an installer you haven't read. Reject
  `curl … | bash` / `iwr … | iex` install instructions — fetch, read, then run.
- **Assume install-time code runs.** Package `postinstall`, plugin hooks, and
  `SessionStart`/`PreToolUse` hooks execute on install/load, before you "use"
  anything. Review them first.
- **Least privilege.** Ask what the artifact actually needs (network? filesystem?
  credentials? which tools?) and treat anything beyond that as suspect.
- **Diff forks against upstream.** For a fork, diff the executable/hook/manifest
  surface against the original; scrutinize what diverges.

## Reviewing programming language projects

When the quarantined source is a full programming project (not just a skill/plugin):

- **Start with the build system.** `Makefile`, `build.rs`, `build.gradle`,
  `CMakeLists.txt`, `setup.py` — these run arbitrary code at build time. A
  malicious build script is the highest-priority target.
- **Check dependency declarations.** Are versions pinned or floating? Are there
  dependencies from unusual registries, git URLs, or local paths?
- **Run language-specific SCA.** See scanning-tools.md for per-language tools.
  Don't rely only on generic scanners; `cargo audit` catches Rust-specific CVEs
  that semgrep won't.
- **Look for native extensions / FFI.** Compiled code (`ext/`, `native/`, `jni/`,
  `cgo/`, `unsafe {}`, `DllImport`) is opaque to text scanners — flag it for
  deeper review or sandboxed testing.
- **Check for vendored dependencies.** A `vendor/` or `third_party/` dir may
  contain modified copies of libraries with injected code.
- **Evaluate test coverage.** A project with no tests is harder to trust — there's
  no evidence the author verified their own code does what it claims.

## Intercepting curl-pipe-to-bash install commands

When a web page or README instructs "run `curl <url> | bash`":

1. **Never run it directly.** Use `quarantine.sh --curl "<command>"` to fetch the
   script into quarantine without executing it.
2. **Read the entire script.** Install scripts are typically short (50–500 lines);
   there is no excuse not to read every line.
3. **Trace the download chain.** Most install scripts download a binary — follow
   the URL. Is it HTTPS? Does it point to the publisher's official domain? Does the
   script verify checksums of what it downloads?
4. **Check what it modifies.** Common actions: write to `/usr/local/bin`, modify
   `$PATH` in `.bashrc`/`.zshrc`, create directories, add to `$PATH`. Each is a
   side effect to disclose.
5. **Look for telemetry.** Many install scripts phone home with OS/arch info for
   analytics. Flag it.
6. **After review, run manually** — don't pipe to bash even after review. Save it,
   `chmod +x`, and execute it directly so you can interrupt/inspect.

## Isolation
- **Static first, dynamic only when sandboxed.** Static analysis and reading are
  safe. Anything that executes the artifact belongs in a throwaway config dir
  (see scanning-tools.md), a container, or a VM — never your real environment.
- **Keep the real config untouched** until the verdict is made and the user
  approves. Scan copies in quarantine, not the live install path.

## Decision & after install
- **Informed consent over pass/fail.** Deliver a verdict plus the concrete side
  effects (see triage.md), so the user approves knowing what it does.
- **Install the exact reviewed ref**, then re-verify what landed matches quarantine.
- **Re-scan on update.** A safe v1 does not make v2 safe; re-run this process when
  the artifact updates or you move to a new commit. Use `quarantine.sh --diff` to
  focus on what changed.
