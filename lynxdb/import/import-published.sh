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
With --ref, the files are read from that ref of the checkout's git
repository instead of its working tree.

A file that is stored already is skipped, so the script can run again. It
prints a line per file and a summary, and exits 1 when nsop refused a file.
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
grep -E "^[^/]+/results/[0-9]{8}/${machine//./\\.}\.json\$" "$tmp/files" | LC_ALL=C sort |
	awk -F/ '{ newest[$1] = $0 } END { for (d in newest) print newest[d] }' | LC_ALL=C sort >"$tmp/newest"

imported=0 existed=0 refused=0 own=0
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
	if out=$(nsop suite import --data "$store" --repo "$repo" --format clickbench \
		--url "$upstream/$f" "$file" 2>&1); then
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
done <"$tmp/newest"

echo "$(wc -l <"$tmp/newest" | tr -d ' ') systems: $imported imported, $existed stored already, $refused refused, $own left out"
[ "$refused" -eq 0 ]
