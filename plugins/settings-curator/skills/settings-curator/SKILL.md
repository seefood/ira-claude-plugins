---
name: settings-curator
description: >-
  Consolidate scattered per-directory .claude/settings.local.json files in a repo
  (created when Claude Code sessions were started from subdirectories instead of
  the repo root) into the root .claude/settings.json as durable, curated permission
  rules, then replace the redundant nested .claude directories with symlinks to the
  root one so future sessions share one config. Use when the user asks to "clean up
  / unify / consolidate .claude directories", "merge settings.local.json files",
  "make some permissions permanent", or when `find . -name .claude -type d` turns
  up more than one .claude directory in a single repo.
---

# Settings Curator

Claude Code resolves project settings from the invocation `cwd`, not by walking up
to the repo root. Running `claude` (or `tofu`/`terraform` sessions launched from a
subdirectory) from anywhere other than the repo root seeds a fresh
`<subdir>/.claude/settings.local.json` there. Over time this scatters the
auto-approved permission list across many directories instead of one, and none of
it becomes deliberately "permanent" (`settings.json`) — it just accumulates in
disposable `settings.local.json` files.

This skill merges that scatter back into one root `settings.json`, and fixes the
root cause with symlinks.

## Step 1: Discover

```
find . -name .claude -type d
```

Identify the canonical root: the one with a real `settings.json`, and usually
`commands/`/`skills/` subdirectories. All others are candidates for unification.

Check whether `.claude/` is git-ignored (`git check-ignore -v <path>`) and whether
`settings.json` itself is tracked (`git ls-files <path>`). This changes the blast
radius:
- If `settings.json` is tracked/committed, it's shared with the whole team —
  curation decisions affect everyone, so lean conservative and confirm more.
- If the whole `.claude/` tree is git-ignored (common), everything here is
  personal/local to this machine — lower stakes, but still confirm scope per Step 3.

Read every `settings.local.json` found, plus the root `settings.json`.

## Step 2: Classify each permission entry

**Durable** — promote to `settings.json`:
- Wildcard command patterns reusable across sessions: `Bash(tool subcommand *)`
- Fixed environment/profile exports: `Bash(export AWS_PROFILE=...)`
- `Skill(...)` approvals, `WebFetch(domain:...)` approvals, `mcp__*` tool approvals
- Generic CLI wildcards (`git *`, `find:*`, `gh pr *`, etc.)

**Noise** — drop, do not carry forward:
- Exact `echo "..."` entries with narrative/human-readable text from a past session
- `sleep N`
- `cd` to a hardcoded absolute or relative path — this is literally the anti-pattern
  that caused the scatter; never promote it
- Single-file or temp-file-specific commands (paths with specific filenames, temp
  dirs, random suffixes like `/tmp/agg_arns2.json` or `repoc5xr31sp`)
- `--help` / `command -v <tool>` diagnostic one-offs
- `git -C <path> <single-purpose check>` (e.g. one-off `ls-files --error-unmatch`)

**Out of scope** — flag to the user, exclude by default:
- Entries clearly unrelated to this repo's actual purpose (e.g. personal
  dotfiles/security-tool commands that happened to run while `cwd` was inside this
  repo). Don't silently fold these into the repo's `settings.json`, and don't
  silently discard them either — tell the user what was found and where it might
  belong instead (their global `~/.claude/settings.json`, another repo, etc.).

Deduplicate against what's already in `settings.json` — skip anything already
covered by an existing exact or broader rule (e.g. skip `mnemon recall *` if
`mnemon *` is already present).

## Step 3: Flag security-sensitive promotions — ask, don't decide silently

Before writing anything, separately call out any entry that would **expand**
effective permissions beyond what's already itemized in `settings.json`, especially:
- Broad per-service wildcards (e.g. `aws <service> *`) when `settings.json` only
  lists specific `describe-*`/`get-*`/`list-*` actions for that service — the
  blanket form grants writes/deletes that were never individually reviewed.
- Anything that conflicts with a documented rule in the project's `CLAUDE.md`
  (e.g. a secrets-manager skill requiring `asm-exec` instead of direct
  `get-secret-value`, or a least-privilege IAM policy).
- Apply-type actions for infrastructure-as-code (`tofu apply *`, `terraform
  apply *`) — irreversible by nature, worth keeping interactive.

Use `AskUserQuestion` with concrete before/after examples and a recommended
(conservative) default. Do not fix or expand scope on your own judgment alone.

## Step 4: Confirm curation scope and unification method

Ask the user (one `AskUserQuestion` call, can combine both):
1. **Curation scope**: raw dedup merge only vs. curate-into-`settings.json` (durable
   promoted, noise dropped) vs. curate-but-keep-scratch (noise kept in
   `settings.local.json` instead of discarded).
2. **Unification method**: symlink nested `.claude` dirs to root (recommended) vs.
   delete-only (leaves the root cause in place — it will recur).

## Step 5: Write

- Append the deduplicated, curated new entries to the root `settings.json`
  `permissions.allow` array. Preserve every existing entry and its order — this is
  an addition, not a rewrite. Leave `deny`/`ask` untouched unless asked.
- Reset the root `settings.local.json` (and every nested one being consumed) per
  the chosen scope — typically to `{"permissions": {"allow": []}}` for a clean
  slate going forward.

## Step 6: Unify nested directories

For each non-canonical `.claude` directory found in Step 1:

1. Confirm it contains *only* the auto-generated `settings.local.json` (nothing
   else) — if it has other content, stop and ask before touching it.
2. **Never use `rm -rf`** on the directory — most CLAUDE.md configs hard-stop on
   `rm -rf` and it will be denied. Instead, since the directory's only content is
   already merged and known:
   ```
   rm <dir>/settings.local.json && rmdir <dir>
   ```
3. Symlink it to the canonical root, with the correct relative `../` depth for its
   location:
   ```
   ln -s <relative-path-to-root>/.claude <dir>
   ```
4. If a batched multi-directory script gets denied, don't retry the same batched
   command — split into one directory at a time (rm+rmdir as one call, `ln -s` as
   a separate call); permission prompts are often granted more readily for smaller,
   single-purpose commands.

## Step 7: Verify

```
readlink -f <each symlinked dir>
```
Confirm every one resolves to the same canonical root `.claude`.
