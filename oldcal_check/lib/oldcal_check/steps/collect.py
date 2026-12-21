"""核对 xtNtuple / hist 是否到位（必要时从日期目录搬过去）。返回就绪（有 hist）的 run 列表。"""

import shutil

from ..batch import bosscondor


def _ensure(target, name, search_dirs):
    if target.is_file():
        return True
    for d in search_dirs:
        candidate = d / name
        if candidate.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(candidate), str(target))
            return True
    return False


def run(ctx, date, runs):
    cfg = ctx.cfg
    if ctx.dry:
        ctx.log.info("[dry-run] collect skipped")
        return []

    cfg.ntuple_dir.mkdir(parents=True, exist_ok=True)
    cfg.hist_dir.mkdir(parents=True, exist_ok=True)
    jobs_dir = ctx.date_dir(date)

    # ---- gate：所有 bosslog 都 gyl（成功）才继续，否则退出、不搬；--no-gyl 跳过 ----
    if not ctx.no_gyl:
        failed = []
        for run_no in runs:
            bosslog = ctx.bosslog(date, run_no)
            if not bosslog.is_file():
                failed.append((run_no, "bosslog not found"))
            elif not bosscondor.bosslog_finished(bosslog):
                err = bosscondor.bosslog_error(bosslog) or "no error line"
                failed.append((run_no, err))
        if failed:
            for run_no, err in failed:
                ctx.log.warn(f"  {run_no}: not finished (error: {err})")
            ctx.log.warn(f"{date}: {len(failed)} job(s) not gyl, exit (no move)")
            return []

    ready = []
    ok = bad = 0
    for run_no in runs:
        ntuple = cfg.ntuple_dir / f"xtNtuple{run_no}.root"
        hist = cfg.hist_dir / f"hist{run_no}.root"

        got_ntuple = _ensure(ntuple, ntuple.name, [jobs_dir])
        got_hist = _ensure(hist, hist.name, [jobs_dir])

        if got_hist:
            ready.append(run_no)
        if got_ntuple and got_hist:
            ok += 1
        else:
            missing = []
            if not got_ntuple:
                missing.append("xtNtuple")
            if not got_hist:
                missing.append("hist")
            ctx.log.warn(f"  {run_no}: missing {'/'.join(missing)}")
            bad += 1

    ctx.log.info(f"{date}: collect ok={ok} missing={bad}")
    return ready
