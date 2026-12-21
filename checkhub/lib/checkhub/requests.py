"""Persistent, explicit-date requests. Created requests run directly (no manual approval).

Separate tables preserve the legacy scheduler database and its schema checks.
Interrupted side-effecting stages are never automatically replayed.
"""
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import uuid
import fnmatch

from . import config, discover, exporter, params, runner, scheduler, util


class Store:
    def __init__(self, cfg):
        self.cfg = cfg
        util.mkdirs(cfg.state)
        self.db = sqlite3.connect(os.path.join(cfg.state, "requests.db"), timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
            plan TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, request_id TEXT NOT NULL, date TEXT NOT NULL,
            status TEXT NOT NULL, updated TEXT NOT NULL, detail TEXT NOT NULL);
        """)
        self.db.commit()

    def close(self):
        self.db.close()

    def get(self, request_id):
        row = self.db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise KeyError(request_id)
        out = dict(row)
        out["payload"] = json.loads(out["payload"])
        out["plan"] = json.loads(out["plan"])
        tasks = []
        for task in self.db.execute("SELECT * FROM tasks WHERE request_id=? ORDER BY date", (request_id,)):
            item = dict(task)
            item["detail"] = json.loads(item["detail"])
            tasks.append(item)
        out["tasks"] = tasks
        states = [t["status"] for t in tasks]
        if out["status"] != "awaiting_approval":
            terminal = {"success", "failed", "needs_review"}
            if all(s == "success" for s in states):
                out["status"] = "success"
            elif all(s in terminal for s in states):
                out["status"] = "partial_success" if "success" in states else "failed"
            elif any(s not in ("queued",) for s in states):
                out["status"] = "running"
        return out

    def update(self, task_id, status, detail):
        self.db.execute("UPDATE tasks SET status=?,updated=?,detail=? WHERE id=?",
                        (status, util.iso(), json.dumps(detail), task_id))
        self.db.commit()


def package(cfg, name):
    packages, errors = discover.discover(cfg)
    for pkg in packages:
        if pkg.name == name:
            return pkg
    raise ValueError("unknown package: %s" % name)


def expand_dates(items):
    """YYMMDD dates and inclusive spans. Never fill gaps between separate dates."""
    if not isinstance(items, list) or not 1 <= len(items) <= 366:
        raise ValueError("expected 1..366 dates or date ranges")
    dates = set()
    for item in items:
        if not isinstance(item, str) or not re.fullmatch(r"[0-9]{6}(-[0-9]{6})?", item):
            raise ValueError("use YYMMDD or YYMMDD-YYMMDD")
        ends = [datetime.datetime.strptime("20" + x, "%Y%m%d").date() for x in item.split("-")]
        span = (ends[-1] - ends[0]).days
        if not 0 <= span < 366:
            raise ValueError("date range must be ascending and at most 366 days")
        dates.update((ends[0] + datetime.timedelta(days=i)).strftime("%y%m%d")
                     for i in range(span + 1))
        if len(dates) > 366:
            raise ValueError("at most 366 distinct dates per batch")
    return sorted(dates)


def validate(body):
    if not isinstance(body, dict) or set(body) - {"package", "dates", "params"}:
        raise ValueError("expected package, dates and optional params only")
    if not isinstance(body.get("package"), str):
        raise ValueError("package must be a string")
    dates = expand_dates(body.get("dates"))
    values = body.get("params", {})
    if not isinstance(values, dict) or set(values) - set(params.GLOBALS):
        raise ValueError("unsupported parameter")
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("parameters must be finite numbers")
        if value < 0 or (key in ("m", "min_runs") and (value < 1 or int(value) != value)):
            raise ValueError("invalid parameter: %s" % key)
    return {"package": body["package"], "dates": dates, "params": values}


def plan(cfg, body, skipped=None):
    body = validate(body)
    pkg = package(cfg, body["package"])
    pcfg = config.yaml_load(pkg.config_file)
    raw_pattern = pcfg.get("data", {}).get("raw_dir") or cfg.get("data.raw_dir")
    run_re = re.compile(pcfg.get("data", {}).get("run_regex") or cfg.get("data.run_regex"))
    batch = pcfg.get("batch", {})
    snapshots = {}
    for path in (pkg.readme, pkg.config_file, pkg.params_file, pkg.submit, pkg.check):
        snapshots[path] = util.sha256(path)
        if os.path.isfile(path + ".real"):
            snapshots[path + ".real"] = util.sha256(path + ".real")
    dates = []
    for date in body["dates"]:
        raw = raw_pattern.format(date=date)
        if not os.path.isdir(raw):
            if skipped is None:
                raise ValueError("raw data directory missing: %s" % raw)
            skipped[date] = "RAW 目录缺失"
            continue
        inputs = []
        for name in sorted(os.listdir(raw)):
            path = os.path.join(raw, name)
            if (fnmatch.fnmatch(name, pcfg.get("data", {}).get("file_glob", "*"))
                    and os.path.isfile(path) and run_re.search(name)):
                stat = os.stat(path)
                inputs.append({"path": path, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns})
        runs = sorted({int(run_re.search(os.path.basename(f["path"])).group(1)) for f in inputs})
        if not runs:
            if skipped is None:
                raise ValueError("no input runs for %s" % date)
            skipped[date] = "无匹配 RAW 文件"
            continue
        if skipped is not None:
            if scheduler.date_runs(pkg, date):
                skipped[date] = "已有作业脚本"
                continue
            if any(os.path.exists(os.path.join(pkg.hist_dir, "hist%d.root" % r)) for r in runs):
                skipped[date] = "已有 ROOT 输出"
                continue
        dates.append({"date": date, "runs": runs, "raw_dir": raw, "inputs": inputs,
                      "command": runner.command(pkg, "submit", [date]),
                      "cwd": pkg.path, "result_dir": os.path.join(pkg.result, date)})
    return {"package": pkg.name, "dates": dates, "jobs": sum(len(d["runs"]) for d in dates),
            "backend": batch.get("submit_cmd", "boss.condor"),
            "group": batch.get("group") or "physics (boss.condor default)",
            "extra_args": batch.get("extra_args", []), "snapshots": snapshots,
            "approval_required": False,
            "note": "auto-approved on create; daemon submits under its BOSS environment."}


def date_batch(cfg, body, submit=False):
    body = validate(body)
    skipped = {}
    proposed = plan(cfg, body, skipped)
    store = Store(cfg) if submit else None
    db = None
    try:
        if store:
            db = store.db
            db.execute("BEGIN IMMEDIATE")
        elif os.path.isfile(os.path.join(cfg.state, "requests.db")):
            from pathlib import Path
            db = sqlite3.connect((Path(cfg.state) / "requests.db").resolve().as_uri() + "?mode=ro", uri=True)
        if db:
            rows = db.execute("""
                SELECT DISTINCT r.payload, t.date FROM requests r
                JOIN tasks t ON r.id=t.request_id
                WHERE t.status NOT IN ('failed','success')
            """)
            for payload, date in rows:
                if date in body["dates"] and json.loads(payload)["package"] == body["package"]:
                    skipped[date] = "已在队列中或待核查"
        dates = [d for d in proposed["dates"] if d["date"] not in skipped]
        proposed["dates"] = dates
        proposed["jobs"] = sum(len(d["runs"]) for d in dates)
        body["dates"] = [d["date"] for d in dates]
        result = {"plan": proposed, "skipped": skipped, "id": None}
        if submit and dates:
            result["id"] = _enqueue(store, body, proposed)["id"]
        return result
    finally:
        if db:
            db.close()


def create(cfg, body):
    body = validate(body)
    proposed = plan(cfg, body)
    store = Store(cfg)
    try:
        store.db.execute("BEGIN IMMEDIATE")
        return _enqueue(store, body, proposed)
    finally:
        store.close()


def _enqueue(store, body, proposed):
    fingerprint = hashlib.sha256(json.dumps([body, proposed], sort_keys=True).encode()).hexdigest()
    row = store.db.execute("SELECT id FROM requests WHERE fingerprint=? AND status IN "
                           "('awaiting_approval','approved')", (fingerprint,)).fetchone()
    if row:
        existing = store.get(row["id"])
        if existing["status"] not in ("success", "failed", "partial_success"):
            return existing
    request_id = uuid.uuid4().hex
    store.db.execute("INSERT INTO requests VALUES (?,?,?,?,?,?)",
                     (request_id, fingerprint, json.dumps(body), json.dumps(proposed),
                      "approved", util.iso()))
    for date in body["dates"]:
        store.db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?)",
                         (uuid.uuid4().hex, request_id, date, "queued", util.iso(), "{}"))
    store.db.commit()
    return store.get(request_id)


def cleanup(cfg, retention_days=None):
    """Delete requests older than `retention_days` (default: requests.retention_days).

    Preserve queued, active and unresolved tasks regardless of age.
    """
    if retention_days is None:
        retention_days = int(cfg.get("requests.retention_days", 1) or 0)
    if retention_days <= 0:
        return []
    cutoff = util.now() - datetime.timedelta(days=retention_days)
    store = Store(cfg)
    deleted = []
    try:
        rows = store.db.execute("SELECT id, created FROM requests ORDER BY created").fetchall()
        for row in rows:
            try:
                if util.parse_iso(row["created"]) > cutoff:
                    continue
            except (TypeError, ValueError):
                continue
            request = store.get(row["id"])
            if any(t["status"] not in ("success", "failed") for t in request["tasks"]):
                continue
            _delete_request(cfg, store, row["id"])
            deleted.append(row["id"])
    finally:
        store.close()
    return deleted


def _delete_request(cfg, store, request_id):
    store.db.execute("DELETE FROM tasks WHERE request_id=?", (request_id,))
    store.db.execute("DELETE FROM requests WHERE id=?", (request_id,))
    store.db.commit()
    folder = os.path.join(cfg.state, "requests", request_id)
    if os.path.isdir(folder):
        shutil.rmtree(folder, ignore_errors=True)


def execute_tick(cfg):
    """Called only under the daemon's exclusive lock. No submission retries."""
    removed = cleanup(cfg)
    if removed:
        print("checkhub: cleaned up %d old request(s)" % len(removed))
    store = Store(cfg)
    try:
        rows = store.db.execute("SELECT id FROM requests WHERE status='approved' ORDER BY created").fetchall()
        busy_packages = set()
        for row in rows:
            request = store.get(row["id"])
            pkg = package(cfg, request["payload"]["package"])
            if pkg.name in busy_packages:
                continue
            if any(t["status"] == "needs_review" for t in request["tasks"]):
                busy_packages.add(pkg.name)
                continue
            for task in request["tasks"]:
                state, detail = task["status"], task["detail"]
                if state in ("success", "failed", "needs_review"):
                    continue
                if state in ("submitting", "checking", "exporting"):
                    original = detail.get("parameter_original")
                    applied = detail.get("parameter_applied_sha256")
                    if original and applied and os.path.isfile(original):
                        if util.sha256(pkg.params_file) == applied:
                            shutil.copy2(original, pkg.params_file)
                            detail["parameter_recovered"] = util.iso()
                    detail["error"] = "Interrupted side effect: inspect logs/outputs before any retry"
                    store.update(task["id"], "needs_review", detail)
                    break
                try:
                    process_task(cfg, store, request, pkg, task)
                except Exception as exc:
                    detail = store.get(request["id"])
                    current = next(t for t in detail["tasks"] if t["id"] == task["id"])
                    data = current["detail"]
                    data["error"] = str(exc)
                    status = "needs_review" if current["status"] in ("submitting", "checking", "exporting") else "failed"
                    store.update(task["id"], status, data)
                # One date per package at a time; do not block the HTTP server.
                busy_packages.add(pkg.name)
                break
    finally:
        store.close()


