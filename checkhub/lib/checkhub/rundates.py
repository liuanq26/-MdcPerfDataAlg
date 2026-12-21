# -*- coding: utf-8 -*-
"""date <-> run mapping from the raw offline data round.

    /besfs8/offline/data/cal/round20/<YYMMDD>/run_<n>_GBB*.raw
"""
from __future__ import print_function

import glob
import os
import re

from . import util

RUN_RE = re.compile(r"run_(\d+)_GBB")


def raw_base(cfg):
    raw = cfg.get("data.raw_dir") or "/besfs8/offline/data/cal/round20/{date}"
    if "{date}" in raw:
        return raw.split("{date}")[0]
    return raw


def scan_raw_runs(cfg, date):
    raw = cfg.get("data.raw_dir") or "/besfs8/offline/data/cal/round20/{date}"
    folder = raw.replace("{date}", str(date))
    runs = set()
    try:
        for path in glob.glob(os.path.join(folder, "run_*_GBB*")):
            m = RUN_RE.search(os.path.basename(path))
            if m:
                runs.add(int(m.group(1)))
    except OSError:
        pass
    return sorted(runs)


def build(cfg):
    """{date: [run, ...]} for every date under the raw base."""
    base = raw_base(cfg)
    dates = {}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return dates
    for name in names:
        if not re.match(r"^\d{6}$", name):
            continue
        runs = scan_raw_runs(cfg, name)
        if runs:
            dates[name] = runs
    return dates


def latest(dates):
    return max(dates) if dates else None


def write(cfg, path=None):
    dates = build(cfg)
    latest_date = latest(dates)
    obj = {
        "schema": 1,
        "generated": util.iso(),
        "raw_base": raw_base(cfg),
        "round": os.path.basename(raw_base(cfg).rstrip("/")) or "round20",
        "latest": latest_date,
        "count": len(dates),
        "dates": dates,
    }
    path = path or os.path.join(cfg.public, "rundates.json")
    util.write_json(path, obj)
    return obj
