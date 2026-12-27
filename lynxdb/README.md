# LynxDB

[LynxDB](https://github.com/lynxbase/lynxdb) is a pure-Go columnar log and
analytics database with a PPL query language. This entry runs all 43 ClickBench
queries in PPL (`queries/lynxdb.ppl`) over the HTTP API of a single server, as
`../json/lynxdb` does for JSONBench, and provides an
[nsop](https://github.com/lynxbase/nsop) harness (`nsop-harness`, declared in
`../nsop.yaml`).

See [BENCHMARK_LOG.md](BENCHMARK_LOG.md) for measured `c8g.4xlarge` (`100m`)
results (`v26.12.3.29`, `v26.12.6.17`, and `main` `7791d8b5`) against
ClickHouse, CedarDB, DuckDB, and StarRocks.

## Building LynxDB

`install` builds LynxDB from source (`LYNXDB_REPO`, `LYNXDB_REF`) with Go 1.27+
and `tools/dist/ldflags.sh` so `lynxdb version` names the release and commit
(`nsop-harness` rejects `dev` builds). For benchmark builds with hardware SIMD
(`NEON` on Graviton4 `arm64`, `AVX-512` on `amd64`):

```sh
CGO_ENABLED=0 GOEXPERIMENT=simd go build -trimpath \
  -ldflags "$(tools/dist/ldflags.sh)" -o lynxdb ./cmd/lynxdb
```

Delete `./lynxdb` to rebuild with `install`.

## Reference Hardware and Storage Parity

Published ClickBench `100m` runs execute on AWS `c8g.4xlarge`:

- **CPU / RAM**: 16 Graviton4 `arm64` vCPUs (`neon`), `30.75 GiB` (`33.01 GB`) RAM.
- **Storage**: `gp3 500 GB` provisioned to **`3000 IOPS` and `250 MB/s`** throughput (`Environment.ID = 72dff65a3db9`), matching official ClickBench `c8g.4xlarge` `gp2 500 GB` (`250 MiB/s` max throughput). Do not use unprovisioned `gp3` (`125 MiB/s` baseline), which halves cold scan throughput.
- **OS / Kernel**: Ubuntu 24.04.5 LTS (`7.0.0-1021-aws`).

## Dataset

`load` reads the partitioned Parquet files `hits_0.parquet` to
`hits_99.parquet` (`download-hits-parquet-partitioned`), with one request to
`/api/v1/ingest` per file:

- Columns keep their native types: 77 `bigint` columns, 28 `string` columns
  (`binary_as_string=true`), and `_time`.
- `EventTime` is declared in `time_fields`, supplying `_time` for
  `span(_time, 1m)` and `minute(_time)` (Q19 and Q43) while staying an integer
  column (`EventDate` stays days since `1970-01-01`).
- Each file is loaded atomically with its two row groups decoded in parallel.
  `hits_0.parquet` (`122 MB`, `1,000,000` rows) is the slice validated by
  `./test.sh`.
- ClickHouse's entry loads the same files.

`load` records accepted, failed, and expired rows per file in `load.log` and
fails unless the index holds every accepted row.

## Settings

`lynxdb.yaml` sets four overrides:

- `retention: 0s`: keeps all 2013 events instead of expiring them after 7 days.
- `ingest.max_body_size: 1gb`: accepts full Parquet files up to ~166 MB.
- `query.sync_timeout: 1h`: keeps long queries synchronous.
- `query.result_cache_bytes: 0`: disables result and partial-aggregate caching so hot attempts execute real warm scans.

`index.json` declares the physical table layout on `PUT /api/v1/indexes/hits`:

- `sort_key: [CounterID, EventDate, UserID]` (matching ClickHouse's `(CounterID, EventDate, UserID, EventTime, WatchID)` primary key).
- `time_fields: [EventTime]`.
- `partition: 366d` (single partition, matching ClickHouse's unpartitioned table).

Everything else uses LynxDB defaults, including word indexes and background
compaction. `load` does **not** call `POST /api/v1/indexes/hits/compact`, in
keeping with ClickBench's no-post-load-optimization rule. `data-size` measures
the full data directory.

`start` binds `0.0.0.0:${LYNXDB_PORT:-3100}` (exposing `/metrics`) and `check`
waits for `GET /ready == 200` (falling back to `/health` only on older binaries
without `/ready`) so cold queries begin only after all index footers are open.

## Queries

Each query runs via `GET /api/v1/query` with `limit=50000`; `query` fails if
the HTTP status is not `200` or the answer truncates (`has_more: true`). Timing
is `curl` wall-clock round-trip time; server execution time (`meta.took_ms`) is
logged to stderr as `server_seconds`.

PPL semantics match `../clickhouse/queries.sql`:

- `octet_length` counts UTF-8 bytes in Q28 and Q29 (matching ClickHouse's `length`).
- `distinct_count(x)` is 100% exact (matching ClickHouse's `uniqExact`); `distinct_count_approx` is never used.
- `LIMIT 10 OFFSET n` is `head 10 from n`.

### Caches

With `query.result_cache_bytes: 0`, LynxDB caches no query answers or partial
aggregates. Between hot attempts without restart, only the compiled query plan
and empty-block skip cache stay in memory. Before every cold attempt, the
harness stops `lynxdb`, drops Linux page cache (`drop_caches = 3`), restarts
`lynxdb`, and waits for `GET /ready == 200`.

## Checking the answers

`compare.py` loads `hits_0.parquet` into DuckDB and compares `../duckdb/queries.sql`
answers against LynxDB row by row (floating-point values to 10 significant
digits, tie-aware on `LIMIT`/`OFFSET` boundaries). `answers/1m.json` stores the
reference answers checked by `nsop-harness`.

## Running

### 1. Local `1m` Validation

```sh
LYNXDB_BINARY=/path/to/lynxdb ./test.sh
```

Downloads `hits_0.parquet` (`122 MB`) once into `LYNXDB_TEST_DIR`, runs
`nsop suite run --scale 1m`, verifies `nsop suite check` and all 43 answers
against `answers/1m.json`, and runs `compare.py` against DuckDB when installed.

### 2. Full `100m` `nsop` Run

```sh
nsop suite run --repo . --ref lynxdb-benchmarks \
  --suite clickbench --scale 100m \
  --machine-type c8g.4xlarge \
  --binary /path/to/lynxdb \
  --out /var/lib/bench/clickbench-100m

nsop suite check /var/lib/bench/clickbench-100m/result.json
nsop suite import /var/lib/bench/clickbench-100m \
  --data s3://lynxdb-nsop-runs --repo lynxbase/lynxdb --commit <lynxdb-sha>
```

Or using the standalone ClickBench driver:

```sh
./benchmark.sh 2>&1 | tee log.txt
./make-json c8g.4xlarge log.txt    # writes results/<YYYYMMDD>/c8g.4xlarge.json
```

By default `load` limits concurrent Parquet uploads (`LYNXDB_LOAD_JOBS`) to
`min(cores, mem_gib / 4)` (`7` files in flight on `c8g.4xlarge`, leaving half
of RAM for the server and page cache). Peak disk requirement at `100m` is
`~45 GB` free across `LYNXDB_HITS_DIR` and `LYNXDB_DATA_DIR`.
