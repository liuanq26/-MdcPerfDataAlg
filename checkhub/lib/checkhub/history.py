"""Isolated historical BOSS runs. The existing date daemon never sees this store."""
import datetime
import fcntl
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from . import config, requests, runner, util


def register(sub):
    p = sub.add_parser("history", help="按 Run 批量生产独立 ROOT 样本")
    actions = p.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("plan")
    plan.add_argument("--pkg", required=True, choices=["noise", "oldcal"])
    plan.add_argument("--dates", nargs="+", help="YYMMDD 或 YYMMDD-YYMMDD")
    plan.add_argument("--runs", nargs="+", help="Run 或闭区间，可用逗号分开")
    plan.add_argument("--file", type=Path, help="Run 清单，支持 # 注释")
    for name in ("submit", "status", "verify", "retry"):
        cmd = actions.add_parser(name)
        cmd.add_argument("id")
        if name in ("submit", "retry"):
            cmd.add_argument("--limit", type=int, default=10)
            cmd.add_argument("--max-active", type=int, default=50)
            cmd.add_argument("--yes", action="store_true", required=True)
        if name == "verify":
            cmd.add_argument("--python", default="python3", help="PyROOT interpreter")


def selections(items, dates=False):
    result = set()
    for token in re.split(r"[,\s]+", " ".join(items).strip()):
        if not token:
            continue
        if not re.fullmatch(r"[0-9]+(-[0-9]+)?", token):
            raise ValueError("bad selection: " + token)
        ends = token.split("-")
        if dates:
            requests.validate(dict(package="history", dates=ends))
            a, b = [datetime.datetime.strptime(s, "%y%m%d") for s in (ends[0], ends[-1])]
            if b < a:
                raise ValueError(token)
            result.update((a + datetime.timedelta(days=i)).strftime("%y%m%d")
                          for i in range((b-a).days + 1))
        else:
            a, b = int(ends[0]), int(ends[-1])
            if a < 1 or b < a or b-a >= 100000:
                raise ValueError(token)
            result.update(range(a, b+1))
        if len(result) > 100000:
            raise ValueError("selection too large")
    return result


def fingerprint(files):
    return {str(f): util.sha256(f) for f in files}


def scan(data, date, index_only=False):
    folder = Path(data["raw_dir"].format(date=date)).absolute()
    pattern = re.compile(data["run_regex"])
    found = defaultdict(list)
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob(data["file_glob"])):
        match = pattern.search(path.name)
        if match and index_only:
            found[int(match.group(1))].append([str(path), None, None])
        elif match and path.is_file():
            stat = path.stat()
            found[int(match.group(1))].append([str(path), stat.st_size, stat.st_mtime_ns])
    return found


def make_plan(cfg, args):
    pkg = requests.package(cfg, args.pkg)
    settings = config.yaml_load(pkg.config_file)
    data, batch = settings["data"], settings["batch"]
    if getattr(args, "merged_root", None):
        data = dict(raw_dir=str(args.merged_root / "{date}"), file_glob="run_*_All_*.raw",
                    run_regex=r"^run_([0-9]+)_All_.*[.]raw$")
    items = list(args.runs or [])
    if args.file:
        items.extend(line.split("#")[0] for line in args.file.read_text().splitlines())
    wanted = selections(items)
    dates = selections(args.dates or [], True)
    if not wanted and (args.file or args.runs or not dates):
        raise ValueError("specify nonempty runs or dates")
    if not dates:
        base = Path(data["raw_dir"].split("{date}")[0])
        dates = {p.name for p in base.iterdir() if re.fullmatch(r"\d{6}", p.name) and p.is_dir()}
    tasks, empty = {}, []
    for date in sorted(dates):
        found = scan(data, date, getattr(args, "index_only", False))
        if not found:
            empty.append(date)
        for run, inputs in found.items():
            if wanted and run not in wanted:
                continue
            if run in tasks:
                raise ValueError("multiple dates for run %s, narrow --dates" % run)
            if any(size == 0 for _, size, _ in inputs):
                raise ValueError("empty input for run %s" % run)
            tasks[run] = dict(run=run, date=date, inputs=inputs)
    templates = Path(pkg.path) / "templates"
    files = [templates / "rec.txt.j2", pkg.config_file, pkg.params_file, Path(__file__)]
    if pkg.name == "oldcal":
        files.append(templates / "Config4Revise.json")
    cmd = batch["submit_cmd"].split()
    if batch.get("group"):
        cmd.extend(["-g", str(batch["group"])])
    extra = batch.get("extra_args") or []
    if extra:
        if not isinstance(extra, list):
            raise ValueError("batch.extra_args must be a list")
        cmd.extend(map(str, extra))
    return dict(package=pkg.name, template=str(files[0]), snapshots=fingerprint(files),
                jobs=list(tasks.values()), missing=sorted(wanted-set(tasks)), empty_dates=empty,
                command=cmd, timeout=float(batch.get("submit_timeout", 180)))


