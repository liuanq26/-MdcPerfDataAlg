# -*- coding: utf-8 -*-
"""Background daemon: consumes triggers, schedules and collects batches."""
from __future__ import print_function

import os
import signal
import subprocess
import sys
import time
import fcntl

from . import config as config_mod
from . import discover, runner, scheduler, shim, trigger, util


def pidfile(cfg):
    return os.path.join(cfg.state, "daemon.pid")


def logfile(cfg):
    return os.path.join(cfg.state, "logs", "daemon.log")


def read_pid(cfg):
    try:
        with open(pidfile(cfg)) as fh:
            return int(fh.read().strip())
    except Exception:
        return None


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def status(cfg):
    pid = read_pid(cfg)
    return {"running": alive(pid), "pid": pid, "log": logfile(cfg),
            "heartbeat": util.read_json(os.path.join(cfg.state, "heartbeat.json"))}


def start(cfg):
    st = status(cfg)
    if st["running"]:
        print("daemon already running (pid %s)" % st["pid"])
        return 1
    util.mkdirs(os.path.dirname(logfile(cfg)))
    env = dict(os.environ)
    env["CHECKHUB_HOME"] = cfg.root
    env["CHECKHUB_CONFIG"] = cfg.path
    argv = [sys.executable, "-m", "checkhub.daemon", "run"]
    log = open(logfile(cfg), "ab")
    proc = subprocess.Popen(argv, cwd=cfg.root, env=env, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=log, start_new_session=True)
    util.mkdirs(cfg.state)
    with open(pidfile(cfg), "w") as fh:
        fh.write(str(proc.pid))
    print("daemon started (pid %d), log %s" % (proc.pid, logfile(cfg)))
    return 0


def stop(cfg):
    st = status(cfg)
    if not st["running"]:
        print("daemon not running")
        return 1
    try:
        os.kill(st["pid"], signal.SIGTERM)
    except OSError:
        pass
    for _ in range(50):
        if not alive(st["pid"]):
            break
        time.sleep(0.2)
    if alive(st["pid"]):
        print("daemon still stopping; pidfile retained")
        return 1
    try:
        os.remove(pidfile(cfg))
    except OSError:
        pass
    print("daemon stopped")
    return 0


def run(cfg=None, once=False, dry_run=False):
    cfg = cfg or config_mod.Config()
    util.mkdirs(cfg.state)
    lock = open(os.path.join(cfg.state, "daemon.lock"), "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise RuntimeError("another daemon holds the execution lock")
    try:
        with open(pidfile(cfg), "w") as fh:
            fh.write(str(os.getpid()))
        return _run(cfg, once=once, dry_run=dry_run)
    finally:
        if read_pid(cfg) == os.getpid():
            os.unlink(pidfile(cfg))
        lock.close()


def _run(cfg=None, once=False, dry_run=False):
    cfg = cfg or config_mod.Config()
    util.mkdirs(cfg.state)
    # Use the actual launch environment, not a stale env.json (which can also
    # contain credentials). Source BOSS before starting the daemon.
    util.write_json(os.path.join(cfg.state, "daemon.json"),
                    {"pid": os.getpid(), "started": util.iso(), "host": os.uname()[1]})
    tick = int(cfg.get("scheduler.tick_sec") or 30)
    print("checkhub daemon pid=%d root=%s tick=%ss" % (os.getpid(), cfg.root, tick))
    while True:
        try:
            packages, errors = discover.discover(cfg)
            for err in errors:
                print("discover: %s" % err)
            db = _open_db(cfg)
            # Legacy fan-out can submit unreviewed jobs. Explicit-date API queue
            # is the default; legacy processing requires an explicit opt-in.
            if cfg.get("scheduler.legacy_triggers", False) and trigger.pending(cfg):
                scheduler.process_trigger_files(cfg, packages, db, dry_run=dry_run)
            if cfg.get("scheduler.legacy_triggers", False):
                scheduler.run_due(cfg, packages, db, dry_run=dry_run)
            db.close()
            if not dry_run:
                from . import requests
                requests.execute_tick(cfg)
            util.write_json(os.path.join(cfg.state, "heartbeat.json"),
                            {"pid": os.getpid(), "last_tick": util.iso()})
        except Exception as exc:                     # pragma: no cover
            print("daemon loop error: %s" % exc)
        if once:
            break
        time.sleep(tick)


def _open_db(cfg):
    from . import rundb
    return rundb.RunDB(os.path.join(cfg.state, "hub.db"))


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    action = argv[0] if argv else "run"
    cfg = config_mod.Config()
    if action == "run":
        run(cfg, once="--once" in argv, dry_run="--dry-run" in argv)
        return 0
    if action == "start":
        return start(cfg)
    if action == "stop":
        return stop(cfg)
    if action == "status":
        print(status(cfg))
        return 0
    print("usage: daemon [start|stop|status|run]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
