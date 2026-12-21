"""提交日期目录里的 rec<run>.txt（每次都提交，不判断是否已提交）。"""

from ..batch import bosscondor


def run(ctx, date, runs) -> None:
    if not runs:
        ctx.log.warn(f"{date}: no runs, skip submit")
        return

    cmd_hint = " ".join(ctx.cfg.submit_command())
    ctx.log.info(f"{date}: {cmd_hint} rec<run>.txt ({len(runs)} runs)")

    n_ok = n_bad = 0
    for run_no in runs:
        if ctx.dry:
            bosscondor.submit(ctx, date, run_no)
            continue

        script = ctx.job_script(date, run_no)
        if not script.is_file():
            ctx.log.error(f"{date} run {run_no}: missing {script.name}")
            n_bad += 1
            continue

        job_id, res = bosscondor.submit(ctx, date, run_no)
        if res.ok:
            ctx.log.info(f"  {run_no} -> job {job_id or '?'}")
            n_ok += 1
        else:
            note = res.tail(300)
            if res.rc == 127:
                note = "boss.condor not found, source your BOSS env first"
            ctx.log.error(f"  {run_no} submit failed: {note}")
            n_bad += 1

    ctx.log.info(f"{date}: submit ok={n_ok} fail={n_bad}")
