#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply the checkhub site patches to a site checkout (idempotent).

    python3 patches/apply_site_patches.py state/site

Fixes:
  1. ?load=data-oldcal must stay a *string* (it used to be parsed as a
     number and folded back to "data").
  2. run -> date comes from manifest.dates when the dataset provides it,
     instead of the linear ANCHOR_RUN/ANCHOR_YMD estimate.
  3. optional: keep the four date boxes in sync after a dataset is loaded.

The canonical artefact is patches/0001-site-dates-and-load.patch, which is
what the state/site clone currently carries; this script only makes a fresh
clone behave the same and keeps dist/ in step with assets/.
"""
import io
import os
import sys

PATCHES = [
    ("load-not-numeric",
     '    ["start", "end", "checkStart", "checkEnd", "m", "n", "minRuns", "minBand", "load"].forEach(function (k) {',
     '    ["start", "end", "checkStart", "checkEnd", "m", "n", "minRuns", "minBand"].forEach(function (k) {'),
    ("load-is-string",
     '    if (q.get("load")) s.source = "disk";',
     '    if (q.get("load")) { s.source = "disk"; s.load = q.get("load"); }'),
    ("date-map-var",
     '  var ANCHOR_RUN = 94200, ANCHOR_YMD = "260101";',
     '  var ANCHOR_RUN = 94200, ANCHOR_YMD = "260101";\n  var DATE_MAP = {};   /* checkhub: run -> YYMMDD from manifest.dates */'),
    ("date-of-run",
     '  function dateOfRun(run) { return daysYmd(ymdDays(ANCHOR_YMD) + (parseInt(run, 10) - ANCHOR_RUN)); }',
     '  function dateOfRun(run) {\n'
     '    var key = String(parseInt(run, 10));\n'
     '    if (DATE_MAP && DATE_MAP[key]) return DATE_MAP[key];\n'
     '    return daysYmd(ymdDays(ANCHOR_YMD) + (parseInt(run, 10) - ANCHOR_RUN));\n'
     '  }'),
    ("date-map-load",
     '      .then(function (manifest) {\n'
     '        var names = Object.keys(manifest.files || {}).map(function (k) { return manifest.files[k]; });',
     '      .then(function (manifest) {\n'
     '        if (manifest && manifest.dates) DATE_MAP = manifest.dates;\n'
     '        var names = Object.keys(manifest.files || {}).map(function (k) { return manifest.files[k]; });'),
    ("date-refresh",
     '          if (ds.missing) toast("清单里有 " + ds.missing + " 个 run 的文件没读到");\n'
     '          return ds;',
     '          if (ds.missing) toast("清单里有 " + ds.missing + " 个 run 的文件没读到");\n'
     '          if (state.settings) {\n'
     '            state.settings.startDate = dateOfRun(state.settings.start);\n'
     '            state.settings.endDate = dateOfRun(state.settings.end);\n'
     '            state.settings.checkStartDate = dateOfRun(state.settings.checkStart);\n'
     '            state.settings.checkEndDate = dateOfRun(state.settings.checkEnd);\n'
     '            if (typeof applyToForm === "function") applyToForm(state.settings);\n'
     '          }\n'
     '          return ds;'),
]


def read(path):
    with io.open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def already(text):
    return "DATE_MAP" in text and 's.load = q.get("load")' in text


def apply_to(text):
    applied, skipped = [], []
    for tag, old, new in PATCHES:
        if new in text:
            skipped.append(tag)
            continue
        if old not in text:
            raise SystemExit("anchor %r not found (site version changed?)" % tag)
        text = text.replace(old, new, 1)
        applied.append(tag)
    return text, applied, skipped


def main(argv):
    root = argv[1] if len(argv) > 1 else "state/site"
    src = os.path.join(root, "assets", "shared.js")
    if not os.path.isfile(src):
        raise SystemExit("no %s" % src)
    text = read(src)
    if already(text):
        print("%s: already patched (%d markers)" % (src, text.count("DATE_MAP")))
    else:
        text, applied, skipped = apply_to(text)
        write(src, text)
        print("%s: applied %d patch(es)" % (src, len(applied)))
    dst = os.path.join(root, "dist", "assets", "shared.js")
    if os.path.isfile(dst) and read(dst) != text:
        write(dst, text)
        print("%s: synced from assets/" % dst)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
