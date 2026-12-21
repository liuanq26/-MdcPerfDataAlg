# -*- coding: utf-8 -*-
"""checkhub command line interface."""
from __future__ import print_function

import argparse
import glob
import os
import re
import sys

from . import __version__
from . import config as config_mod
from . import daemon as daemon_mod
from . import discover, exporter, publisher, runner, shim, trigger, util
from . import params as params_mod
from . import rundb, scheduler


def _db(cfg):
    return rundb.RunDB(os.path.join(cfg.state, "hub.db"))


def _packages(cfg):
    pkgs, errors = discover.discover(cfg)
    for err in errors:
        print("discover: %s" % err, file=sys.stderr)
    if not pkgs:
        raise SystemExit("no checkhub packages found; edit %s" % cfg.path)
    return pkgs


def _pick(pkgs, name):
    for pkg in pkgs:
        if pkg.name == name:
            return pkg
    raise SystemExit("unknown package %r (have: %s)" % (name, ", ".join(p.name for p in pkgs)))


def _runs_from_hist(pkg):
    runs = []
    for path in glob.glob(os.path.join(pkg.hist_dir, "hist*.root")):
        m = re.search(r"hist(\d+)\.root$", os.path.basename(path))
        if m:
            runs.append(int(m.group(1)))
    return sorted(runs)


# ---------------------------------------------------------------------------
def cmd_discover(cfg, args):
    pkgs, errors = discover.discover(cfg)
    for err in errors:
        print("  ! %s" % err)
    print("packages: %d" % len(pkgs))
    for pkg in pkgs:
        pages = ", ".join("%d:%s" % (p["page"], p["key"]) for p in pkg.pages)
        print("  %-8s %-22s %d page(s)  %s" % (pkg.name, pkg.title, len(pkg.pages), pages))
        print("           result %s" % pkg.result)
        print("           submit %s" % (pkg.submit or "-"))
        print("           check  %s" % (pkg.check or "-"))
    return 0 if pkgs and not errors else 1


def cmd_doctor(cfg, args):
    pkgs, errors = discover.discover(cfg)
    checks = discover.doctor(cfg, pkgs, errors, shim.status(cfg))
    counts = {"ok": 0, "warn": 0, "error": 0}
    for level, text in checks:
        counts[level] = counts.get(level, 0) + 1
        mark = {"ok": "ok  ", "warn": "warn", "error": "ERR "}[level]
        print("  [%s] %s" % (mark, text))
    print("doctor: %(ok)d ok, %(warn)d warn, %(error)d error" % counts)
    return 1 if counts["error"] else 0


def cmd_params(cfg, args):
    for pkg in _packages(cfg):
        p = params_mod.parse_file(pkg.params_file)
        print("%s: m=%s n=%s min_runs=%s min_rel_band=%s"
              % (pkg.name, p.get("m"), p.get("n"), p.get("min_runs"), p.get("min_rel_band")))
        for name in p.get("order") or []:
            q = p["quantities"][name]
            print("   %-12s %s  %s" % (name, "on " if q["on"] else "off", q["label"]))
    return 0


def _params_from_args(args):
    """网页传来的 m/n/min_runs/min_rel_band -> exporter 用的 dict。"""
    out = {}
    if getattr(args, "m", None) is not None:
        out["m"] = args.m
    if getattr(args, "n", None) is not None:
        out["n"] = args.n
    if getattr(args, "minruns", None) is not None:
        out["minruns"] = args.minruns
    if getattr(args, "band", None) is not None:
        out["band"] = args.band
    return out


