#!/usr/bin/env python3
"""Compares LynxDB's answers to the 43 queries with DuckDB's on the same rows.

    compare.py --parquet hits_0.parquet --duckdb ref.duckdb [--write answers/1m.json]

LynxDB is the server of this directory's scripts, with the rows loaded by
./load (LYNXDB_PORT as for them). DuckDB loads the same Parquet file as the
DuckDB entry of ClickBench does (../duckdb/create.sql and the INSERT of
../duckdb/load) into --duckdb, unless that file exists, and runs
../duckdb/queries.sql, the published DuckDB texts: ClickHouse's texts with
length() written STRLEN(), which counts bytes as ClickHouse's length() does.

For each query it prints the rows of both answers and whether they match: the
same rows, in the order of the ORDER BY key, with floating point numbers
compared to ten significant digits. Where LIMIT and OFFSET cut a group of rows
with equal keys, the rows LynxDB holds of that group must be among the
reference's rows of it (see answers.py). Queries whose answer at this size is
empty or nearly so are run a second time as probes, with OFFSET left out or
the HAVING bound lowered, in both texts. --write keeps the reference answers
for the harness. Exits 1 when an answer does not match.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

import answers

HERE = os.path.dirname(os.path.abspath(__file__))

# The ORDER BY key of each query as columns of its answer; an index at or past
# the width of the select list is a column that compare.py adds to the full
# reference query because the key is not selected (HIDDEN).
KEYS = {
    1: [], 2: [], 3: [], 4: [], 5: [], 6: [], 7: [],
    8: [1], 9: [1], 10: [2], 11: [1], 12: [2], 13: [1], 14: [1], 15: [2],
    16: [1], 17: [2], 18: [], 19: [3], 20: [], 21: [], 22: [2], 23: [3],
    24: [4], 25: [1], 26: [0], 27: [1, 0], 28: [1], 29: [1], 30: [],
    31: [2], 32: [2], 33: [2], 34: [1], 35: [2], 36: [4],
    37: [1], 38: [1], 39: [1], 40: [5], 41: [2], 42: [2], 43: [0],
}
HIDDEN = {25: "EventTime", 27: "EventTime"}

# Probes: queries that a slice answers with no rows or one or two, or whose
# conditions it does not reach, run again with these replacements of text in
# both the SQL and the PPL text; one list of replacements per probe. Every
# row of the slice is of 2013-07-15.
OFFSET = [(" OFFSET 10000;", ";"), (" OFFSET 1000;", ";"), (" OFFSET 100;", ";"),
          ("head 10 from 10000", "head 10"), ("head 10 from 1000", "head 10"),
          ("head 10 from 100", "head 10")]
PROBES = {
    20: [[("435090932899640449", "1508127196834704092")]],
    28: [[("> 100000", "> 10000")]],
    29: [[("> 100000", "> 10000")]],
    37: [[("2013-07-31", "2013-07-15")], [("2013-07-01", "2013-07-16")],
         [("2013-07-31", "2013-07-14")]],
    39: [OFFSET],
    40: [OFFSET],
    41: [OFFSET],
    42: [OFFSET],
    43: [OFFSET, [("2013-07-14", "2013-07-15")],
         [("2013-07-15", "2013-07-14")]],
}

LOAD = """
.read {create}
INSERT INTO hits
SELECT * REPLACE (
    make_date(EventDate) AS EventDate,
    epoch_ms(EventTime * 1000) AS EventTime,
    epoch_ms(ClientEventTime * 1000) AS ClientEventTime,
    epoch_ms(LocalEventTime * 1000) AS LocalEventTime)