def plan_id(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:20]


def render(plan, job, directory):
    template = Path(plan["template"])
    run = str(job["run"])
    prefix = "nt" if plan["package"] == "noise" else "xtNtuple"
    tokens = dict(RUNNO=run, DATE=job["date"], GENERATED=util.iso(), JOBDIR=str(directory),
                  CONFIGJSON=str(template.parent / "Config4Revise.json"),
                  HISTFILE=str(directory / ("hist%s.root" % run)),
                  NTUPLEFILE=str(directory / (prefix + run + ".root")),
                  INPUTS=",\n".join("  " + json.dumps(i[0], ensure_ascii=False) for i in job["inputs"]))
    return re.sub(r"@([A-Z]+)@", lambda m: tokens[m[1]], template.read_text())


def submit(plan, job, folder, record, save):
    attempt = record.get("attempt", 0) + 1
    work = folder / str(job["run"]) / str(attempt)
    work.mkdir(parents=True)
    script = work / ("rec%d.txt" % job["run"])
    script.write_text(render(plan, job, work))
    record["script_sha256"] = util.sha256(script)
    script.chmod(0o755)
    record.update(attempt=attempt, status="review", work=str(work), started=util.iso(), job_id=None)
    save()
    with (work / "submit.log").open("w") as log:
        try:
            proc = subprocess.run(plan["command"] + [script.name], cwd=str(work),
                                  env=runner.child_env(), stdout=log, stderr=subprocess.STDOUT,
                                  timeout=plan["timeout"])
        except (FileNotFoundError, PermissionError) as exc:
            log.write(str(exc))
            record["status"] = "failed"
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.write(str(exc))
        else:
            log.flush()
            text = (work / "submit.log").read_text(errors="replace")
            match = re.search(r"(?i)\b(?:cluster|job(?:\s+id)?)\s*[:=#]?\s*(\d+(?:\.\d+)?)\b|^\s*(\d+)\s*$", text, re.M)
            if proc.returncode == 0 and match:
                record.update(status="submitted", job_id=match[1] or match[2])
    save()


CHECK_ROOT = """
import sys, ROOT
f = ROOT.TFile.Open(sys.argv[1])
if not f or f.IsZombie() or f.TestBit(ROOT.TFile.kRecovered):
    sys.exit(42)
folder = f.Get(sys.argv[2])
if not folder or not all(folder.FindObjectAny(k) for k in sys.argv[3:]):
    sys.exit(42)
f.Close()
"""


