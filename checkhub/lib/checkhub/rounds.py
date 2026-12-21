"""Bounded, resumable production for merged RAW date trees."""
import fcntl
import re
import time
import subprocess
from argparse import Namespace
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from . import history, util


def register(sub):
    p = sub.add_parser("rounds", help="merged All RAW, one job per date/run and package")
    p.add_argument("action", choices=["plan", "pilot", "run", "status"])
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--roots", type=Path, nargs="+")
    p.add_argument("--index-only", action="store_true", help="stat each run immediately before submission")
    p.add_argument("--max-active", type=int, default=40)
    p.add_argument("--yes", action="store_true")


def prepare(cfg, base, roots, index_only=False):
    plans = {}
    for root in roots:
        root = root.resolve()
        if not re.fullmatch("round[0-9]+", root.name):
            raise ValueError(root)
        dates = sorted(d.name for d in root.iterdir() if d.is_dir() and re.fullmatch("[0-9]{6}", d.name))
        for pkg in ("noise", "oldcal"):
            key = root.name + "/" + pkg
            if key in plans:
                raise ValueError("duplicate round")
            args = Namespace(pkg=pkg, dates=dates, runs=None, file=None, merged_root=root, index_only=index_only)
            plan = history.make_plan(cfg, args)
            if not plan["jobs"]:
                raise ValueError("no jobs for " + key)
            # Use the smallest complete run for validation. Keep the remainder chronological.
            if index_only:
                candidates = sorted(plan["jobs"], key=lambda j: len(j["inputs"]))[:64]
                first = min(candidates, key=lambda j: sum(Path(f[0]).stat().st_size for f in j["inputs"]))
            else:
                first = min(plan["jobs"], key=lambda j: sum(f[1] for f in j["inputs"]))
            plan["jobs"].remove(first)
            plan["jobs"].insert(0, first)
            plan["root"] = str(root)
            plans[key] = plan
            print(key, len(dates), "dates", len(plan["jobs"]), "runs",
                  sum(len(j["inputs"]) for j in plan["jobs"]), "files",
                  "empty", plan["empty_dates"], "pilot", first["date"], first["run"])
    util.write_json(base / "plans.json", plans)


def state_path(base, key, job):
    return base / key / job["date"] / str(job["run"]) / "state.json"


def read_records(base, plans):
    records = {}
    for path in base.glob("round*/*/*/*/state.json"):
        rnd, pkg, date, run, _ = path.relative_to(base).parts
        key = rnd + "/" + pkg
        if key in plans:
            records[key, int(run)] = history.load(path)
    return records


def summary(base, plans, records):
    totals = {}
    for key, plan in plans.items():
        counts = Counter(records.get((key, j["run"]), {}).get("status", "planned")
                         for j in plan["jobs"])
        print(util.iso(), key, dict(counts), flush=True)
        totals[key] = counts
    util.write_json(base / "summary.json", totals, indent=2)


def check_result(plan, job, rec):
    """Record the two observed geometry diagnostics separately from other failures."""
    work = Path(rec["work"])
    log = work / ("rec%d.txt.bosslog" % job["run"])
    if not log.exists():
        return
    if plan["package"] != "oldcal":
        history.verify(plan, job, rec, "python3")
        return
    with log.open("rb") as fh:
        fh.seek(max(0, log.stat().st_size - 200000))
        tail = fh.read().decode(errors="replace")
    if "Application Manager Terminated successfully" not in tail:
        return
    if "FATAL" not in tail:
        history.verify(plan, job, rec, "python3")
        return
    if util.sha256(work / ("rec%d.txt" % job["run"])) != rec["script_sha256"]:
        raise ValueError("script changed")
    diagnostics = []
    with log.open(errors="replace") as fh:
        for line in fh:
            if "FATAL" not in line:
                continue
            clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
            if not re.fullmatch(r"TGeoPgon::Compute\.\.\.\s+FATAL Shape solidBSCPhi[01] at index [78]: Not allowed first two or last two sections at same Z", clean):
                rec.update(status="failed", error=clean[:500])
                return
            diagnostics.append(clean)
    hist = work / ("hist%d.root" % job["run"])
    if not all(marker in tail for marker in ("Application Manager Finalized successfully",
                                              "MdcPerfDataAlg End.", str(hist) + " was written")):
        rec.update(status="failed", error="incomplete oldcal output")
        return
    rec.update(status="finished", geometry_diagnostics=diagnostics)
    if not hist.is_file():
        return
    with (work / "verify.log").open("w") as out:
        proc = subprocess.run(["python3", "-c", CHECK_OLDCAL, str(hist), "common", "TesAll", "HResAllAve"],
                              env=history.runner.child_env(), stdout=out, stderr=subprocess.STDOUT, timeout=120)
    if proc.returncode == 42:
        rec["status"] = "failed"
    elif proc.returncode == 0:
        result = history.load(work / "entries.json")
        rec.update(status="geometry_review", entries=result,
                   empty_histograms=[k for k, n in result.items() if not n])


