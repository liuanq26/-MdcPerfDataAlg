"""提交入口：./oldcal_submit.exe 260918 [260920] [options]

无状态：每次都重新生成 rec<run>.txt 并提交，不判断是否已提交。
"""
import argparse
import re
import sys
from datetime import datetime, timedelta

from . import __version__
from .config import Config
from .context import Context
from .utils.log import Logger
from .steps import plan, meta, genjob, submit
from .steps.base import StepError


def expand_dates(first, last=None):
    d0 = datetime.strptime(first, "%y%m%d")
    d1 = datetime.strptime(last, "%y%m%d") if last else d0
    if d0 > d1:
        d0, d1 = d1, d0
    out = []
    while d0 <= d1:
        out.append(d0.strftime("%y%m%d"))
        d0 += timedelta(days=1)
    return out


def ask_submit(total):
    try:
        answer = input("submit %d job(s)? [y/N] " % total).strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        prog="oldcal_submit.exe",
        description="submit MDC calibration jobs (stateless, always resubmit)",
    )
    ap.add_argument("args", nargs="*", help="YYMMDD [YYMMDD] [result_dir]")
    ap.add_argument("--result", help="result dir")
    ap.add_argument("--config", help="config file")
    ap.add_argument("--group", help='boss.condor -g value, "" to omit')
    ap.add_argument("--dry-run", action="store_true", help="print commands only")
    ap.add_argument("-y", "--yes", action="store_true", help="skip submit confirmation")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args(argv)

    tokens = list(a.args)
    date_tokens = [t for t in tokens if re.fullmatch(r"\d{6}", t)]
    dir_tokens = [t for t in tokens if not re.fullmatch(r"\d{6}", t)]
    if not date_tokens:
        ap.error("need at least one date YYMMDD")
    if len(date_tokens) > 2:
        ap.error("too many dates (expect YYMMDD [YYMMDD])")
    if len(dir_tokens) > 1:
        ap.error("only one result dir allowed: %s" % " ".join(dir_tokens))
    result_dir = dir_tokens[0] if dir_tokens else None
    if a.result:
        result_dir = a.result
    dates = expand_dates(date_tokens[0], date_tokens[1] if len(date_tokens) > 1 else None)

    overrides = {}
    if a.group is not None:
        overrides["batch"] = {"group": a.group}
    cfg = Config(result=result_dir, config_file=a.config, overrides=overrides, use_last=False)
    cfg.ensure_dirs()
    cfg.save_last_result(str(cfg.result_dir))
    log = Logger(cfg.logs_dir / "run.log", quiet=a.quiet)

    log.info("oldcal-submit %s  package=%s" % (__version__, cfg.package))
    log.info("result %s" % cfg.result_dir)
    log.info("dates %s..%s (%d)" % (dates[0], dates[-1], len(dates)))
    log.info("submit command: %s rec<run>.txt" % " ".join(cfg.submit_command()))

    ctx = Context(cfg=cfg, log=log, dry=a.dry_run)

    found_by_date = {}
    for d in dates:
        try:
            _, found = plan.discover_runs(ctx, d)
            found_by_date[d] = found
        except StepError as exc:
            log.error("%s: %s" % (d, exc))

    if not found_by_date:
        log.error("no run found for any date")
        return 1

    total = sum(len(v) for v in found_by_date.values())
    print()
    print("plan")
    print("  result  %s%s" % (cfg.result_dir, "" if cfg.is_shared_path() else "  (not shared)"))
    print("  range   %s..%s (%d day%s)"
          % (dates[0], dates[-1], len(dates), "" if len(dates) == 1 else "s"))
    print("  runs    %d" % total)
    for d in dates:
        if d in found_by_date:
            runs = sorted(found_by_date[d])
            print("          %s  %d run(s)  (%d..%d)" % (d, len(runs), runs[0], runs[-1]))
    print("  cmd     %s rec<run>.txt" % " ".join(cfg.submit_command()))
    print()
    sys.stdout.flush()

    if total and not a.yes and not a.dry_run:
        if not sys.stdin.isatty():
            log.error("refusing to submit %d job(s) without a terminal; add --yes" % total)
            return 1
        if not ask_submit(total):
            log.info("not submitted")
            return 0

    failures = 0
    for d in dates:
        found = found_by_date.get(d)
        if not found:
            continue
        log.bind(d)
        runs = sorted(found)
        try:
            meta.fetch(ctx, runs)
            genjob.run(ctx, d, found)
            submit.run(ctx, d, runs)
        except StepError as exc:
            failures += 1
            log.error("%s: %s" % (d, exc))

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
