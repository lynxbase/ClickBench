# LynxDB

[LynxDB](https://github.com/lynxbase/lynxdb) is a log store with a PPL query language. The
entry runs the 43 queries in PPL (`queries/lynxdb.ppl`) over the HTTP API of one server,
as `../json/lynxdb` does for JSONBench, and has a harness for
[nsop](https://github.com/lynxbase/nsop) (`nsop-harness`, declared in `../nsop.yaml`).

`install` builds LynxDB from source: `LYNXDB_REPO` (default
`https://github.com/lynxbase/lynxdb`) at `LYNXDB_REF` (default `v26.12.2.9-stable`), with
Go 1.27 or later from the path or the official Go tarball, and with the flags of the
release builds (`tools/dist/ldflags.sh` of the checkout), so that `lynxdb version` names
the release and its commit. Delete `./lynxdb` to build again.

## Dataset

The load reads the partitioned Parquet files, `hits_0.parquet` to `hits_99.parquet`
(`download-hits-parquet-partitioned`), with one request to `/api/v1/ingest` per file:

- The columns keep their types. The 77 integer columns load as integers and the 28
  binary columns as strings (`binary_as_string=true`); `describe hits` lists 77 `bigint`
  and 28 `string` fields and `_time`. The JSON file writes the 64-bit columns (WatchID,
  UserID, RefererHash, URLHash, FUniqID, ParamPrice) as quoted strings, so they would
  load as text; LynxDB has no ingest of TSV or CSV.
- EventTime is the time of the events (`time_fields`), so `_time` is a timestamp, and
  `span(_time, 1m)` and `minute(_time)` serve Q19 and Q43. EventTime, ClientEventTime
  and LocalEventTime also stay integers, seconds since the epoch, and EventDate the
  number of days since 1970-01-01, as the files store them. Q37 to Q43 compare EventDate
  with `datediff('2013-07-01', '1970-01-01')`, the same day as a number. Where an answer
  holds these columns (Q7, Q24, Q41), `strftime` writes them as a date or a time after
  the aggregation or the `head`, so that only the rows of the answer are converted.
- A file is loaded whole or not at all, and its two row groups are read in parallel.
  The first file, 122 MB, holds 1,000,000 rows and starts with the rows that
  `hits.json.gz` and `hits.tsv.gz` start with; it is the slice that the test loads.
- ClickHouse's entry loads the same files.

On an Apple M4 Pro (12 cores), `load` takes 1.4 s for the first file, which then takes
111,561,773 bytes, and 14.4 s for 12 copies of it, 12 at once.

The load counts what the server accepted, failed and dropped as expired per file in
`load.log`, and fails unless the index holds every accepted row. A failed request fails
the load.

## Settings

`lynxdb.yaml` holds the three settings that the run needs, as for JSONBench:

- `retention: 0s` keeps all events; the default keeps seven days, and the events are from
  2013.
- `ingest.max_body_size: 1gb` lets one request carry one file (about 166 MB at most); the default
  is 100 MB.
- `query.sync_timeout: 1h`: by default a query that runs longer than 30 seconds is
  answered with `202` and a job handle.

The design of the index is declared when `load` creates it with
`PUT /api/v1/indexes/hits` and the body in `index.json`, as the load of ClickHouse creates
its table with a primary key:

- `sort_key: [CounterID, EventDate, UserID]` orders the rows of every part by these
  fields, and by the time (EventTime) within them: ClickHouse's primary key is
  `(CounterID, EventDate, UserID, EventTime, WatchID)`.
- `time_fields: [EventTime]`, see above.
- `partition: 366d` keeps the events in one partition: ClickHouse's table has no
  `PARTITION BY`, and the queries filter by EventDate, not by the time of the events.

Everything else is LynxDB's default. That includes the word index of string fields,
which LynxDB builds by itself, and the merges of parts in the background: the load does
not merge the index (`POST /api/v1/indexes/hits/compact`), since the rules allow no
explicit optimization after the load. `data-size` is the whole data directory.

## Queries

Each query is a GET of `/api/v1/query` with the text and `limit=50000`; `query` fails
when the answer is not `200` or has more rows than one page. The time is the round trip
of the request as curl measures it; the server's own time goes to standard error as
`server_seconds`.

The texts compute what `../clickhouse/queries.sql` computes. Where PPL differs:

- LynxDB's `LIKE` ignores case; ClickHouse's does not, so Q21 to Q24 use
  `like(field, pattern, true)`, the case-sensitive form.
- ClickHouse's `length` counts bytes, LynxDB's characters, and LynxDB has no byte length.
  Q28 and Q29 add, to the characters, one for each character from U+0080, one more for
  each from U+0800 and one more for each from U+10000, counted with `regexp_replace`:
  the UTF-8 length of a valid string.
- `avg(UserID)` sums in a 64-bit integer, which overflows on these IDs, so Q4 casts to a
  double first, as ClickHouse's `avg` computes in floating point.
- `COUNT(DISTINCT x)` is `distinct_count(x)`, which is exact, as ClickHouse's
  `uniqExact`: in 26.12.2.9 both of its executors, over the columns and over rows, keep
  a set of 128-bit hashes of the values, whatever the number of values, parts or
  partitions; only `distinct_count_approx` estimates. The note of the PPL docs that
  `distinct_count` is estimated beyond 10,000 values per group does not hold for this
  release.
- `LIMIT 10 OFFSET n` is `head 10 from n`; `fields` puts the columns in the order of the
  select list.

### Caches

LynxDB keeps no answers between queries. Two things a query leaves in memory help a
later one, and a restart clears both: the compiled plan of the query text, and, per part
and condition, the blocks found to hold no matching row plus up to 16 blocks of at most
32 matching rows (comparable to ClickHouse's query condition cache). The cold attempt
runs after a restart with neither.

## Checking the answers

`compare.py` loads the same Parquet file into DuckDB as `../duckdb` does and compares
the answers of `../duckdb/queries.sql` (ClickHouse's texts with `STRLEN` for `length`)
with LynxDB's: the rows, their order by the ORDER BY key, and the values, floating point
numbers to ten significant digits. Where LIMIT and OFFSET cut through rows with equal
keys, any of those rows is a correct answer. It also runs the queries whose answer on
the first million rows is empty or short with OFFSET left out, the HAVING bound lowered
or the date bounds moved. `answers/1m.json` keeps the reference answers that the harness
checks (`answer.check`); `compare.py --write answers/1m.json` makes it again.

## Running

On a fresh machine, as for every entry:

```sh
./benchmark.sh 2>&1 | tee log.txt
./make-json c8g.4xlarge log.txt    # writes results/<YYYYMMDD>/c8g.4xlarge.json
```

The driver refuses a data size below 5 GB, so it runs on the whole dataset only.

With nsop, from a checkout of this repository, the suite `clickbench` at the scale `100m`
(all 100 files) or `1m` (the first file):

```sh
nsop suite run --repo . --ref feat/lynxdb-nsop-suite --suite clickbench --scale 100m \
  --binary /path/to/lynxdb --out /path/to/result
```

The harness takes the binary from `--binary` or builds one with `install`, downloads the
files into `LYNXDB_HITS_DIR` (default this directory) unless they are there, loads them
with `load` and times it with a `sync` as the driver does, and runs each query three
times: the first after `stop`, dropping the page cache and `start`, the other two right
after. It checks the answers where `answers/<scale>.json` exists and rewrites
`result.json` after the load and after every query. It refuses a binary that reports
the version `dev`. On macOS it cannot drop the page cache and says so in the result's
`notes`.

An attempt that fails is `null`, and when no attempt of a query succeeds, the query gets
the error: the server's message, or, when the server has exited during the query, that
it did, from the kernel's log when the kernel killed it for running out of memory, else
with the last line of `server.log`. As the driver records them, the attempts after the
server has exited are failed too, and the next query starts it again. The harness stops
with a `failure` when `NSOP_TIMEOUT` has passed before a query.

At its peak the run at `100m` needs about 44 GB of free disk on a machine with 16 cores:
the 100 files (14.7 GB), the parts (about 11.2 GB), as much again for a merge that
rewrites all of them before it removes them, and the 16 request bodies (up to 170 MB
each) that the server buffers on disk while the files load, plus a tenth. The harness
counts this for the file systems of `LYNXDB_HITS_DIR` and `LYNXDB_DATA_DIR`, leaving out
the files already downloaded, and refuses the run (exit status 2) when one has less
free.

`LYNXDB_PORT` (default 3100), `LYNXDB_DATA_DIR` (default `lynxdb-data`) and the server's
own variables, such as `LYNXDB_INGEST_OTLP_HTTP_LISTEN` (default `localhost:4318`), move
what the server uses; `LYNXDB_LOAD_JOBS` sets the files loaded at once. By default
`load` and the harness load one file per core and per 4 GiB of memory, at least one: 16
on a machine of 16 cores and 128 GiB, 7 on one of 16 cores and 31 GiB. A file being
loaded takes up to about 2 GB of the server's memory (16 at once reached 29.4 GB and
were killed for running out of memory on a c8g.4xlarge, 31 GiB), so the bound leaves
half of the memory to the rest of the server and the page cache. The harness writes
the number into its log and into the result's `notes`.

## Test

```sh
LYNXDB_BINARY=/path/to/lynxdb ./test.sh
```

runs the suite at `1m` through `nsop suite run` with the branch checked out (committed:
nsop clones it), checks the result with `nsop suite check`, that all 43 queries were
measured in every attempt and that every answer matches `answers/1m.json`, and that the
query files are the declared ones. When `duckdb` is on the path, it then loads the slice
again and runs `compare.py`. Without `LYNXDB_BINARY` it builds LynxDB with `install`
(Go and a clone of LynxDB). It downloads `hits_0.parquet` (122 MB) once into
`LYNXDB_TEST_DIR` (default `/var/tmp/lynxdb-clickbench-test`) and needs nsop, jq, curl
and python3. It takes about a minute.
