#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze2json.py — 在集群侧把 v1 直方图 JSON 预计算成 v2「已判读」JSON。

网页端只做绘图：拟合、硬阈值、历史带、judgment 全部在这里算好。
计算本身复用页面同一份 ``assets/core.js``（通过 node 运行），所以结果和
浏览器逐位一致，不存在“两份物理逻辑”。

    # 集群上（有 node 的节点，或 login 节点）
    python3 tools/analyze2json.py --indir data --outdir data-v2
    python3 tools/analyze2json.py --indir data --outdir data-v2 --check 95970-96020

    # 自定义参数（默认取 manifest.params / Parameter.txt）
    python3 tools/analyze2json.py --indir data --outdir data-v2 --m 200 --n 1.0

输入 v1：``manifest.json`` + ``<run>.json``（含 histograms）
输出 v2：``manifest.json``（带 ``analysis.bands/config/summary``）+ ``<run>.json``
          （保留 histograms，新增 ``analysis/judgment/advice``）
"""
from __future__ import print_function

import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.join(HERE, "analyze-node.js")


def find_node(explicit=None):
    if explicit:
        return explicit
    for name in ("node", "nodejs"):
        path = shutil.which(name)
        if path:
            return path
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="v1 histogram json -> v2 precomputed verdict json")
    ap.add_argument("--indir", required=True, help="v1 数据目录（含 manifest.json）")
    ap.add_argument("--outdir", required=True, help="v2 输出目录")
    ap.add_argument("--check", help="判定窗口 lo-hi；默认用 v1 manifest.checkRuns")
    ap.add_argument("--m", type=int, help="历史窗口（run 数）")
    ap.add_argument("--n", type=float, help="sigma 倍数")
    ap.add_argument("--minruns", type=int, help="最少历史样本")
    ap.add_argument("--band", type=float, help="最小相对带宽 min_rel_band")
    ap.add_argument("--node", help="node 可执行文件路径")
    ap.add_argument("--core", help="core.js 路径（默认 ../assets/core.js）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    indir = os.path.abspath(args.indir)
    outdir = os.path.abspath(args.outdir)
    if not os.path.isfile(os.path.join(indir, "manifest.json")):
        print("error: %s/manifest.json 不存在" % indir, file=sys.stderr)
        return 2
    if not os.path.isfile(NODE):
        print("error: 缺少 %s" % NODE, file=sys.stderr)
        return 2
    node = find_node(args.node)
    if not node:
        print("error: 找不到 node（analyze2json 需要 node 运行 core.js）。"
              "请装 nodejs，或用 --node 指定。", file=sys.stderr)
        return 2

    cmd = [node, NODE, "--indir", indir, "--outdir", outdir]
    if args.core:
        cmd += ["--core", os.path.abspath(args.core)]
    if args.check:
        cmd += ["--check", args.check]
    for flag, val in (("--m", args.m), ("--n", args.n), ("--minruns", args.minruns), ("--band", args.band)):
        if val is not None:
            cmd += [flag, str(val)]

    if not args.quiet:
        print("analyze: %s" % " ".join(cmd))
    rc = subprocess.call(cmd)
    if rc != 0:
        print("error: analyze-node.js 退出码 %d" % rc, file=sys.stderr)
        return rc

    man_path = os.path.join(outdir, "manifest.json")
    if not os.path.isfile(man_path):
        print("error: 没有生成 %s" % man_path, file=sys.stderr)
        return 2
    with open(man_path, "r", encoding="utf-8") as fh:
        man = json.load(fh)

    # 站点侧需要的附加字段（若 v1 里已有就保留）
    man.setdefault("env", "test")
    man["checkhub"] = True
    if not args.quiet:
        cfg = man.get("analysis", {}).get("config", {})
        print("analyze: v2 ok, runs=%d check=%d env=%s m=%s n=%s"
              % (len(man.get("runs") or []), len(man.get("checkRuns") or []),
                 man.get("env"), cfg.get("m"), cfg.get("n")))
        print("         -> %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
