# -*- coding: utf-8 -*-
"""Check the published (GitHub Pages) dataset against the local export."""
from __future__ import print_function

import json
import urllib.request

DEFAULT_BASE = "https://liuanq26.github.io/checkhub/data"


def fetch_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "checkhub"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def compare(local_manifest, remote_manifest, label="data"):
    lines, issues = [], []
    lr = local_manifest.get("runs") or []
    rr = remote_manifest.get("runs") or []
    lines.append("  %-10s local %d run(s)  remote %d run(s)" % (label, len(lr), len(rr)))
    if len(rr) != len(lr):
        issues.append("%s: run count differs (%d vs %d)" % (label, len(rr), len(lr)))
    if rr and lr and (rr[0] != lr[0] or rr[-1] != lr[-1]):
        issues.append("%s: run range differs (%s..%s vs %s..%s)"
                      % (label, rr[0], rr[-1], lr[0], lr[-1]))
    ld = len(local_manifest.get("dates") or {})
    rd = len(remote_manifest.get("dates") or {})
    lines.append("  %-10s local %d date(s)  remote %d date(s)" % (label, ld, rd))
    if rd < ld:
        issues.append("%s: remote dates missing (%d < %d)" % (label, rd, ld))
    return lines, issues


def check_pages(cfg, base=None, local=None):
    base = (base or cfg.get("hub.pages_base") or DEFAULT_BASE).rstrip("/")
    local = local or cfg.public + "/data"
    lines, issues = [], []
    try:
        remote = fetch_json(base + "/manifest.json")
    except Exception as exc:
        return ["  remote: %s" % base], ["cannot fetch manifest: %s" % exc]
    lines.append("  remote: %s" % base)
    from . import util
    local_manifest = util.read_json(local + "/manifest.json") or {}
    if not local_manifest:
        return lines, ["local manifest missing: %s" % local]
    l2, i2 = compare(local_manifest, remote)
    lines += l2
    issues += i2
    runs = remote.get("runs") or []
    if runs:
        try:
            one = fetch_json(base + "/%d.json" % runs[0])
            if not one.get("histograms"):
                issues.append("run %d: no histograms on the page" % runs[0])
            else:
                lines.append("  run %d: %d histogram(s)" % (runs[0], len(one["histograms"])))
        except Exception as exc:
            issues.append("run %d fetch failed: %s" % (runs[0], exc))
    return lines, issues
