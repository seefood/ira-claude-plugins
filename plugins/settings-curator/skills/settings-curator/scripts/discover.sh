#!/usr/bin/env bash
# Discover scattered .claude directories in the current repo and summarize
# their settings. Run from the repo root.
#
# Usage:
#   discover.sh [repo-root]
#
# Output: structured report of all .claude directories found, their contents,
# permission entries, and whether they're candidates for unification.
set -euo pipefail

ROOT="${1:-.}"
ROOT="$(cd "$ROOT" && pwd)"

# Find the git root (if in a git repo)
GIT_ROOT=""
if git -C "$ROOT" rev-parse --show-toplevel >/dev/null 2>&1; then
	GIT_ROOT="$(git -C "$ROOT" rev-parse --show-toplevel)"
fi

echo "===================== SETTINGS CURATOR: DISCOVERY ====================="
echo "REPO_ROOT=$ROOT"
[[ -n "$GIT_ROOT" ]] && echo "GIT_ROOT=$GIT_ROOT"
echo

# --- Find all .claude directories (skip symlinks) ----------------------------
mapfile -t CLAUDE_DIRS < <(
	find "$ROOT" -name .claude -type d -not -path '*/.git/*' -not -path '*/node_modules/*' 2>/dev/null | sort
)

if [[ ${#CLAUDE_DIRS[@]} -eq 0 ]]; then
	echo "No .claude directories found."
	exit 0
fi

echo "Found ${#CLAUDE_DIRS[@]} .claude director(y/ies):"
echo

# --- Also find symlinks pointing to .claude -----------------------------------
mapfile -t CLAUDE_SYMLINKS < <(
	find "$ROOT" -name .claude -type l -not -path '*/.git/*' 2>/dev/null | sort
)

# --- Identify the canonical root .claude --------------------------------------
CANONICAL=""
for dir in "${CLAUDE_DIRS[@]}"; do
	rel="${dir#"$ROOT/"}"
	# The root-level .claude (depth 1 from repo root) is canonical
	if [[ "$rel" == ".claude" ]]; then
		CANONICAL="$dir"
		break
	fi
done

# If no root-level .claude, pick the one with a settings.json as canonical
if [[ -z "$CANONICAL" ]]; then
	for dir in "${CLAUDE_DIRS[@]}"; do
		if [[ -f "$dir/settings.json" ]]; then
			CANONICAL="$dir"
			break
		fi
	done
fi

echo "===================== CANONICAL ROOT ====================="
if [[ -n "$CANONICAL" ]]; then
	rel="${CANONICAL#"$ROOT/"}"
	echo "  $rel"

	# Check git status
	if [[ -n "$GIT_ROOT" ]]; then
		if git -C "$GIT_ROOT" check-ignore -q "$CANONICAL" 2>/dev/null; then
			echo "  git-status: IGNORED (personal/local)"
		elif git -C "$GIT_ROOT" ls-files --error-unmatch "$CANONICAL/settings.json" >/dev/null 2>&1; then
			echo "  git-status: TRACKED (shared with team — curation affects everyone)"
		else
			echo "  git-status: untracked (not committed yet)"
		fi
	fi

	# Summarize contents
	echo "  contents:"
	find "$CANONICAL" -type f | sed "s#$CANONICAL/##" | sort | while read -r f; do
		echo "    $f"
	done

	# Show settings.json permission count
	if [[ -f "$CANONICAL/settings.json" ]]; then
		allow_count="$(grep -c '"' "$CANONICAL/settings.json" 2>/dev/null || echo 0)"
		echo "  settings.json entries: ~$allow_count lines"
	fi
	if [[ -f "$CANONICAL/settings.local.json" ]]; then
		local_count="$(grep -c '"' "$CANONICAL/settings.local.json" 2>/dev/null || echo 0)"
		echo "  settings.local.json entries: ~$local_count lines"
	fi
else
	echo "  (none found — no root-level .claude directory)"
fi
echo

# --- Report each non-canonical directory --------------------------------------
echo "===================== SCATTERED DIRECTORIES ====================="
scatter_count=0
for dir in "${CLAUDE_DIRS[@]}"; do
	[[ "$dir" == "$CANONICAL" ]] && continue
	scatter_count=$((scatter_count + 1))
	rel="${dir#"$ROOT/"}"
	echo "--- $rel ---"

	# List contents
	contents=()
	while IFS= read -r f; do
		contents+=("$f")
	done < <(find "$dir" -type f -not -path '*/.git/*' | sed "s#$dir/##" | sort)

	echo "  contents: ${contents[*]:-<empty>}"

	# Classify: simple (only settings.local.json) vs. complex (has other files)
	if [[ ${#contents[@]} -eq 1 && "${contents[0]}" == "settings.local.json" ]]; then
		echo "  status: SIMPLE (only settings.local.json) — safe to merge+symlink"
	elif [[ ${#contents[@]} -eq 0 ]]; then
		echo "  status: EMPTY — can be removed and symlinked directly"
	else
		has_commands=false
		has_claude_md=false
		has_other=false
		for f in "${contents[@]}"; do
			case "$f" in
			commands/*) has_commands=true ;;
			CLAUDE.md) has_claude_md=true ;;
			settings.local.json) ;;
			settings.json) ;;
			*) has_other=true ;;
			esac
		done
		echo -n "  status: COMPLEX ("
		$has_commands && echo -n "commands/ "
		$has_claude_md && echo -n "CLAUDE.md "
		$has_other && echo -n "other-files "
		echo ") — needs manual review before unification"
	fi

	# Summarize permission entries from settings.local.json
	if [[ -f "$dir/settings.local.json" ]]; then
		echo "  permissions.allow:"
		# Extract allow entries (simple grep for quoted strings in the allow array)
		in_allow=false
		while IFS= read -r line; do
			if [[ "$line" =~ \"allow\" ]]; then
				in_allow=true
				continue
			fi
			if $in_allow; then
				if [[ "$line" =~ ^\s*\] ]]; then
					break
				fi
				# Strip leading whitespace and trailing comma
				entry="${line#"${line%%[![:space:]]*}"}"
				entry="${entry%,}"
				if [[ -n "$entry" && "$entry" != "[" ]]; then
					echo "    $entry"
				fi
			fi
		done <"$dir/settings.local.json"
	fi
	echo
done

if [[ $scatter_count -eq 0 ]]; then
	echo "  (none — all directories are canonical or already symlinked)"
fi

# --- Report existing symlinks -------------------------------------------------
if [[ ${#CLAUDE_SYMLINKS[@]} -gt 0 ]]; then
	echo
	echo "===================== EXISTING SYMLINKS ====================="
	for link in "${CLAUDE_SYMLINKS[@]}"; do
		rel="${link#"$ROOT/"}"
		target="$(readlink "$link")"
		resolved="$(readlink -f "$link" 2>/dev/null || echo "BROKEN")"
		if [[ "$resolved" == "$CANONICAL" ]]; then
			echo "  $rel -> $target (✓ points to canonical)"
		elif [[ "$resolved" == "BROKEN" ]]; then
			echo "  $rel -> $target (✗ BROKEN)"
		else
			echo "  $rel -> $target (⚠ points elsewhere: $resolved)"
		fi
	done
fi

# --- .gitignore check ---------------------------------------------------------
echo
echo "===================== .GITIGNORE STATUS ====================="
if [[ -f "$ROOT/.gitignore" ]]; then
	claude_ignores="$(grep -n '\.claude' "$ROOT/.gitignore" 2>/dev/null || true)"
	if [[ -n "$claude_ignores" ]]; then
		echo "  .gitignore entries matching .claude:"
		echo "$claude_ignores" | while IFS= read -r line; do
			printf '    %s\n' "$line"
		done
		# Check if the pattern is anchored (only covers root)
		if grep -q '^/\.claude' "$ROOT/.gitignore" 2>/dev/null; then
			echo "  ⚠ Pattern is anchored (/.claude) — symlinks in subdirs may NOT be ignored"
			echo "    Consider: .claude/ (unanchored) or add each subdir path"
		fi
	else
		echo "  No .claude entries in .gitignore"
		echo "  ⚠ Symlinks may show up as untracked files"
	fi
else
	echo "  No .gitignore found at repo root"
fi

# --- Summary ------------------------------------------------------------------
echo
echo "===================== SUMMARY ====================="
echo "  Canonical: ${CANONICAL:-none}"
echo "  Scattered: $scatter_count"
echo "  Symlinks: ${#CLAUDE_SYMLINKS[@]}"
echo
echo "NEXT STEPS:"
echo "1. Read each scattered settings.local.json above"
echo "2. Classify entries as durable / noise / out-of-scope (see SKILL.md Step 2)"
echo "3. Backup root settings.json before writing"
echo "4. Promote durable entries, drop noise, flag out-of-scope"
echo "5. Replace scattered dirs with symlinks to canonical root"
echo "6. Fix .gitignore if needed"
echo "7. Verify with: find . -name .claude -type l -exec readlink -f {} \\;"
