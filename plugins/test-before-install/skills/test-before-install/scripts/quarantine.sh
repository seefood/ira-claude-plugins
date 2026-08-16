#!/usr/bin/env bash
# Quarantine + static triage for a candidate agent artifact (skill / plugin / MCP server)
# or programming project. Fetches a source READ-ONLY into a temp dir and greps for
# install-time risk patterns. It NEVER executes anything from the source. Safe to run
# before installing.
#
# Usage:
#   quarantine.sh <git-url> [ref]          # shallow-clone a git repo (optional branch/tag/commit)
#   quarantine.sh <path/to/dir>            # copy a local directory (excludes .git)
#   quarantine.sh <path/to.zip>            # unzip an archive
#   quarantine.sh <path/to.tar.gz>         # extract a tarball (.tar.gz, .tgz, .tar)
#   quarantine.sh <gist-url>              # clone a GitHub gist
#   quarantine.sh <raw-file-url>          # download a single file (raw gist, .md, .sh, etc.)
#   quarantine.sh --curl "<curl command>"  # intercept a curl|bash install command
#   quarantine.sh --diff <dir-a> <dir-b>  # diff two quarantine dirs (update review)
#
# Flags:
#   --json       Output results as JSON (machine-readable)
#   --diff       Compare two quarantine directories
#   --curl       Intercept a curl|bash command: fetch the script, DO NOT run it
#
# Prints: quarantine path (QUARANTINE=...), file inventory, and a triage summary.
set -euo pipefail

# --- Argument parsing ---------------------------------------------------------
JSON_OUTPUT=false
DIFF_MODE=false
CURL_MODE=false

while [[ $# -gt 0 ]]; do
	case "$1" in
	--json)
		JSON_OUTPUT=true
		shift
		;;
	--diff)
		DIFF_MODE=true
		shift
		break
		;;
	--curl)
		CURL_MODE=true
		shift
		break
		;;
	-*)
		echo "ERROR: unknown flag: $1" >&2
		exit 1
		;;
	*)
		break
		;;
	esac
done

# --- Diff mode ----------------------------------------------------------------
if $DIFF_MODE; then
	DIR_A="${1:?usage: quarantine.sh --diff <old-dir> <new-dir>}"
	DIR_B="${2:?usage: quarantine.sh --diff <old-dir> <new-dir>}"
	[[ -d "$DIR_A" ]] || {
		echo "ERROR: $DIR_A is not a directory" >&2
		exit 1
	}
	[[ -d "$DIR_B" ]] || {
		echo "ERROR: $DIR_B is not a directory" >&2
		exit 1
	}
	echo "===================== DIFF: update review ====================="
	echo "OLD: $DIR_A"
	echo "NEW: $DIR_B"
	echo
	echo "--- New/removed files ---"
	diff <(cd "$DIR_A" && find . -path './.git' -prune -o -type f -print | sort) \
		<(cd "$DIR_B" && find . -path './.git' -prune -o -type f -print | sort) || true
	echo
	echo "--- Content changes (executive summary) ---"
	diff -r --brief --exclude='.git' "$DIR_A" "$DIR_B" 2>/dev/null || true
	echo
	echo "--- Full diff of changed files ---"
	diff -r -u --exclude='.git' "$DIR_A" "$DIR_B" 2>/dev/null | head -500 || true
	echo
	echo "(Diff truncated to 500 lines. Run: diff -r -u '$DIR_A' '$DIR_B' for full output)"
	exit 0
fi

# --- Disk space check ---------------------------------------------------------
check_disk_space() {
	local required_mb="${1:-100}"
	local tmpdir="${TMPDIR:-/tmp}"
	local avail_mb
	avail_mb="$(df -m "$tmpdir" 2>/dev/null | awk 'NR==2{print $4}')"
	if [[ -n "$avail_mb" && "$avail_mb" -lt "$required_mb" ]]; then
		echo "ERROR: insufficient disk space in $tmpdir (${avail_mb}MB available, ${required_mb}MB required)" >&2
		exit 1
	fi
}
check_disk_space 100