CHECK_OLDCAL = history.CHECK_ROOT.replace("f.Close()", """
import json, os
with open(os.path.join(os.path.dirname(sys.argv[1]), 'entries.json'), 'w') as out:
    json.dump({k: int(folder.FindObjectAny(k).GetEntries()) for k in sys.argv[3:]}, out)
f.Close()
""")


def tick(base, plans, records, limit, pilot):
    active = 0
    blocked = set()
    for (key, run), rec in list(records.items()):
        if rec["status"] in ("submitted", "review", "finished"):
            job = {"run": run}
            before = rec["status"]
            check_result(plans[key], job, rec)
            if before != rec["status"]:
                util.write_json(Path(rec["work"]).parent / "state.json", rec)
            if rec["status"] in ("submitted", "review", "finished"):
                active += 1
        if rec["status"] == "review":
            blocked.add(key)
    queues = []
    for key, plan in plans.items():
        first = records.get((key, plan["jobs"][0]["run"]))
        if key in blocked or (first and (pilot or first["status"] not in ("verified", "geometry_review"))):
            continue
        if sum(r["status"] == "failed" for (k, _), r in records.items() if k == key) >= 5:
            continue
        pending = [j for j in plan["jobs"] if (key, j["run"]) not in records]
        queues.append([(key, j) for j in (pending if first else pending[:1])])
    slots = min(12, limit - active)
    for group in zip_longest(*queues):
        for item in group:
            if not item or item[0] in blocked or slots <= 0:
                continue
            key, job = item
            path = state_path(base, key, job)
            if path.exists():
                raise RuntimeError("unexpected state " + str(path))
            checked = []
            for name, size, stamp in job["inputs"]:
                stat = Path(name).stat()
                if not stat.st_size or (size is not None and (stat.st_size, stat.st_mtime_ns) != (size, stamp)):
                    raise ValueError("RAW changed: " + name)
                checked.append([name, stat.st_size, stat.st_mtime_ns])
            rec = records[key, job["run"]] = {"date": job["date"], "run": job["run"], "inputs": checked}
            history.submit(plans[key], job, path.parent.parent, rec, lambda: util.write_json(path, rec))
            print(util.iso(), key, job["date"], job["run"], rec["status"], rec["job_id"], flush=True)
            slots -= 1
            if rec["status"] != "submitted":
                blocked.add(key)
    summary(base, plans, records)
    return active > 0 or any(queues)


def main(cfg, args):
    base = args.output.resolve()
    base.mkdir(parents=True, exist_ok=True)
    manifest = base / "plans.json"
    if args.action == "status":
        plans = history.load(manifest)
        summary(base, plans, read_records(base, plans))
        return 0
    with (base / "controller.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "plan":
            if manifest.exists() or not args.roots:
                raise SystemExit("provide --roots and a new output location")
            prepare(cfg, base, args.roots, args.index_only)
            return 0
        if not args.yes or args.max_active < 1:
            raise SystemExit("requires --yes and positive --max-active")
        plans = history.load(manifest)
        records = read_records(base, plans)
        while not (base / "PAUSE").exists():
            for plan in plans.values():
                if history.fingerprint(plan["snapshots"]) != plan["snapshots"]:
                    raise SystemExit("configuration changed")
            if not tick(base, plans, records, args.max_active, args.action == "pilot"):
                break
            if args.action == "pilot":
                break
            time.sleep(60)
    return 0
