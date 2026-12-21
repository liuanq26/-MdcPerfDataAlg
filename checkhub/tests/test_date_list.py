import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from checkhub import cli


class DateListTest(unittest.TestCase):
    def test_native_submit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkgs = []
            for name in ("oldcal", "noise"):
                exe = root / name
                exe.write_text('#!/bin/sh\necho "$CHECKHUB_CHILD $@" >> calls\n')
                exe.chmod(0o755)
                pkgs.append(SimpleNamespace(name=name, path=tmp, submit=str(exe),
                                            submit_prefix="submit" if name == "noise" else "",
                                            result=str(root / (name + "_result"))))
            with patch.object(cli, "_packages", return_value=pkgs), patch.object(
                    cli.config_mod, "Config", return_value=SimpleNamespace(state=tmp)):
                def run(*args):
                    return cli.main(["--list"] + list(args))
                for dates in [("260229", "260301"), ("261216", "260918")]:
                    with self.assertRaises(SystemExit):
                        run(*dates)
                self.assertEqual(run("240229", "240301", "--dry-run"), 0)
                calls = root / "calls"
                self.assertFalse(calls.exists())
                self.assertEqual(run("240229", "240301"), 0)
                self.assertEqual(run("240301", "240301"), 0)
                self.assertEqual(calls.read_text().splitlines(), [
                    "1 240229 --yes", "1 submit 240229 --yes",
                    "1 240301 --yes", "1 submit 240301 --yes"])
                (root / "date-list/240302-oldcal.log").write_text("interrupted")
                self.assertEqual(run("240302", "240302"), 1)
                self.assertEqual(len(calls.read_text().splitlines()), 5)
