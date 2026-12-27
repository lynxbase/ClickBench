# LynxDB JSONBench `1000m` Execution Log

Measured `nsop` results on 1,000,000,000 Bluesky NDJSON lines (`999,999,241` valid JSON documents stored, `759` malformed lines refused) on AWS `m6i.8xlarge` (`32` vCPU `Intel Xeon Platinum 8375C`, `123.78 GiB` RAM, Ubuntu 24.04.5 LTS, kernel `7.0.0-1021-aws`, `gp3` `16000 IOPS / 1000 MB/s`, `query.result_cache_bytes: 0`).

## Published LynxDB Runs (`s3://lynxdb-nsop-runs/suites/`)

| Version | Commit | S3 Run ID | UTC Window | Load + Compact (s) | Ingest / Compact Split | Storage (GiB) | Cold Sum (5q) | Hot Sum (5q) |
|---|---|---|---|---:|---|---:|---:|---:|
| `26.12.2.9` | prev | `20261207-jsonbench-lynxdb-1000m-aaf33ac5` | `2026-12-07` | `966.20` | `406.0s` ingest + `559.9s` compact (`97` parts) | `88.79` | `0.479s` | `0.157s` |
| `26.12.6.17` | `a9e83048` | `20261227-jsonbench-lynxdb-1000m-a66ff12d` | `2026-12-26T23:35Z..2026-12-27T00:00Z` | `1,299.50` | `501.0s` ingest + `798.0s` compact (`62` parts) | `93.46` | `0.839s` | `0.161s` |
| **`26.12.6.17+3.g7791d8b`** | **`7791d8b5`** | **`20261227-jsonbench-lynxdb-1000m-600ce801`** | **`2026-12-27T10:04Z..10:27Z`** | **`1,182.65`** | **`459.3s` ingest (`2.18M/s`) + `723.35s` compact** | **`93.64`** | **`0.838s`** | **`0.159s`** |

## Competitor Comparison (`1000m`, `m6i.8xlarge`)

LynxDB ranks `#1` of all 30 published systems across all 5 queries (cold and hot) with the smallest on-disk footprint.

| System | Version | OK | Load + Compact (s) | Storage (GiB) | Cold Sum | Hot Sum | `q1` (c / h) | `q2` (c / h) | `q3` (c / h) | `q4` (c / h) | `q5` (c / h) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **LynxDB (`7791d8b5`)** | `26.12.6.17+3.g7791d8b` | **5/5** | **`1,182.7`** | **`93.64`** | **`0.838s`** | **`0.159s`** | `3.8ms / 1.4ms` | `51.8ms / 49.0ms` | `359.7ms / 47.8ms` | `6.6ms / 1.0ms` | `415.9ms / 59.7ms` |
| LynxDB (`v26.12.6.17`) | `26.12.6.17` | 5/5 | `1,299.5` | `93.46` | `0.839s` | `0.161s` | `3.7ms / 1.4ms` | `51.1ms / 46.3ms` | `362.4ms / 48.7ms` | `6.6ms / 1.4ms` | `414.7ms / 62.8ms` |
| ClickHouse | `26.12.1.1911` | 5/5 | `5,883.9` | `182.34` | `6.082s` | `3.739s` | `0.284s / 0.095s` | `2.16s / 1.73s` | `2.10s / 1.09s` | `0.637s / 0.299s` | `0.898s / 0.529s` |
| VictoriaLogs | `v1.53.0` | 5/5 | `1,077.8` | `113.02` | `40.217s` | `34.677s` | `0.098s / 0.033s` | `21.31s / 19.16s` | `1.67s / 1.52s` | `7.09s / 5.91s` | `10.04s / 8.05s` |
| Elasticsearch | `9.5.6` | 5/5 | `22,255.1` | `358.32` | `27.345s` | `27.091s` | `2.15s / 0.618s` | `7.48s / 4.93s` | `5.88s / 14.21s` | `5.57s / 3.44s` | `6.27s / 3.89s` |
| Elasticsearch (no source) | `9.5.6` | 5/5 | `22,326.6` | `219.36` | `27.49s` | `33.92s` | `2.19s / 0.603s` | `7.70s / 5.24s` | `7.63s / 22.51s` | `4.67s / 2.60s` | `5.30s / 2.97s` |
| Apache Doris | `4.1.5` | 5/5 | `10,630.6` | `162.97` | `43.56s` | `35.39s` | `16.24s / 16.11s` | `17.68s / 13.61s` | `4.60s / 3.93s` | `2.48s / 0.830s` | `2.56s / 0.910s` |
| OpenSearch | `3.9.0` | 5/5 | `64,359.7` | `265.51` | `202.13s` | `517.02s` | `19.25s / 19.92s` | `61.59s / 59.57s` | `90.87s / 412.2s` | `8.63s / 6.96s` | `21.79s / 18.37s` |
| DataFusion | `55.3.0` | 5/5 | `223.2` | `115.30` | `600.6s` | `348.1s` | `116.9s / 35.43s` | `128.2s / 124.8s` | `118.4s / 61.49s` | `118.6s / 63.09s` | `118.5s / 63.29s` |
| DuckDB | `2.0.0` | 5/5 | `5,131.1` | `279.02` | `1,422.4s` | `1,412.8s` | `283.1s / 281.1s` | `287.6s / 285.9s` | `283.3s / 281.3s` | `284.1s / 282.1s` | `284.3s / 282.4s` |
| Polars | `2.2.0` | 5/5 | `354.0` | `116.65` | `2,134.5s` | `2,128.3s` | `158.2s / 158.3s` | `547.2s / 546.9s` | `496.0s / 494.6s` | `466.7s / 463.7s` | `466.4s / 464.8s` |
| MongoDB | `9.0.4` | 4/5 | `28,268.2` | `174.77` | `4,678.5s` | `2,879.3s` | `1,036s` h | fail | `1,453s` h | `192.7s` h | `197.4s` h |
| PostgreSQL | `18.6` | 5/5 | `40,145.7` | `705.72` | `16,340.1s` | `16,228.8s` | `1,478s` h | `9,759s` h | `1,721s` h | `1,632s` h | `1,639s` h |

## Load Telemetry Notes (`v26.12.6.17` -> `main` `7791d8b5`)

- Scaling `defaultFlushSlots()` from `2` to `4` on 32-core hosts eliminated `s.makeRoom()` ingest stalls (`501.0s -> 459.3s`, `2.18M docs/s`).
- Elastic `MergePool` borrowing (`20% -> 45%` when `QueryPool` is idle) plus bounded closed-partition tiered merges during ingest reduced `POST /compact` from `798.0s` to `723.35s`, cutting total load + compact by `116.85s`.
