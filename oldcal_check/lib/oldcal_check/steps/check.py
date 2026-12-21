"""step check：编译/运行取数程序，从 fitResults.txt 判异常。

历史统计直接读 result/plot/fitResults.txt（check_pdf.cpp 用 ios::app 追加，且启动时先读它
跳过已处理的 run），不依赖状态库。
"""
import math
import time
from bisect import bisect_left
from pathlib import Path
from shutil import which

from .. import params as paramfile
from ..utils import pdf as pdfutil
from ..utils import proc
from .base import StepError

# 页序，按 check_pdf.cpp 输出的 noise_<min>_<max>.pdf
PAGE_MAP = {
    "reso": 1, "pcms": 2, "pmean": 3, "ppos": 4, "pneg": 4,
    "bbeffRec": 5, "effDet2": 6, "effDet3": 6, "z0": 7,
}


def ensure_binary(ctx):
    cfg = ctx.cfg
    binary = cfg.check_binary
    source = cfg.check_source

    if not source.is_file():
        raise StepError("checker source not found: %s" % source)
    if binary.is_file() and binary.stat().st_mtime >= source.stat().st_mtime:
        return

    if ctx.dry:
        ctx.log.info("[dry-run] would compile %s" % source.name)
        return

    if which("root-config") is None:
        raise StepError("root-config not found, source your BOSS env first")

    cflags = proc.run("root-config --cflags", timeout=60)
    libs = proc.run("root-config --libs", timeout=60)
    if not (cflags.ok and libs.ok):
        raise StepError("root-config failed")

    binary.parent.mkdir(parents=True, exist_ok=True)
    cmd = (["g++"] + str(cfg.get("check.compile_flags", "")).split() + [source.name]
           + cflags.out.split() + libs.out.split())
    if cfg.get("check.lib_dir"):
        cmd += ["-L", str(cfg.get("check.lib_dir"))]
    cmd += str(cfg.get("check.link_libs", "")).split()
    cmd += ["-o", str(binary)]

    ctx.log.info("compiling %s -> %s" % (source.name, binary))
    res = proc.run(cmd, cwd=source.parent, timeout=1800,
                   log_file=cfg.logs_dir / "compile.log")
    if not res.ok:
        raise StepError("compile failed: %s" % res.tail(400))


def _floats(line):
    out = []
    for tok in line.split():
        try:
            out.append(float(tok))
        except ValueError:
            out.append(float("nan"))
    return out


def parse_fit_results(path):
    """fitResults.txt -> {run: {quantity: value}}；每个 run 5 行，追加式。"""
    path = Path(path)
    if not path.is_file():
        return {}
    lines = [l for l in path.read_text(errors="replace").splitlines() if l.strip()]
    out, i, total = {}, 0, len(lines)
    while i < total:
        toks = lines[i].split()
        if len(toks) >= 8 and toks[0].isdigit() and toks[1] in ("GOOD", "FAIL") and i + 4 < total:
            try:
                run = int(toks[0])
                head = [float(x) for x in toks[2:8]]
                l2, l3 = _floats(lines[i + 1]), _floats(lines[i + 2])
                l4, l5 = _floats(lines[i + 3]), _floats(lines[i + 4])
            except ValueError:
                i += 1
                continue

            def pick(seq, idx):
                return seq[idx] if len(seq) > idx else None

            out[run] = {
                "reso": head[0], "rms": head[1], "plab": head[2], "pcms": head[4],
                "pmean": pick(l2, 0), "ppos": pick(l2, 2), "pneg": pick(l2, 4),
                "effRec": pick(l3, 0), "bbeffRec": pick(l3, 2), "effCal": pick(l3, 4),
                "effDet1": pick(l4, 0), "effDet2": pick(l4, 2), "effDet3": pick(l4, 4),
                "noiseRatio": pick(l5, 0), "z0": pick(l5, 2), "z0sig": pick(l5, 4),
            }
            i += 5
        else:
            i += 1
    return out


def _valid(v):
    if v is None:
        return False
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return False
    return True


def evaluate(all_rows, params, date_runs, date):
    """对 date_runs 里每个 run 判异常；历史 = 全量 fitResults 里按 run 号前 m 个。"""
    anomalies = []
    min_runs = int(params.get("min_runs", 5))
    floor_frac = float(params.get("min_rel_band", 0.0))
    ordered = sorted(all_rows)

    for quantity, spec in params["quantities"].items():
        if not spec["enabled"]:
            continue
        window = int(spec["m"])
        k = float(spec["n"])
        series = [(r, all_rows[r][quantity]) for r in ordered
                  if quantity in all_rows[r] and _valid(all_rows[r][quantity])]
        run_index = [r for r, _ in series]
        values = [v for _, v in series]

        for run in date_runs:
            rec = all_rows.get(run)
            if not rec or quantity not in rec or not _valid(rec[quantity]):
                continue
            value = rec[quantity]
            pos = bisect_left(run_index, run)
            history = values[max(0, pos - window):pos]
            if len(history) < min_runs:
                continue
            mean = sum(history) / len(history)
            var = sum((x - mean) ** 2 for x in history) / max(len(history) - 1, 1)
            sigma = math.sqrt(var)
            low, high = mean - k * sigma, mean + k * sigma
            floor = abs(mean) * floor_frac
            if (high - low) < 2 * floor:
                low, high = mean - floor, mean + floor
            if value < low or value > high:
                anomalies.append({
                    "date": date, "run": run, "quantity": quantity,
                    "label": spec["label"], "value": value,
                    "mean": mean, "sigma": sigma, "low": low, "high": high,
                    "m": window, "n": k,
                })
    return anomalies


