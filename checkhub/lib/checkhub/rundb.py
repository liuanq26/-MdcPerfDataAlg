# -*- coding: utf-8 -*-
"""SQLite store: run<->date map and the batch queue."""
from __future__ import print_function

import os
import re
import sqlite3

from . import util

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_dates (
    package TEXT NOT NULL,
    run     INTEGER NOT NULL,
    date    TEXT NOT NULL,
    source  TEXT,
    created TEXT,
    PRIMARY KEY (package, run)
);
CREATE TABLE IF NOT EXISTS batches (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    package   TEXT NOT NULL,
    dates     TEXT NOT NULL,
    runs      TEXT,
    trigger_pkg TEXT,
    created   TEXT,
    due_at    TEXT,
    attempts  INTEGER DEFAULT 0,
    status    TEXT DEFAULT 'pending',
    last_error TEXT,
    updated   TEXT
);
CREATE TABLE IF NOT EXISTS triggers (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    package TEXT,
    date    TEXT,
    args    TEXT,
    created TEXT,
    state   TEXT
);
CREATE INDEX IF NOT EXISTS batches_due ON batches(status, due_at);
"""

DATE_DIR_RE = re.compile(r"^\d{6}$")
REC_RE = re.compile(r"^rec(\d+)\.txt$")


class RunDB(object):
    REQUIRED = {
        "run_dates": set(["package", "run", "date", "source", "created"]),
        "batches": set(["id", "package", "dates", "runs", "trigger_pkg", "created",
                        "due_at", "attempts", "status", "last_error", "updated"]),
    }

    def __init__(self, path):
        self.path = path
        util.mkdirs(os.path.dirname(path))
        self.conn = self._open()
        if not self._compatible():
            # an older/experimental schema: keep a copy and start clean
            self.conn.close()
            backup = "%s.bak-%s" % (path, util.now().strftime("%Y%m%d%H%M%S"))
            os.replace(path, backup)
            for suffix in ("-wal", "-shm"):
                try:
                    os.replace(path + suffix, backup + suffix)
                except OSError:
                    pass
            print("rundb: incompatible schema, moved old db to %s" % backup)
            self.conn = self._open()

    def _open(self):
        conn = sqlite3.connect(self.path, timeout=60)
        conn.row_factory = sqlite3.Row
        for pragma in ("PRAGMA journal_mode=WAL", "PRAGMA synchronous=NORMAL",
                       "PRAGMA busy_timeout=60000"):
            try:
                conn.execute(pragma)
            except sqlite3.Error:
                pass
        for stmt in SCHEMA.split(";"):
            stmt = stmt.strip()
            if not stmt:
                continue
            try:
                conn.execute(stmt)
            except sqlite3.Error:
                # an incompatible legacy table: _compatible() will move it away
                pass
        conn.commit()
        return conn

    def _compatible(self):
        for table, wanted in self.REQUIRED.items():
            have = set(r[1] for r in self.conn.execute("PRAGMA table_info(%s)" % table))
            if have != wanted:
                return False
        return True

    def close(self):
        self.conn.close()

    # -- run -> date -----------------------------------------------------
    def add_run_date(self, package, run, date, source="scan"):
        self.conn.execute(
            "INSERT OR REPLACE INTO run_dates(package, run, date, source, created)"
            " VALUES (?,?,?,?,?)", (package, int(run), str(date), source, util.iso()))
        self.conn.commit()

    def add_run_dates(self, package, runs, date, source="trigger"):
        """One transaction for a whole date's runs (scratchfs is slow at fsync)."""
        if not runs:
            return 0
        now = util.iso()
        rows = [(package, int(r), str(date), source, now) for r in runs]
        self.conn.executemany(
            "INSERT OR REPLACE INTO run_dates(package, run, date, source, created)"
            " VALUES (?,?,?,?,?)", rows)
        self.conn.commit()
        return len(rows)

    def run_dates(self, package):
        rows = self.conn.execute(
            "SELECT run, date FROM run_dates WHERE package=? ORDER BY run", (package,)).fetchall()
        return dict((int(r["run"]), str(r["date"])) for r in rows)

    def scan_result_dates(self, package, result_dir):
        """Fill run<->date from <result>/<YYMMDD>/rec<run>.txt files."""
        added = 0
        try:
            names = sorted(os.listdir(result_dir))
        except OSError:
            return 0
        for name in names:
            if not DATE_DIR_RE.match(name):
                continue
            folder = os.path.join(result_dir, name)
            if not os.path.isdir(folder):
                continue
            for fn in os.listdir(folder):
                m = REC_RE.match(fn)
                if m:
                    self.add_run_date(package, int(m.group(1)), name, "result-dir")
                    added += 1
        return added

    def dates_in_range(self, package, lo, hi):
        rows = self.conn.execute(
            "SELECT run, date FROM run_dates WHERE package=? AND run BETWEEN ? AND ? ORDER BY run",
            (package, int(lo), int(hi))).fetchall()
        return dict((int(r["run"]), str(r["date"])) for r in rows)

    # -- batches ---------------------------------------------------------
    def add_batch(self, package, dates, runs=None, trigger_pkg=None, due_at=None):
        cur = self.conn.execute(
            "INSERT INTO batches(package, dates, runs, trigger_pkg, created, due_at, status, updated)"
            " VALUES (?,?,?,?,?,?,'pending',?)",
            (package, ",".join(dates), ",".join(str(r) for r in (runs or [])),
             trigger_pkg, util.iso(), due_at or util.iso(), util.iso()))
        self.conn.commit()
        return cur.lastrowid

    def due_batches(self, now_iso=None):
        now_iso = now_iso or util.iso()
        rows = self.conn.execute(
            "SELECT * FROM batches WHERE status='pending' AND due_at<=? ORDER BY due_at",
            (now_iso,)).fetchall()
        return [dict(r) for r in rows]

    def update_batch(self, batch_id, **fields):
        if not fields:
            return
        fields["updated"] = util.iso()
        cols = ", ".join("%s=?" % k for k in fields)
        self.conn.execute("UPDATE batches SET %s WHERE id=?" % cols,
                          list(fields.values()) + [batch_id])
        self.conn.commit()

    def pending_batches(self, package=None):
        sql = "SELECT * FROM batches WHERE status IN ('pending','running')"
        args = []
        if package:
            sql += " AND package=?"
            args.append(package)
        sql += " ORDER BY due_at"
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    # -- triggers --------------------------------------------------------
    def add_trigger(self, package, date, args, state="new"):
        cur = self.conn.execute(
            "INSERT INTO triggers(package, date, args, created, state) VALUES (?,?,?,?,?)",
            (package, date, " ".join(args), util.iso(), state))
        self.conn.commit()
        return cur.lastrowid

    def recent_trigger(self, package, date, since_iso):
        row = self.conn.execute(
            "SELECT * FROM triggers WHERE package=? AND date=? AND created>=? ORDER BY id DESC LIMIT 1",
            (package, date, since_iso)).fetchone()
        return dict(row) if row else None

    def stats(self):
        out = {}
        try:
            out["runs"] = self.conn.execute("SELECT COUNT(*) c FROM run_dates").fetchone()["c"]
            out["batches"] = self.conn.execute(
                "SELECT status, COUNT(*) c FROM batches GROUP BY status").fetchall()
        except sqlite3.Error:                      # pragma: no cover
            pass
        return out
