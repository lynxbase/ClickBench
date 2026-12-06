# Published results for nsop

`import-published.sh` stores the results that ClickBench publishes for the machine
`c8g.4xlarge` in an nsop store, as results of the `clickbench` suite of
`lynxbase/lynxdb` (`../../nsop.yaml`), so that the site ranks LynxDB next to them.

```bash
git clone https://github.com/ClickHouse/ClickBench /tmp/ClickBench
lynxdb/import/import-published.sh /tmp/ClickBench s3://<bucket>
```

It needs bash, git (for `--ref`), and nsop 0.3.0 or later on the path, with the
credentials of the store; it stops at the start with an older nsop. `--ref <ref>` reads the files from that ref of the checkout's repository
instead of its working tree, for example `--ref upstream/main` in a fork.

For every system directory it takes the newest `<system>/results/<YYYYMMDD>/c8g.4xlarge.json`
and runs

```bash
nsop suite import --data <store> --repo lynxbase/lynxdb --format clickbench \
    --url https://github.com/ClickHouse/ClickBench/blob/main/<file> <file>
```

nsop converts the file, keeps it unchanged next to the result as `original.json`, and
names the 43 queries as `nsop.yaml` declares them, `q1` to `q43`. The system key comes
from the file's `system`, lowercased with other characters than letters and digits
replaced by `-`: `ClickHouse (Parquet, single)` is `clickhouse-parquet-single`. When
the files of two directories give the same key, each of them is stored with
`--system <directory>` instead, since one key on one machine is one place in the
ranking, and with `--system-name`: the file's name followed by the directory without
the shared key, so that `opteryx-parquet` and `opteryx-skene`, both `Opteryx`, are
shown as `Opteryx (parquet)` and `Opteryx (skene)`. The stored `original.json` stays
the published file. The `lynxdb` directory is left out: LynxDB's results are the ones nsop
measures.

The script prints a line per file and a summary:

```
using nsop 0.3.0 (commit aa5f9c102748, built 2026-12-06T16:36:37Z, go1.27.4 darwin/arm64)
system opteryx-parquet  opteryx-parquet/results/20261102/c8g.4xlarge.json: its system key opteryx is also another directory's; shown as Opteryx (parquet)
system opteryx-skene  opteryx-skene/results/20261004/c8g.4xlarge.json: its system key opteryx is also another directory's; shown as Opteryx (skene)
imported  arc/results/20260511/c8g.4xlarge.json: 20260511-clickbench-arc-100m-6ed15d78
...
134 systems: 134 imported, 0 stored already, 0 refused, 0 left out
```

It exits 1 when nsop refused a file, with nsop's reason on the file's line. A file
the store holds already is skipped, so the script can run again, for example after
ClickBench publishes newer results: a newer file of a system is stored next to the
older one, and the site shows the newer.

A key and a name the script gave stay with the stored result. If a new directory
later makes a system's key collide, its earlier result keeps the old key, and the site
shows both until that result is deleted from the store. A store that holds a file
under another name than the script now gives (for example the two Opteryx results
stored without `--system-name`) refuses it with `slot taken ...; give --replace to
replace it`, since the result is the same slot and date. Store each refused file again
with `--replace`, and the flags of its line:

```bash
nsop suite import --data <store> --repo lynxbase/lynxdb --format clickbench \
    --url https://github.com/ClickHouse/ClickBench/blob/main/opteryx-skene/results/20261004/c8g.4xlarge.json \
    --system opteryx-skene --system-name "Opteryx (skene)" --replace <file>
```

nsop then deletes the result it replaces, and the next run of the script finds every
file stored already.

Into a local store, the 134 files of 2026-12-06 take about 7 s, one `nsop suite import`
per file. Each of them reads every result the store holds, so against S3 a run takes
longer the more results the bucket has.