FROM read_parquet('{parquet}', binary_as_string=True);
"""


def duckdb(db, sql, readonly=True):
    args = ["duckdb", "-no-agent"] + (["-readonly"] if readonly else []) + [db]
    out = subprocess.run(args + ["-json", "-c", sql], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError("duckdb: %s" % out.stderr.strip())
    return json.loads(out.stdout) if out.stdout.strip() else []


def reference(db, sql):
    """Columns, their kinds and rows of a DuckDB answer."""
    body = sql.rstrip().rstrip(";")
    described = duckdb(db, "DESCRIBE " + body)
    columns = [d["column_name"] for d in described]
    kinds = [answers.kind_of(d["column_type"]) for d in described]
    rows = [list(r.values()) for r in duckdb(db, body)]
    return columns, kinds, rows


def lynxdb(port, ppl):
    url = "http://127.0.0.1:%s/api/v1/query?%s" % (port, urllib.parse.urlencode({"q": ppl, "limit": 50000}))
    try:
        with urllib.request.urlopen(url) as r:
            return json.load(r), None
    except urllib.error.HTTPError as e:
        return None, "HTTP %d: %s" % (e.code, e.read().decode(errors="replace").strip())


def window_of(sql):
    m = re.search(r"\bLIMIT (\d+)(?: OFFSET (\d+))?;?\s*$", sql)
    if not m:
        return sql, 0, None
    full = sql[:m.start()].rstrip() + ";"
    return full, int(m.group(2) or 0), int(m.group(1))


def show(rows, n=12):
    lines = ["      " + json.dumps(r, ensure_ascii=False)[:300] for r in rows[:n]]
    if len(rows) > n:
        lines.append("      ... %d rows" % len(rows))
    return "\n".join(lines) if lines else "      (no rows)"


def compare(db, port, num, sql, ppl, label):
    full_sql, offset, limit = window_of(sql)
    key = KEYS[num]
    if num in HIDDEN:
        full_sql = full_sql.replace(" FROM hits", ", %s FROM hits" % HIDDEN[num], 1)
    columns, kinds, full = reference(db, full_sql)
    width = len(columns) - (1 if num in HIDDEN else 0)
    full = [list(answers.canon_row(r, kinds)) for r in full]
    groups = answers.build(full, width, key, offset, limit)
    expected = [r for g in groups for r in (g["rows"] if g["take"] == g["count"] else [])]
    response, error = lynxdb(port, ppl)
    out = ["%s:" % label]
    if error:
        out.append("  LynxDB: error %s" % error)
        out.append("  reference: %d rows" % sum(g["take"] for g in groups))
        return False, "\n".join(out), None
    rows = answers.rows_of(response, columns[:width])
    problem = answers.check(groups, rows, kinds[:width], key, width)
    n_ref = sum(g["take"] for g in groups)
    out.append("  rows: LynxDB %d, reference %d" % (len(rows), n_ref))
    cut = [g for g in groups if g["take"] < g["count"]]
    for g in cut:
        out.append("  ties: the window holds %d of the %d reference rows with the key %s" % (
            g["take"], g["count"], json.dumps(g["key"], ensure_ascii=False)))
    if problem:
        out.append("  MISMATCH: " + problem)
        out.append("    LynxDB:")
        out.append(show([list(answers.canon_row(r, kinds[:width])) for r in rows]))
        out.append("    reference (window):")
        win = full[offset:None if limit is None else offset + limit]
        out.append(show([r[:width] for r in win]))
        return False, "\n".join(out), None
    out.append("  match")
    spec = {"columns": columns[:width], "kinds": kinds[:width], "key": key, "width": width,
            "groups": answers.build(full, width, key, offset, limit, answers.CANDIDATES)}
    return True, "\n".join(out), spec


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parquet", required=True, help="the Parquet file LynxDB loaded")
    ap.add_argument("--duckdb", required=True, help="DuckDB database of the reference, built when missing")
    ap.add_argument("--port", default=os.environ.get("LYNXDB_PORT", "3100"))
    ap.add_argument("--scale", default="1m", help="scale key for --write")
    ap.add_argument("--write", help="write the reference answers to this file")
    args = ap.parse_args()

    if not os.path.exists(args.duckdb):
        load = LOAD.format(create=os.path.join(HERE, "..", "duckdb", "create.sql"),
                           parquet=os.path.abspath(args.parquet))
        out = subprocess.run(["duckdb", "-no-agent", args.duckdb], input=load, capture_output=True, text=True)
        if out.returncode != 0:
            sys.exit("compare: loading DuckDB failed: %s" % out.stderr.strip())
    rows = duckdb(args.duckdb, "SELECT count(*) AS n FROM hits")[0]["n"]

    sqls = open(os.path.join(HERE, "..", "duckdb", "queries.sql")).read().splitlines()
    ppls = open(os.path.join(HERE, "queries", "lynxdb.ppl")).read().splitlines()
    if len(sqls) != 43 or len(ppls) != 43:
        sys.exit("compare: %d SQL and %d PPL texts, 43 each expected" % (len(sqls), len(ppls)))

    print("DuckDB %s with %d rows of %s; LynxDB at 127.0.0.1:%s" % (
        args.duckdb, rows, os.path.basename(args.parquet), args.port))
    failed, specs = [], {}
    for num in range(1, 44):
        ok, text, spec = compare(args.duckdb, args.port, num, sqls[num - 1], ppls[num - 1], "q%d" % num)
        print(text, flush=True)
        if ok:
            specs["q%d" % num] = spec
        else:
            failed.append("q%d" % num)
        for rewrites in PROBES.get(num, []):
            sql, ppl = sqls[num - 1], ppls[num - 1]
            for a, b in rewrites:
                sql, ppl = sql.replace(a, b), ppl.replace(a, b)
            ok, text, _ = compare(args.duckdb, args.port, num, sql, ppl, "q%d probe: %s | %s" % (num, sql, ppl))
            print(text, flush=True)
            if not ok:
                failed.append("q%d probe" % num)

    print("%d of 43 queries match%s" % (43 - len([f for f in failed if " " not in f]),
                                         "; differ: " + ", ".join(failed) if failed else ""))
    if args.write and not failed:
        with open(args.write, "w") as f:
            json.dump({"scale": args.scale, "rows": rows,
                       "reference": "DuckDB, ../duckdb/queries.sql", "queries": specs}, f, ensure_ascii=False)
            f.write("\n")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