def cmd_export(cfg, args):
    pkgs = _packages(cfg)
    db = _db(cfg)
    targets = [_pick(pkgs, args.pkg)] if args.pkg else pkgs
    params = _params_from_args(args)
    rc = 0
    for pkg in targets:
        runs = _runs_from_hist(pkg)
        if not runs:
            print("%s: no hist<run>.root in %s" % (pkg.name, pkg.hist_dir))
            rc = 1
            continue
        lo = args.frm or runs[0]
        hi = args.to or runs[-1]
        if db.scan_result_dates(pkg.name, pkg.result):
            pass
        outdir = args.out
        if outdir and len(targets) > 1:
            outdir = os.path.join(outdir, exporter.dataset_dir_name(cfg, pkg.name))
        info, err = exporter.export_package(pkg, cfg, lo, hi, outdir=outdir, db=db,
                                            params=params, analyze=not args.no_analyze)
        if err:
            print("%s: %s" % (pkg.name, err))
            rc = 1
            continue
        print("%s: %d run(s) %s -> %s (%.1f KB)%s"
              % (pkg.name, info["runs"], info["run_range"], info["outdir"],
                 info["bytes"] / 1024.0, "  [v2 预计算]" if info.get("analyzed") else "  [v1]"))
        for note in info.get("notes") or []:
            print("  ! %s" % note)
    if args.index:
        index = exporter.build_index(cfg)
        print("index: %d dataset(s) -> %s" % (len(index["datasets"]), os.path.join(cfg.public, "index.json")))
    db.close()
    return rc


def cmd_rundates(cfg, args):
    from . import rundates as rd
    obj = rd.write(cfg)
    print("rundates: %d date(s), latest %s (%d runs) -> %s"
          % (obj["count"], obj["latest"], len(obj["dates"].get(obj["latest"] or "", [])),
             os.path.join(cfg.public, "rundates.json")))
    return 0


def _set_default_check(cfg, pkg, runs, date):
    outdir = os.path.join(cfg.public, exporter.dataset_dir_name(cfg, pkg.name))
    man_path = os.path.join(outdir, "manifest.json")
    man = util.read_json(man_path)
    if not man:
        return
    man["checkRuns"] = list(runs)
    man["defaultCheck"] = [min(runs), max(runs)]
    man["latestDate"] = date
    util.write_json(man_path, man)


def cmd_daydone(cfg, args):
    """模拟某天检查完毕：写 rundates.json -> 跑检查 -> 导出并把网页检查区间指向这天。"""
    from . import rundates as rd
    pkgs = _packages(cfg)
    targets = [_pick(pkgs, args.pkg)] if args.pkg else pkgs
    dates_map = rd.build(cfg)
    date = args.date
    if not date or date == "latest":
        date = rd.latest(dates_map)
    if not date or date not in dates_map:
        raise SystemExit("date %r 不在 run 库（共 %d 天）" % (date, len(dates_map)))
    runs = dates_map[date]
    if not runs:
        raise SystemExit("date %s 没有 run" % date)
    obj = rd.write(cfg)
    print("rundates: %d date(s), latest=%s (%d runs) -> %s"
          % (obj["count"], obj["latest"], len(runs), os.path.join(cfg.public, "rundates.json")))
    lo, hi = min(runs), max(runs)
    db = _db(cfg)
    rc = 0
    params = _params_from_args(args)
    for pkg in targets:
        if not args.no_check:
            argv = runner.command(pkg, "collect", [date])
            print("check %s: %s" % (pkg.name, " ".join(argv)))
            r, _ = util.run(argv, cwd=pkg.path, env=runner.child_env(),
                            dry_run=args.dry_run, timeout=6 * 3600)
            if r != 0 and not args.dry_run:
                print("  check failed (rc=%d), skip export" % r)
                rc = 1
                continue
        info, err = exporter.export_package(pkg, cfg, lo, hi, db=db, params=params,
                                            analyze=not args.no_analyze)
        if err:
            print("  %s: export failed: %s" % (pkg.name, err))
            rc = 1
            continue
        _set_default_check(cfg, pkg, runs, date)
        print("  %s: %d run(s) -> %s  check=%d..%d date=%s"
              % (pkg.name, info["runs"], info["outdir"], lo, hi, date))
    if args.publish:
        publisher.publish(cfg, args.profile, dry_run=args.dry_run, push=args.push)
    db.close()
    return rc


