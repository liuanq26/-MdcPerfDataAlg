"""检查入口：./oldcal_check.exe 260918 [260920] [options]

无状态：verify(bosslog) → collect → check → report，历史统计读 result/plot/fitResults.txt。
"""
import argparse
import re
import sys
from datetime import datetime, timedelta

from . import __version__
from .config import Config
from .context import Context
from .utils.log import Logger
from .steps import plan, collect, check, report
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


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        prog="oldcal_check.exe",
        description="collect + check + report MDC calibration results (stateless)",
    )
    ap.add_argument("dates", nargs="+", help="YYMMDD [YYMMDD]")
    ap.add_argument("--result", help="result dir")
    ap.add_argument("--config", help="config file")
    ap.add_argument("--dry-run", action="store_true", help="print commands only")
    ap.add_argument("--no-gyl", action="store_true",
                    help="skip the all-gyl gate; run if .root products exist")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args(argv)

    bad = [t for t in a.dates if not re.fullmatch(r"\d{6}", t)]
    if bad:
        ap.error("bad date(s): %s (expect YYMMDD)" % " ".join(bad))
    dates = expand_dates(a.dates[0], a.dates[1] if len(a.dates) > 1 else None)

    cfg = Config(result=a.result, config_file=a.config)
    cfg.ensure_dirs()
    cfg.save_last_result(str(cfg.result_dir))
    log = Logger(cfg.logs_dir / "run.log", quiet=a.quiet)

    log.info("oldcal-check %s  package=%s" % (__version__, cfg.package))
    log.info("result %s" % cfg.result_dir)
    log.info("dates %s..%s (%d)" % (dates[0], dates[-1], len(dates)))

    ctx = Context(cfg=cfg, log=log, dry=a.dry_run, no_gyl=a.no_gyl)

    date_bounds = {}
    failures = 0
    for d in dates:
        log.bind(d)
        try:
            _, found = plan.discover_runs(ctx, d)
        except StepError as exc:
            log.warn("%s: %s" % (d, exc))
            failures += 1
            continue
        runs = sorted(found)
        if not runs:
            log.warn("%s: no runs" % d)
            continue
        date_bounds[d] = (runs[0], runs[-1])
        try:
            ready = collect.run(ctx, d, runs)
            if ready:
                check.run(ctx, d, ready)
        except StepError as exc:
            failures += 1
            log.error("%s: %s" % (d, exc))

    if date_bounds:
        try:
            report.run(ctx, dates, date_bounds)
        except StepError as exc:
            failures += 1
            log.error("report: %s" % exc)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
