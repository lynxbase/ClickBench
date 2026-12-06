#!/usr/bin/env bash
# Stores in an nsop store the newest result on c8g.4xlarge of every system
# that ClickBench publishes, as results of the clickbench suite of
# lynxbase/lynxdb. The published files are read, never changed.
set -euo pipefail

usage() {
	cat <<'EOF'
Usage: import-published.sh [--ref <ref>] <ClickBench checkout> <store>

For every system directory of the checkout, takes the newest
<system>/results/<YYYYMMDD>/c8g.4xlarge.json and runs nsop suite import on it
with the file's URL on GitHub. The store is a directory or s3://bucket/prefix.
When the files of two directories name systems of one key, each of them is
stored with --system <directory> and --system-name "<name> (<directory
without the key and ->)>".
With --ref, the files are read from that ref of the checkout's git
repository instead of its working tree.

A file that is stored already is skipped, so the script can run again. It
prints a line per file and a summary, and exits 1 when nsop refused a file.

Needs nsop 0.3.0 or later (nsop suite import --system-name) on the path.
EOF
}

ref=
while [ $# -gt 0 ]; do
	case $1 in
	--ref) ref=${2:?--ref needs a ref}; shift 2 ;;
	-h | --help) usage; exit 0 ;;
	-*) usage >&2; exit 2 ;;
	*) break ;;
	esac
done
[ $# -eq 2 ] || { usage >&2; exit 2; }
src=$1 store=$2

if ! help=$(nsop suite import -h 2>&1) || ! grep -q -- '-system-name' <<<"$help"; then
	echo "import-published.sh: needs nsop 0.3.0 or later, with nsop suite import --system-name; found: $(nsop version 2>&1 || echo no nsop)" >&2
	exit 1
fi
echo "using $(nsop version)"

machine=c8g.4xlarge
repo=lynxbase/lynxdb
upstream=https://github.com/ClickHouse/ClickBench/blob/main

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

if [ -n "$ref" ]; then
	git -C "$src" ls-tree -r --name-only "$ref" >"$tmp/files"
else
	(cd "$src" && find . -path "./*/results/*/$machine.json" | sed 's|^\./||') >"$tmp/files"
fi
# Dates are YYYYMMDD, so the last file of a directory in sorted order is its newest.
{ grep -E "^[^/]+/results/[0-9]{8}/${machine//./\\.}\.json\$" "$tmp/files" || true; } | LC_ALL=C sort |
	awk -F/ '{ newest[$1] = $0 } END { for (d in newest) print newest[d] }' | LC_ALL=C sort >"$tmp/newest"

# system_name prints a file's "system"; system_key the key nsop derives
# from it: the name lowercased, with every run of other characters than a-z
# and 0-9 made one -.
system_name() {
	sed -n 's/^[[:space:]]*"system"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$1" | head -n 1
}
system_key() {
	printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-+//; s/-+$//'
}

own=0
: >"$tmp/keyed"
while IFS= read -r f; do
	if [ "${f%%/*}" = lynxdb ]; then
		# LynxDB's results on the site are the ones nsop suite run measures.
		echo "left out  $f: the results of lynxdb itself come from nsop suite run"
		own=$((own + 1))
		continue
	fi
	file=$src/$f
	if [ -n "$ref" ]; then
		file=$tmp/files.d/$f
		mkdir -p "${file%/*}"
		git -C "$src" show "$ref:$f" >"$file"
	fi
	name=$(system_name "$file")
	printf '%s|%s|%s|%s\n' "$(system_key "$name")" "$name" "$f" "$file" >>"$tmp/keyed"
done <"$tmp/newest"

# Lines of keyed and plan are |-separated: a tab would let read merge empty fields.
# Directories whose files name the same system would share one slot, and the
# site would show only the newest of them: each is stored under its
# directory's name instead, and shown under the file's name followed by what
# tells the directory apart: opteryx-skene, of key opteryx, is "Opteryx (skene)".
cut -d '|' -f 1 "$tmp/keyed" | sed '/^$/d' | LC_ALL=C sort | uniq -d >"$tmp/collisions"
: >"$tmp/plan"
while IFS='|' read -r key name f file; do
	system= title=
	if grep -qxF -- "$key" "$tmp/collisions"; then
		system=${f%%/*}
		title="$name (${system#"$key"-})"
		echo "system $system  $f: its system key $key is also another directory's; shown as $title"
	fi
	printf '%s|%s|%s|%s|%s\n' "${system:-$key}" "$system" "$title" "$f" "$file" >>"$tmp/plan"
done <"$tmp/keyed"
clash=$(cut -d '|' -f 1 "$tmp/plan" | sed '/^$/d' | LC_ALL=C sort | uniq -d)
if [ -n "$clash" ]; then
	echo "import-published.sh: system keys still shared after renaming, nothing imported:" >&2
	printf '%s\n' "$clash" | while IFS= read -r k; do awk -F '|' -v k="$k" '$1 == k { print k "  " $4 }' "$tmp/plan"; done >&2
	exit 1
fi

imported=0 existed=0 refused=0
while IFS='|' read -r _ system title f file; do
	args=()
	[ -z "$system" ] || args=(--system "$system" --system-name "$title")
	if out=$(nsop suite import --data "$store" --repo "$repo" --format clickbench \
		--url "$upstream/$f" ${args[@]+"${args[@]}"} "$file" 2>&1); then
		case $out in
		*"is stored already"*)
			echo "stored already  $f"
			existed=$((existed + 1))
			;;
		*)
			id=${out##*nsop: stored }
			echo "imported  $f: ${id%% in *}"
			imported=$((imported + 1))
			;;
		esac
	else
		reason=$(printf '%s\n' "$out" | grep -v '^nsop: suite import: ' | sed "s|^nsop: $file: ||")
		echo "refused  $f: $reason"
		refused=$((refused + 1))
	fi
done <"$tmp/plan"

echo "$(wc -l <"$tmp/newest" | tr -d ' ') systems: $imported imported, $existed stored already, $refused refused, $own left out"
[ "$refused" -eq 0 ]
