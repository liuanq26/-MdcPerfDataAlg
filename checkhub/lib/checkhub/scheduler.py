# -*- coding: utf-8 -*-
"""Batch scheduling: turn triggers into submit/collect batches."""
from __future__ import print_function

import datetime
import os
import re

from . import runner, trigger as trigger_mod, util

SUCCESS = "Application Manager Terminated successfully"
FATAL = "FATAL"
REC_RE = re.compile(r"^rec(\d+)\.txt$")


def date_runs(pkg, date):
    folder = os.path.join(pkg.result, date)
    if not os.path.isdir(folder):
        return []
    runs = []
    for fn in os.listdir(folder):
        m = REC_RE.match(fn)
        if m:
            runs.append(int(m.group(1)))
    return sorted(runs)


def bosslog_ok(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except IOError:
        return False
    if SUCCESS not in text:
        return False
    return FATAL not in text[-4000:]


def date_completed(pkg, date):
    runs = date_runs(pkg, date)
    if not runs:
        return False
    folder = os.path.join(pkg.result, date)
    for run in runs:
        if not bosslog_ok(os.path.join(folder, "rec%d.txt.bosslog" % run)):
            return False
    return True


def _due(minutes):
    return (util.now() + datetime.timedelta(minutes=int(minutes))).strftime(util.FMT)


def collect_argv(pkg, dates):
    return runner.command(pkg, "collect", dates)


def handle_trigger(cfg, packages, db, trig, dry_run=False, submit=True):
    date = trig.get("date")
    src = trig.get("package")
    if not date:
        print("  trigger: no date, ignored")
        return []
    include_self = cfg.get("hub.include_self", True)
    delay = cfg.get("scheduler.delay_min") or 120
    out = []
    for pkg in packages:
        if pkg.name == src and not include_self:
            out.append((pkg.name, "self", "left to the running process"))
            continue
        runs = date_runs(pkg, date)
        if not runs:
            out.append((pkg.name, "skip", "no rec<run>.txt for %s" % date))
            continue
        db.add_run_dates(pkg.name, runs, date, "trigger")
        done = date_completed(pkg, date)
        if done:
            due = _due(delay)
            db.add_batch(pkg.name, [date], runs, src, due)
            out.append((pkg.name, "collect-queued", "%s due %s" % (date, due)))
            continue
        if not submit:
            out.append((pkg.name, "submit-skipped", date))
            continue
        argv = runner.command(pkg, "submit", [date], ("--yes",))
        rc, _ = util.run(argv, cwd=pkg.path, env=runner.child_env(),
                         dry_run=dry_run, timeout=1800)
        if rc != 0:
            out.append((pkg.name, "submit-failed", "rc=%d" % rc))
            continue
        due = _due(delay)
        db.add_batch(pkg.name, [date], runs, src, due)
        out.append((pkg.name, "submitted", "%s due %s" % (date, due)))
    return out


def process_trigger_files(cfg, packages, db, dry_run=False):
    results = []
    for trig in trigger_mod.pending(cfg):
        print("trigger: %s %s (%s)" % (trig.get("package"), trig.get("date"), trig.get("_file")))
        for name, state, msg in handle_trigger(cfg, packages, db, trig, dry_run=dry_run):
            print("  %-10s %-16s %s" % (name, state, msg))
            results.append((name, state, msg))
        trigger_mod.consume(cfg, trig)
    return results


def collect_batch(cfg, pkg, batch, db, dry_run=False):
    dates = [d for d in (batch.get("dates") or "").split(",") if d]
    argv = collect_argv(pkg, dates)
    print("collect %s: %s" % (pkg.name, " ".join(argv)))
    rc, out = util.run(argv, cwd=pkg.path, env=runner.child_env(),
                       dry_run=dry_run, timeout=6 * 3600)
    ok = rc == 0
    db.update_batch(batch["id"], status="done" if ok else "failed",
                    attempts=(batch.get("attempts") or 0) + 1,
                    last_error=None if ok else (out or "")[-500:])
    return ok


def run_due(cfg, packages, db, dry_run=False, export=True):
    by_name = dict((p.name, p) for p in packages)
    results = []
    for batch in db.due_batches():
        pkg = by_name.get(batch["package"])
        if not pkg:
            db.update_batch(batch["id"], status="failed", last_error="unknown package")
            continue
        ok = collect_batch(cfg, pkg, batch, db, dry_run=dry_run)
        results.append((pkg.name, batch["dates"], ok))
        if ok and export:
            from . import exporter
            datasets = [d for d in (batch.get("dates") or "").split(",") if d]
            runs = [int(x) for x in (batch.get("runs") or "").split(",") if x]
            if runs:
                info, err = exporter.export_package(pkg, cfg, min(runs), max(runs), db=db, quiet=True)
                if err:
                    print("  export %s failed: %s" % (pkg.name, err))
                else:
                    print("  export %s: %s runs -> %s" % (pkg.name, info.get("runs"), info.get("outdir")))
    return results
