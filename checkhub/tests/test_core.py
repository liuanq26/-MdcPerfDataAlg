#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dependency-free checks for the pure parts of checkhub.

    PYTHONPATH=lib python3 tests/test_core.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from checkhub import config, exporter, marker, params, rundb, util  # noqa: E402

FAILED = []


def check(name, cond, extra=""):
    print("  %-40s %s %s" % (name, "ok" if cond else "FAIL", extra if not cond else ""))
    if not cond:
        FAILED.append(name)


def test_marker():
    text = """# demo

<!-- checkhub:v1
name      = demo
title     = Demo check
submit    = demo_submit.exe
check     = demo_check.exe
result    = ../demo_result
results   = demo.txt|kv
trigger   = submit,check
delay_min = 90
page = 1:occ|occupancy
page = 2:occT|T-channel
-->

body
"""
    m = marker.parse_text(text)
    check("marker: parsed", m is not None)
    check("marker: name", m["name"] == "demo")
    check("marker: delay", m["delay_min"] == 90)
    check("marker: pages", [p["page"] for p in m["pages"]] == [1, 2], m["pages"])
    check("marker: page key", m["pages"][0]["key"] == "occ")
    check("marker: no marker -> None", marker.parse_text("# nothing") is None)
    rendered = marker.render_marker_block(m)
    again = marker.parse_text(rendered)
    check("marker: round-trip", again["name"] == "demo" and len(again["pages"]) == 2)


def test_params():
    text = """# header
m            = 200
n            = 1.5
min_runs     = 5
min_rel_band = 0.01

occStp        200   1.0   on       step occupancy
occOut        200   1.0   off      outer occupancy
"""
    fd, path = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    p = params.parse_file(path)
    os.unlink(path)
    check("params: m", p.get("m") == 200, p.get("m"))
    check("params: n", abs(p.get("n") - 1.5) < 1e-9, p.get("n"))
    check("params: quantities", set(p["quantities"]) == set(["occStp", "occOut"]))
    check("params: on/off", p["quantities"]["occStp"]["on"] and not p["quantities"]["occOut"]["on"])
    s = params.summary(p)
    check("params: summary", s["m"] == 200 and s["quantities"]["occStp"]["on"] is True)


def test_config():
    text = """hub:
  root: /tmp/hub
  packages:
    - /tmp/pkgA
    - name: b
      path: /tmp/pkgB
publish:
  default_profile: test
"""
    data = config.mini_yaml(text)
    check("mini_yaml: root", data["hub"]["root"] == "/tmp/hub", data.get("hub"))
    check("mini_yaml: packages", len(data["hub"]["packages"]) == 2, data["hub"]["packages"])
    check("mini_yaml: nested map in list", data["hub"]["packages"][1]["path"] == "/tmp/pkgB")


def test_dates():
    ranges = exporter.compress_dates({1: "260101", 2: "260101", 4: "260101", 5: "260102"})
    check("exporter: compress", ranges == [[1, 2, "260101"], [4, 4, "260101"], [5, 5, "260102"]], ranges)


def test_rundb():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    db = rundb.RunDB(path)
    db.add_run_dates("p", [1, 2, 3], "260101")
    check("rundb: dates", db.run_dates("p") == {1: "260101", 2: "260101", 3: "260101"})
    check("rundb: range", db.dates_in_range("p", 2, 3) == {2: "260101", 3: "260101"})
    bid = db.add_batch("p", ["260101"], [1, 2, 3], "p", "2000-01-01T00:00:00")
    due = db.due_batches()
    check("rundb: due batch", len(due) == 1 and due[0]["id"] == bid, due)
    db.update_batch(bid, status="done")
    check("rundb: update", db.pending_batches() == [])
    db.add_trigger("p", "260101", ["x"])
    check("rundb: trigger", db.recent_trigger("p", "260101", "2000-01-01T00:00:00") is not None)
    db.close()
    # legacy schema must be backed up, not crashed on
    import sqlite3
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE batches")
    conn.execute("CREATE TABLE batches (id INTEGER PRIMARY KEY, package TEXT)")
    conn.commit()
    conn.close()
    db2 = rundb.RunDB(path)
    check("rundb: legacy migration", os.path.isfile(db2.path) and db2.stats()["runs"] == 0)
    db2.close()
    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass


def main():
    print("checkhub core tests")
    for fn in (test_marker, test_params, test_config, test_dates, test_rundb):
        print("[%s]" % fn.__name__)
        fn()
    print("")
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
