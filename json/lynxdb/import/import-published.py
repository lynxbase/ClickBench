#!/usr/bin/env python3
"""Stores the published JSONBench results of the other systems in an nsop store.

    import-published.py [--ref REF] [--out DIR] [--dry-run] CHECKOUT STORE

CHECKOUT is a git checkout of github.com/ClickHouse/ClickBench and REF a ref
of it (default HEAD), from which the files are read, never changed:
json/<system>/results/<YYYYMMDD>/<file>.json. As json/generate-results.sh
builds the page, the newest dated copy of each (system, file name) is taken and
a file tagged "historical" is left out. Of those, the files
m6i.8xlarge_bluesky_<N>m.json of a scale that nsop.yaml declares for the
suite jsonbench are converted; json/lynxdb is left out, since LynxDB's results
come from nsop suite run.

Each file becomes DIR/<system key>-<scale>/ with result.json and the file as
published, original.json, and is stored with nsop suite import into STORE (a
directory or s3://bucket/prefix). With --dry-run nothing is stored.

The conversion is nsop's own import of JSONBench files (docs/suites.md,
"Import of JSONBench results") with two differences. retains_structure is
also a tag, "keeps structure" or "flattened". The machine is recorded as the environment named 32vcpu-128gb, with 32 cores,
128 GiB, linux/amd64 and no machine type, the name under which LynxDB's own
result on m6i.8xlarge is recorded, so that nsop compares them. The note says
the machine as published: "AWS m6i.8xlarge", and the disk where it is known:
the files from 2026-11-02 on come from json/run-benchmark.sh, which gives
every run a gp3 volume of 2000 GB, 16000 IOPS and 1000 MB/s; an older file
names the disk in its machine field, or not at all.

source.url and source.scripts link to the file and the system's directory at
the commit of REF. The licence is CC BY-NC-SA 4.0. It prints a line per file
and a summary, and exits 1 when a file was refused.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

GITHUB = "https://github.com/ClickHouse/ClickBench"
REPOSITORY = "lynxbase/lynxdb"
SUITE = "jsonbench"
MACHINE = "m6i.8xlarge"
ENVIRONMENT = {"name": "32vcpu-128gb", "cores": 32, "memoryBytes": 128 << 30, "arch": "amd64"}
RUNNER_DISK = "gp3 2000 GB, 16000 IOPS, 1000 MB/s"
RUNNER_SINCE = "20261102"
# The tag that carries retains_structure, so that the Type filter of the site
# can show or hide the systems that flatten documents, as the page's toggle
# does. The suite's own system has the tag in nsop.yaml.
STRUCTURE_TAGS = {"yes": "keeps structure", "no": "flattened"}
LICENSE = "CC-BY-NC-SA-4.0"
FILE_RE = re.compile(r"^json/([^/]+)/results/(\d{8})/([^/]+\.json)$")
NAME_RE = re.compile(r"^%s_bluesky_(\d+)m\.json$" % re.escape(MACHINE))
# Fields of a file that the conversion maps, as nsop's importer does, and
# comment, which the page shows next to a result.
MAPPED = {"system", "version", "os", "date", "machine", "proprietary", "retains_structure", "tags",
          "dataset_size", "num_loaded_documents", "load_time", "total_size", "data_size", "index_size",
          "result", "error", "comment"}
HERE = os.path.dirname(os.path.abspath(__file__))


def git(checkout, *args):
    return subprocess.run(["git", "-C", checkout, *args], check=True, capture_output=True).stdout


def declared_scales():
    """The scales of the suite jsonbench in the repository's nsop.yaml."""
    text = open(os.path.join(HERE, "..", "..", "..", "nsop.yaml")).read()
    suite = text.split("- key: %s\n" % SUITE, 1)[1].split("\n  - key: ", 1)[0]
    return {int(r): k for k, r in re.findall(r"\{ key: (\w+), rows: (\d+) \}", suite)}


