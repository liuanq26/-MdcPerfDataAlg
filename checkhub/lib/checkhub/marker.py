# -*- coding: utf-8 -*-
"""README marker parsing:  ``<!-- checkhub:v1 ... -->``"""
from __future__ import print_function

import re

BLOCK_RE = re.compile(r"<!--\s*checkhub:v(\d+)\s*\n(.*?)-->", re.S)

SCALAR_KEYS = ("name", "title", "submit", "check", "precheck", "result",
               "hist", "params", "config", "results", "plot_bin", "trigger")
INT_KEYS = ("delay_min", "keep_per_pkg")
BOOL_KEYS = ("include_self",)


def _coerce(key, value):
    if key in INT_KEYS:
        try:
            return int(value)
        except ValueError:
            return 0
    if key in BOOL_KEYS:
        return value.strip().lower() in ("1", "true", "yes", "on")
    return value


def parse_text(text):
    """Return marker dict or None. Unknown keys are kept under ``extra``."""
    m = BLOCK_RE.search(text)
    if not m:
        return None
    out = {"version": int(m.group(1)), "pages": [], "extra": {}}
    for raw in m.group(2).splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        value = value.strip()
        if key == "page":
            out["pages"].append(_parse_page(value))
        elif key in SCALAR_KEYS or key in INT_KEYS or key in BOOL_KEYS:
            out[key] = _coerce(key, value)
        elif key == "package":
            out["package"] = value
        else:
            out["extra"][key] = value
    if not out.get("name"):
        out["name"] = out.get("package") or None
    return out


def _parse_page(value):
    """``1:reso|Spatial resolution`` -> {page:1, key:'reso', title:'...'}"""
    page, _, rest = value.partition(":")
    try:
        num = int(page)
    except ValueError:
        num = 0
    key, _, title = rest.partition("|")
    return {"page": num, "key": key.strip(), "title": title.strip() or key.strip()}


def read_marker(readme_path):
    try:
        with open(readme_path, "r", encoding="utf-8", errors="replace") as fh:
            return parse_text(fh.read())
    except IOError:
        return None


def render_marker_block(marker):
    """Serialise a marker dict back into a README block (used by doctor/fix)."""
    lines = ["<!-- checkhub:v1"]
    for key in SCALAR_KEYS:
        if marker.get(key):
            lines.append("%-9s = %s" % (key, marker[key]))
    for key in ("include_self",):
        if key in marker:
            lines.append("%-9s = %s" % (key, "true" if marker[key] else "false"))
    if marker.get("delay_min"):
        lines.append("%-9s = %d" % ("delay_min", marker["delay_min"]))
    for page in marker.get("pages") or []:
        lines.append("page = %d:%s|%s" % (page["page"], page["key"], page["title"]))
    for key, value in (marker.get("extra") or {}).items():
        lines.append("%-9s = %s" % (key, value))
    lines.append("-->")
    return "\n".join(lines) + "\n"
