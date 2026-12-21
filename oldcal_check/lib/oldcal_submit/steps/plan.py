"""discover runs：日期 -> {run: [raw 文件]}。"""

import re

from ..context import Context
from .base import StepError


def discover_runs(ctx: Context, date: str):
    """返回 (原始数据目录, {run: [文件...]})。"""
    raw_dir = ctx.cfg.p("data.raw_dir", date=date)
    if raw_dir is None or not raw_dir.is_dir():
        raise StepError(f"raw data dir not found: {raw_dir}")

    pattern = ctx.cfg.get("data.file_glob", "*")
    regex = re.compile(ctx.cfg.get("data.run_regex") or r"(\d{5})")

    found = {}
    for path in sorted(raw_dir.glob(pattern)):
        if not path.is_file():
            continue
        match = regex.search(path.name)
        if not match:
            continue
        run = int(match.group(1))
        found.setdefault(run, []).append(path)
    if not found:
        raise StepError(f"no file matching {pattern} in {raw_dir}")
    return raw_dir, found