def _extract_pages(source, pages, outdir):
    out = []
    for page in sorted(set(pages)):
        target = outdir / ("p%d.pdf" % page)
        res = proc.run(["qpdf", "--empty", "--pages", str(source), str(page), "--", str(target)],
                       timeout=120)
        if res.ok and target.is_file():
            out.append(target)
    return out


def write_reports(ctx, date, anomalies, source_pdf, profile_name):
    cfg = ctx.cfg
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    txt = cfg.reports_dir / ("anomaly_%s.txt" % date)

    lines = []
    for a in anomalies:
        lines.append(
            "%s  %6d  %-11s %9.4f  out of [%.4f, %.4f]  mean %.4f  n=%.1f  m=%d"
            % (a["date"], a["run"], a["quantity"], a["value"], a["low"], a["high"],
               a["mean"], a["n"], a["m"])
        )
    if lines:
        txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif txt.is_file():
        txt.unlink()

    if not anomalies:
        return txt, None

    cover = cfg.logs_dir / "cover" / ("anomaly_%s.pdf" % date)
    head = ["oldcal-check anomalies", "date: %s" % date,
            "%d point(s) out of band" % len(anomalies)]
    for a in anomalies[:6]:
        head.append("%s %6d  %8.3f" % (a["quantity"], a["run"], a["value"]))
    if len(anomalies) > 6:
        head.append("... +%d more" % (len(anomalies) - 6))
    pdfutil.write_text_page(cover, head, 200 * 72 / 25.4, 127 * 72 / 25.4, font_size=18)

    parts = [cover]
    if source_pdf and Path(source_pdf).is_file() and profile_name == "noiseRun" and which("qpdf"):
        pages = [PAGE_MAP[a["quantity"]] for a in anomalies if a["quantity"] in PAGE_MAP]
        parts += _extract_pages(Path(source_pdf), pages, cfg.logs_dir / "cover")

    out = cfg.reports_dir / ("anomaly_%s.pdf" % date)
    tool, err = pdfutil.merge_pdfs(parts, out, log_file=cfg.logs_dir / "anomaly.log")
    if err:
        ctx.log.warn("anomaly pdf failed: %s" % err)
        return txt, None
    return txt, out


def run(ctx, date, runs):
    cfg = ctx.cfg
    profiles = cfg.get("check.profiles") or {}
    if not profiles:
        ctx.log.warn("no check.profiles configured, skip")
        return

    if not runs:
        ctx.log.warn("%s: no hist product, skip check" % date)
        return

    ensure_binary(ctx)
    binary = cfg.check_binary
    runmin, runmax = min(runs), max(runs)

    params = paramfile.load(Path(cfg.package) / "Parameter.txt", cfg.package)
    if params.get("error"):
        ctx.log.warn(params["error"])

    produced = {}
    for name, profile in profiles.items():
        hist_dir = cfg.result_dir / str(profile.get("hist_dir") or "hist")
        cwd = cfg.result_dir / str(profile["cwd"])
        cwd.mkdir(parents=True, exist_ok=True)
        out_name = str(profile["output"]).format(runmin=runmin, runmax=runmax)
        out_path = cwd / out_name

        if ctx.dry:
            ctx.log.info("[dry-run] (cd %s && %s %s %d %d)"
                         % (cwd, binary, hist_dir, runmin, runmax))
            continue

        started = time.time()
        res = proc.run([str(binary), str(hist_dir), str(runmin), str(runmax)],
                       cwd=cwd, timeout=float(cfg.get("check.timeout", 7200)),
                       log_file=cfg.logs_dir / ("check_%s_%s.log" % (name, date)))
        if not res.ok or not out_path.is_file():
            ctx.log.warn("%s/%s: check failed rc=%d %s"
                         % (date, name, res.rc, res.tail(200)))
            continue
        produced[name] = out_path
        ctx.log.info("%s: %s -> %s (%.0f KB, %.0fs)"
                     % (date, name, out_path.name, out_path.stat().st_size / 1024.0,
                        time.time() - started))

    if ctx.dry or not produced:
        return

    first = list(profiles.keys())[0]
    fit_results = cfg.result_dir / str(profiles[first]["cwd"]) / "fitResults.txt"
    rows = parse_fit_results(fit_results)
    if not rows:
        ctx.log.warn("%s: no fitResults.txt, numeric check skipped" % date)
        return

    date_runs = [r for r in sorted(rows) if runmin <= r <= runmax]
    anomalies = evaluate(rows, params, date_runs, date)
    txt, pdf = write_reports(ctx, date, anomalies, produced.get(first), first)

    if anomalies:
        for a in anomalies:
            ctx.log.warn("%s run %d  %-11s %8.3f  out of [%.3f, %.3f]  mean %.3f n=%.1f m=%d"
                         % (a["date"], a["run"], a["quantity"], a["value"], a["low"],
                            a["high"], a["mean"], a["n"], a["m"]))
        ctx.log.warn("%s: %d anomaly(s) -> %s%s"
                     % (date, len(anomalies), txt, "" if pdf is None else " , %s" % pdf))
    else:
        ctx.log.info("%s: all enabled quantities within band (m=%d, n=%.1f)"
                     % (date, int(params.get("m", 200)), float(params.get("n", 1.0))))
