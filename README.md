# ira-claude-plugins

Personal [Claude Code](https://code.claude.com) skills, published as an
installable plugin marketplace.

Description follows below after the installation instructions.

for more of my homedir and dotfiles settings see [my dotfiles](https://github.com/seefood/dotfiles) and [my dot-claude](https://github.com/seefood/dotclaude).

## Install in ClaudeCode

```
/plugin marketplace add seefood/ira-claude-plugins
/plugin install test-before-install@ira-claude-plugins
/plugin install json-to-toon@ira-claude-plugins
/plugin install debugging-with-the-scientific-method@ira-claude-plugins
/plugin install settings-curator@ira-claude-plugins
/plugin install laya-local@ira-claude-plugins
```

## Install with homeshick in Kiro and Cursor

This repository is also a [homeshick](https://github.com/andsens/homeshick)
castle. With homeshick installed, clone and link it like this:

```
homeshick clone git@github.com:seefood/ira-claude-plugins.git
homeshick link ira-claude-plugins
```

Linking the castle installs the global skills and Kiro permission hook from
`home/`:

- `~/.cursor/skills/` — Cursor copies of the skills
- `~/.kiro/skills/` — Kiro copies of the skills
- `~/.kiro/hooks/permission-gate.json` and
  `~/.kiro/hooks/permission-gate.py` — a Kiro `PreToolUse` hook that applies
  Claude-style allow/deny rules from the current project's
  `.claude/settings.json`

The hook falls through to Kiro's built-in permission system when no matching
Claude rule exists. Linking the castle manages all files under `home/`, not
just these paths; use `homeshick unlink ira-claude-plugins` to remove its
links without deleting the castle checkout.

## Install as a Kiro Power

This repository is also a [Kiro Power](https://kiro.dev/docs/powers/installation.md)
using the vendor-neutral [Agent Plugins](https://agent-plugins.org/) format.
The root `plugin.json` identifies the Power, and the root `skills/` directory
exposes the existing skills under `plugins/` without duplicating their files:

```
plugin.json
skills/<name> -> ../plugins/<name>/skills/<name>
```

Each symlink points to the complete skill directory, including its
`SKILL.md`, `references/`, and `scripts/` files. The Agent Plugins manifest has
no path-remapping field, so these root-level links provide the conventional
Kiro `skills/<name>/` layout while keeping the Claude plugin sources canonical.

### Install as a Kiro Power

In Kiro, open the Powers panel, choose **Add Custom Power** → **Import power
from GitHub**, enter:

```
https://github.com/seefood/ira-claude-plugins
```

and install it. Kiro can update a GitHub-installed Power from its source; see
[Install Powers](https://kiro.dev/docs/powers/installation.md) and [Create
Powers](https://kiro.dev/docs/powers/create.md).

The Kiro Power packages the five skills. The Claude-compatible permission gate
and other global files under `home/.kiro/` remain managed by the homeshick
installation above, because Kiro Powers do not currently document packaging
arbitrary global hooks or configuration.

## Plugins

### test-before-install

Vet a third-party agent artifact (Claude Code skill, plugin, MCP server) or a
local "enhancement" from a remote or external source before installing it
locally. Fetches the source read-only into quarantine, runs static and
type-appropriate scanners in isolation, triages findings with a deterministic filter plus manual classification, and reports
a verdict with the side effects to consent to.

See [`plugins/test-before-install/skills/test-before-install/SKILL.md`](plugins/test-before-install/skills/test-before-install/SKILL.md).

### json-to-toon

Converts JSON command output (AWS CLI, `kubectl -o json`, `terraform show
-json`, `snyk-agent-scan --json`, etc.) to compact TOON notation before it
enters the conversation, to save ingestion tokens. Skips conversion when the
raw JSON itself is the deliverable (editing, piping to another JSON
consumer, saving for later). Maintains a living registry of known
JSON-emitting commands that grows as new ones are discovered.

See [`plugins/json-to-toon/skills/json-to-toon/SKILL.md`](plugins/json-to-toon/skills/json-to-toon/SKILL.md).

Measured token savings on real command output (`tiktoken`, `cl100k_base` /
`o200k_base` — an approximation of the actual Sonnet 5 tokenizer, not an
exact count):

| Source | JSON tokens | TOON tokens | Savings |
|---|---|---|---|
| `mnemon status` (tabular) | 481 | 195 | 59.5% |
| `mnemon search` (free-text) | 2521 | 2310 | 8.4% |

Savings scale with how tabular the data is: uniform arrays of objects
collapse into `key[N]{fields}:` header + rows, while prose-heavy fields
(e.g. long `content` strings) don't compress much beyond removing JSON
punctuation.

### settings-curator

Consolidate scattered per-directory `.claude/settings.local.json` files
(created when Claude Code sessions were started from subdirectories instead
of the repo root) into the root `.claude/settings.json` as durable, curated
permission rules, then replace the redundant nested `.claude` directories
with symlinks to the root one so future sessions share one config.

See [`plugins/settings-curator/skills/settings-curator/SKILL.md`](plugins/settings-curator/skills/settings-curator/SKILL.md).

### debugging-with-the-scientific-method

Replaces ad hoc "try this, try that" debugging with a written lab-notebook
log of hypothesis, experiment, and result — one falsifiable hypothesis at a
time, forcing precision and preventing repeated dead ends.

See [`plugins/debugging-with-the-scientific-method/skills/debugging-with-the-scientific-method/SKILL.md`](plugins/debugging-with-the-scientific-method/skills/debugging-with-the-scientific-method/SKILL.md).

Method and example adapted from Noam Elfanbaum's [debugging-with-the-scientific-method](https://github.com/noamelf/debugging-with-the-scientific-method).

### laya-local

Use [Laya](https://laya.convaiinnovations.com/), the open-weights (Apache-2.0)
System One decision model, locally instead of a hosted API. An overlay for the
`typesafe:typesafe-ai` skill: keeps its design guidance (narrow questions,
fan-out, code owns policy) and replaces the Jev-specific API details with the
verified Laya question schema, measured latency on Apple Silicon, quality
caveats (uncalibrated confidence, weak wide-choice and `score` questions) and
supply-chain safety notes. It assumes a local uv project with `laya` installed;
the paths and pinned revision inside are from the author's machine, so adapt
them. It also assumes the TypeSafe skill is installed alongside it.

See [`plugins/laya-local/skills/laya-local/SKILL.md`](plugins/laya-local/skills/laya-local/SKILL.md).

## Repository layout

The repository combines three packaging formats:

Claude Code marketplace:

```
.claude-plugin/marketplace.json                 - marketplace manifest
plugins/<name>/.claude-plugin/plugin.json       - per-plugin manifest
plugins/<name>/skills/<name>/SKILL.md           - canonical skill files
```

Kiro Agent Plugin / Power:

```
plugin.json                                     - Agent Plugins manifest
skills/<name> -> ../plugins/<name>/skills/<name> - skill directory links
```

The root `skills/` links expose the complete skill directories, including
`SKILL.md`, `references/`, and `scripts/`, without duplicating the canonical
files under `plugins/`.

Homeshick castle:

```
home/.cursor/                                   - Cursor global files
home/.kiro/                                     - Kiro global skills, hooks, and settings
```

See the [Claude Code plugin marketplace schema](https://code.claude.com/docs/en/plugin-marketplaces),
the [Agent Plugins specification](https://agent-plugins.org/), and the
[homeshick documentation](https://github.com/andsens/homeshick) for the
corresponding packaging formats.

## License

MIT, see [LICENSE](LICENSE).

### code-review

Language-agnostic, two-stage code review of a branch. A standard-library
Python precheck diffs against the base, classifies files, sizes the change,
flags mechanical issues (source without tests, manifest without lock file,
new migrations) and selects which reviewers run. Six specialist agents
(architecture, code quality, security, performance, test coverage,
documentation) then run in two parallel tiers and the findings are triaged
into a short "Fix before merge" report with follow-ups. It runs no linters
or scanners: your CI and hooks own those.

See [`plugins/code-review/skills/code-review/SKILL.md`](plugins/code-review/skills/code-review/SKILL.md).
