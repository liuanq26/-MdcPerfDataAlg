# -*- coding: utf-8 -*-
"""Child-process environment and command execution for check packages.

The packages' launchers replace ``PYTHONPATH`` with their own ``lib`` and
hand the original value back through ``MDC_ORIG_PYTHONPATH`` /
``NOISE_ORIG_PYTHONPATH``.  checkhub uses the same trick so that ROOT and
``boss.condor`` still see the full BOSS environment.
"""
from __future__ import print_function

import json
import os

from . import util

ORIG_KEYS = ("MDC_ORIG_PYTHONPATH", "NOISE_ORIG_PYTHONPATH", "CHECKHUB_ORIG_PYTHONPATH")


def snapshot_env(path=None):
    """Freeze the current environment so the daemon can replay it later."""
    env = dict(os.environ)
    if path:
        util.mkdirs(os.path.dirname(path))
        util.write_json(path, env, indent=1)
    return env


def load_env(path):
    data = util.read_json(path)
    return data if isinstance(data, dict) else None


def child_env(base=None):
    """Environment for running a package entry point."""
    env = dict(base if base is not None else os.environ)
    orig = None
    for key in ORIG_KEYS:
        if env.get(key) is not None:
            orig = env[key]
            break
    if orig is not None:
        env["PYTHONPATH"] = orig
    # Internal invocations must not notify the hub through installed shims.
    env["CHECKHUB_CHILD"] = "1"
    return env


def command(pkg, kind, dates, extra=None, child=True):
    """Build the argv for a package step.

    kind: submit | check | collect
    """
    if kind == "submit":
        exe, prefix = pkg.submit, pkg.submit_prefix
    else:
        exe, prefix = pkg.check, pkg.check_prefix
    argv = [exe]
    if prefix:
        argv.append(prefix)
    if kind == "collect" and pkg.precheck:
        # noise needs `wait` before `collect` (it writes bosslog_ok)
        argv = [exe, "--steps", "%s,collect,check" % pkg.precheck, "--no-ask"]
    argv.extend(dates)
    if kind == "submit":
        argv.append("--yes")
    if extra:
        argv.extend(extra)
    return argv


def run_step(pkg, kind, dates, extra=None, env=None, dry_run=False, quiet=False,
             timeout=None):
    argv = command(pkg, kind, dates, extra)
    return util.run(argv, cwd=pkg.path, env=env or child_env(),
                    timeout=timeout, dry_run=dry_run, quiet=quiet), argv


def status_pkg(pkg, env=None):
    """Ask the package itself for its state (best effort)."""
    argv = [pkg.check, "status"]
    rc, out = util.run(argv, cwd=pkg.path, env=env or child_env(), timeout=120, quiet=True)
    return rc, out
