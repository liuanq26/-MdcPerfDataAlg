"""站点补丁：?load 字符串、manifest.dates 真实日期、测试徽标。"""
from pathlib import Path

from . import runner
from .exporter import ensure_site

REPLACEMENTS = [
    ('["start", "end", "checkStart", "checkEnd", "m", "n", "minRuns", "minBand", "load"]',
     '["start", "end", "checkStart", "checkEnd", "m", "n", "minRuns", "minBand"]'),
    ('if (q.get("load")) s.source = "disk";',
     'if (q.get("load")) { s.source = "disk"; s.load = q.get("load"); }'),
    ('var ANCHOR_RUN = 94200, ANCHOR_YMD = "260101";',
     'var ANCHOR_RUN = 94200, ANCHOR_YMD = "260101";\n  var DATE_MAP = {};'),
    ('function dateOfRun(run) { return daysYmd(ymdDays(ANCHOR_YMD) + (parseInt(run, 10) - ANCHOR_RUN)); }',
     'function dateOfRun(run) {\n'
     '    var key = String(parseInt(run, 10));\n'
     '    if (DATE_MAP && DATE_MAP[key]) return DATE_MAP[key];\n'
     '    return daysYmd(ymdDays(ANCHOR_YMD) + (parseInt(run, 10) - ANCHOR_RUN));\n'
     '  }\n'
     '  function refreshDates() {\n'
     '    if (typeof document === "undefined") return;\n'
     '    [["#startRun","#startDate"],["#endRun","#endDate"],'
     '["#checkStartRun","#checkStartDate"],["#checkEndRun","#checkEndDate"]]'
     '.forEach(function (pair) {\n'
     '      var r = $(pair[0]), d = $(pair[1]);\n'
     '      if (r && d && r.value !== "") d.value = dateOfRun(r.value);\n'
     '    });\n'
     '  }'),
    ('var manifest = manifests[0] || null;',
     'var manifest = manifests[0] || null;\n'
     '    DATE_MAP = (manifest && manifest.dates) ? manifest.dates : {};\n'
     '    if (manifest && manifest.runs && manifest.runs.length && typeof document !== "undefined") {\n'
     '      var lo = Math.min.apply(null, manifest.runs), hi = Math.max.apply(null, manifest.runs);\n'
     '      var sr = parseInt(($("#startRun") || {}).value, 10), er = parseInt(($("#endRun") || {}).value, 10);\n'
     '      if (!(sr <= hi && er >= lo)) {\n'
     '        if ($("#startRun")) $("#startRun").value = lo;\n'
     '        if ($("#endRun")) $("#endRun").value = hi;\n'
     '        if ($("#checkStartRun")) $("#checkStartRun").value = lo;\n'
     '        if ($("#checkEndRun")) $("#checkEndRun").value = hi;\n'
     '      }\n'
     '    }\n'
     '    if (manifest) refreshDates();'),
    ('function setBadge(text, live) {',
     'function setBadge(text, live) {\n'
     '    if (state.dataset && state.dataset.manifest && '
     'state.dataset.manifest.env === "test" && String(text).indexOf("测试") !== 0) '
     'text = "测试 · " + text;'),
]


def patch(hub, dry=False):
    site = ensure_site(hub, dry=dry)
    path = site / "assets" / "shared.js"
    if not path.is_file():
        raise SystemExit("shared.js not found: %s" % path)
    text = path.read_text(encoding="utf-8")
    if "DATE_MAP" in text:
        print("site already patched")
        return 0

    for old, new in REPLACEMENTS:
        if old not in text:
            print("WARN: pattern not found, skipped: %s" % old[:60])
            continue
        text = text.replace(old, new, 1)

    if dry:
        print("[dry] would patch %s" % path)
        return 0
    path.write_text(text, encoding="utf-8")

    rc, diff = runner.run(["git", "-C", str(site), "diff", "--", "assets/shared.js"],
                          timeout=60)
    patch_dir = hub.base / "patches"
    patch_dir.mkdir(parents=True, exist_ok=True)
    (patch_dir / "site-dates.patch").write_text(diff or "", encoding="utf-8")
    print("patched: %s" % path)
    print("diff -> %s" % (patch_dir / "site-dates.patch"))
    return 0
