#!/usr/bin/env python3
"""Checks LynxDB's answers to the five queries against ClickHouse's.

    compare.py --data-dir DIR --scale 1m [--write answers/1m.json] [--port 3100]

The reference is ClickHouse itself: clickhouse-local loads the first N files
of the scale (file_0001.json.gz ...) into the table of ../clickhouse/create.sql,
as ../clickhouse/load does, with the documents that are not valid JSON
skipped, and runs ../clickhouse/queries.sql as published, in UTC, as the
benchmark machines run. A query with LIMIT runs once more without it, so that
rows of equal ORDER BY keys that the LIMIT cuts can be told apart from wrong
ones (see ../../lynxdb/answers.py, shared with the ClickBench entry).

With --port, it asks the LynxDB server there for the answers of queries.ppl
and compares them; with --write, it keeps the reference answers that the nsop
harness checks (answer.check of result.json).
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "lynxdb"))
import answers  # noqa: E402

# For each query: the columns of the SQL select list, named as LynxDB names
# them, their kinds, the ORDER BY key as indexes into them, and the LIMIT.
SPEC = {
    "q1": (["commit.collection", "count"], ["str", "int"], [1], None),
    "q2": (["commit.collection", "count", "users"], ["str", "int", "int"], [1], None),
    "q3": (["commit.collection", "hour_of_day", "count"], ["str", "int", "int"], [1, 0], None),
    "q4": (["did", "first_post_ts"], ["str", "time"], [1], 3),
    "q5": (["did", "activity_span"], ["str", "int"], [1], 3),
}

_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z?$")


def canon(value, kind):
    """A value in a form that compares equal across ClickHouse and LynxDB.

    A string path that a document lacks is "" in ClickHouse's typed JSON paths
    and null in LynxDB; both are "". A time is written to the microsecond.
    """
    if kind == "str":
        return "" if value is None else str(value)
    if kind == "int":
        return None if value is None else int(value)
    if kind == "time":
        m = _TIME.match(str(value))
        if not m:
            return str(value)
        return "%s %s.%s" % (m.group(1), m.group(2), (m.group(3) or "").ljust(6, "0")[:6])
    return value


def lynxdb_rows(response, columns, kinds):
    """The rows of a LynxDB answer, in the columns of the SQL select list."""
    data = response["data"]
    at = [data["columns"].index(c) for c in columns]
    return [[canon(row[i], k) for i, k in zip(at, kinds)] for row in data["rows"]]


def check(spec, response):
    """None when LynxDB's answer is one the reference allows, else why not."""
    rows = lynxdb_rows(response, spec["columns"], spec["kinds"])
    return answers.check(spec["groups"], rows, [None] * spec["width"], spec["key"], spec["width"])


def clickhouse(path, sql):
    out = subprocess.run(["clickhouse-local", "--path", path, "--query", sql],
                         capture_output=True, text=True, env=dict(os.environ, TZ="UTC"))
    if out.returncode != 0:
        raise RuntimeError("clickhouse-local: %s" % out.stderr.strip()[-500:])
    return out.stdout


def reference(data_dir, files, queries_sql):
    """The reference answers and ClickHouse's count of the loaded documents."""
    paths = [os.path.join(data_dir, "file_%04d.json.gz" % i) for i in range(1, files + 1)]
    for p in paths:
        if not os.path.exists(p):
            raise RuntimeError("%s is missing" % p)
    texts = [l.strip() for l in open(queries_sql) if l.strip()]
    with tempfile.TemporaryDirectory(prefix="jsonbench-reference.") as tmp:
        create = open(os.path.join(HERE, "..", "clickhouse", "create.sql")).read()
        load = "".join(
            "INSERT INTO bluesky SELECT * FROM file('%s', JSONAsObject) SETTINGS "
            "input_format_allow_errors_num = 1000000000, input_format_allow_errors_ratio = 1;" % p
            for p in paths)
        clickhouse(tmp, create + ";" + load)
        count = int(clickhouse(tmp, "SELECT count() FROM bluesky").strip())
        specs = {}
        for n, sql in enumerate(texts, 1):
            key = "q%d" % n
            columns, kinds, order, limit = SPEC[key]
            full = re.sub(r"\s+LIMIT\s+\d+\s*;?\s*$", "", sql.rstrip().rstrip(";"), flags=re.I)
            got = json.loads(clickhouse(tmp, full + " FORMAT JSONCompact"))
            rows = [[canon(v, k) for v, k in zip(r, kinds)] for r in got["data"]]
            width = len(columns)
            specs[key] = {
                "columns": columns, "kinds": kinds, "key": order, "width": width,
                "groups": answers.build([tuple(r) for r in rows], width, order, 0, limit, answers.CANDIDATES),
                "reference_rows": len(rows),
            }
    return specs, count


def lynxdb(port, ppl):
    url = "http://127.0.0.1:%d/api/v1/query?%s" % (port, urllib.parse.urlencode({"q": ppl}))
    with urllib.request.urlopen(url, timeout=3600) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data-dir", required=True, help="directory with file_0001.json.gz ...")
    ap.add_argument("--scale", default="1m", help="1m, 10m, 100m or 1000m: the first N files")
    ap.add_argument("--port", type=int, help="compare with the LynxDB server on this port")
    ap.add_argument("--write", help="write the reference answers to this file")
    args = ap.parse_args()
    files = int(args.scale.rstrip("m"))
    specs, count = reference(args.data_dir, files, os.path.join(HERE, "..", "clickhouse", "queries.sql"))
    print("reference: ClickHouse (clickhouse-local %s) holds %d documents of the %d files" % (
        clickhouse(tempfile.gettempdir(), "SELECT version()").strip(), count, files))
    failed = 0
    if args.port:
        texts = [l.strip() for l in open(os.path.join(HERE, "queries", "lynxdb.ppl")) if l.strip()]
        for n, ppl in enumerate(texts, 1):
            key = "q%d" % n
            spec = specs[key]
            response = lynxdb(args.port, ppl)
            problem = check(spec, response)
            got = lynxdb_rows(response, spec["columns"], spec["kinds"])
            cut = [g for g in spec["groups"] if g["take"] < g["count"]]
            print("%s: %s, %d rows, reference %d rows%s" % (
                key, "MISMATCH: " + problem if problem else "match", len(got),
                sum(g["take"] for g in spec["groups"]),
                "; the LIMIT cuts %d of %d rows of the key %s" % (cut[0]["take"], cut[0]["count"], cut[0]["key"])
                if cut else ""))
            for r in got[:5]:
                print("    %s" % json.dumps(r, ensure_ascii=False))
            failed += bool(problem)
        print("%d of %d answers match" % (len(texts) - failed, len(texts)))
    if args.write and not failed:
        doc = {"scale": args.scale, "documents": count,
               "reference": "ClickHouse, ../clickhouse/create.sql and ../clickhouse/queries.sql, in clickhouse-local",
               "queries": {k: {f: v for f, v in s.items() if f != "reference_rows"} for k, s in specs.items()}}
        with open(args.write, "w") as f:
            json.dump(doc, f, ensure_ascii=False)
            f.write("\n")
        print("wrote %s" % args.write)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
