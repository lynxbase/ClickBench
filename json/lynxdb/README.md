# LynxDB

[LynxDB](https://github.com/lynxbase/lynxdb) is a log store with a PPL query language. It
has no release build of every commit, so `install` builds it from source: `LYNXDB_REPO`
(default `https://github.com/lynxbase/lynxdb`) at `LYNXDB_REF` (a branch, tag or commit,
default `main`), with Go 1.26 or later from the path or the official Go tarball. The
commit that was built is the version of the result. The entry also has a harness for
[nsop](https://github.com/lynxbase/nsop) (`nsop-harness`, the suite `jsonbench` of
`../../nsop.yaml`), described [below](#nsop).

## Settings

`lynxdb.yaml` holds the three settings that the run needs:

- `retention: 0s` keeps all events; the default keeps seven days, and the events are from
  2024.
- `ingest.max_body_size: 1gb` lets one request carry one file (about 480 MB), as for
  VictoriaLogs; the default is 100 MB.
- `query.sync_timeout: 1h`: by default a query that runs longer than 30 seconds is
  answered with `202` and a job handle. VictoriaLogs gets `-search.maxQueryDuration=5m`
  for the same reason.

The physical design of the index is declared when `load` creates it with
`PUT /api/v1/indexes/bluesky` and the body in `index.json`, as the load of ClickHouse
creates its table with `ORDER BY`:

- `sort_key: [kind, commit.operation, commit.collection, did]` orders the rows of every
  part by these fields, and by time within them: ClickHouse's `ORDER BY` has the same
  fields, then the time, and VictoriaLogs gets the first three as `_stream_fields`.
- `time_fields: [time_us]` takes the event time from `time_us`, as VictoriaLogs is told
  with `_time_field=time_us`.
- `partition: 366d`, the longest span the server takes, keeps the events in one
  partition. ClickHouse's table in this benchmark has no `PARTITION BY`, so one partition
  is the like-for-like design; LynxDB's default of daily partitions serves retention and
  time-range pruning, which this benchmark does not exercise. With daily partitions the
  same build (df41edc0, m6i.8xlarge) ran Q2 at 100m in 0.121 s hot and 0.238 s cold, and
  with one partition in 0.007 s hot and 0.014 s cold.

## Load

The load takes the files `file_0001.json.gz` to `file_<N>.json.gz` by name, so that a
missing file fails it. Up to 16 files are loaded at once, each with one request to `/api/v1/ingest` with the
file decompressed by `gzip -dc`, and a failed request fails the load. VictoriaLogs loads
8 at once. For LynxDB (commit b47cac79, m6i.8xlarge), 16 loaded 100m in 39.4 s against
48.9 s with 8, and 32 took 38.4 s; sending the `.json.gz` files as they are with
`Content-Encoding: gzip` was as fast at 16 and 32 and spent 40% more CPU of the server.
`load.log` has the response of every file.

After the files, a request for the stats writes the buffered events to disk, and the load
checks that the index holds every accepted event. Then it merges the index
(`POST /api/v1/indexes/bluesky/compact`, which returns when the merge is done), as the
loads of Elasticsearch and OpenSearch end with a force merge: the merge is a part of the
load time, and the queries run with no merge in flight. On 1000m (commit ad9d7e3b,
m6i.8xlarge) the files took 394 s and the merge 430 s of the 824 s.
`LYNXDB_LOAD_WAIT_MERGES=no` leaves the merges to the background, as for VictoriaLogs and
ClickHouse, for comparison.

The results were made with commit ad9d7e3b, which kept the lines that are not JSON objects
(a few documents longer than 64 KiB are split into two lines in the dataset: 6 lines in
10m, 32 in 100m) as events with only `_raw` and the time of arrival. ClickHouse and
VictoriaLogs reject them, so LynxDB counts 10,000,000 documents on 10m where they count
9,999,994, and 100,000,000 on 100m where they count 99,999,968. In Q1 the row of the
events without `commit.collection` is larger by the same number; the other answers are the
same as ClickHouse's. On 1000m LynxDB counts 1,000,000,000 events, one for each line of
the 1000 files; ClickHouse loads 999,999,258 documents and VictoriaLogs 999,999,241.

Since commit fa9cf5f1 (23 November 2026), `/api/v1/ingest` counts such a line as failed
(`/api/v1/ingest/raw` takes log text), so the entry, which builds `main` by default, no
longer loads them, and `load` reports them as failed lines. On 1000m, main (657aa79f,
m6i.8xlarge) fails 759 lines and holds 999,999,241 events, as VictoriaLogs does: 755 lines
that are not JSON objects and 4 objects in `file_0178.json.gz` whose `commit.record.langs`
is nested 2,163 levels deep, beyond the parser's limit of 256.

## Start

LynxDB reads its own executable into the page cache before it listens (a build of main is
about 34 MB), so `check` passes only after that, and the first query after a restart does
not fault in the code of the server from the volume. Opening the index also reads the
footer of every part: the index of its blocks, their first sort keys, key and time
records and the counts of small string fields, but no column data. On 1000m (main
657aa79f, m6i.8xlarge) the start reads 151 MiB from the volume and takes 1.4 s. The
ClickHouse entry loads its primary keys at startup for the same reason.

## Queries

`queries.ppl` (a link to `queries/lynxdb.ppl`) has the semantics of
`../clickhouse/queries.sql`: `distinct_count` is exact,
as `uniqExact`, and `hour(_time)` is the hour in UTC. ClickHouse's
`date_diff('milliseconds', a, b)` counts the millisecond boundaries between `a` and `b`,
and `timestampdiff(MILLISECOND, a, b)` the whole milliseconds from `a` to `b`, so Q5 takes
the difference of the two times in whole milliseconds since the epoch.

The runtime is the wall-clock time of the HTTP request, as for VictoriaLogs. `query`
also prints the server's own time (`took_ms` of the response) to stderr as
`server_seconds`.

## Size and structure

`data-size` is the size of the files of the index on disk (`du -sb`): the parts, with
their token filters, and the manifest. It also prints the size of the parts from
`/api/v1/stats` to stderr; the two differ by the manifest, a few hundred bytes.

`retains_structure` is `no`: nested objects are stored as columns named by their dotted
paths and come back that way, so `{"a": {"b": 1}}` and `{"a.b": 1}` cannot be told apart.
Arrays, empty objects and nulls are kept.

## nsop

The suite `jsonbench` of `../../nsop.yaml` runs this entry through `nsop-harness`, at the
scales 1m, 10m, 100m and 1000m: the first 1, 10, 100 or 1000 files, with 1,000,000 lines
each. One run measures one scale:

```sh
BENCH_DATA_DIR=/data/bluesky nsop suite run --repo . --ref feat/lynxdb-nsop-suite \
  --suite jsonbench --scale 1000m --binary /path/to/lynxdb --out /path/to/result
```

The harness follows `../lib/benchmark-common.sh`:

- It takes the binary of `--binary` and refuses one whose `lynxdb version` is `dev`: build
  it as the releases are, with the flags of `tools/dist/ldflags.sh`. (`install` stamps only
  the commit, so the harness does not use it.)
- It downloads the files of the scale that are not in `BENCH_DATA_DIR` (default
  `/data/bluesky`, as the driver) from
  `https://clickhouse-public-datasets.s3.amazonaws.com/bluesky/`, 16 at once. A file is
  written as `file_NNNN.json.gz.part`, resumed from there by a later run, and renamed
  when it is whole. Files of an earlier scale stay, so the four scales in turn download
  the 1000 files once.
- Before the download it refuses the run (exit status 2) when a file system has less
  free space than the run needs at its peak: 140 MB for each file still to download,
  and twice 101 bytes per document for the index, whose merge at the end of the load
  writes the new parts before it removes the old ones, plus a tenth. The index of an
  earlier load counts as free, since `load` removes it. 1000m needs about 360 GB on a
  volume that holds both, of which 140 GB are the files.
- `load` removes the data of the earlier load (`LYNXDB_DATA_DIR`, default
  `lynxdb-data`) and loads the files of the scale only. The load time is `load` and a
  `sync`, as the driver times it; the merge is a part of it. `load.rows` is what `count`
  answers, `storage.bytes` what `data-size` measures, both right after the load.
- Each query runs three times: the first after `stop`, dropping the page cache and
  `start`, the other two right after. An attempt that runs longer than
  `LYNXDB_QUERY_TIMEOUT` seconds (default 3600, after which the server answers with a
  job handle anyway: `query.sync_timeout`) is killed and failed, and so are the attempts
  after it, as the driver records them. The driver allows 3600 s for 1m and 10m, 7200 s
  for 100m and 36000 s for 1000m. When the server exits during a query, the query gets
  the reason, from the kernel's log when it ran out of memory, and the next query starts
  it again.
- The answer of every attempt that has one is checked against `answers/<scale>.json`
  where it exists (`answer.check`), see below.
- It rewrites `result.json` after the load and after every query. On SIGTERM or SIGINT
  it stops the server and keeps what it measured. When the download, the load or
  `NSOP_TIMEOUT` ends the run, the last line of its standard error starts with
  `harness: FAILED:`.

The lines of the dataset that are not JSON objects are refused by the load and noted in
the result, and so is a count of documents short of the lines of the scale. LynxDB
26.12.2.9 holds 1,000,000 documents of 1m (measured). It contains the change of
fa9cf5f1 described under Load, so for the larger scales it is expected to hold
9,999,994, 99,999,968 and 999,999,241, as main 657aa79f and VictoriaLogs do. The other
published systems hold 9,999,994 to 9,999,998 documents of 10m, 99,999,947 to 99,999,984
of 100m, and 999,999,034 (Elasticsearch) to 999,999,266 (Spark) of 1000m, apart from
SingleStore, StarRocks and Umbra, which hold fewer.

### Settings

Everything is LynxDB's default except:

- the three settings of `lynxdb.yaml` (see Settings above), which the run needs;
- the index that `load` creates with `index.json`: `sort_key`, `time_fields` and
  `partition` (see Settings above), which JSONBench allows as a clustered index;
- the merge at the end of the load (see Load above), timed as a part of it;
- 16 files loaded at once.

What differs from the driver: `data-size` is measured right after the load, where the
driver measures it after the queries; there is no merge in flight after the load, so
the two agree. The cap of a query attempt is one hour at every scale (see above).

`retains_structure` is `no` (see Size and structure): JSON documents are stored as
fields named by their dotted paths, without the original text, which is JSONBench's
grey zone of a native JSON type that flattens at insertion, as for VictoriaLogs,
Elasticsearch without `_source`, GreptimeDB and Quickwit. The JSONBench page hides
these systems by default. In nsop LynxDB has the tag `flattened` (`../../nsop.yaml`), as
the imported results of these systems have (see below), so that the Type filter can hide
them, and the suite's `settings` say so.

### Queries

| Query | `../clickhouse/queries.sql` | `queries/lynxdb.ppl` |
|---|---|---|
| q1 | `count()` by `data.commit.collection`, by count descending | `stats count() as count by commit.collection \| sort - count` |
| q2 | the same of `kind = 'commit'` and `commit.operation = 'create'`, with `uniqExact(data.did)` | the same filter, `distinct_count(did)`, which is exact |
| q3 | the same filter and the three collections, `count()` by collection and `toHour(fromUnixTimestamp64Micro(time_us))`, by hour and collection | `hour(_time)`, the hour in UTC of `time_us`, the time field |
| q4 | posts, `min` of the time by `did`, the three first | `stats min(_time) by did \| sort first_post_ts \| head 3` |
| q5 | posts, `date_diff('milliseconds', min, max)` of the time by `did`, the three largest | the difference of the two times in whole milliseconds since the epoch, which counts the millisecond boundaries as `date_diff` does |

LynxDB answers the aggregates before the fields it groups by (`count`,
`commit.collection`), where the SQL lists the collection first, and writes a missing
`commit.collection` as `null` where ClickHouse's typed path has `""`. ClickHouse's
answers are in the server's time zone, UTC on the benchmark machines; LynxDB's `hour`
is UTC whatever the time zone of the server.

`queries/clickhouse.sql`, `queries/victorialogs.logsql` and `queries/elasticsearch.esql`
are copies of `../clickhouse/queries.sql`, `../victorialogs/queries.logsql` and
`../elasticsearch/queries.txt`, which nsop shows next to LynxDB's texts; `test.sh`
checks that they are the same.

### Checking the answers

`compare.py` loads the files of a scale into ClickHouse with `clickhouse-local`, in the
table of `../clickhouse/create.sql` and with the documents that are not valid JSON
skipped, as `../clickhouse/load` does, runs `../clickhouse/queries.sql` as published in
UTC, and compares LynxDB's answers: the rows, their order by the ORDER BY key, and the
values, the times to the microsecond. Where LIMIT 3 cuts through rows of one key, any
of those rows is a correct answer (`../../lynxdb/answers.py`, shared with the ClickBench
entry). `answers/1m.json` keeps ClickHouse's answers (clickhouse-local 26.11.1.827) for
the harness; `compare.py --write answers/1m.json` makes it again.

In 1m, all the events of q3 are in one hour (16 UTC). The hours of the other 23 were
checked with 24 documents one hour apart, loaded into a server in another time zone:
`hour(_time)` gave the hour in UTC of each.

### Test

```sh
LYNXDB_BINARY=/path/to/lynxdb ./test.sh
```

runs the suite at 1m through `nsop suite run` with the branch checked out (committed:
nsop clones it), checks the result with `nsop suite check`, that the five queries were
measured in every attempt, that every answer matches `answers/1m.json` and that LynxDB
holds 1,000,000 documents, that the query files are the declared ones, and that the
check of an answer finds a wrong one. When `clickhouse-local` is on the path, it then
loads the file again and runs `compare.py`. It downloads `file_0001.json.gz` (135 MB)
once into `LYNXDB_TEST_DIR` (default `/var/tmp/lynxdb-jsonbench-test`) and needs nsop,
jq, curl and python3. It takes about half a minute.

### Results of the other systems

`import/import-published.py` stores the results that JSONBench publishes for the other
systems in an nsop store, as results of the suite `jsonbench` of `lynxbase/lynxdb`:

```sh
git clone https://github.com/ClickHouse/ClickBench /tmp/clickbench-upstream
import/import-published.py /tmp/clickbench-upstream s3://bucket/prefix
```

It reads `json/<system>/results/<YYYYMMDD>/m6i.8xlarge_bluesky_<N>m.json` at a ref of the
checkout (`--ref`, default `HEAD`), the newest dated copy of each file as
`../generate-results.sh` builds the page, and leaves out the files tagged `historical`,
which the page does not show, the files of other machines, and `json/lynxdb`. It
converts each file as `nsop suite import --format jsonbench` does, keeps it as
`original.json`, links it and the system's directory at the commit read, with the
licence CC BY-NC-SA 4.0, and stores it with `nsop suite import`; a file stored already
is skipped. Two things differ from nsop's own import. `retains_structure` is also a tag,
`keeps structure` or `flattened`, which LynxDB has too, so that the site's Type filter
can hide the systems that flatten documents as the JSONBench page does. The machine is
the environment named `32vcpu-128gb` (32 cores, 128 GiB, linux/amd64, no machine type),
under which LynxDB's own result on m6i.8xlarge is recorded, so that nsop compares them,
with the note "AWS m6i.8xlarge" and the disk where it is known: the runs since
2026-11-02 come from `../run-benchmark.sh`, which gives each a gp3 volume of 2000 GB,
16000 IOPS and 1000 MB/s. `--dry-run` converts and checks without storing.