def cmd_run(cfg, args):
    """网页参数 -> 写进包 Parameter.txt -> 跑检查 -> 导出三份 JSON -> 还原参数。"""
    from . import params as params_mod
    pkgs = _packages(cfg)
    targets = [_pick(pkgs, args.pkg)] if args.pkg else pkgs
    dates = [args.date] if args.date else []
    if not dates:
        raise SystemExit("checkhub run 需要 --date YYMMDD")
    params = _params_from_args(args)
    db = _db(cfg)
    backups, rc = [], 0
    try:
        for pkg in targets:
            runs = scheduler.date_runs(pkg, dates[0])
            if not runs:
                print("%s: no rec<run>.txt for %s" % (pkg.name, dates[0]))
                continue
            if params:
                backup, missing = params_mod.write_package_params(
                    pkg.params_file,
                    m=params.get("m"), n=params.get("n"),
                    min_runs=params.get("minruns"), min_rel_band=params.get("band"))
                backups.append((pkg, backup))
                print("params -> %s: %s%s"
                      % (pkg.name, params,
                         ("  (missing keys: %s)" % ",".join(missing)) if missing else ""))
            argv = runner.command(pkg, "collect", dates)
            print("check %s: %s" % (pkg.name, " ".join(argv)))
            r, _ = util.run(argv, cwd=pkg.path, env=runner.child_env(),
                            dry_run=args.dry_run, timeout=6 * 3600)
            if r != 0:
                print("  check failed (rc=%d)" % r)
                rc = 1
                continue
            if args.no_export:
                continue
            info, err = exporter.export_package(pkg, cfg, min(runs), max(runs), db=db,
                                                params=params, analyze=not args.no_analyze)
            if err:
                print("  export failed: %s" % err)
                rc = 1
                continue
            print("  export: %d run(s) -> %s   params.json results.json plots.json"
                  % (info["runs"], info["outdir"]))
            for note in info.get("notes") or []:
                print("  ! %s" % note)
    finally:
        for pkg, backup in backups:
            if params_mod.restore_package_params(pkg.params_file, backup):
                print("params restored: %s" % pkg.params_file)
        db.close()
    return rc


def cmd_verify(cfg, args):
    lines, issues = exporter.verify_public(cfg)
    print("public: %s" % cfg.public)
    for line in lines:
        print(line)
    if issues:
        for item in issues:
            print("  ERR %s" % item)
        return 1
    print("verify: ok")
    return 0


