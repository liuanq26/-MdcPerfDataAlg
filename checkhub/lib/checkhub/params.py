# -*- coding: utf-8 -*-
"""Parameter.txt parsing:  ``m = 200`` globals plus a quantity table."""
from __future__ import print_function

import os
import re
import shutil
import time

GLOBALS = ("m", "n", "min_runs", "min_rel_band")


def _num(text):
    try:
        if re.match(r"^[+-]?\d+$", text):
            return int(text)
        return float(text)
    except ValueError:
        return None


def parse_file(path):
    """Return {'m':200, 'n':1.0, ..., 'quantities': {name: {...}}}."""
    out = {"quantities": {}, "order": []}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except IOError:
        return out
    seen_table = False
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        # globals:  m = 200   (spaces around '=' are optional)
        key, eq, rest = line.partition("=")
        if eq:
            key = key.strip().lower()
            if key in GLOBALS:
                toks = rest.split()
                val = _num(toks[0]) if toks else None
                if val is not None:
                    out[key] = val
                continue
        parts = line.split()
        low = parts[0].lower()
        if low in GLOBALS and len(parts) >= 2 and not seen_table:
            val = _num(parts[1])
            if val is not None:
                out[low] = val
            continue
        # quantity table: name m n on/off label...
        if len(parts) >= 4:
            name = parts[0]
            m = _num(parts[1])
            n = _num(parts[2])
            on = parts[3].lower() in ("on", "1", "true", "yes")
            if m is None or n is None:
                continue
            seen_table = True
            out["quantities"][name] = {
                "m": m, "n": n, "on": on,
                "label": " ".join(parts[4:]) if len(parts) > 4 else name,
            }
            out["order"].append(name)
    return out


def summary(params):
    """Compact view embedded into manifest.json."""
    q = {}
    for name, info in (params.get("quantities") or {}).items():
        q[name] = {"on": bool(info.get("on"))}
    out = {
        "m": params.get("m"),
        "n": params.get("n"),
        "minRuns": params.get("min_runs"),
        "minRelBand": params.get("min_rel_band"),
        "quantities": q,
    }
    return out


# ---------------------------------------------------------------------------
# 把网页传来的 m / n / min_runs / min_rel_band 写进包的 Parameter.txt
# ---------------------------------------------------------------------------
def write_package_params(path, m=None, n=None, min_runs=None, min_rel_band=None):
    """Rewrite only the four global keys; returns backup path (or None).

    保留文件其余内容（注释、量表、开关），只动 ``m = / n = / min_runs = /
    min_rel_band =`` 这四行；找不到的 key 原样保留。
    """
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    backup = "%s.bak-%s" % (path, time.strftime("%Y%m%d%H%M%S"))
    shutil.copy2(path, backup)

    values = {"m": m, "n": n, "min_runs": min_runs, "min_rel_band": min_rel_band}
    out = []
    seen = set()
    for line in text.splitlines():
        stripped = line.strip()
        key = stripped.split("=", 1)[0].strip() if "=" in stripped else ""
        if key in values and values[key] is not None and not stripped.startswith("#"):
            out.append("%-12s = %s" % (key, values[key]))
            seen.add(key)
        else:
            out.append(line)
    missing = [k for k in values if values[k] is not None and k not in seen]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    return backup, missing


def restore_package_params(path, backup):
    if backup and os.path.isfile(backup):
        shutil.move(backup, path)
        return True
    return False
