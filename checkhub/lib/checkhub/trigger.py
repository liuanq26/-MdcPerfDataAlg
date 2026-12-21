# -*- coding: utf-8 -*-
"""Trigger files dropped by shims and consumed by the daemon."""
from __future__ import print_function

import datetime
import os
import re
import socket

from . import util

DATE_RE = re.compile(r"^(\d{6})$")


def pick_date(args):
    for a in args or []:
        m = DATE_RE.match(str(a))
        if m:
            return m.group(1)
    return None


def trigger_dir(cfg):
    return os.path.join(cfg.state, "triggers")


def debounced(cfg, db, pkg_name, date):
    minutes = cfg.get("shim.debounce_min") or 10
    since = (util.now() - datetime.timedelta(minutes=minutes)).strftime(util.FMT)
    row = db.recent_trigger(pkg_name, date or "", since)
    return row is not None


def notify(cfg, db, pkg_name, args):
    """Called by the shim.  Writes an atomic trigger file, never raises."""
    args = list(args or [])
    if args and args[0] == "--":
        args = args[1:]
    date = pick_date(args) or last_date(cfg, pkg_name) or ""
    if debounced(cfg, db, pkg_name, date):
        return None, "debounced"
    util.mkdirs(trigger_dir(cfg))
    name = "%s-%d.json" % (util.now().strftime("%Y%m%dT%H%M%S"), os.getpid())
    payload = {"package": pkg_name, "date": date, "args": list(args or []),
               "host": socket.gethostname(), "at": util.iso()}
    util.write_json(os.path.join(trigger_dir(cfg), name), payload)
    db.add_trigger(pkg_name, date, list(args or []), "new")
    return name, "queued"


def last_date(cfg, pkg_name):
    path = os.path.join(os.path.expanduser("~"), ".%s" % pkg_name, "last.json")
    data = util.read_json(path) or {}
    return data.get("date") or data.get("start") or None


def pending(cfg):
    folder = trigger_dir(cfg)
    if not os.path.isdir(folder):
        return []
    out = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".json"):
            data = util.read_json(os.path.join(folder, name))
            if data:
                data["_file"] = name
                out.append(data)
    return out


def consume(cfg, trigger):
    try:
        os.remove(os.path.join(trigger_dir(cfg), trigger["_file"]))
    except OSError:
        pass
