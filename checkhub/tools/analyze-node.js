#!/usr/bin/env node
/* =========================================================================
 * analyze-node.js — 集群侧预计算：v1 直方图 JSON  ->  v2 「已判读」JSON
 *
 * 网页端不再做拟合/判异，只按 JSON 绘图。计算用的是页面同一份 assets/core.js
 * （node 里 require 进来），所以结果与浏览器逐位一致，不需要重写物理逻辑。
 *
 * 用法：
 *   node tools/analyze-node.js --indir data --outdir data-v2 \
 *        [--check 94207-94208] [--m 200] [--n 1.0] [--minruns 5] [--band 0.01]
 *
 * 输入：<indir>/manifest.json + <indir>/<run>.json（v1，schema 1，带 histograms）
 * 输出：<outdir>/<run>.json（v2：保留 histograms + analysis/judgment/advice）
 *       <outdir>/manifest.json（v2：analysis.bands / config / summary）
 * ========================================================================= */
"use strict";

const fs = require("fs");
const path = require("path");

const CORE = require(path.resolve(arg("--core", path.join(__dirname, "..", "assets", "core.js"))));

function arg(name, def) {
  const i = process.argv.indexOf(name);
  return i >= 0 && i + 1 < process.argv.length ? process.argv[i + 1] : def;
}
function num(v, def) {
  const n = parseFloat(v);
  return isFinite(n) ? n : def;
}

const indir = path.resolve(arg("--indir", "data"));
const outdir = path.resolve(arg("--outdir", "data-v2"));

function readJson(p) {
  return JSON.parse(fs.readFileSync(p, "utf8"));
}

const manPath = path.join(indir, "manifest.json");
if (!fs.existsSync(manPath)) {
  console.error("analyze: missing " + manPath);
  process.exit(2);
}
const man = readJson(manPath);
const files = man.files || {};
const byRun = {};
const runs = [];
let failed = 0;

Object.keys(files).forEach(function (k) {
  const file = path.join(indir, files[k]);
  if (!fs.existsSync(file)) {
    failed++;
    return;
  }
  let obj;
  try {
    obj = readJson(file);
  } catch (e) {
    failed++;
    return;
  }
  const run = parseInt(obj.run, 10);
  if (!isFinite(run)) return;
  byRun[run] = {
    run: run,
    source: obj.source || "",
    reference: obj.reference || null,
    histograms: obj.histograms || {}
  };
  runs.push(run);
});
runs.sort(function (a, b) { return a - b; });
if (!runs.length) {
  console.error("analyze: no run json under " + indir);
  process.exit(2);
}

let checkRuns = (man.checkRuns && man.checkRuns.length)
  ? man.checkRuns.filter(function (r) { return byRun[r]; })
  : runs.slice();
const rangeArg = arg("--check", "");
if (rangeArg) {
  const m = /^\s*(\d+)\s*[-:]\s*(\d+)\s*$/.exec(rangeArg);
  if (!m) {
    console.error("analyze: --check must look like 94207-94208");
    process.exit(2);
  }
  const lo = Math.min(+m[1], +m[2]), hi = Math.max(+m[1], +m[2]);
  checkRuns = runs.filter(function (r) { return r >= lo && r <= hi; });
}
if (!checkRuns.length) checkRuns = runs.slice();

const cfg = CORE.defaultConfig();
const params = man.params || {};
cfg.m = Math.max(1, Math.round(num(arg("--m", params.m != null ? params.m : cfg.m), cfg.m)));
cfg.n = num(arg("--n", params.n != null ? params.n : cfg.n), cfg.n);
cfg.minRuns = Math.max(1, Math.round(num(arg("--minruns", params.minRuns != null ? params.minRuns : cfg.minRuns), cfg.minRuns)));
cfg.minRelBand = Math.max(0, num(arg("--band", params.minRelBand != null ? params.minRelBand : cfg.minRelBand), cfg.minRelBand));

const ds = { byRun: byRun, runs: runs, checkRuns: checkRuns, source: man.source || indir };
const out = CORE.analyzeDataset(ds, cfg);

if (!fs.existsSync(outdir)) fs.mkdirSync(outdir, { recursive: true });

function writeJson(p, obj) {
  fs.writeFileSync(p, JSON.stringify(obj), "utf8");
}

const filesOut = {};
let bytes = 0;
runs.forEach(function (run) {
  const res = out.results[run];
  const rec = {
    schema: 2,
    run: run,
    source: byRun[run].source,
    reference: byRun[run].reference,
    histograms: byRun[run].histograms,
    analysis: {
      values: res.analysis.values,
      errors: res.analysis.errors || null,
      flags: res.analysis.flags,
      fits: res.analysis.fits || null,
      quality: res.analysis.quality || null
    },
    judgment: res.judgment,
    advice: res.advice
  };
  const name = run + ".json";
  const text = JSON.stringify(rec);
  fs.writeFileSync(path.join(outdir, name), text, "utf8");
  filesOut[String(run)] = name;
  bytes += Buffer.byteLength(text);
});

const bands = out.eval.bands;
const byRunLight = {};
runs.forEach(function (run) {
  const a = out.eval.byRun[run];
  byRunLight[run] = { values: a.values, errors: a.errors || null };
});

