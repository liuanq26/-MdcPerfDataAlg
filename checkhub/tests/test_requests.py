"""Isolated API/queue regression tests; NEVER submits a scheduler job."""
import datetime
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock
from functools import partial
from http.server import ThreadingHTTPServer

from checkhub import api, config, requests, runner


class RequestsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="checkhub-api-")
        self.root = self.tmp.name
        self.cfg = config.Config(root=self.root, path=os.path.join(self.root, "missing.yaml"))
        self.pkg = os.path.join(self.root, "pkg")
        os.makedirs(self.pkg)
        for name in ("submit.exe", "check.exe"):
            with open(os.path.join(self.pkg, name), "w") as fh:
                fh.write("#!/bin/sh\nexit 99\n")
        with open(os.path.join(self.pkg, "README.md"), "w") as fh:
            fh.write("<!-- checkhub:v1\nname = demo\nsubmit = submit.exe\ncheck = check.exe\nresult = ../result\nconfig = default.yaml\nparams = Parameter.txt\n-->\n")
        with open(os.path.join(self.pkg, "Parameter.txt"), "w") as fh:
            fh.write("m = 200\nn = 1\nmin_runs = 5\nmin_rel_band = 0.01\n")
        with open(os.path.join(self.pkg, "default.yaml"), "w") as fh:
            fh.write("batch:\n  submit_cmd: boss.condor\n")
        self.cfg.data["hub"]["packages"] = [self.pkg]
        self.cfg.data["data"] = {"raw_dir": os.path.join(self.root, "raw", "{date}"), "run_regex": r"^run_(\d+)_GBB"}
        for date, run in (("261101", 10), ("261103", 12)):
            folder = self.cfg.get("data.raw_dir").format(date=date)
            os.makedirs(folder)
            open(os.path.join(folder, "run_%d_GBB.raw" % run), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def body(self):
        return {"package": "demo", "dates": ["261103", "261101", "261103"], "params": {"m": 100}}

    def test_calendar(self):
        self.assertEqual(requests.expand_dates(["240228-240301", "240229", "240303"]),
                         ["240228", "240229", "240301", "240303"])
        self.assertEqual(requests.expand_dates(["261231-270101"]), ["261231", "270101"])
        for value in ("260229", "261103-261101", "260101-271231", "261101-"):
            with self.assertRaises(ValueError):
                requests.expand_dates([value])

    def test_date_queue(self):
        body = {"package": "demo", "dates": ["261101-261103", "261101"]}
        preview = requests.date_batch(self.cfg, body)
        self.assertEqual(preview["plan"]["jobs"], 2)
        self.assertEqual(list(preview["skipped"]), ["261102"])
        self.assertFalse(os.path.exists(self.cfg.state))
        first = requests.date_batch(self.cfg, dict(body, dates=["261101"]), True)
        second = requests.date_batch(self.cfg, body, True)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual([d["date"] for d in second["plan"]["dates"]], ["261103"])
        self.assertIsNone(requests.date_batch(self.cfg, body, True)["id"])
        self.assertEqual(requests.date_batch(self.cfg, body)["plan"]["jobs"], 0)

    def test_day_isolation(self):
        body = {"package": "demo", "dates": ["261101-261103"]}
        result = requests.date_batch(self.cfg, body, True)
        os.unlink(os.path.join(self.root, "raw", "261103", "run_12_GBB.raw"))
        with mock.patch.object(requests.util, "run", return_value=(1, "mock")) as run:
            requests.execute_tick(self.cfg)
            self.assertEqual(run.call_args[0][0][1:], ["261101", "--yes"])
        store = requests.Store(self.cfg)
        self.assertEqual([t["status"] for t in store.get(result["id"])["tasks"]],
                         ["needs_review", "queued"])
        store.close()

    def test_preserve_existing_outputs(self):
        hist = os.path.join(self.root, "result", "hist")
        os.makedirs(hist)
        open(os.path.join(hist, "hist10.root"), "w").close()
        folder = os.path.join(self.root, "result", "261103")
        os.makedirs(folder)
        open(os.path.join(folder, "rec12.txt"), "w").close()
        result = requests.date_batch(self.cfg, self.body(), True)
        self.assertIsNone(result["id"])
        self.assertEqual(len(result["skipped"]), 2)

    def test_validation(self):
        for dates in (["261132"], [261101], [], ["26111"]):
            with self.assertRaises(ValueError):
                requests.validate(dict(self.body(), dates=dates))
        for value in (True, float("nan"), -1, 1.5):
            with self.assertRaises(ValueError):
                requests.validate(dict(self.body(), params={"m": value}))

    def test_explicit_dates_dedup_and_autoapprove(self):
        result = requests.create(self.cfg, self.body())
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["plan"]["approval_required"], False)
        self.assertEqual([t["date"] for t in result["tasks"]], ["261101", "261103"])
        self.assertEqual(result["plan"]["jobs"], 2)
        self.assertEqual(requests.create(self.cfg, self.body())["id"], result["id"])

    def test_changed_plan_blocks_submission(self):
        result = requests.create(self.cfg, self.body())
        with open(os.path.join(self.pkg, "Parameter.txt"), "a") as fh:
            fh.write("# changed\n")
        with mock.patch.object(requests.util, "run") as run:
            requests.execute_tick(self.cfg)
            run.assert_not_called()
        store = requests.Store(self.cfg)
        self.assertEqual(store.get(result["id"])["tasks"][0]["status"], "failed")
        store.close()

    def test_cleanup_deletes_old_requests(self):
        result = requests.create(self.cfg, self.body())
        folder = os.path.join(self.cfg.state, "requests", result["id"])
        os.makedirs(os.path.join(folder, "261101"), exist_ok=True)
        with open(os.path.join(folder, "261101", "submit.log"), "w") as fh:
            fh.write("x")
        store = requests.Store(self.cfg)
        store.db.execute("UPDATE requests SET created=? WHERE id=?",
                         (requests.util.iso(requests.util.now() - datetime.timedelta(days=2)), result["id"]))
        store.db.commit()
        store.close()
        self.assertEqual(requests.cleanup(self.cfg), [])
        store = requests.Store(self.cfg)
        for task in result["tasks"]:
            store.update(task["id"], "success", {})
        store.close()
        self.assertEqual(requests.cleanup(self.cfg), [result["id"]])
        self.assertFalse(os.path.isdir(folder))
        store = requests.Store(self.cfg)
        with self.assertRaises(KeyError):
            store.get(result["id"])
        store.close()

    def test_cleanup_skips_waiting(self):
        result = requests.create(self.cfg, self.body())
        store = requests.Store(self.cfg)
        store.db.execute("UPDATE requests SET created=? WHERE id=?",
                         (requests.util.iso(requests.util.now() - datetime.timedelta(days=2)), result["id"]))
        store.update(result["tasks"][0]["id"], "waiting", {})
        store.db.commit()
        store.close()
        self.assertEqual(requests.cleanup(self.cfg), [])
        store = requests.Store(self.cfg)
        self.assertEqual(store.get(result["id"])["tasks"][0]["status"], "waiting")
        store.close()

    def test_interrupted_submission_never_replays(self):
        result = requests.create(self.cfg, self.body())
        store = requests.Store(self.cfg)
        store.db.execute("UPDATE requests SET status='approved' WHERE id=?", (result["id"],))
        store.db.commit()
        store.update(result["tasks"][0]["id"], "submitting", {})
        store.close()
        with mock.patch.object(requests.util, "run") as run:
            requests.execute_tick(self.cfg)
            requests.execute_tick(self.cfg)
            run.assert_not_called()
        store = requests.Store(self.cfg)
        self.assertEqual(store.get(result["id"])["tasks"][0]["status"], "needs_review")
        store.close()

    def test_http(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(api.Handler, cfg=self.cfg))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        try:
            conn.request("GET", "/api/v1/packages")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["packages"][0]["name"], "demo")
            conn.request("POST", "/api/v1/batches", json.dumps(self.body()), {"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 202)
            request_id = json.loads(response.read())["id"]
            conn.request("GET", "/api/v1/batches/" + request_id)
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["plan"]["jobs"], 2)
            conn.request("POST", "/api/v1/batches", json.dumps(self.body()),
                         {"Content-Type": "application/json", "Origin": "https://untrusted.example"})
            response = conn.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
        finally:
            conn.close()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_shim_suppression(self):
        self.assertEqual(runner.child_env({})["CHECKHUB_CHILD"], "1")

    def test_submit_wait_check_export_and_restore(self):
        result = requests.create(self.cfg, self.body())
        store = requests.Store(self.cfg)
        store.db.execute("UPDATE requests SET status='approved' WHERE id=?", (result["id"],))
        store.db.commit()
        store.close()
        before = open(os.path.join(self.pkg, "Parameter.txt")).read()

        def fake_run(argv, **kwargs):
            date = "261101"
            folder = os.path.join(self.root, "result", date)
            os.makedirs(folder, exist_ok=True)
            if argv[0].endswith("submit.exe"):
                open(os.path.join(folder, "rec10.txt"), "w").close()
                with open(os.path.join(folder, "rec10.txt.bosslog"), "w") as fh:
                    fh.write(requests.scheduler.SUCCESS)
                return 0, "test executor only; no scheduler invoked"
            hist = os.path.join(self.root, "result", "hist")
            os.makedirs(hist, exist_ok=True)
            with open(os.path.join(hist, "hist10.root"), "w") as fh:
                fh.write("test fixture, not a real ROOT file")
            return 0, "check fixture"

        def fake_export(pkg, cfg, lo, hi, outdir=None, **kwargs):
            os.makedirs(outdir)
            for name in ("manifest.json", "params.json", "results.json", "plots.json", "10.json"):
                with open(os.path.join(outdir, name), "w") as fh:
                    json.dump({"schema": 2}, fh)
            return {"analyzed": True}, None

        with mock.patch.object(requests.util, "run", side_effect=fake_run) as execute:
            with mock.patch.object(requests.exporter, "export_package", side_effect=fake_export):
                requests.execute_tick(self.cfg)
                store = requests.Store(self.cfg)
                self.assertEqual(store.get(result["id"])["tasks"][0]["status"], "waiting")
                store.close()
                requests.execute_tick(self.cfg)
            self.assertEqual(execute.call_count, 2)
        store = requests.Store(self.cfg)
        task = store.get(result["id"])["tasks"][0]
        self.assertEqual(task["status"], "success")
        self.assertTrue(os.path.isfile(task["detail"]["provenance"]))
        self.assertEqual(open(os.path.join(self.pkg, "Parameter.txt")).read(), before)
        store.close()


if __name__ == "__main__":
    unittest.main()
