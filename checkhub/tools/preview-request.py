#!/usr/bin/env python3
"""Render submission-review copies only; never invokes a scheduler or package CLI."""
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
from checkhub import config, requests


def main(request_id):
    cfg = config.Config()
    store = requests.Store(cfg)
    try:
        request = store.get(request_id)
    finally:
        store.close()
    pkg = requests.package(cfg, request["payload"]["package"])
    template_path = os.path.join(pkg.path, "templates", "rec.txt.j2")
    with open(template_path) as fh:
        template = fh.read()
    output = os.path.join(cfg.state, "requests", request_id, "preview")
    for date in request["plan"]["dates"]:
        by_run = defaultdict(list)
        for item in date["inputs"]:
            run = int(__import__("re").search(r"run_(\d+)_GBB", item["path"]).group(1))
            by_run[run].append(item["path"])
        folder = os.path.join(output, date["date"])
        os.makedirs(folder, exist_ok=True)
        for run in date["runs"]:
            values = {"RUNNO": str(run), "INPUTS": ",\n".join('  "%s"' % p for p in sorted(by_run[run])),
                      "HISTFILE": os.path.join(pkg.hist_dir, "hist%d.root" % run),
                      "NTUPLEFILE": os.path.join(pkg.result, "ntuple", "nt%d.root" % run),
                      "DATE": date["date"], "JOBDIR": date["result_dir"],
                      "GENERATED": "SUBMISSION REVIEW COPY; NOT SUBMITTED"}
            text = template
            for key, value in values.items():
                text = text.replace("@%s@" % key, value)
            path = os.path.join(folder, "rec%d.txt" % run)
            with open(path, "w") as fh:
                fh.write(text)
            os.chmod(path, 0o755)
    print(json.dumps({"request_id": request_id, "jobs": request["plan"]["jobs"],
                      "preview": output, "submitted": False}, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