const v2 = Object.assign({}, man, {
  schema: 2,
  generated: new Date().toISOString().slice(0, 19),
  checkRuns: checkRuns,
  files: filesOut,
  counts: { runs: runs.length, failed: failed },
  engine: "core.js@node",
  analysis: {
    version: 2,
    computedAt: new Date().toISOString().slice(0, 19),
    engine: "core.js@node",
    config: {
      m: cfg.m, n: cfg.n, minRuns: cfg.minRuns, minRelBand: cfg.minRelBand,
      enabled: cfg.enabled
    },
    runs: out.eval.runs,
    bands: bands,
    byRun: byRunLight,
    summary: out.summary,
    elapsedMs: Math.round(out.elapsedMs)
  }
});
writeJson(path.join(outdir, "manifest.json"), v2);

/* ------------------------------------------------------------------ *
 * 三个派生 JSON：params（用的参数）/ results（检查结果）/ plots（绘图数据）
 * 网页读这三个就够画图，不必再碰 manifest.analysis。
 * ------------------------------------------------------------------ */
const generated = new Date().toISOString().slice(0, 19);

const paramsJson = {
  schema: 1,
  generated: generated,
  source: man.paramsSource || "Parameter.txt",
  m: cfg.m,
  n: cfg.n,
  minRuns: cfg.minRuns,
  minRelBand: cfg.minRelBand,
  enabled: cfg.enabled,
  packages: man.packages || [],
  dateRanges: man.dateRanges || [],
  dates: man.dates || {}
};
writeJson(path.join(outdir, "params.json"), paramsJson);

const resultsJson = {
  schema: 1,
  generated: generated,
  runs: runs,
  checkRuns: checkRuns,
  summary: out.summary.counts,
  results: {}
};
runs.forEach(function (run) {
  const res = out.results[run];
  resultsJson.results[run] = {
    values: res.analysis.values,
    errors: res.analysis.errors || null,
    flags: res.analysis.flags,
    judgment: res.judgment,
    advice: res.advice
  };
});
writeJson(path.join(outdir, "results.json"), resultsJson);

/* 图定义：与页面上原来的 figures 一一对应（calib 7 张 + noise 2 张） */
const FIGURES = [
  { pkg: "calib", id: "reso", title: "Spatial resolution", unit: "\u00b5m", y: [100, 130],
    series: [{ id: "reso", label: "Spatial resolution" }] },
  { pkg: "calib", id: "pcms", title: "\u03c3P", unit: "MeV/c", y: [0, 30],
    series: [{ id: "pcms", label: "\u03c3P" }] },
  { pkg: "calib", id: "pmean", title: "P \u5747\u503c", unit: "GeV/c", y: [1.82, 2.5],
    series: [{ id: "pmean", label: "P \u5747\u503c" }] },
  { pkg: "calib", id: "pposneg", title: "e\u207a / e\u207b \u52a8\u91cf", unit: "GeV/c", y: [1.82, 2.5],
    series: [{ id: "ppos", label: "e\u207a" }, { id: "pneg", label: "e\u207b" }] },
  { pkg: "calib", id: "bbeffRec", title: "effmdcrec", unit: "", y: [0, 1],
    series: [{ id: "bbeffRec", label: "effmdcrec" }] },
  { pkg: "calib", id: "hiteff", title: "Hit efficiency", unit: "", y: [0, 1],
    series: [{ id: "effDet2", label: "Step" }, { id: "effDet3", label: "Outer" }] },
  { pkg: "calib", id: "z0", title: "z0", unit: "mm", y: [-10, 10],
    series: [{ id: "z0", label: "z0" }] },
  { pkg: "noise", id: "occ-tq", title: "T&Q match \u540e\u7684\u566a\u58f0\u5360\u6709\u7387", unit: "", y: [0, 0.1],
    series: [{ id: "occStp", label: "occStp (Step)" }, { id: "occOut", label: "occOut (Outer)" }] },
  { pkg: "noise", id: "occ-t", title: "T \u901a\u9053\u566a\u58f0\u5360\u6709\u7387", unit: "", y: [0, 0.1],
    series: [{ id: "occStp_T", label: "occStp_T (Step)" }, { id: "occOut_T", label: "occOut_T (Outer)" }] }
];

const plotsJson = { schema: 1, generated: generated, checkRuns: checkRuns, figures: [] };
FIGURES.forEach(function (fig) {
  const item = { pkg: fig.pkg, id: fig.id, title: fig.title, unit: fig.unit, yRange: fig.y, series: [] };
  fig.series.forEach(function (s) {
    const points = [];
    runs.forEach(function (run) {
      const a = out.eval.byRun[run];
      const v = a.values[s.id];
      if (!isFinite(v)) return;
      const b = bands[s.id] && bands[s.id][run];
      points.push({
        run: run,
        value: v,
        err: a.errors ? a.errors[s.id] : null,
        low: b && b.status !== "insufficient" ? b.low : null,
        high: b && b.status !== "insufficient" ? b.high : null,
        status: b ? b.status : "na"
      });
    });
    item.series.push({ id: s.id, label: s.label, points: points });
  });
  plotsJson.figures.push(item);
});
writeJson(path.join(outdir, "plots.json"), plotsJson);

console.log("analyze: " + runs.length + " run(s) -> " + outdir +
  " (" + (bytes / 1024).toFixed(1) + " KB), check " + checkRuns.length +
  ", bands " + Object.keys(bands).length);
console.log("  summary: " + JSON.stringify(out.summary.counts));
if (failed) console.log("  missing json: %d", failed);
