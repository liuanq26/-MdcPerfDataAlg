"""渲染 rec<run>.txt（每次强制重生成，不判断是否已存在）。"""

import os
from datetime import datetime

from ..config import PKG_ROOT
from .base import StepError

TEMPLATE = PKG_ROOT / "templates" / "rec.txt.j2"
PLACEHOLDERS = (
    "@RUNNO@", "@INPUTS@", "@NTUPLEFILE@", "@HISTFILE@", "@DATE@",
    "@JOBDIR@", "@GENERATED@", "@CONFIGJSON@",
)


def render(template: str, **tokens: str) -> str:
    text = template
    for key, value in tokens.items():
        text = text.replace(f"@{key}@", value)
    leftover = [t for t in PLACEHOLDERS if t in text]
    if leftover:
        raise StepError(f"unresolved template placeholders: {leftover}")
    return text


def run(ctx, date, found) -> None:
    cfg = ctx.cfg
    if not TEMPLATE.is_file():
        raise StepError(f"template not found: {TEMPLATE}")

    jobs_dir = ctx.date_dir(date)
    jobs_dir.mkdir(parents=True, exist_ok=True)
    cfg.ntuple_dir.mkdir(parents=True, exist_ok=True)
    cfg.hist_dir.mkdir(parents=True, exist_ok=True)

    template = TEMPLATE.read_text(encoding="utf-8")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    configjson = str(PKG_ROOT / "templates" / "Config4Revise.json")

    made = 0
    for run_no in sorted(found):
        inputs = ",\n".join(f'  "{p}"' for p in sorted(found[run_no]))
        if not inputs:
            ctx.log.warn(f"run {run_no}: no raw input, skip")
            continue

        ntuple = f"xtNtuple{run_no}.root"
        hist = f"hist{run_no}.root"
        text = render(
            template,
            RUNNO=str(run_no),
            INPUTS=inputs,
            NTUPLEFILE=str(ntuple),
            HISTFILE=str(hist),
            DATE=date,
            JOBDIR=str(jobs_dir),
            GENERATED=now,
            CONFIGJSON=configjson,
        )
        target = ctx.job_script(date, run_no)
        if ctx.dry:
            ctx.log.info(f"[dry-run] write {target} ({len(found[run_no])} input)")
        else:
            target.write_text(text, encoding="utf-8")
            os.chmod(target, 0o755)
        made += 1

    ctx.log.info(f"{date}: {made} job file(s) -> {jobs_dir}")