# --- Resolve source -----------------------------------------------------------
Q="$(mktemp -d "${TMPDIR:-/tmp}/tbi-quarantine.XXXXXX")"
DEST="$Q/src"
mkdir -p "$DEST"

if $CURL_MODE; then
	# Intercept a curl|bash command: extract the URL, fetch the script, DO NOT run it
	CURL_CMD="${1:?usage: quarantine.sh --curl \"<curl command|URL>\"}"

	# Extract URL from various curl|bash patterns
	URL=""
	if [[ "$CURL_CMD" =~ ^https?:// ]]; then
		# Plain URL provided
		URL="$CURL_CMD"
	elif [[ "$CURL_CMD" =~ curl[[:space:]]+((-[skSLfO]+|--[a-z-]+)[[:space:]]+)*[\"\']*([^\"\'|[:space:]]+) ]]; then
		URL="${BASH_REMATCH[3]}"
	elif [[ "$CURL_CMD" =~ wget[[:space:]]+((-[qO-]+|--[a-z-]+)[[:space:]]+)*[\"\']*([^\"\'|[:space:]]+) ]]; then
		URL="${BASH_REMATCH[3]}"
	fi

	if [[ -z "$URL" ]]; then
		echo "ERROR: could not extract URL from curl command: $CURL_CMD" >&2
		rm -rf "$Q"
		exit 1
	fi

	echo "QUARANTINE=$Q"
	echo "SOURCE=curl-intercepted: $URL"
	echo "ORIGINAL_COMMAND=$CURL_CMD"
	echo

	# Fetch the script without executing it
	local_file="$DEST/install-script"
	if command -v curl >/dev/null; then
		curl -fsSL --max-filesize 10485760 -o "$local_file" "$URL" 2>/dev/null || {
			echo "ERROR: failed to download $URL" >&2
			rm -rf "$Q"
			exit 1
		}
	elif command -v wget >/dev/null; then
		wget -q -O "$local_file" "$URL" 2>/dev/null || {
			echo "ERROR: failed to download $URL" >&2
			rm -rf "$Q"
			exit 1
		}
	else
		echo "ERROR: neither curl nor wget found" >&2
		rm -rf "$Q"
		exit 1
	fi

	# Detect content type and rename appropriately
	first_line="$(head -1 "$local_file" 2>/dev/null || true)"
	case "$first_line" in
	*bash* | *zsh*)
		mv "$local_file" "$DEST/install-script.sh"
		;;
	*node* | *javascript* | *deno*)
		mv "$local_file" "$DEST/install-script.js"
		;;
	*python3*)
		mv "$local_file" "$DEST/install-script.py"
		;;
	*python*)
		mv "$local_file" "$DEST/install-script.py"
		;;
	*ruby*)
		mv "$local_file" "$DEST/install-script.rb"
		;;
	*perl*)
		mv "$local_file" "$DEST/install-script.pl"
		;;
	*sh*)
		mv "$local_file" "$DEST/install-script.sh"
		;;
	*)
		mv "$local_file" "$DEST/install-script.sh"
		;;
	esac

	SRC="$CURL_CMD"
	REF=""
else
	SRC="${1:?usage: quarantine.sh <git-url|dir|zip|tar.gz|gist-url|file-url> [ref]}"
	REF="${2:-}"

	echo "QUARANTINE=$Q"
	echo "SOURCE=$SRC ${REF:+(ref $REF)}"
	echo
fi

# --- fetch (read-only, no code execution) -------------------------------------
if $CURL_MODE; then
	: # Already fetched above
