# -*- coding: utf-8 -*-
"""Small helpers: json io, hashing, subprocess, time."""
from __future__ import print_function

import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

FMT = "%Y-%m-%dT%H:%M:%S"


def now():
    return datetime.datetime.now()


def iso(dt=None):
    return (dt or now()).strftime(FMT)


def parse_iso(text):
    return datetime.datetime.strptime(text, FMT)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path, obj, indent=None):
    """Atomic write: temp file in the same directory, then rename."""
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=indent,
                      separators=(",", ": ") if indent else (",", ":"))
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def mkdirs(path):
    if path and not os.path.isdir(path):
        os.makedirs(path)


def run(argv, cwd=None, env=None, timeout=None, dry_run=False, quiet=False):
    """Run a command; returns (rc, output). rc 0/127 style, never raises."""
    printable = " ".join(argv)
    if dry_run:
        print("  [dry-run] %s%s" % (printable, ("  (cwd=%s)" % cwd) if cwd else ""))
        return 0, ""
    try:
        proc = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True)
        out = proc.stdout or ""
        if out and not quiet:
            sys.stdout.write(out)
            if not out.endswith("\n"):
                sys.stdout.write("\n")
        return proc.returncode, out
    except FileNotFoundError:
        return 127, "%s: command not found" % argv[0]
    except subprocess.TimeoutExpired as exc:
        return 124, "timeout after %ss: %s" % (timeout, printable)
    except Exception as exc:                      # pragma: no cover
        return 1, "%s: %s" % (printable, exc)


def which(name):
    return shutil.which(name)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0