def cmd_backup(cfg, args):
    """Copy the code (not state/data) to a second filesystem (plan risk item)."""
    import shutil
    dest = args.dest or cfg.get("hub.backup") or os.path.join(cfg.root, "..", "checkhub-backup")
    dest = os.path.abspath(dest)
    if dest == cfg.root or dest.startswith(cfg.root + os.sep):
        raise SystemExit("refusing to back up into the hub itself: %s" % dest)
    items = ["checkhub", "lib", "config", "patches", "tests", "tools",
             "README.md", "STATUS.md"]
    util.mkdirs(dest)
    copied = 0
    for item in items:
        src = os.path.join(cfg.root, item)
        if not os.path.exists(src):
            continue
        target = os.path.join(dest, item)
        if os.path.isdir(src):
            if os.path.isdir(target):
                shutil.rmtree(target)
            shutil.copytree(src, target,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(src, target)
        copied += 1
    util.write_json(os.path.join(dest, ".backup.json"),
                    {"at": util.iso(), "from": cfg.root})
    print("backup: %d item(s) -> %s" % (copied, dest))
    return 0


def cmd_pages(cfg, args):
    from . import pages
    lines, issues = pages.check_pages(cfg, base=args.base)
    for line in lines:
        print(line)
    if issues:
        for item in issues:
            print("  ERR %s" % item)
        return 1
    print("pages: ok")
    return 0


def cmd_index(cfg, args):
    index = exporter.build_index(cfg)
    for ds in index["datasets"]:
        print("  %-8s %-12s %d run(s) %s" % (ds["name"], ds["path"], ds["count"], ds["runs"]))
    return 0


def cmd_git_keygen(cfg, args):
    keydir = os.path.join(cfg.state, "gitkey")
    util.mkdirs(keydir)
    key = os.path.join(keydir, "checkhub_deploy")
    if os.path.isfile(key) and not args.force:
        print("key exists: %s (use --force to regenerate)" % key)
    else:
        for suffix in ("", ".pub"):
            path = key + suffix
            if os.path.isfile(path):
                os.remove(path)
        rc, _ = util.run(["ssh-keygen", "-t", "ed25519", "-N", "",
                          "-C", "checkhub@lxlogin.ihep.ac.cn", "-f", key], quiet=True)
        if rc != 0:
            return rc
    with open(key + ".pub") as fh:
        pub = fh.read().strip()
    print("deploy key: %s" % key)
    print("add this public key to the repo's Deploy keys (Allow write):")
    print("")
    print(pub)
    return 0


def cmd_publish(cfg, args):
    publisher.publish(cfg, args.profile, dry_run=args.dry_run, push=args.push)
    return 0


def cmd_shim(cfg, args):
    pkgs = _packages(cfg)
    if args.action == "status":
        st = shim.status(cfg)
        if not st:
            print("no shim installed")
        for name, info in sorted(st.items()):
            print("  %-8s installed %s  exe=%s" % (name, info.get("at"), info.get("exe")))
        return 0
    pkg = _pick(pkgs, args.pkg)
    root = args.root
    if args.action == "install":
        ok, msg = shim.install(cfg, pkg, root=root, exe_kind=args.kind, dry_run=args.dry_run)
    else:
        ok, msg = shim.remove(cfg, pkg, dry_run=args.dry_run)
    print("%s: %s" % ("ok" if ok else "failed", msg))
    return 0 if ok else 1


def cmd_notify(cfg, args):
    db = _db(cfg)
    name, msg = trigger.notify(cfg, db, args.pkg, args.args)
    db.close()
    if not args.quiet:
        print("%s: %s" % (name, msg))
    return 0


def cmd_trigger(cfg, args):
    db = _db(cfg)
    pkgs = _packages(cfg)
    pkg = _pick(pkgs, args.pkg)
    name, msg = trigger.notify(cfg, db, pkg.name, [args.date] if args.date else [])
    print("trigger: %s" % msg)
    if args.process:
        scheduler.process_trigger_files(cfg, pkgs, db, dry_run=args.dry_run)
        scheduler.run_due(cfg, pkgs, db, dry_run=args.dry_run, export=not args.no_export)
    db.close()
    return 0 if msg == "queued" else 1


def cmd_schedule(cfg, args):
    pkgs = _packages(cfg)
    db = _db(cfg)
    if args.process_triggers:
        scheduler.process_trigger_files(cfg, pkgs, db, dry_run=args.dry_run)
    scheduler.run_due(cfg, pkgs, db, dry_run=args.dry_run, export=not args.no_export)
    db.close()
    return 0


def cmd_daemon(cfg, args):
    if args.action == "start":
        return daemon_mod.start(cfg)
    if args.action == "stop":
        return daemon_mod.stop(cfg)
    if args.action == "status":
        print(daemon_mod.status(cfg))
        return 0
    return daemon_mod.run(cfg, once=args.once, dry_run=args.dry_run)


def cmd_status(cfg, args):
    pkgs, errors = discover.discover(cfg)
    print("root: %s" % cfg.root)
    print("config: %s" % cfg.path)
    print("site: %s" % cfg.site)
    print("public: %s" % cfg.public)
    print("daemon: %s" % daemon_mod.status(cfg))
    st = shim.status(cfg)
    print("shims: %s" % (", ".join(sorted(st)) or "none"))
    try:
        lines, issues = exporter.verify_public(cfg)
        for line in lines:
            print("dataset:%s" % line)
        for item in issues:
            print("  ERR %s" % item)
    except Exception as exc:
        print("public: %s" % exc)
    try:
        db = _db(cfg)
        stats = db.stats()
        print("runs in db: %s" % stats.get("runs"))
        for row in stats.get("batches") or []:
            print("  batch %-8s %s" % (row["status"], row["c"]))
        for pkg in pkgs:
            pending = db.pending_batches(pkg.name)
            print("  %-8s pending batches: %d" % (pkg.name, len(pending)))
        db.close()
    except Exception as exc:
        print("db: %s" % exc)
    for err in errors:
        print("  ! %s" % err)
    return 0


def cmd_serve(cfg, args):
    from . import serve as serve_mod
    root = args.root or cfg.root
    return serve_mod.main(cfg, host=args.host, port=args.port, root=root)


def cmd_api(cfg, args):
    from . import api
    api.serve(cfg, host=args.host, port=args.port)
    return 0


def cmd_batch(cfg, args):
    import json
    from . import requests
    if args.action in ("plan", "submit", "create"):
        if not args.pkg or not args.dates:
            raise SystemExit("batch 需要 --pkg 和 --dates")
    if args.action in ("plan", "submit"):
        if args.params:
            raise SystemExit("日期批量提交使用包内参数")
        if args.action == "submit" and not args.yes:
            raise SystemExit("请先使用 batch plan 预览，提交时加 --yes")
        try:
            info = requests.date_batch(cfg, {"package": args.pkg, "dates": args.dates},
                                       submit=args.action == "submit")
        except ValueError as exc:
            raise SystemExit(str(exc))
        plan = info["plan"]
        days = {d["date"]: d for d in plan["dates"]}
        for date in sorted(set(days) | set(info["skipped"])):
            if date in info["skipped"]:
                print(date, "跳过", info["skipped"][date])
            else:
                day = days[date]
                print(date, len(day["inputs"]), "RAW", len(day["runs"]), "jobs", day["result_dir"])
        print(args.pkg, len(days), "days", plan["jobs"], "jobs", len(info["skipped"]), "skipped")
        if info["id"]:
            print("queued", info["id"])
            if not daemon_mod.status(cfg)["running"]:
                print("守护进程未运行，需在 BOSS 环境执行 ./checkhub daemon start 才会投递")
        return 0
    if args.action == "create":
        body = {"package": args.pkg, "dates": args.dates, "params": {}}
        if args.params:
            body["params"] = json.loads(args.params)
        print(json.dumps(requests.create(cfg, body), ensure_ascii=False, indent=2))
        return 0
    if args.action == "cleanup":
        print(json.dumps({"deleted": requests.cleanup(cfg)}, ensure_ascii=False, indent=2))
        return 0
    store = requests.Store(cfg)
    try:
        result = store.get(args.id)
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_site(cfg, args):
    site = cfg.site
    if args.action == "clone":
        if os.path.isdir(site):
            print("site clone already exists: %s" % site)
            return 0
        url = input("git url [https://github.com/liuanq26/checkhub.git]: ") or \
            "https://github.com/liuanq26/checkhub.git"
        util.mkdirs(os.path.dirname(site))
        return util.run(["git", "clone", "--depth", "1", url, site])[0]
    if args.action == "status":
        print("site: %s" % site)
        if os.path.isdir(os.path.join(site, ".git")):
            util.run(["git", "-C", site, "log", "--oneline", "-1"])
            util.run(["git", "-C", site, "remote", "-v"])
        else:
            print("not a git clone")
        return 0
    print("usage: checkhub site [clone|status]")
    return 2


# ---------------------------------------------------------------------------
def cmd_date_list(cfg, args):
    """Dispatch one native submit command per package and calendar day."""
    import datetime
    from pathlib import Path

    def parse(value):
        if re.fullmatch(r"[0-9]{6}", value):
            try:
                return datetime.datetime.strptime("20" + value, "%Y%m%d").date()
            except ValueError:
                pass
        raise SystemExit("无效日期 %s，请使用 YYMMDD" % value)

    first, last = parse(args.start), parse(args.end)
    if first > last:
        raise SystemExit("开始日期不能晚于结束日期")
    packages = _packages(cfg)
    selected = [_pick(packages, name) for name in ("oldcal", "noise")]
    for pkg in selected:
        if not pkg.submit or not os.path.isfile(pkg.submit) or not os.access(pkg.submit, os.X_OK):
            raise SystemExit("提交程序不可执行 %s" % pkg.submit)

    logs = Path(cfg.state) / "date-list"
    if not args.dry_run:
        logs.mkdir(parents=True, exist_ok=True)
    ok = skipped = failed = preview = 0
    for offset in range((last - first).days + 1):
        day = (first + datetime.timedelta(days=offset)).strftime("%y%m%d")
        for pkg in selected:
            log = logs / ("%s-%s.log" % (day, pkg.name))
            previous = Path(pkg.result) / day
            if log.exists() or any(previous.glob("rec*.submit.log")) or any(previous.glob("rec*.txt.bosslog")):
                print(day, pkg.name, "已有调用记录或作业日志，跳过", log if log.exists() else previous)
                skipped += 1
                if log.exists():
                    with log.open() as saved:
                        if not saved.read().endswith("\nexit=0\n"):
                            failed += 1
                continue
            command = runner.command(pkg, "submit", [day])
            print(day, pkg.name, "[预览]" if args.dry_run else "[提交]", *command, flush=True)
            if args.dry_run:
                preview += 1
                continue
            # Claim before launching. A crash may leave real jobs in the queue.
            try:
                record = log.open("x")
            except FileExistsError:
                print("其他进程已接管", log)
                skipped += 1
                continue
            with record:
                print(" ".join(command), file=record, flush=True)
                (rc, output), _ = runner.run_step(pkg, "submit", [day], quiet=True)
                record.write(output)
                record.write("\nexit=%d\n" % rc)
            if rc:
                print("调用失败，请核对", log, file=sys.stderr)
                failed += 1
            else:
                ok += 1
    print("预览 %d  调用成功 %d  跳过 %d  需核对 %d" % (preview, ok, skipped, failed))
    return int(bool(failed))


def build_parser():
    from . import history, rounds
    ap = argparse.ArgumentParser(prog="checkhub", description="MDC check package hub", epilog="批量提交 ./checkhub --list YYMMDD YYMMDD [--dry-run]")
    ap.add_argument("-V", "--version", action="version", version="checkhub %s" % __version__)
    ap.add_argument("--home", help="hub root (default: $CHECKHUB_HOME or repo root)")
    ap.add_argument("--config", help="config file (default: <home>/config/hub.yaml)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("date-list", help="逐日提交 oldcal 和 noise，包含首尾日期")
    p.add_argument("start", metavar="YYMMDD")
    p.add_argument("end", metavar="YYMMDD")
    p.add_argument("--dry-run", action="store_true", help="仅预览命令")

    sub.add_parser("discover")
    sub.add_parser("doctor")
    sub.add_parser("index")
    sub.add_parser("verify")
    sub.add_parser("rundates")
    p = sub.add_parser("api", help="loopback experimental request API")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8766)
    history.register(sub)
    rounds.register(sub)
    p = sub.add_parser("batch", help="按日期批量提交 BOSS 作业")
    p.add_argument("action", choices=["plan", "submit", "create", "show", "cleanup"])
    p.add_argument("--pkg")
    p.add_argument("--dates", nargs="+", help="YYMMDD 或 YYMMDD-YYMMDD，可混用")
    p.add_argument("--yes", action="store_true", help="确认将可用日期加入队列")
    p.add_argument("--params", help="JSON parameter overrides")
    p.add_argument("--id")
    p = sub.add_parser("pages")
    p.add_argument("--base", help="manifest base url (default: hub.pages_base)")

    p = sub.add_parser("backup")
    p.add_argument("--dest", help="backup directory (default: hub.backup)")
    sub.add_parser("status")

    p = sub.add_parser("params")
    p.add_argument("--pkg")

    p = sub.add_parser("export")
    p.add_argument("--pkg")
    p.add_argument("--from", dest="frm", type=int)
    p.add_argument("--to", dest="to", type=int)
    p.add_argument("--out")
    p.add_argument("--index", action="store_true", help="rebuild public/index.json")
    p.add_argument("--m", type=int, help="历史窗口（透传 analyze2json）")
    p.add_argument("--n", type=float, help="sigma 倍数")
    p.add_argument("--minruns", type=int)
    p.add_argument("--band", type=float, help="min_rel_band")
    p.add_argument("--no-analyze", action="store_true", help="只出 v1 直方图 JSON")

    p = sub.add_parser("run", help="按网页参数跑检查并导出 v2")
    p.add_argument("--pkg")
    p.add_argument("--date", help="YYMMDD")
    p.add_argument("--m", type=int)
    p.add_argument("--n", type=float)
    p.add_argument("--minruns", type=int)
    p.add_argument("--band", type=float)
    p.add_argument("--no-export", action="store_true")
    p.add_argument("--no-analyze", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("daydone", help="模拟某天检查完毕并让网页检查区间指向这天")
    p.add_argument("--pkg")
    p.add_argument("--date", help="YYMMDD 或 latest（默认 latest）")
    p.add_argument("--m", type=int)
    p.add_argument("--n", type=float)
    p.add_argument("--minruns", type=int)
    p.add_argument("--band", type=float)
    p.add_argument("--no-check", action="store_true", help="跳过检查程序，直接导出")
    p.add_argument("--no-analyze", action="store_true")
    p.add_argument("--publish", action="store_true", help="导出后 publish")
    p.add_argument("--push", action="store_true")
    p.add_argument("--profile")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("publish")
    p.add_argument("--profile")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--push", action="store_true", help="git push after commit")

    p = sub.add_parser("shim")
    p.add_argument("action", choices=["install", "remove", "status"])
    p.add_argument("--pkg")
    p.add_argument("--root", help="install into this directory instead of the package")
    p.add_argument("--kind", default="check", choices=["check", "submit"])
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("notify")
    p.add_argument("--pkg", required=True)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("args", nargs=argparse.REMAINDER)

    p = sub.add_parser("trigger")
    p.add_argument("--pkg", required=True)
    p.add_argument("--date")
    p.add_argument("--process", action="store_true", help="run the scheduler right away")
    p.add_argument("--no-export", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("schedule")
    p.add_argument("--process-triggers", action="store_true")
    p.add_argument("--no-export", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("daemon")
    p.add_argument("action", nargs="?", default="status", choices=["start", "stop", "status", "run"])
    p.add_argument("--once", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("serve")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--root")

    p = sub.add_parser("site")
    p.add_argument("action", nargs="?", default="status", choices=["clone", "status"])

    p = sub.add_parser("git-keygen")
    p.add_argument("--force", action="store_true")
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--list"]:
        argv[0] = "date-list"
    ap = build_parser()
    args = ap.parse_args(argv)
    root = args.home or os.environ.get("CHECKHUB_HOME") or os.path.join(
        os.path.dirname(__file__), "..", "..")
    cfg = config_mod.Config(path=args.config or config_mod.default_config_path(root), root=root)
    from . import history, rounds
    handler = {
        "date-list": cmd_date_list,
        "history": history.main,
        "rounds": rounds.main,
        "discover": cmd_discover, "doctor": cmd_doctor, "params": cmd_params,
        "api": cmd_api, "batch": cmd_batch,
        "export": cmd_export, "index": cmd_index, "verify": cmd_verify, "pages": cmd_pages,
        "run": cmd_run, "backup": cmd_backup, "rundates": cmd_rundates, "daydone": cmd_daydone,
        "publish": cmd_publish,
        "shim": cmd_shim, "notify": cmd_notify, "trigger": cmd_trigger,
        "schedule": cmd_schedule, "daemon": cmd_daemon, "status": cmd_status,
        "serve": cmd_serve, "site": cmd_site, "git-keygen": cmd_git_keygen,
    }.get(args.cmd)
    if handler is None:
        ap.print_help()
        return 2
    return handler(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
