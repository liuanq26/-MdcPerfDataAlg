# -*- coding: utf-8 -*-
"""Export package results into the JSON contract consumed by the web page.

The heavy lifting is done by the site's own ``tools/root2json.py``; this
module adds the checkhub extras (dates, params, env, packages) and keeps
``public/index.json`` (the dataset directory) in sync.
"""
from __future__ import print_function

import os
import sys

from . import params as params_mod
from . import runner, util

SAFE_DATASET = "data"


def dataset_dir_name(cfg, pkg_name):
    default = cfg.get("hub.default_dataset") or "noise"
    return SAFE_DATASET if pkg_name == default else SAFE_DATASET + "-" + pkg_name


def compress_dates(run_dates):
    """{run: 'YYMMDD'} -> [[from, to, 'YYMMDD'], ...]"""
    ranges = []
    items = sorted(run_dates.items())
    for run, date in items:
        if ranges and ranges[-1][2] == date and ranges[-1][1] == run - 1:
            ranges[-1][1] = run
        else:
            ranges.append([run, run, date])
    return ranges


def export_package(pkg, cfg, lo, hi, outdir=None, db=None, dry_run=False, quiet=False,
                   params=None, analyze=True):
    tool = os.path.join(cfg.site, "tools", "root2json.py")
    if not os.path.isfile(tool):
        return None, "site tool missing: %s" % tool
    if not os.path.isdir(pkg.hist_dir):
        return None, "hist dir missing: %s" % pkg.hist_dir
    outdir = outdir or os.path.join(cfg.public, dataset_dir_name(cfg, pkg.name))

    argv = [sys.executable, tool,
            "--indir", pkg.hist_dir,
            "--outdir", outdir,
            "--range", "%d-%d" % (int(lo), int(hi))]
    fit = os.path.join(pkg.result, "plot", "fitResults.txt")
    if os.path.isfile(fit):
        argv += ["--fitresults", fit]
    if quiet:
        argv.append("--quiet")

    rc, out = util.run(argv, env=runner.child_env(), dry_run=dry_run,
                       quiet=quiet, timeout=3600)
    if dry_run:
        return {"dry_run": True, "cmd": argv}, None
    if rc != 0:
        return None, "root2json failed (rc=%d)" % rc

    manifest_path = os.path.join(outdir, "manifest.json")
    man = util.read_json(manifest_path)
    if not man:
        return None, "no manifest written in %s" % outdir

    # root2json writes every hist<run>.root it finds; keep only the window
    keep = [r for r in man.get("runs") or [] if int(lo) <= int(r) <= int(hi)]
    for run in man.get("runs") or []:
        if run not in keep:
            try:
                os.remove(os.path.join(outdir, "%d.json" % run))
            except OSError:
                pass
    man["runs"] = keep
    man["files"] = dict((str(r), "%d.json" % r) for r in keep)
    man["counts"] = dict(man.get("counts") or {}, runs=len(keep))

    # ---- extras --------------------------------------------------------
    p = params_mod.parse_file(pkg.params_file)
    dates = {}
    if db is not None:
        dates = db.dates_in_range(pkg.name, lo, hi)
    man["env"] = cfg.data_class
    man["checkhub"] = True
    man["packages"] = [pkg.name]
    man["title"] = pkg.title
    man["generated"] = util.iso()
    man["dates"] = dict((str(k), v) for k, v in sorted(dates.items()))
    man["dateRanges"] = compress_dates(dates)
    man["params"] = params_mod.summary(p)
    man["pages"] = pkg.pages
    util.write_json(manifest_path, man)

    # ---- 预计算：v1 直方图 -> v2 判读结果（集群侧，node 跑 core.js）----
    notes = []
    analyzed = False
    if analyze:
        tool2 = os.path.join(cfg.root, "tools", "analyze2json.py")
        core = os.path.join(cfg.site, "assets", "core.js")
        if not os.path.isfile(tool2):
            notes.append("analyze2json missing: %s" % tool2)
        else:
            argv2 = [sys.executable, tool2, "--indir", outdir, "--outdir", outdir,
                     "--check", "%d-%d" % (int(lo), int(hi))]
            if os.path.isfile(core):
                argv2 += ["--core", core]
            if params:
                for flag, key in (("--m", "m"), ("--n", "n"),
                                  ("--minruns", "minruns"), ("--band", "band")):
                    if params.get(key) is not None:
                        argv2 += [flag, str(params[key])]
            if quiet:
                argv2.append("--quiet")
            rc2, _ = util.run(argv2, env=runner.child_env(), dry_run=dry_run,
                              quiet=quiet, timeout=3600)
            if rc2 != 0:
                notes.append("analyze2json failed (rc=%d); dataset stays v1" % rc2)
            else:
                analyzed = True
                man = util.read_json(manifest_path) or man

    runs = man.get("runs") or []
    size = sum(os.path.getsize(os.path.join(outdir, f)) for f in os.listdir(outdir)
               if f.endswith(".json"))
    return {"pkg": pkg.name, "outdir": outdir, "runs": len(runs),
            "run_range": [min(runs), max(runs)] if runs else [],
            "bytes": size, "dates": len(dates),
            "analyzed": analyzed, "notes": notes}, None


