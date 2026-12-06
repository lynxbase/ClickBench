"""Checks an answer of LynxDB against the reference answer of a query.

A reference answer is a list of groups in the order of the answer: each group
is the rows of one value of the ORDER BY key (or of the whole answer, for a
query without ORDER BY), how many of them the answer holds, and, when it holds
only some of them, which rows it may hold. The rows of a group that the window
of LIMIT and OFFSET cuts can be any of the rows with that key: SQL leaves their
order open, so an answer that holds other rows of the same key is as correct.

compare.py builds the groups from the full answer of the reference engine
(the query without LIMIT and OFFSET); answers/<scale>.json keeps them for the
harness, with the candidate rows of a cut group as digests, and left out when
there are more than CANDIDATES of them: the harness then checks only the key
of such rows.
"""

import datetime
import hashlib
import json
import re

# Most candidate rows a reference file keeps for a group that the window cuts.
CANDIDATES = 1000

_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}:\d{2})(?:\.0*)?)?Z?$")


def kind_of(sql_type):
    """The kind of a column of the reference's answer, by its SQL type."""
    t = sql_type.upper()
    if t == "DATE":
        return "date"
    if t.startswith("TIMESTAMP"):
        return "time"
    if t in ("DOUBLE", "FLOAT", "REAL") or t.startswith("DECIMAL"):
        return "float"
    if t.endswith("INT") or t in ("INTEGER", "BIGINT", "HUGEINT", "SMALLINT", "TINYINT"):
        return "int"
    return None


def canon(value, kind=None):
    """A value in a form that compares equal across the two engines.

    kind is the kind of the reference's column (kind_of). LynxDB holds
    EventDate as the number of days and EventTime, ClientEventTime and
    LocalEventTime as the seconds since the epoch, as the Parquet files store
    them (see README.md), where the reference has a date or a time.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        value = int(value)
    if kind in ("date", "time"):
        if isinstance(value, int):
            epoch = datetime.datetime(1970, 1, 1)
            step = datetime.timedelta(days=value) if kind == "date" else datetime.timedelta(seconds=value)
            return (epoch + step).strftime("%Y-%m-%d %H:%M:%S")
        m = _TIME.match(str(value))
        if m:
            return "%s %s" % (m.group(1), m.group(2) or "00:00:00")
        return str(value)
    if kind == "float":
        # Ten significant digits: the engines add floating point numbers in
        # different orders.
        return float("%.10g" % float(value))
    if kind == "int":
        # DuckDB writes a HUGEINT, such as a sum, as text.
        return int(value)
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    return value


def canon_row(row, kinds):
    return tuple(canon(v, k) for v, k in zip(row, kinds))


def digest(row):
    """A short digest of a canonical row."""
    text = json.dumps(list(row), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def build(full_rows, width, key_cols, offset, limit, candidates=None):
    """The groups of the window [offset, offset + limit) of full_rows.

    full_rows are the reference's rows in its order, canonical, each holding
    the width columns of the answer and then any hidden ORDER BY columns.
    key_cols index the ORDER BY key in a row; empty when there is no ORDER BY.
    """
    end = len(full_rows) if limit is None else offset + limit
    window = full_rows[offset:end]
    totals = {}
    for r in full_rows:
        k = tuple(r[i] for i in key_cols)
        totals.setdefault(k, []).append(r[:width])
    groups = []
    for r in window:
        k = tuple(r[i] for i in key_cols)
        if groups and groups[-1]["key"] == list(k):
            groups[-1]["take"] += 1
            groups[-1]["window"].append(list(r[:width]))
            continue
        groups.append({"key": list(k), "take": 1, "window": [list(r[:width])]})
    for g in groups:
        rows = totals[tuple(g["key"])]
        g["count"] = len(rows)
        if g["count"] == g["take"]:
            g["rows"] = g.pop("window")
        else:
            del g["window"]
            g["rows"] = None
            if candidates is None:
                g["rows"] = [list(r) for r in rows]
            elif len(rows) <= candidates:
                g["digests"] = sorted(digest(r) for r in rows)
    return groups


def rows_of(response, columns):
    """The rows of an answer of the query API, in the reference's columns.

    An aggregation answers a table whose columns are those of the query's
    fields command, in the order of the SQL's select list; a search answers
    events, whose fields are taken by the reference's column names.
    """
    data = response["data"]
    if "rows" in data:
        return data["rows"]
    return [[e.get(c) for c in columns] for e in data["events"]]


def check(groups, rows, kinds, key_cols, width):
    """None when rows are an answer that the groups allow, else why not."""
    rows = [list(canon_row(r, kinds)) for r in rows]
    expected = sum(g["take"] for g in groups)
    if len(rows) != expected:
        return "%d rows, the reference has %d" % (len(rows), expected)
    visible = all(i < width for i in key_cols)
    i = 0
    for g in groups:
        part = rows[i:i + g["take"]]
        i += g["take"]
        if visible:
            for r in part:
                k = [r[j] for j in key_cols]
                if k != g["key"]:
                    return "row %s has the key %s where the reference has %s" % (r, k, g["key"])
        if "digests" in g:
            left = list(g["digests"])
            for r in part:
                if digest(r) in left:
                    left.remove(digest(r))
                else:
                    return "row %s is not among the reference's rows of the key %s" % (r, g["key"])
            continue
        if g["rows"] is None:
            continue
        left = [list(r) for r in g["rows"]]
        for r in part:
            if r in left:
                left.remove(r)
            else:
                return "row %s is not among the reference's rows of the key %s" % (r, g["key"])
    return None