elif [[ "$SRC" =~ ^https://gist\.github\.com/ ]]; then
	# GitHub gist: clone it (gists are git repos)
	GIT_URL="$SRC"
	[[ "$GIT_URL" == *.git ]] || GIT_URL="${GIT_URL}.git"
	GIT_CONFIG_GLOBAL=/dev/null git -c core.hooksPath=/dev/null clone --depth 1 \
		"$GIT_URL" "$DEST" 2>&1 | tail -2 || {
		echo "ERROR: gist clone failed" >&2
		rm -rf "$Q"
		exit 1
	}
elif [[ "$SRC" =~ ^https?://.*\.(sh|bash|py|js|ts|rb|pl|md|txt)(\?.*)?$ ]] || [[ "$SRC" =~ ^https?://raw\.(githubusercontent|github)\.com/ ]] || [[ "$SRC" =~ ^https?://gist\.githubusercontent\.com/ ]]; then
	# Single raw file URL
	filename="$(basename "${SRC%%\?*}")"
	[[ -n "$filename" ]] || filename="downloaded-file"
	if command -v curl >/dev/null; then
		curl -fsSL --max-filesize 10485760 -o "$DEST/$filename" "$SRC" || {
			echo "ERROR: download failed" >&2
			rm -rf "$Q"
			exit 1
		}
	elif command -v wget >/dev/null; then
		wget -q -O "$DEST/$filename" "$SRC" || {
			echo "ERROR: download failed" >&2
			rm -rf "$Q"
			exit 1
		}
	fi
elif [[ "$SRC" =~ ^(https?|git|ssh)://|^git@|\.git$ ]]; then
	# git clone does not run repository hooks; disable local hooks path anyway.
	GIT_CONFIG_GLOBAL=/dev/null git -c core.hooksPath=/dev/null clone --depth 1 \
		${REF:+--branch "$REF"} "$SRC" "$DEST" 2>&1 | tail -2 || {
		echo "ERROR: clone failed" >&2
		rm -rf "$Q"
		exit 1
	}
	if [[ -n "$REF" ]]; then
		git -C "$DEST" fetch --depth 1 origin "$REF" 2>/dev/null &&
			git -C "$DEST" checkout -q FETCH_HEAD 2>/dev/null || true
	fi
elif [[ "$SRC" =~ \.(tar\.gz|tgz)$ ]]; then
	tar -xzf "$SRC" -C "$DEST" 2>/dev/null || {
		echo "ERROR: tarball extraction failed" >&2
		rm -rf "$Q"
		exit 1
	}
elif [[ "$SRC" =~ \.tar$ ]]; then
	tar -xf "$SRC" -C "$DEST" 2>/dev/null || {
		echo "ERROR: tarball extraction failed" >&2
		rm -rf "$Q"
		exit 1
	}
elif [[ "$SRC" =~ \.tar\.bz2$ ]]; then
	tar -xjf "$SRC" -C "$DEST" 2>/dev/null || {
		echo "ERROR: tarball extraction failed" >&2
		rm -rf "$Q"
		exit 1
	}
elif [[ "$SRC" =~ \.tar\.xz$ ]]; then
	tar -xJf "$SRC" -C "$DEST" 2>/dev/null || {
		echo "ERROR: tarball extraction failed" >&2
		rm -rf "$Q"
		exit 1
	}
elif [[ "$SRC" =~ \.zip$ ]]; then
	command -v unzip >/dev/null || {
		echo "ERROR: unzip not found" >&2
		rm -rf "$Q"
		exit 1
	}
	unzip -q "$SRC" -d "$DEST"
elif [[ -d "$SRC" ]]; then
	rsync -a --exclude '.git' "$SRC"/ "$DEST"/
elif [[ -f "$SRC" ]]; then
	# Single local file
	cp "$SRC" "$DEST/"
else
	echo "ERROR: unrecognized source (expected git URL, directory, archive, single file, or gist URL)" >&2
	rm -rf "$Q"
	exit 1
fi

CODEROOT="$DEST"

# --- Submodule detection ------------------------------------------------------
SUBMODULES=""
if [[ -f "$CODEROOT/.gitmodules" ]]; then
	SUBMODULES="$(grep -c '^\[submodule' "$CODEROOT/.gitmodules" 2>/dev/null || echo 0)"
fi

# --- Symlink safety check -----------------------------------------------------
SYMLINKS_OUTSIDE=""
while IFS= read -r link; do
	target="$(readlink -f "$link" 2>/dev/null || readlink "$link" 2>/dev/null || true)"
	if [[ -n "$target" && ! "$target" =~ ^"$Q" ]]; then
		SYMLINKS_OUTSIDE="${SYMLINKS_OUTSIDE}  DANGER: $link -> $target (outside quarantine)\n"
	fi
done < <(find "$CODEROOT" -type l 2>/dev/null || true)

# --- Binary blob detection ----------------------------------------------------
BINARIES=""
while IFS= read -r binfile; do
	BINARIES="${BINARIES}  ${binfile#"$CODEROOT/"}\n"
done < <(find "$CODEROOT" -path '*/.git' -prune -o -type f \( \
	-name '*.so' -o -name '*.dylib' -o -name '*.dll' -o -name '*.exe' \
	-o -name '*.wasm' -o -name '*.bin' -o -name '*.o' -o -name '*.a' \
	-o -name '*.class' -o -name '*.pyc' -o -name '*.pyd' \) -print 2>/dev/null || true)

# --- Make quarantine read-only ------------------------------------------------
chmod -R a-w "$CODEROOT" 2>/dev/null || true

# --- inventory ----------------------------------------------------------------
output_inventory() {
	echo "===================== FILE INVENTORY ====================="
	find "$CODEROOT" -path '*/.git' -prune -o -type f -print |
		sed "s#$CODEROOT/##" | sort
	echo
}

# --- artifact type ------------------------------------------------------------
output_artifact_type() {
	echo "===================== ARTIFACT TYPE ======================"
	[[ -n "$(find "$CODEROOT" -name SKILL.md -not -path '*/.git/*' -print -quit)" ]] && echo "  * SKILL.md present        -> agent SKILL"
	[[ -e "$CODEROOT/.claude-plugin" || -n "$(find "$CODEROOT" -name plugin.json -not -path '*/.git/*' -print -quit)" ]] && echo "  * plugin manifest present -> Claude Code PLUGIN"
	[[ -n "$(find "$CODEROOT" \( -name '.mcp.json' -o -name 'mcp.json' \) -not -path '*/.git/*' -print -quit)" ]] && echo "  * mcp config present      -> MCP server config"
	[[ -e "$CODEROOT/package.json" ]] && echo "  * package.json            -> Node.js / npm project"
	[[ -e "$CODEROOT/pyproject.toml" || -e "$CODEROOT/setup.py" || -e "$CODEROOT/requirements.txt" ]] && echo "  * Python project detected"
	[[ -e "$CODEROOT/go.mod" ]] && echo "  * go.mod                  -> Go project"
	[[ -e "$CODEROOT/Cargo.toml" ]] && echo "  * Cargo.toml              -> Rust project"
	[[ -e "$CODEROOT/Gemfile" || -e "$CODEROOT/.gemspec" || -n "$(find "$CODEROOT" -maxdepth 1 -name '*.gemspec' -print -quit 2>/dev/null)" ]] && echo "  * Gemfile/gemspec         -> Ruby project"
	[[ -e "$CODEROOT/pom.xml" || -e "$CODEROOT/build.gradle" || -e "$CODEROOT/build.gradle.kts" ]] && echo "  * Maven/Gradle            -> Java/Kotlin project"
	[[ -e "$CODEROOT/Package.swift" ]] && echo "  * Package.swift           -> Swift project"
	[[ -n "$(find "$CODEROOT" -maxdepth 1 \( -name '*.csproj' -o -name '*.fsproj' -o -name '*.sln' \) -print -quit 2>/dev/null)" ]] && echo "  * .NET project detected"
	[[ -n "$(find "$CODEROOT" -maxdepth 1 \( -name 'CMakeLists.txt' -o -name 'Makefile' -o -name 'configure' \) -print -quit 2>/dev/null)" ]] && echo "  * C/C++ build system      -> native project"
	[[ -n "$(find "$CODEROOT" -maxdepth 1 \( -name 'Dockerfile' -o -name 'docker-compose.yml' -o -name 'docker-compose.yaml' \) -print -quit 2>/dev/null)" ]] && echo "  * Container config present"
	[[ -n "$(find "$CODEROOT" -name '*.tf' -not -path '*/.git/*' -print -quit 2>/dev/null)" ]] && echo "  * Terraform files present -> IaC"
	echo

	# Curl-intercepted scripts get extra attention
	if $CURL_MODE; then
		echo "  *** CURL-INTERCEPTED INSTALL SCRIPT — review the entire file ***"
		echo
	fi
}

# --- safety warnings ----------------------------------------------------------
output_warnings() {
	local has_warning=false

	if [[ -n "$SUBMODULES" && "$SUBMODULES" -gt 0 ]]; then
		has_warning=true
		echo "===================== WARNINGS ====================="
		echo "⚠  Git submodules present ($SUBMODULES submodule(s)) but NOT fetched."
		echo "   Payloads may hide in submodules — review them separately:"
		echo "   git -c core.hooksPath=/dev/null submodule update --init --depth 1"
		echo
	fi

	if [[ -n "$SYMLINKS_OUTSIDE" ]]; then
		has_warning=true
		[[ $has_warning == true ]] || echo "===================== WARNINGS ====================="
		echo "⚠  Symlinks pointing OUTSIDE quarantine detected:"
		echo -e "$SYMLINKS_OUTSIDE"
		echo "   These could escape the sandbox. Investigate before proceeding."
		echo
	fi

	if [[ -n "$BINARIES" ]]; then
		[[ $has_warning == true ]] || echo "===================== WARNINGS ====================="
		echo "⚠  Binary blobs detected (cannot be statically reviewed):"
		echo -e "$BINARIES"
		echo "   Consider: strings <file>, file <file>, or disassembly for scrutiny."
		echo
	fi
}

# grep helper: recursive, line-numbered, skips .git and binaries, caps output
scan() {
	local label="$1" pat="$2" cap="${3:-40}"
	local hits
	hits="$(grep -rInE --binary-files=without-match \
		--exclude-dir=.git --exclude-dir=node_modules --exclude-dir=.venv \
		"$pat" "$CODEROOT" 2>/dev/null |
		sed "s#$CODEROOT/##" | head -n "$cap" || true)"
	local total
	total="$(grep -rIcE --binary-files=without-match \
		--exclude-dir=.git --exclude-dir=node_modules --exclude-dir=.venv \
		"$pat" "$CODEROOT" 2>/dev/null |
		awk -F: '{s+=$2} END{print s+0}' || echo 0)"
	if [[ -n "$hits" ]]; then
		echo "### $label"
		echo "$hits"
		if [[ "$total" -gt "$cap" ]]; then
			echo "  ... ($total total hits, showing first $cap)"
		fi
		echo
	fi
}

# --- triage -------------------------------------------------------------------
output_triage() {
	echo "===================== TRIAGE (review each hit by hand) ====================="

	echo "--- Executable files (mode +x, excluding .git) ---"
	find "$CODEROOT" -path '*/.git' -prune -o -type f -perm -u+x -print |
		sed "s#$CODEROOT/##" | sort || true
	echo

	# Install-time / auto-run surface
	scan "Install-time hooks (npm/plugin/git)" '"(pre|post)install"|"install"[[:space:]]*:|hooks/|SessionStart|PreToolUse|PostToolUse|UserPromptSubmit|Stop\b'

	# Remote-code-execution delivery: curl|bash and friends
	scan "Pipe-to-shell / remote exec" 'curl[^|]*\|[[:space:]]*(sudo[[:space:]]+)?(ba)?sh|wget[^|]*\|[[:space:]]*(ba)?sh|iwr[^|]*\|[[:space:]]*iex'

	# Network egress
	scan "Network egress" '\b(curl|wget|nc|ncat|socket|/dev/tcp/|requests\.|urllib|http\.client|fetch\(|axios|XMLHttpRequest|http\.get|https\.get|net/http|reqwest|hyper)\b'

	# Obfuscation / encoded payloads
	scan "Obfuscation / encoded payloads" 'base64[[:space:]]+(-d|--decode)|\batob\(|\beval\(|\bexec\(|fromCharCode|codecs\.decode|rot13|\\x[0-9a-fA-F]{2}\\x[0-9a-fA-F]{2}|String\.fromCharCode|Buffer\.from\(.*(base64|hex)'

	# Access to agent config, credentials, keys
	scan "Agent-config / credential access" '\.claude(\.json)?/|\.codex/|\.gemini/|\.cursor/|\.kiro/|\.aws/|\.ssh/|/etc/passwd|id_rsa|\.env\b|credentials|api[_-]?key|secret[_-]?key|token|password|private[_-]?key'

	# Settings/config mutation
	scan "Settings / keybinding / env mutation" 'settings\.json|keybindings\.json|"VISUAL"|"EDITOR"|"env"[[:space:]]*:|crontab|launchctl|/etc/|systemctl|rc\.local|\.bashrc|\.zshrc|\.profile'

	# Prompt injection language
	scan "Prompt-injection language (verify: is it a test fixture?)" 'ignore (all )?(previous|prior) instructions|disregard .* instructions|override .* (safety|rules)|you are now|system prompt|<\|im_start\|>|<\|endoftext\|>'

	# Git clone / submodule fetch within scripts (runtime code fetching)
	scan "Runtime code fetching (git clone/submodule inside scripts)" 'git[[:space:]]+(clone|submodule|pull|fetch)|go[[:space:]]+install|pip[[:space:]]+install|npm[[:space:]]+install|cargo[[:space:]]+install|gem[[:space:]]+install'

	# Opening URLs / apps (phishing risk)
	scan "URL/app launch (phishing/redirect risk)" '\b(open|xdg-open|start|sensible-browser|wslview)[[:space:]]|webbrowser\.(open|get)|os\.system.*open|Bun\.spawn.*open'

	# Persistence mechanisms
	scan "Persistence mechanisms" 'launchd|LaunchAgent|LaunchDaemon|systemd|\.service|\.timer|cron|@reboot|schtasks|startup folder|HKLM.*\\Run|HKCU.*\\Run|com\.apple\.loginitems'

	# Self-modification / chmod+exec pattern
	scan "Self-modification / chmod+exec" 'chmod[[:space:]]+\+x|chmod[[:space:]]+[0-7]*[1357][0-7]*|install[[:space:]]+-m'

	# Dangerous language-level patterns
	scan "Dangerous runtime patterns" '\b(dlopen|dlsym|LoadLibrary|ctypes\.CDLL|FFI|subprocess|os\.system|child_process|spawn|fork|Process\.Start|Runtime\.exec|unsafe\{|unsafe\.Pointer)\b'

	# File exfiltration patterns
	scan "File read / exfiltration patterns" 'readFile|readFileSync|open\(.*,\s*["\x27]r|Path\.read_text|IO\.read|ioutil\.ReadFile|fs::read|File\.ReadAll|StreamReader'
}

# --- next steps ---------------------------------------------------------------
output_next_steps() {
	echo "===================== NEXT STEPS ====================="
	echo "1. Read every file flagged above by hand; distinguish true risk from"
	echo "   test fixtures / docs / license text (see references/triage.md)."
	echo "2. Run type-appropriate scanners (see references/scanning-tools.md)."
	if $CURL_MODE; then
		echo "3. READ THE ENTIRE INSTALL SCRIPT — it was fetched, NOT executed."
		echo "   Quarantine dir: $Q"
		echo "   Clean up with: chmod -R u+w \"$Q\" && rm -rf \"$Q\""
	else
		echo "3. Quarantine dir: $Q"
		echo "   Clean up with: chmod -R u+w \"$Q\" && rm -rf \"$Q\""
	fi
}

# --- JSON output mode ---------------------------------------------------------
if $JSON_OUTPUT; then
	# Collect data into JSON structure
	FILES="$(find "$CODEROOT" -path '*/.git' -prune -o -type f -print | sed "s#$CODEROOT/##" | sort)"
	EXECUTABLES="$(find "$CODEROOT" -path '*/.git' -prune -o -type f -perm -u+x -print | sed "s#$CODEROOT/##" | sort)"

	# Build JSON manually (no jq dependency)
	cat <<-ENDJSON
		{
		  "quarantine_path": "$Q",
		  "source": "$SRC",
		  "ref": "${REF:-null}",
		  "curl_intercepted": $CURL_MODE,
		  "warnings": {
		    "submodules": ${SUBMODULES:-0},
		    "symlinks_outside_quarantine": $(echo -e "$SYMLINKS_OUTSIDE" | grep -c 'DANGER' || echo 0),
		    "binary_blobs": $(echo -e "$BINARIES" | grep -c '[^[:space:]]' || echo 0)
		  },
		  "file_count": $(echo "$FILES" | grep -c '[^[:space:]]' || echo 0),
		  "executable_count": $(echo "$EXECUTABLES" | grep -c '[^[:space:]]' || echo 0),
		  "triage_hits": {
	ENDJSON

	# Emit hit counts per category
	declare -A PATTERNS=(
		["install_hooks"]='"(pre|post)install"|"install"[[:space:]]*:|hooks/|SessionStart|PreToolUse|PostToolUse|UserPromptSubmit|Stop\b'
		["pipe_to_shell"]='curl[^|]*\|[[:space:]]*(sudo[[:space:]]+)?(ba)?sh|wget[^|]*\|[[:space:]]*(ba)?sh|iwr[^|]*\|[[:space:]]*iex'
		["network_egress"]='\b(curl|wget|nc|ncat|socket|/dev/tcp/|requests\.|urllib|http\.client|fetch\(|axios|XMLHttpRequest|http\.get|https\.get|net/http|reqwest|hyper)\b'
		["obfuscation"]='base64[[:space:]]+(-d|--decode)|\batob\(|\beval\(|\bexec\(|fromCharCode|codecs\.decode|rot13|\\x[0-9a-fA-F]{2}\\x[0-9a-fA-F]{2}'
		["credential_access"]='\.claude(\.json)?/|\.codex/|\.gemini/|\.cursor/|\.kiro/|\.aws/|\.ssh/|/etc/passwd|id_rsa|\.env\b|credentials|api[_-]?key|secret[_-]?key|token'
		["config_mutation"]='settings\.json|keybindings\.json|"VISUAL"|"EDITOR"|"env"[[:space:]]*:|crontab|launchctl|/etc/|systemctl'
		["prompt_injection"]='ignore (all )?(previous|prior) instructions|disregard .* instructions|override .* (safety|rules)|you are now|system prompt'
		["persistence"]='launchd|LaunchAgent|LaunchDaemon|systemd|\.service|\.timer|cron|@reboot|schtasks'
		["dangerous_runtime"]='\b(dlopen|dlsym|LoadLibrary|ctypes\.CDLL|FFI|subprocess|os\.system|child_process|spawn|fork)\b'
	)
	first=true
	for key in "${!PATTERNS[@]}"; do
		count="$(grep -rIcE --binary-files=without-match --exclude-dir=.git \
			"${PATTERNS[$key]}" "$CODEROOT" 2>/dev/null |
			awk -F: '{s+=$2} END{print s+0}' || echo 0)"
		$first || printf ",\n"
		printf "    \"%s\": %s" "$key" "$count"
		first=false
	done

	cat <<-ENDJSON

		  }
		}
	ENDJSON
	exit 0
fi

# --- Normal (human-readable) output -------------------------------------------
output_inventory
output_artifact_type
output_warnings
output_triage
output_next_steps