def build_index(cfg, dataset_specs=None):
    """Write public/index.json from the manifests found under public/."""
    public = cfg.public
    datasets = []
    if os.path.isdir(public):
        for name in sorted(os.listdir(public)):
            folder = os.path.join(public, name)
            if not os.path.isdir(folder) or not name.startswith("data"):
                continue
            man = util.read_json(os.path.join(folder, "manifest.json"))
            if not man:
                continue
            runs = man.get("runs") or []
            datasets.append({
                "name": (man.get("packages") or [name])[0],
                "path": name,
                "runs": [min(runs), max(runs)] if runs else [],
                "count": len(runs),
                "env": man.get("env", cfg.data_class),
                "runsCheck": man.get("checkRuns") or [],
                "generated": man.get("generated"),
            })
    index = {
        "schema": "checkhub/v1",
        "generated": util.iso(),
        "env": cfg.data_class,
        "datasets": datasets,
    }
    util.write_json(os.path.join(public, "index.json"), index)
    return index


def verify_public(cfg):
    """Sanity-check every dataset under public/ against its manifest.

    Returns (summary_lines, issues).  A non-empty issues list means the page
    would show a broken or partially empty dataset.
    """
    public = cfg.public
    lines, issues = [], []
    index = util.read_json(os.path.join(public, "index.json")) or {}
    datasets = index.get("datasets") or []
    if not datasets:
        issues.append("public/index.json missing or empty")
    for ds in datasets:
        folder = os.path.join(public, ds["path"])
        man = util.read_json(os.path.join(folder, "manifest.json"))
        label = ds.get("path")
        if not man:
            issues.append("%s: manifest.json missing" % label)
            continue
        runs = man.get("runs") or []
        files = man.get("files") or {}
        check = man.get("checkRuns") or []
        dates = man.get("dates") or {}
        if not runs:
            issues.append("%s: no runs" % label)
        if len(files) != len(runs):
            issues.append("%s: files=%d but runs=%d" % (label, len(files), len(runs)))
        missing = [r for r in runs
                   if not os.path.isfile(os.path.join(folder, files.get(str(r), "")))]
        if missing:
            issues.append("%s: %d run json missing (first %s)" % (label, len(missing), missing[0]))
        outside = [r for r in check if r not in runs]
        if outside:
            issues.append("%s: %d checkRuns outside runs (first %s)" % (label, len(outside), outside[0]))
        undated = [r for r in check if str(r) not in dates]
        if undated:
            issues.append("%s: %d checkRuns without date (first %s)" % (label, len(undated), undated[0]))
        empty = []
        for run in runs[:5] + runs[-5:]:
            data = util.read_json(os.path.join(folder, files.get(str(run), "")))
            if not data or not data.get("histograms"):
                empty.append(run)
        if empty:
            issues.append("%s: run json without histograms: %s" % (label, empty[:3]))
        size = sum(os.path.getsize(os.path.join(folder, f))
                   for f in os.listdir(folder) if f.endswith(".json"))
        lines.append("  %-12s %3d run(s) %s..%s  check %d  dates %d  %.1f KB"
                     % (label, len(runs), runs[0] if runs else "-", runs[-1] if runs else "-",
                        len(check), len(dates), size / 1024.0))
    return lines, issues
