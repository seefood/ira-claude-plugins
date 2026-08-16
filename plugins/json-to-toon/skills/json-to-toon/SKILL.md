---
name: json-to-toon
description: "Automatically convert JSON command output to compact TOON notation to save ingestion tokens. Activate BEFORE reading any JSON output from commands (aws, kubectl, terraform, gh, docker, npm, etc.) or when stdout starts with { or [ and parses as valid JSON. Skip ONLY when the raw JSON itself is the deliverable (editing, piping to jq, saving to file, committing)."
---

# JSON to TOON

Pipes JSON-emitting command output through a bundled converter so large
structured/tabular results cost fewer tokens to read, without ever touching
the real JSON artifact the user or another tool might need.

## When to convert vs. not

Convert when the JSON is being read only so Claude can analyze, summarize,
or answer a question about it — the AWS API response, the `terraform plan
-json`, the scan results.

Do **not** convert when:
- the user is going to see/copy/edit the exact JSON
- the output is being saved to a file, committed, or passed to another
  JSON-consuming command (`jq`, a script, an API request body)
- exact byte fidelity is the point (debugging a parser, diffing a raw API
  response)

## Auto-detection heuristic

Rather than relying solely on the known-emitters registry, detect JSON
output heuristically:

1. If a command's stdout starts with `{` or `[` and parses as valid JSON,
   it is a candidate for conversion.
2. Apply the "convert vs. not" rules above — if the output is for reading/
   analysis, pipe through the converter.
3. If the command is not in `references/known-emitters.md`, add it after
   confirming it reliably emits JSON.

This eliminates manual rediscovery: any new JSON-emitting command is caught
on first encounter.

## Usage

Pipe the command's stdout through the converter, or pass it a file:

```bash
aws ec2 describe-instances --output json | scripts/json2toon.py
terraform show -json tfplan | scripts/json2toon.py
scripts/json2toon.py already-saved-output.json
```

### Options

```bash
# Truncate long string values (useful for description/body/content fields)
some-command --json | scripts/json2toon.py --truncate-strings 200
```

### Error handling

If the input is not valid JSON, the converter passes it through unchanged
to stdout. This prevents pipeline breakage when a command emits an error
message instead of JSON.

## Encoding features

The converter applies these token-saving encodings:

| Feature | Example |
|---|---|
| Uniform arrays of objects | `key[N]{fields}:` header + comma-joined rows |
| Nested uniform arrays | Objects with scalar + nested fields: scalar header + nested below |
| Timestamp compression | `created@2024-03-15T*` strips common date prefix from rows |
| Empty objects | `ø` instead of `{}` |
| String truncation | `--truncate-strings N` adds `…[truncated]` marker |
| Scalar arrays | `key[N]: val1,val2,val3` inline |
| Pass-through on error | Non-JSON input passes through unchanged |

## Known JSON emitters

Check `references/known-emitters.md` for programs/flags already confirmed
to emit JSON, with example invocations.

**When you find a new one**: if a command you're running turns out to emit
JSON (via a flag like `--json`/`--output json`/`-o json`, or JSON-shaped
stdout by default) and it isn't in the reference file yet, add a row there
(program, trigger flag, example) before moving on. This keeps the registry
current for future sessions instead of rediscovering it each time.

## Implementation note

`scripts/json2toon.py` is a from-scratch, stdlib-only implementation of the
TOON encoding idea. It has not been verified against the upstream toon-format
spec for byte-for-byte compatibility — the goal here is token reduction for
Claude's own reading, not interop with other TOON consumers.
