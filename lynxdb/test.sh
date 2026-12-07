#!/bin/bash
# The test of the entry: runs the suite of nsop.yaml at the scale 1m (the first
# of the 100 Parquet files, 122 MB, downloaded once) through `nsop suite run`
# and checks the result, then compares the answers of LynxDB with DuckDB's
# when duckdb is on the path. Needs nsop, jq, curl and python3.
#
#   ./test.sh
#
# LYNXDB_BINARY  the LynxDB binary to test; default ./lynxdb, built by
#                ./install when it is not there
# LYNXDB_TEST_DIR  where the Parquet file, the results and the data go;
#                default /var/tmp/lynxdb-clickbench-test
# TEST_REF       the revision of this repository to run; default the branch
#                checked out. nsop clones it, so the changes must be committed.
# LYNXDB_PORT and LYNXDB_INGEST_OTLP_HTTP_LISTEN move the server's listeners,
# as for the other scripts.
set -e -o pipefail

cd "$(dirname "$0")"
REPO=$(cd .. && pwd -P)
DIR="${LYNXDB_TEST_DIR:-/var/tmp/lynxdb-clickbench-test}"
REF="${TEST_REF:-$(git -C "${REPO}" rev-parse --abbrev-ref HEAD)}"
mkdir -p "${DIR}"

if [ -z "${LYNXDB_BINARY}" ]; then
    [ -x ./lynxdb ] || ./install
    LYNXDB_BINARY=./lynxdb
fi
BINARY="$(cd "$(dirname "${LYNXDB_BINARY}")" && pwd -P)/$(basename "${LYNXDB_BINARY}")"
BINARY=$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${BINARY}")

if [ ! -f "${DIR}/hits_0.parquet" ]; then
    curl -sS --fail -o "${DIR}/hits_0.parquet.part" \
        https://datasets.clickhouse.com/hits_compatible/athena_partitioned/hits_0.parquet
    mv "${DIR}/hits_0.parquet.part" "${DIR}/hits_0.parquet"
fi

failed=0
fail() { echo "test: FAIL: $*"; failed=1; }

echo "test: one text of each query"
[ "$(readlink queries.ppl)" = queries/lynxdb.ppl ] || fail "queries.ppl is not a link to queries/lynxdb.ppl"
cmp queries/clickhouse.sql ../clickhouse/queries.sql || fail "queries/clickhouse.sql differs from ../clickhouse/queries.sql"
nsop suite check --repo "${REPO}" || fail "nsop suite check of nsop.yaml"

echo "test: nsop suite run of ${REF} with ${BINARY}"
out="${DIR}/result"
rm -rf "${out}" "${DIR}/data"
LYNXDB_HITS_DIR="${DIR}" LYNXDB_DATA_DIR="${DIR}/data" \
    nsop suite run --repo "${REPO}" --ref "${REF}" --branch "${REF}" --suite clickbench --scale 1m \
    --binary "${BINARY}" --out "${out}" || fail "nsop suite run"
rm -rf "${DIR}/data"

if [ -f "${out}/result.json" ]; then
    nsop suite check "${out}/result.json" || fail "nsop suite check of the result"
    jq -r '"status \(.status), \(.load.rows) rows loaded in \(.load.seconds) s, \(.storage.bytes) bytes"' "${out}/result.json"
    declared=$(awk '/^  - key: / { on = ($3 == "clickbench") } on && /^      - key: q/ { n++ } END { print n }' ../nsop.yaml)
    measured=$(jq '[.queries[] | select(([.cold[], .hot[]] | all(. != null)) and .error == null)] | length' "${out}/result.json")
    matched=$(jq '[.queries[] | select(.answer.check == "match")] | length' "${out}/result.json")
    echo "test: ${measured} of ${declared} queries measured in every attempt, ${matched} answers match the reference"
    [ "${measured}" = "${declared}" ] || fail "$((declared - measured)) queries not measured"
    [ "${matched}" = "${declared}" ] || fail "$((declared - matched)) answers do not match: $(jq -r \
        '[.queries[] | select(.answer.check != "match") | .key] | join(", ")' "${out}/result.json")"
else
    fail "no result.json"
fi

if command -v duckdb >/dev/null 2>&1; then
    echo "test: the answers of LynxDB and DuckDB on the same rows"
    rm -rf "${DIR}/compare-data"
    [ ./lynxdb -ef "${BINARY}" ] || ln -sf "${BINARY}" ./lynxdb
    export LYNXDB_DATA_DIR="${DIR}/compare-data" LYNXDB_HITS_DIR="${DIR}" LYNXDB_HITS_FILES=1
    trap './stop; rm -rf "${LYNXDB_DATA_DIR}"' EXIT
    ./load
    python3 compare.py --parquet "${DIR}/hits_0.parquet" --duckdb "${DIR}/reference.duckdb" \
        | tee "${DIR}/compare.txt" | tail -n 1 || fail "the answers of LynxDB and DuckDB differ, see ${DIR}/compare.txt"
else
    echo "test: duckdb is not on the path, the comparison with DuckDB is skipped"
fi

[ "${failed}" = 0 ] && echo "test: ok"
exit "${failed}"
