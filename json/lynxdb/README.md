# LynxDB

[LynxDB](https://github.com/lynxbase/lynxdb) is a pure-Go columnar log and
analytics database with a PPL query language. This entry benchmarks LynxDB on
JSONBench (Bluesky events, `1m` to `1000m`) and provides an
[nsop](https://github.com/lynxbase/nsop) harness (`nsop-harness`, declared as
suite `jsonbench` in `../../nsop.yaml`).

See [BENCHMARK_LOG.md](BENCHMARK_LOG.md) for full `1000m` measured results on
AWS `m6i.8xlarge` (`v26.12.2.9`, `v26.12.6.17`, and `main` `7791d8b5`) against
ClickHouse, VictoriaLogs, Elasticsearch, OpenSearch, DuckDB, MongoDB, and
PostgreSQL.

## Building LynxDB

Build with Go 1.27+ using `tools/dist/ldflags.sh` so `lynxdb version` embeds
the tag and commit SHA (`nsop-harness` rejects binaries reporting `dev`):

```sh
CGO_ENABLED=0 GOEXPERIMENT=simd go build -trimpath \
  -ldflags "$(tools/dist/ldflags.sh)" -o lynxdb ./cmd/lynxdb
```

## Reference Hardware

Published `1000m` runs match upstream `../run-benchmark.sh`:

- **Host**: AWS `m6i.8xlarge` (32 vCPUs `Intel Xeon Platinum 8375C`, `123.78 GiB` RAM, `amd64`, AVX-512).
- **Storage**: EBS `gp3`, `16000 IOPS`, `1000 MB/s` throughput (`~360 GB` minimum free space when holding both `140 GB` of `.json.gz` files and the compacted index).
- **OS / Kernel**: Ubuntu 24.04.5 LTS (`7.0.0-1021-aws`).

## Settings

`lynxdb.yaml` sets four overrides:

- `retention: 0s`: keeps the 2024 Bluesky corpus instead of expiring after 7 days.
- `ingest.max_body_size: 1gb`: accepts one decompressed file per HTTP request (~480 MB).
- `query.sync_timeout: 1h`: keeps long queries synchronous.
- `query.result_cache_bytes: 0`: disables result and partial-aggregate caching so hot attempts execute real warm scans.

`index.json` declares the clustered index layout on `PUT /api/v1/indexes/bluesky`:

- `sort_key: [kind, commit.operation, commit.collection, did]` (matching ClickHouse's `ORDER BY` and VictoriaLogs' `_stream_fields`).
- `time_fields: [time_us]` (matching VictoriaLogs' `_time_field=time_us`).
- `partition: 366d` (single partition, matching ClickHouse's unpartitioned table).

## Load

`load` streams `file_0001.json.gz` to `file_<N>.json.gz` via `gzip -dc` across
16 concurrent HTTP requests to `/api/v1/ingest?index=bluesky`, flushes via
`/api/v1/stats`, verifies accepted document count, and runs synchronous full
compaction (`POST /api/v1/indexes/bluesky/compact`) as part of the measured
load time (matching Elasticsearch and OpenSearch's `_forcemerge` step). Set
`LYNXDB_LOAD_WAIT_MERGES=no` to leave merges in the background.

Since commit `fa9cf5f1`, `/api/v1/ingest` strictly validates JSON objects (raw
text logs use `/api/v1/ingest/raw`). On `1000m`, LynxDB refuses `759` lines
(`755` split non-JSON lines plus `4` objects in `file_0178.json.gz` nested
`2,163` levels deep beyond the 256-level parser limit) and stores `999,999,241`
valid JSON documents (matching VictoriaLogs' `999,999,241` and closely matching
ClickHouse's `999,999,258`).

## Start

LynxDB pre-faults its own binary into the page cache before listening and reads
part footers (block directories, first sort keys, time records, and small-field
counts — no column data) before `GET /ready` returns `200`. `start` binds
`0.0.0.0:${LYNXDB_PORT:-3100}` and `check` polls `GET /ready == 200` (falling
back to `/health` only on older binaries).

## Queries

`queries.ppl` (symlink to `queries/lynxdb.ppl`) implements the exact semantics
of `../clickhouse/queries.sql`:

| Query | `../clickhouse/queries.sql` | `queries/lynxdb.ppl` |
|---|---|---|
| `q1` | `count()` by `data.commit.collection`, descending | `stats count() as count by commit.collection \| sort - count` |
| `q2` | `kind = 'commit'` and `commit.operation = 'create'`, `uniqExact(data.did)` | same filter, exact `distinct_count(did)` |
| `q3` | same filter and 3 collections, `count()` by collection and UTC hour | `hour(_time)` in UTC |
| `q4` | posts, `min(time)` by `did`, top 3 earliest | `stats min(_time) by did \| sort first_post_ts \| head 3` |
| `q5` | posts, `date_diff('milliseconds', min, max)` by `did`, top 3 largest | difference of min/max times in whole milliseconds since epoch |

Runtime is `curl` wall-clock HTTP round-trip; `meta.took_ms` is printed to
stderr as `server_seconds`.

## Size and Structure

`data-size` measures the full index directory (`du -sb`). `retains_structure`
is `no`: nested objects flatten into dotted-path columns at insertion without
storing raw JSON text (`{"a": {"b": 1}}` and `{"a.b": 1}` share path `a.b`;
arrays, empty objects, and nulls are preserved). In `../../nsop.yaml`, LynxDB
carries the `flattened` tag alongside VictoriaLogs, Elasticsearch without
`_source`, GreptimeDB, and Quickwit.

## Checking the Answers and Reproducing Runs

### 1. Local `1m` Validation

```sh
LYNXDB_BINARY=/path/to/lynxdb ./test.sh
```

Downloads `file_0001.json.gz` (`135 MB`) into `LYNXDB_TEST_DIR`, runs
`nsop suite run --scale 1m`, checks `nsop suite check`, verifies all 5 answers
against `answers/1m.json` (generated by `clickhouse-local 26.11.1.827`) and
exact `1,000,000` document count, and runs `compare.py` against
`clickhouse-local` when installed.

### 2. Full `1000m` `nsop` Run

```sh
BENCH_DATA_DIR=/data/bluesky nsop suite run \
  --repo . --ref lynxdb-benchmarks \
  --suite jsonbench --scale 1000m \
  --env-name 32vcpu-128gb \
  --binary /path/to/lynxdb \
  --out /var/lib/bench/jsonbench-1000m

nsop suite check /var/lib/bench/jsonbench-1000m/result.json
nsop suite import /var/lib/bench/jsonbench-1000m \
  --data s3://lynxdb-nsop-runs --repo lynxbase/lynxdb --commit <lynxdb-sha>
```

For each query, `nsop-harness` stops `lynxdb`, drops OS page cache
(`drop_caches = 3`), restarts `lynxdb`, waits for `GET /ready == 200`, executes
1 cold attempt, and immediately executes 2 hot attempts.

### 3. Importing Published Competitor Results

```sh
git clone https://github.com/ClickHouse/ClickBench /tmp/clickbench-upstream
import/import-published.py /tmp/clickbench-upstream s3://lynxdb-nsop-runs
```
