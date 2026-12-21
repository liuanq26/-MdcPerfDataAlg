import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from checkhub import cli, history


class History(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        src = Path(__file__).resolve().parents[2]
        self.raw = self.root / "raw" / "261101"
        self.raw.mkdir(parents=True)
        for name in ("10_GBB_1", "10_GBB_2", "11_GBB", "12_GBB", "13_other"):
            (self.raw / ("run_" + name + ".raw")).write_text("test")
        for pkg in ("noise_check", "oldcal_check"):
            dest = self.root / pkg
            dest.mkdir()
            for name in ("README.md", "Parameter.txt"):
                shutil.copy(src/pkg/name, dest/name)
            shutil.copytree(src/pkg/"templates", dest/"templates")
            (dest/"config").mkdir()
            conf = (src/pkg/"config/default.yaml").read_text()
            (dest/"config/default.yaml").write_text(conf.replace(
                "/besfs8/offline/data/cal/round20", str(self.raw.parent)))
        self.home = self.root/"checkhub"
        self.home.mkdir()
        shutil.copytree(src/"checkhub/config", self.home/"config")
        self.fake = self.root/"boss.condor"
        self.fake.write_text('#!/bin/sh\nset -eu\ntest "$CHECKHUB_CHILD" = 1\necho "$1" >> "' +
                             str(self.root/"calls") + '"\necho "1 job(s) submitted to cluster 12345."\n')
        self.fake.chmod(0o755)
        env = patch.dict(os.environ, PATH=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["--home", str(self.home), "history"] + list(args))
        return rc, out.getvalue()

    def plan(self, pkg="noise", *extra):
        rc, msg = self.invoke("plan", "--pkg", pkg, "--dates", "261101-261102", *extra)
        self.assertEqual(rc, 0, msg)
        self.id = msg.split()[1]
        self.folder = self.home/"state/history"/self.id
        return json.loads((self.folder/"plan.json").read_text())

    def state(self, run=10):
        return json.loads((self.folder/("run-%s.json" % run)).read_text())

    def test_file_and_ranges(self):
        f = self.root/"runs"
        f.write_text("10,10 # two files\n11 15")
        data = self.plan("oldcal", "--file", str(f), "--runs", "10-11")
        self.assertEqual([len(j["inputs"]) for j in data["jobs"]], [2, 1])
        self.assertEqual(data["missing"], [15])
        self.assertEqual(data["empty_dates"], ["261102"])
        self.assertFalse((self.root/"calls").exists())
        self.invoke("submit", self.id, "--limit", "1", "--yes")
        text = (self.folder/"10/1/rec10.txt").read_text()
        self.assertNotIn("@INPUTS@", text)
        self.assertIn("Config4Revise.json", text)
        self.assertIn("xtNtuple10.root", text)
        self.assertNotIn("run_11", text)

    def test_limit_resume_overlap_retry(self):
        self.plan()
        self.invoke("submit", self.id, "--limit", "1", "--yes")
        self.assertEqual(self.state()["job_id"], "12345")
        self.invoke("submit", self.id, "--max-active", "1", "--yes")
        self.assertFalse((self.folder/"run-11.json").exists())
        work = self.folder/"10/1"
        (work/"rec10.txt.bosslog").write_text("FATAL\nApplication Manager Terminated successfully")
        self.assertEqual(self.invoke("verify", self.id)[0], 1)
        self.invoke("retry", self.id, "--yes")
        self.assertEqual(self.state()["attempt"], 2)
        self.assertTrue(work.exists())
        self.invoke("submit", self.id, "--yes")
        self.invoke("submit", self.id, "--yes")
        self.plan("noise", "--runs", "10")
        self.assertIn("skipped", self.invoke("submit", self.id, "--yes")[1])
        self.assertEqual(len((self.root/"calls").read_text().splitlines()), 4)

    def test_ambiguous_receipt(self):
        self.plan()
        self.fake.write_text("#!/bin/sh\necho unknown\n")
        self.assertEqual(self.invoke("submit", self.id, "--yes")[0], 1)
        self.invoke("retry", self.id, "--yes")
        self.assertEqual(self.state()["status"], "review")
        self.assertEqual(self.state()["attempt"], 1)

    def test_drift(self):
        self.plan()
        (self.raw/"run_10_GBB_3.raw").write_text("more")
        with self.assertRaisesRegex(SystemExit, "inputs changed"):
            self.invoke("submit", self.id, "--yes")
        self.assertFalse((self.root/"calls").exists())

    def test_intervals(self):
        self.assertEqual(history.selections(["260228-260301"], True), {"260228", "260301"})
        for invalid in ("0", "300-1", "a", "1-100001"):
            with self.assertRaises(ValueError):
                history.selections([invalid])

    def test_success_and_protection(self):
        self.plan("oldcal", "--runs", "10")
        self.invoke("submit", self.id, "--yes")
        work = self.folder/"10/1"
        (work/"rec10.txt.bosslog").write_text("Application Manager Finalized successfully")
        (work/"hist10.root").write_text("test fixture")
        with patch("checkhub.history.subprocess.run") as proc:
            proc.return_value.returncode = 0
            self.invoke("verify", self.id)
            self.assertEqual(proc.call_args[0][0][-3:], ["common", "TesAll", "HResAllAve"])
        self.assertEqual(self.state()["status"], "verified")
        self.invoke("retry", self.id, "--yes")
        self.assertEqual(self.state()["attempt"], 1)

    def test_large_plan(self):
        for i in range(1000, 2000):
            (self.raw/("run_%d_GBB.raw" % i)).write_text("x")
        rc, msg = self.invoke("plan", "--pkg", "noise", "--runs", "1000-2001")
        self.assertEqual(rc, 0)
        self.assertIn("jobs 1000 ", msg)
        self.assertIn("missing [2000, 2001]", msg)
        self.assertFalse((self.root/"calls").exists())

    def test_timeout(self):
        self.plan()
        import subprocess
        with patch("checkhub.history.subprocess.run", side_effect=subprocess.TimeoutExpired("test", 1)):
            self.assertEqual(self.invoke("submit", self.id, "--yes")[0], 1)
        self.assertEqual(self.state()["status"], "review")
        self.assertFalse((self.folder/"run-11.json").exists())

    def test_merged_rounds(self):
        from checkhub import rounds
        root = self.root/"round18"
        day = root/"250521"
        day.mkdir(parents=True)
        for name in ["run_0012_All_file1.raw", "run_0012_All_merge0_file2.raw", "run_13_All_file1.raw", "101raw"]:
            (day/name).write_text("x")
        out = self.root/"output"
        def invoke(action, *args):
            return cli.main(["--home", str(self.home), "rounds", action, "--output", str(out)] + list(args))
        invoke("plan", "--roots", str(root), "--index-only")
        invoke("pilot", "--yes")
        invoke("pilot", "--yes")
        self.assertEqual(len((self.root/"calls").read_text().splitlines()), 2)
        plans = history.load(out/"plans.json")
        records = rounds.read_records(out, plans)
        for rec in records.values():
            self.assertEqual(rec["inputs"][0][1], 1)
            rec["status"] = "verified"
        rounds.tick(out, plans, records, 1, False)
        self.assertEqual(len((self.root/"calls").read_text().splitlines()), 3)

    def test_geometry_diagnostic_is_not_physics_approval(self):
        from checkhub import rounds
        self.plan("oldcal", "--runs", "10")
        self.invoke("submit", self.id, "--yes")
        work = self.folder/"10/1"
        hist = work/"hist10.root"
        hist.write_text("fixture")
        log = work/"rec10.txt.bosslog"
        log.write_text("TGeoPgon::Compute...   FATAL Shape solidBSCPhi0 at index 8: Not allowed first two or last two sections at same Z\n"
                       + str(hist) + " was written\nMdcPerfDataAlg End.\nApplication Manager Finalized successfully\nApplication Manager Terminated successfully\n")
        rec = self.state()
        (work/"entries.json").write_text('{"TesAll":2723,"HResAllAve":0}')
        with patch("checkhub.rounds.subprocess.run") as proc:
            proc.return_value.returncode = 0
            rounds.check_result({"package":"oldcal"}, {"run":10}, rec)
            self.assertEqual(rec["status"], "geometry_review")
            self.assertEqual(rec["empty_histograms"], ["HResAllAve"])
            log.write_text("FATAL service failed\n"+log.read_text())
            rounds.check_result({"package":"oldcal"}, {"run":10}, rec)
            self.assertEqual(rec["status"], "failed")
