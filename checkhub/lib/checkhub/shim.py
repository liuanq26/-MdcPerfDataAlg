# -*- coding: utf-8 -*-
"""Shim: wrap a package entry point so a manual run notifies the hub.

    oldcal_check.exe  ->  oldcal_check.exe (shim, bash)  +  oldcal_check.exe.real

The shim only forwards; the real entry point keeps its behaviour.  Records
live in state/shims.json with sha256 so ``doctor`` can spot an upgrade that
overwrote the shim.
"""
from __future__ import print_function

import json
import os
import stat

from . import util

SHIM_TEMPLATE = """#!/bin/bash
# checkhub shim -- generated, do not edit (remove with: checkhub shim remove)
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
if [ -z "$CHECKHUB_CHILD" ]; then
  {hub}/checkhub notify --pkg {pkg} --quiet -- "$@" >/dev/null 2>&1 || true
fi
exec "$HERE/{exe}.real" "$@"
"""

STATE = "state/shims.json"


def _state_path(cfg):
    return os.path.join(cfg.root, STATE)


def load_state(cfg):
    return util.read_json(_state_path(cfg), {}) or {}


def save_state(cfg, data):
    util.write_json(_state_path(cfg), data)


def install(cfg, pkg, root=None, exe_kind="check", dry_run=False):
    """Install the shim for one entry point.  root overrides the package dir."""
    base = os.path.abspath(root) if root else pkg.path
    exe_name = os.path.basename(pkg.exe_for(exe_kind))
    exe = os.path.join(base, exe_name)
    real = exe + ".real"
    if not os.path.isfile(exe):
        return False, "entry missing: %s" % exe
    if os.path.isfile(real):
        return False, "already wrapped (found %s)" % real
    script = SHIM_TEMPLATE.format(hub=cfg.root,
                                  pkg=pkg.name, exe=exe_name)
    print("  shim: %s -> %s.real" % (exe, exe_name))
    if dry_run:
        return True, "dry-run"
    os.rename(exe, real)
    with open(exe, "w") as fh:
        fh.write(script)
    os.chmod(exe, os.stat(real).st_mode | stat.S_IXUSR | stat.S_IXGRP)
    st = load_state(cfg)
    st[pkg.name] = {
        "installed": True,
        "exe": exe,
        "real": real,
        "kind": exe_kind,
        "shim_sha": util.sha256(exe),
        "real_sha": util.sha256(real),
        "at": util.iso(),
    }
    save_state(cfg, st)
    return True, "installed"


def remove(cfg, pkg, dry_run=False):
    st = load_state(cfg)
    info = st.get(pkg.name)
    if not info or not info.get("installed"):
        return False, "no shim installed for %s" % pkg.name
    exe, real = info.get("exe"), info.get("real")
    if not os.path.isfile(real):
        return False, "real entry missing: %s" % real
    print("  shim: restore %s from %s" % (exe, real))
    if dry_run:
        return True, "dry-run"
    if os.path.isfile(exe):
        os.remove(exe)
    os.rename(real, exe)
    st.pop(pkg.name, None)
    save_state(cfg, st)
    return True, "removed"


def status(cfg):
    st = load_state(cfg)
    return st
