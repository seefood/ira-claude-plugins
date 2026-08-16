#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Convert JSON to TOON (Token-Oriented Object Notation).

Reads JSON from a file argument or stdin, writes TOON to stdout.
If the input is not valid JSON, it is passed through unchanged (so piping
a command that emits an error message to stderr + non-JSON to stdout won't
crash the pipeline).

This is a from-scratch, stdlib-only implementation of the TOON encoding
idea (not verified against the upstream toon-format spec byte-for-byte):
uniform arrays of objects become a `key[N]{field,...}:` header with
comma-joined rows, scalars become `key: value`, everything else nests
with 2-space indentation. Goal is token reduction for LLM ingestion of
JSON that a human never needs to see verbatim, not perfect round-tripping.

Usage:
    json2toon.py input.json
    json2toon.py --truncate-strings 200 input.json
    some-command --json | json2toon.py
    some-command --json | json2toon.py --truncate-strings 300
"""
import json
import re
import sys

INDENT = "  "
TRUNCATE_STRINGS = None  # Set via --truncate-strings N


def needs_quoting(s):
    """Return True if the string value needs JSON-style quoting in TOON output."""
    if s == "":
        return True
    if s.strip() != s:
        return True
    if any(c in s for c in (",", ":", "\n", "{", "}", "[", "]")):
        return True
    if s in ("true", "false", "null"):
        return True
    # Check if it looks numeric, but exclude NaN/Infinity which float() accepts
    # but are not valid JSON numbers
    if s in ("nan", "inf", "-inf", "infinity", "-infinity",
             "NaN", "Inf", "-Inf", "Infinity", "-Infinity"):
        return True
    try:
        float(s)
        return True
    except ValueError:
        return False


def truncate_string(s):
    """Truncate a string if --truncate-strings is set and it exceeds the limit."""
    if TRUNCATE_STRINGS is not None and len(s) > TRUNCATE_STRINGS:
        return s[:TRUNCATE_STRINGS] + "…[truncated]"
    return s


def scalar(value):
    """Encode a scalar value to its TOON representation."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        value = truncate_string(value)
        return json.dumps(value) if needs_quoting(value) else value
    raise TypeError(f"not a scalar: {value!r}")


def is_scalar(value):
    return value is None or isinstance(value, (bool, int, float, str))


def uniform_object_keys(items):
    """Return the shared key order if every item is a dict with identical keys
    and all leaf values are scalars or uniform arrays (recursively), else None."""
    if not items or not all(isinstance(i, dict) for i in items):
        return None
    keys = list(items[0].keys())
    for item in items:
        if list(item.keys()) != keys:
            return None
        if not all(is_scalar(v) for v in item.values()):
            return None
    return keys


def is_uniform_array(arr):
    """Check if an array is a uniform array of objects (all dicts with same scalar-only keys)."""
    return uniform_object_keys(arr) is not None


def detect_timestamp_prefix(items, keys):
    """For uniform arrays, detect timestamp columns where all values share a common
    prefix (e.g., same date). Returns a dict of {key: prefix} for compressible columns."""
    # ISO 8601 pattern: YYYY-MM-DDTHH:MM:SS or similar
    iso_pattern = re.compile(r'^\d{4}-\d{2}-\d{2}T')
    prefixes = {}
    for key in keys:
        values = [item[key] for item in items]
        if not all(isinstance(v, str) and iso_pattern.match(v) for v in values):
            continue
        if len(values) < 2:
            continue
        # Find common date prefix (YYYY-MM-DD or YYYY-MM-DDTHH:)
        # Use the shortest common prefix up to 'T' + hours
        first = values[0]
        # Try YYYY-MM-DDTHH: as prefix (11 chars)
        candidate = first[:11]
        if all(v.startswith(candidate) for v in values):
            prefixes[key] = candidate
        else:
            # Try just YYYY-MM-DD (10 chars)
            candidate = first[:10]
            if all(v.startswith(candidate) for v in values):
                prefixes[key] = candidate
    return prefixes


