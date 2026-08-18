#!/bin/bash
# Block reads of secret files (.env, .env.build, .env.run, .env.run.local)
# Exit 2 = block tool execution; STDERR returned to LLM.

EVENT=$(cat)
# Extract the file path from tool_input — handles both "path" and nested "operations[].path"
FILE_PATH=$(echo "$EVENT" | python3 -c "
import json, sys
event = json.load(sys.stdin)
ti = event.get('tool_input', {})
# Direct path field
p = ti.get('path', '')
if p:
    print(p)
    sys.exit(0)
# Operations array (read tool format)
for op in ti.get('operations', []):
    p = op.get('path', '')
    if p:
        print(p)
        sys.exit(0)
" 2>/dev/null)

# Check against blocked file basenames
BASENAME=$(basename "$FILE_PATH" 2>/dev/null)
case "$BASENAME" in
	.env | .env.build | .env.run | .env.run.local)
		echo "BLOCKED: reading $BASENAME is denied — it contains secrets. Reference env var names from .env.example or docs/DATABASE.md instead." >&2
		exit 2
		;;
esac

exit 0