def process_task(cfg, store, request, pkg, task):
    from . import rundb
    date, detail = task["date"], task["detail"]
    target = next(d for d in request["plan"]["dates"] if d["date"] == date)
    runs = target["runs"]
    folder = os.path.join(cfg.state, "requests", request["id"], date)
    util.mkdirs(folder)
    detail["provenance"] = os.path.join(folder, "datachain.json")
    if task["status"] == "queued":
        expected = dict(request["plan"], dates=[target], jobs=len(runs))
        if plan(cfg, dict(request["payload"], dates=[date])) != expected:
            raise ValueError("approved plan changed; submission blocked")
        # Never invoke noise's smart resubmit branch, which can delete date folders.
        if scheduler.date_runs(pkg, date):
            raise ValueError("existing date jobs found; review/reuse explicitly instead of resubmitting")
        if any(os.path.exists(os.path.join(pkg.hist_dir, "hist%d.root" % r)) for r in runs):
            raise ValueError("existing ROOT output; refusing to overwrite")
        detail.update({"runs": runs, "submit_command": target["command"],
                       "submit_log": os.path.join(folder, "submit.log"), "started": util.iso()})
        store.update(task["id"], "submitting", detail)
        rc, out = util.run(target["command"], cwd=pkg.path, env=runner.child_env(), timeout=1800, quiet=True)
        with open(detail["submit_log"], "w") as fh:
            fh.write(out)
        if rc:
            raise RuntimeError("submission rc=%s; inspect submit.log, do not retry blindly" % rc)
        # Preserve the actual BOSS/hep_sub receipts, not a guessed job ID.
        receipts = {}
        for run in runs:
            receipt = os.path.join(pkg.result, date, "rec%d.submit.log" % run)
            if os.path.isfile(receipt):
                receipts[str(run)] = {"path": receipt, "sha256": util.sha256(receipt)}
        detail["submission_receipts"] = receipts
        if scheduler.date_runs(pkg, date) != runs:
            raise RuntimeError("generated run set differs from approved input set")
        detail["submitted_at"] = util.iso()
        store.update(task["id"], "waiting", detail)
        util.write_json(detail["provenance"], detail, indent=2)
        return
    if task["status"] != "waiting":
        return
    if not scheduler.date_completed(pkg, date):
        started = util.parse_iso(detail["submitted_at"])
        if (util.now() - started).total_seconds() > float(cfg.get("scheduler.max_wait_hours", 6)) * 3600:
            raise RuntimeError("BOSS completion timeout; jobs are NOT cancelled or resubmitted")
        return
    values = request["payload"]["params"]
    backup = None
    db = None
    # Keep an exact copy for restoration, even if the process is interrupted.
    original = os.path.join(folder, "Parameter.original.txt")
    shutil.copy2(pkg.params_file, original)
    detail["parameter_original"] = original
    detail["params"] = values
    store.update(task["id"], "checking", detail)
    try:
        if values:
            backup, missing = params.write_package_params(pkg.params_file, **values)
            if missing:
                raise ValueError("Parameter.txt missing keys: %s" % missing)
        detail["parameter_applied_sha256"] = util.sha256(pkg.params_file)
        store.update(task["id"], "checking", detail)
        util.write_json(os.path.join(folder, "params.actual.json"), params.parse_file(pkg.params_file), indent=2)
        argv = runner.command(pkg, "collect", [date])
        detail["check_command"] = argv
        rc, out = util.run(argv, cwd=pkg.path, env=runner.child_env(), timeout=6*3600, quiet=True)
        with open(os.path.join(folder, "check.log"), "w") as fh:
            fh.write(out)
        if rc:
            raise RuntimeError("check failed rc=%s" % rc)
        for run in runs:
            path = os.path.join(pkg.hist_dir, "hist%d.root" % run)
            if not os.path.isfile(path) or not os.path.getsize(path):
                raise RuntimeError("missing/empty ROOT output: %s" % path)
        store.update(task["id"], "exporting", detail)
        db = rundb.RunDB(os.path.join(cfg.state, "hub.db"))
        db.add_run_dates(pkg.name, runs, date, "api-request")
        overrides = {"m": values.get("m"), "n": values.get("n"),
                     "minruns": values.get("min_runs"), "band": values.get("min_rel_band")}
        overrides = {k: v for k, v in overrides.items() if v is not None}
        output = os.path.join(folder, "dataset")
        info, error = exporter.export_package(pkg, cfg, min(runs), max(runs), outdir=output,
                                               db=db, params=overrides, quiet=True)
        if error:
            raise RuntimeError(error)
        if not info.get("analyzed"):
            raise RuntimeError("v2 analysis failed: %s" % info.get("notes"))
        required = ["manifest.json", "params.json", "results.json", "plots.json"]
        required += ["%d.json" % r for r in runs]
        for name in required:
            if not os.path.isfile(os.path.join(output, name)):
                raise RuntimeError("export missing %s" % name)
        detail["dataset"] = output
        detail["artifacts"] = {name: util.sha256(os.path.join(output, name)) for name in required}
        detail["finished"] = util.iso()
        util.write_json(detail["provenance"], detail, indent=2)
        store.update(task["id"], "success", detail)
    finally:
        if backup:
            params.restore_package_params(pkg.params_file, backup)
        else:
            shutil.copy2(original, pkg.params_file)
        if db:
            db.close()