def encode_array(key_prefix, arr, depth, lines):
    """Encode an array, using uniform-table format when possible."""
    n = len(arr)

    if n == 0:
        lines.append(INDENT * depth + f"{key_prefix}[0]:")
        return

    keys = uniform_object_keys(arr)
    if keys is not None:
        # Uniform array of objects with scalar values — use table format
        ts_prefixes = detect_timestamp_prefix(arr, keys)
        header_parts = []
        for k in keys:
            if k in ts_prefixes:
                header_parts.append(f"{k}@{ts_prefixes[k]}*")
            else:
                header_parts.append(k)
        header = f"{key_prefix}[{n}]{{{','.join(header_parts)}}}:"
        lines.append(INDENT * depth + header)
        for item in arr:
            row_parts = []
            for k in keys:
                v = item[k]
                if k in ts_prefixes and isinstance(v, str):
                    # Strip the common prefix from timestamps
                    row_parts.append(scalar(v[len(ts_prefixes[k]):]))
                else:
                    row_parts.append(scalar(v))
            lines.append(INDENT * (depth + 1) + ",".join(row_parts))
        return

    # Check for uniform array of objects that have SOME nested uniform arrays
    # (mixed scalar + nested-array fields) — use nested table encoding
    if arr and all(isinstance(i, dict) for i in arr):
        first_keys = list(arr[0].keys())
        if all(list(item.keys()) == first_keys for item in arr):
            # All dicts have same keys — check if we can encode as nested tables
            scalar_keys = []
            nested_keys = []
            for k in first_keys:
                values_for_key = [item[k] for item in arr]
                if all(is_scalar(v) for v in values_for_key):
                    scalar_keys.append(k)
                elif all(isinstance(v, list) for v in values_for_key):
                    nested_keys.append(k)
                elif all(isinstance(v, dict) for v in values_for_key):
                    nested_keys.append(k)
                else:
                    break
            else:
                if scalar_keys and nested_keys:
                    # Encode with scalar fields on the header row, nested below
                    lines.append(INDENT * depth + f"{key_prefix}[{n}]:")
                    for item in arr:
                        # Emit scalar fields as a compact line
                        scalar_parts = [f"{k}={scalar(item[k])}" for k in scalar_keys]
                        lines.append(INDENT * (depth + 1) + "- " + " ".join(scalar_parts))
                        # Emit nested fields indented below
                        for k in nested_keys:
                            encode_pair(k, item[k], depth + 2, lines)
                    return

    # All scalars — inline
    if all(is_scalar(v) for v in arr):
        row = ",".join(scalar(v) for v in arr)
        lines.append(INDENT * depth + f"{key_prefix}[{n}]: {row}")
        return

    # Mixed array — list items
    lines.append(INDENT * depth + f"{key_prefix}[{n}]:")
    for item in arr:
        encode_list_item(item, depth + 1, lines)


def encode_list_item(value, depth, lines):
    prefix = INDENT * depth + "- "
    if isinstance(value, dict):
        if not value:
            lines.append(prefix + "ø")
            return
        first = True
        for k, v in value.items():
            if first:
                encode_pair(k, v, depth, lines, first_prefix=prefix)
                first = False
            else:
                encode_pair(k, v, depth + 1, lines)
    elif isinstance(value, list):
        lines.append(prefix.rstrip())
        encode_array("", value, depth + 1, lines)
    else:
        lines.append(prefix + scalar(value))


def encode_pair(key, value, depth, lines, first_prefix=None):
    indent = first_prefix if first_prefix is not None else INDENT * depth
    if is_scalar(value):
        lines.append(f"{indent}{key}: {scalar(value)}")
    elif isinstance(value, list):
        if not value:
            lines.append(f"{indent}{key}[0]:")
        else:
            tmp = []
            encode_array(key, value, 0, tmp)
            lines.append(indent + tmp[0])
            lines.extend(INDENT * depth + t for t in tmp[1:])
    elif isinstance(value, dict):
        if not value:
            lines.append(f"{indent}{key}: ø")
        else:
            lines.append(f"{indent}{key}:")
            encode_object(value, depth + 1, lines)
    else:
        raise TypeError(f"unsupported value: {value!r}")


def encode_object(obj, depth, lines):
    for k, v in obj.items():
        encode_pair(k, v, depth, lines)


def to_toon(data):
    lines = []
    if isinstance(data, dict):
        if not data:
            lines.append("ø")
        else:
            encode_object(data, 0, lines)
    elif isinstance(data, list):
        encode_array("", data, 0, lines)
    else:
        lines.append(scalar(data))
    return "\n".join(lines) + "\n"


def main():
    args = sys.argv[1:]
    global TRUNCATE_STRINGS
    input_file = None

    i = 0
    while i < len(args):
        if args[i] == "--truncate-strings":
            if i + 1 >= len(args):
                sys.stderr.write("error: --truncate-strings requires a number\n")
                sys.exit(1)
            try:
                TRUNCATE_STRINGS = int(args[i + 1])
            except ValueError:
                sys.stderr.write(f"error: --truncate-strings value must be an integer, got: {args[i + 1]}\n")
                sys.exit(1)
            i += 2
        elif args[i].startswith("-"):
            sys.stderr.write(f"error: unknown flag: {args[i]}\n")
            sys.exit(1)
        else:
            input_file = args[i]
            i += 1

    try:
        if input_file:
            with open(input_file) as f:
                raw = f.read()
        else:
            raw = sys.stdin.read()

        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        # Not valid JSON — pass through unchanged so the pipeline doesn't break
        sys.stdout.write(raw)
        return
    except FileNotFoundError:
        sys.stderr.write(f"error: file not found: {input_file}\n")
        sys.exit(1)
    except OSError as e:
        sys.stderr.write(f"error: {e}\n")
        sys.exit(1)

    sys.stdout.write(to_toon(data))


if __name__ == "__main__":
    main()