def system_key(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def yes_no(value):
    return {"yes": True, "no": False}.get(value)


def convert(d, path, commit, scale_key):
    sysdir, date = FILE_RE.match(path).group(1, 2)
    machine, _, disk = (d.get("machine") or "").partition(",")
    if machine.strip() != MACHINE:
        raise ValueError("the machine is %r, not %s" % (d.get("machine"), MACHINE))
    disk = disk.strip() or (RUNNER_DISK if date >= RUNNER_SINCE else "")
    env = dict(ENVIRONMENT, note="AWS %s%s" % (MACHINE, ", " + disk if disk else ""))
    if disk:
        env["disk"] = disk
    if d.get("os"):
        env["osVersion"] = d["os"]
        if re.search(r"linux|ubuntu|debian|centos|fedora|red hat|rhel|rocky|alma", d["os"], re.I):
            env["os"] = "linux"
    name = d.get("system") or ""
    system = {"key": system_key(name), "name": name}
    if d.get("version"):
        system["version"] = d["version"]
    tags = list(d.get("tags") or [])
    if d.get("retains_structure") in STRUCTURE_TAGS:
        tags.append(STRUCTURE_TAGS[d["retains_structure"]])
    if tags:
        system["tags"] = tags
    for field, key in (("proprietary", "proprietary"), ("retains_structure", "retainsStructure")):
        if yes_no(d.get(field)) is not None:
            system[key] = yes_no(d[field])
    r = {
        "schema": 1,
        "repository": REPOSITORY,
        "suite": SUITE,
        "scale": {"key": scale_key, "rows": d["dataset_size"]},
        "system": system,
        "environment": env,
        "date": d.get("date"),
        "status": "ok",
        "source": {
            "kind": "import",
            "format": "jsonbench",
            "url": "%s/blob/%s/%s" % (GITHUB, commit, path),
            "scripts": "%s/tree/%s/json/%s" % (GITHUB, commit, sysdir),
            "license": LICENSE,
            "original": "original.json",
        },
    }
    ignored = sorted(set(d) - MAPPED)
    if ignored:
        r["source"]["ignored"] = ignored
    if d.get("load_time") is not None or d.get("num_loaded_documents") is not None:
        r["load"] = {k: d[f] for k, f in (("seconds", "load_time"), ("rows", "num_loaded_documents"))
                     if d.get(f) is not None}
    sizes = {k: d[f] for k, f in (("bytes", "total_size"), ("dataBytes", "data_size"), ("indexBytes", "index_size"))
             if d.get(f) is not None}
    if sizes:
        r["storage"] = sizes
    if d.get("comment"):
        r["notes"] = d["comment"]
    r["queries"] = []
    for i, row in enumerate(d.get("result") or []):
        if not row:
            raise ValueError("result[%d] has no time" % i)
        q = {"key": "q%d" % (i + 1), "cold": row[:1], "hot": row[1:]}
        if all(t is None for t in row):
            q["error"] = "no attempt succeeded in the published result"
        r["queries"].append(q)
    if d.get("error"):
        r["status"], r["failure"] = "failed", d["error"].splitlines()[0]
    elif len(r["queries"]) != 5:
        raise ValueError("%d queries, the suite has 5" % len(r["queries"]))
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("checkout", help="git checkout of github.com/ClickHouse/ClickBench")
    ap.add_argument("store", help="nsop store: a directory or s3://bucket/prefix")
    ap.add_argument("--ref", default="HEAD", help="ref of the checkout to read (default %(default)s)")
    ap.add_argument("--out", help="directory for the converted results (default a temporary one)")
    ap.add_argument("--dry-run", action="store_true", help="convert and check, store nothing")
    args = ap.parse_args()

    scales = declared_scales()
    commit = git(args.checkout, "rev-parse", args.ref + "^{commit}").decode().strip()
    print("reading %s at %s; %s" % (GITHUB, commit, subprocess.run(["nsop", "version"], capture_output=True,
                                                                     text=True).stdout.strip()))
    newest = {}
    for path in git(args.checkout, "ls-tree", "-r", "--name-only", commit, "json/").decode().splitlines():
        m = FILE_RE.match(path)
        if m and newest.get(m.group(1, 3), ("",))[0] < m.group(2):
            newest[m.group(1, 3)] = (m.group(2), path)

    out = args.out or tempfile.mkdtemp(prefix="jsonbench-published.")
    plan, counts = [], {"left out": 0, "refused": 0}
    for (sysdir, name), (_, path) in sorted(newest.items()):
        raw = git(args.checkout, "show", "%s:%s" % (commit, path))
        d = json.loads(raw)
        m = NAME_RE.match(name)
        why = None
        if sysdir == "lynxdb":
            why = "the results of lynxdb itself come from nsop suite run"
        elif "historical" in (d.get("tags") or []):
            why = "tagged historical, which the page does not show"
        elif not m:
            why = "not a result on %s of one of the scales" % MACHINE
        elif int(m.group(1)) * 1_000_000 not in scales or d.get("dataset_size") != int(m.group(1)) * 1_000_000:
            why = "dataset_size %s is not a declared scale" % d.get("dataset_size")
        if why:
            print("left out  %s: %s" % (path, why))
            counts["left out"] += 1
            continue
        try:
            r = convert(d, path, commit, scales[d["dataset_size"]])
        except (ValueError, KeyError, TypeError) as e:
            print("refused  %s: %s" % (path, e))
            counts["refused"] += 1
            continue
        plan.append((path, r, raw))

    keys = {}
    for path, r, _ in plan:
        keys.setdefault((r["system"]["key"], r["scale"]["key"]), []).append(path)
    clash = {k: v for k, v in keys.items() if len(v) > 1}
    if clash:
        for (key, scale), paths in sorted(clash.items()):
            print("import-published.py: system %s at %s is named by %s; nothing stored" % (key, scale, ", ".join(paths)),
                  file=sys.stderr)
        return 1

    stored = existed = 0
    for path, r, raw in plan:
        d = os.path.join(out, "%s-%s" % (r["system"]["key"], r["scale"]["key"]))
        os.makedirs(d)
        with open(os.path.join(d, "original.json"), "wb") as f:
            f.write(raw)
        with open(os.path.join(d, "result.json"), "w") as f:
            json.dump(r, f, indent=2, ensure_ascii=False)
            f.write("\n")
        check = subprocess.run(["nsop", "suite", "check", os.path.join(d, "result.json")], capture_output=True, text=True)
        if check.returncode != 0:
            print("refused  %s: %s" % (path, (check.stderr or check.stdout).strip().splitlines()[-1]))
            counts["refused"] += 1
            continue
        line = "%s %s at %s, %s" % (r["system"]["key"], r["system"].get("version", "(no version)"),
                                     r["scale"]["key"], r["status"])
        if args.dry_run:
            print("checked  %s: %s" % (path, line))
            stored += 1
            continue
        imp = subprocess.run(["nsop", "suite", "import", "--data", args.store, d], capture_output=True, text=True)
        text = (imp.stdout + imp.stderr).strip()
        if imp.returncode != 0:
            print("refused  %s: %s" % (path, text.splitlines()[-1] if text else "nsop exited %d" % imp.returncode))
            counts["refused"] += 1
        elif "is stored already" in text:
            print("stored already  %s" % path)
            existed += 1
        else:
            print("imported  %s: %s" % (path, line))
            stored += 1
    print("%d files: %d %s, %d stored already, %d refused, %d left out; converted results in %s" % (
        len(newest), stored, "checked" if args.dry_run else "imported", existed, counts["refused"],
        counts["left out"], out))
    return 1 if counts["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