def verify(plan, job, record, python):
    work = Path(record["work"])
    script = work / ("rec%d.txt" % job["run"])
    if util.sha256(script) != record["script_sha256"]:
        raise ValueError("job file changed: %s" % script)
    log = work / ("rec%d.txt.bosslog" % job["run"])
    if not log.is_file():
        return
    with log.open("rb") as fh:
        fh.seek(max(0, log.stat().st_size-200000))
        tail = fh.read().decode(errors="replace")
    terminated = "Application Manager Terminated successfully" in tail
    finalized = "Application Manager Finalized successfully" in tail
    if not terminated and not (plan["package"] == "oldcal" and finalized):
        return
    if "FATAL" in tail or (plan["package"] == "oldcal" and not finalized):
        record["status"] = "failed"
        return
    record["status"] = "finished"
    hist = work / ("hist%d.root" % job["run"])
    keys = ["all", "nhitRawStp"] if plan["package"] == "noise" else ["common", "TesAll", "HResAllAve"]
    if not hist.is_file():
        return
    with (work / "verify.log").open("w") as out:
        proc = subprocess.run([python, "-c", CHECK_ROOT, str(hist)] + keys, env=runner.child_env(),
                              stdout=out, stderr=subprocess.STDOUT, timeout=120)
    if proc.returncode == 0 and hist.is_file():
        record["status"] = "verified"
    elif proc.returncode == 42:
        record["status"] = "failed"


def load(path):
    return json.loads(path.read_text())


def operate(cfg, args, base):
    if args.action == "plan":
        plan = make_plan(cfg, args)
        batch_id = plan_id(plan)
        folder = base / batch_id
        folder.mkdir(exist_ok=True)
        util.write_json(folder / "plan.json", plan, indent=2)
    else:
        batch_id = args.id
        if not re.fullmatch("[0-9a-f]{20}", batch_id):
            raise ValueError("invalid batch ID")
        folder = base / batch_id
        plan = load(folder / "plan.json")
        if plan_id(plan) != batch_id:
            raise ValueError("plan changed")
    sending = args.action in ("submit", "retry")
    slots = 0
    if sending:
        if min(args.limit, args.max_active) < 1:
            raise ValueError("limits must be positive")
        if fingerprint(plan["snapshots"]) != plan["snapshots"]:
            raise ValueError("source/config changed, plan again")
        active = sum(load(p)["status"] in ("submitted", "review")
                     for p in base.glob("*/run-*.json"))
        slots = min(args.limit, max(0, args.max_active-active))
    print("batch", batch_id, plan["package"], "jobs", len(plan["jobs"]), folder)
    print("missing", plan["missing"], "empty dates", plan["empty_dates"])
    counts = Counter()
    scanned = {}
    errors = False
    for job in plan["jobs"]:
        run = job["run"]
        path = folder / ("run-%d.json" % run)
        record = load(path) if path.exists() else {"status": "planned"}
        claim = base / ("%s-%d.owner" % (plan["package"], run))
        owner = claim.read_text() if claim.exists() else None
        if owner is not None and owner != batch_id:
            record = dict(status="skipped", owner=owner)
        elif slots and record["status"] == ("failed" if args.action == "retry" else "planned"):
            date = job["date"]
            if date not in scanned:
                pkg = requests.package(cfg, plan["package"])
                scanned[date] = scan(config.yaml_load(pkg.config_file)["data"], date)
            if scanned[date].get(run) != job["inputs"]:
                raise ValueError("inputs changed for %s, plan again" % run)
            claim.write_text(batch_id)
            submit(plan, job, folder, record, lambda: util.write_json(path, record))
            slots -= 1
            if record["status"] != "submitted":
                errors = True
                slots = 0
        elif args.action == "verify" and record["status"] in ("submitted", "review", "finished"):
            verify(plan, job, record, args.python)
            util.write_json(path, record)
            errors |= record["status"] in ("finished", "failed")
        if args.action == "plan":
            for file, size, _ in job["inputs"]:
                print("  input", file, size)
        print(job["date"], run, len(job["inputs"]), "files", record["status"],
              record.get("job_id") or "-", record.get("owner") or record.get("work") or folder / str(run))
        counts[record["status"]] += 1
    print(dict(counts))
    return int(errors or not plan["jobs"])


def main(cfg, args):
    base = Path(cfg.state) / "history"
    try:
        base.mkdir(parents=True, exist_ok=True)
        with (base / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return operate(cfg, args, base)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc))
