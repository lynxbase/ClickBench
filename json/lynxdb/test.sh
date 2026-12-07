#!/bin/bash
# The test of the entry: runs the suite jsonbench of nsop.yaml at the scale 1m
# (file_0001.json.gz, 135 MB, downloaded once) through `nsop suite run` and
# checks the result, then compares the answers of LynxDB with ClickHouse's
# when clickhouse-local is on the path. Needs nsop, jq, curl and python3.
#
#   LYNXDB_BINARY=/path/to/lynxdb ./test.sh
#
# LYNXDB_BINARY  the LynxDB binary to test, a release build; default ./lynxdb
# LYNXDB_TEST_DIR  where the file, the result and the data go; default
#                /var/tmp/lynxdb-jsonbench-test
# TEST_REF       the revision of this repository to run; default the branch
#                checked out. nsop clones it, so the changes must be committed.
# LYNXDB_PORT and LYNXDB_INGEST_OTLP_HTTP_LISTEN move the server's listeners,
# as for the other scripts.
set -e -o pipefail

cd "$(dirname "$0")"
REPO=$(cd ../.. && pwd -P)
DIR="${LYNXDB_TEST_DIR:-/var/tmp/lynxdb-jsonbench-test}"
REF="${TEST_REF:-$(git -C "${REPO}" rev-parse --abbrev-ref HEAD)}"
mkdir -p "${DIR}/data"

BINARY=$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${LYNXDB_BINARY:-./lynxdb}")
[ -x "${BINARY}" ] || { echo "test: no LynxDB binary at ${BINARY}: set LYNXDB_BINARY" >&2; exit 1; }

if [ ! -f "${DIR}/data/file_0001.json.gz" ]; then
    curl -sS --fail -o "${DIR}/data/file_0001.json.gz.part" \
        https://clickhouse-public-datasets.s3.amazonaws.com/bluesky/file_0001.json.gz
    mv "${DIR}/data/file_0001.json.gz.part" "${DIR}/data/file_0001.json.gz"
fi

failed=0
fail() { echo "test: FAIL: $*"; failed=1; }

echo "test: one text of each query"
[ "$(readlink queries.ppl)" = queries/lynxdb.ppl ] || fail "queries.ppl is not a link to queries/lynxdb.ppl"
cmp queries/clickhouse.sql ../clickhouse/queries.sql || fail "queries/clickhouse.sql differs from ../clickhouse/queries.sql"
cmp queries/victorialogs.logsql ../victorialogs/queries.logsql || fail "queries/victorialogs.logsql differs from ../victorialogs/queries.logsql"
cmp queries/elasticsearch.esql ../elasticsearch/queries.txt || fail "queries/elasticsearch.esql differs from ../elasticsearch/queries.txt"
nsop suite check --repo "${REPO}" || fail "nsop suite check of nsop.yaml"

echo "test: a wrong answer is a mismatch"
python3 - <<'EOF' || fail "compare.check takes a wrong answer"
import copy, json
import compare
spec = json.load(open("answers/1m.json"))["queries"]["q1"]
rows = [r for g in spec["groups"] for r in g["rows"]]
good = {"data": {"columns": ["count", "commit.collection"], "rows": [[c, e or None] for e, c in rows]}}
assert compare.check(spec, good) is None, compare.check(spec, good)
bad = copy.deepcopy(good)
bad["data"]["rows"][0][0] += 1
assert compare.check(spec, bad) is not None
EOF

echo "test: nsop suite run of ${REF} with ${BINARY}"
out="${DIR}/result"
rm -rf "${out}" "${DIR}/store"
BENCH_DATA_DIR="${DIR}/data" LYNXDB_DATA_DIR="${DIR}/store" \
    nsop suite run --repo "${REPO}" --ref "${REF}" --branch "${REF}" --suite jsonbench --scale 1m \
    --binary "${BINARY}" --out "${out}" || fail "nsop suite run"
rm -rf "${DIR}/store"

if [ -f "${out}/result.json" ]; then
    nsop suite check "${out}/result.json" || fail "nsop suite check of the result"
    jq -r '"status \(.status), \(.load.rows) documents loaded in \(.load.seconds) s, \(.storage.bytes) bytes"' "${out}/result.json"
    declared=$(awk '/- key: jsonbench/ { on = 1 } on && /^      - key: q/ { n++ } END { print n }' ../../nsop.yaml)
    measured=$(jq '[.queries[] | select(([.cold[], .hot[]] | all(. != null)) and .error == null)] | length' "${out}/result.json")
    matched=$(jq '[.queries[] | select(.answer.check == "match")] | length' "${out}/result.json")
    echo "test: ${measured} of ${declared} queries measured in every attempt, ${matched} answers match the reference"
    [ "${measured}" = "${declared}" ] || fail "$((declared - measured)) queries not measured"
    [ "${matched}" = "${declared}" ] || fail "$((declared - matched)) answers do not match: $(jq -r \
        '[.queries[] | select(.answer.check != "match") | .key] | join(", ")' "${out}/result.json")"
    [ "$(jq .load.rows "${out}/result.json")" = 1000000 ] || fail "LynxDB holds $(jq .load.rows "${out}/result.json") documents, not 1000000"
else
    fail "no result.json"
fi

if command -v clickhouse-local >/dev/null 2>&1; then
    echo "test: the answers of LynxDB and ClickHouse on the same file"
    [ ./lynxdb -ef "${BINARY}" ] || ln -sf "${BINARY}" ./lynxdb
    export LYNXDB_DATA_DIR="${DIR}/compare-store" BENCH_DATA_DIR="${DIR}/data" BENCH_FILES=1
    rm -rf "${LYNXDB_DATA_DIR}"
    trap './stop; rm -rf "${LYNXDB_DATA_DIR}"' EXIT
    ./load
    python3 compare.py --data-dir "${DIR}/data" --scale 1m --port "${LYNXDB_PORT:-3100}" \
        | tee "${DIR}/compare.txt" | tail -n 1 || fail "the answers of LynxDB and ClickHouse differ, see ${DIR}/compare.txt"
else
    echo "test: clickhouse-local is not on the path, the comparison with ClickHouse is skipped"
fi

[ "${failed}" = 0 ] && echo "test: ok"
exit "${failed}"
