"""Qdisc-probe safety tests for run_experiments.py.

These tests use a fake `tc` on PATH, so they never touch real qdiscs.
They verify that:
  1. probe_netem() refuses to disturb a pre-existing custom qdisc.
  2. probe_netem() only removes a temporary qdisc after a successful install.
  3. remove_netem() is a no-op when the harness installed nothing.
"""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run_experiments


def fake_tc(dirpath: Path, *, show_output: str, add_ok: bool) -> Path:
    """Write a fake `tc` shell script; record every invocation to tc.log."""
    script = dirpath / "tc"
    log = dirpath / "tc.log"
    body = f"""#!/bin/sh
echo "$@" >> "{log}"
case "$1 $2" in
  "qdisc show") printf '%s\\n' '{show_output}' ;;
  "qdisc add") exit {'0' if add_ok else '1'} ;;
  "qdisc del") exit 0 ;;
  "qdisc replace") exit 0 ;;
  "-V") echo "tc (fake)" ;;
esac
exit 0
"""
    script.write_text(body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return script


class QdiscSafetyTests(unittest.TestCase):
    def setUp(self):
        run_experiments._INSTALLED_QDISC = False
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()
        run_experiments._INSTALLED_QDISC = False

    def run_with_fake_tc(self, *, show_output: str, add_ok: bool):
        fake_tc(self.dir, show_output=show_output, add_ok=add_ok)
        env = dict(os.environ)
        env["PATH"] = f"{self.dir}:{env.get('PATH', '')}"
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(run_experiments, "LINUX", True):
            result = run_experiments.probe_netem()
        calls = (self.dir / "tc.log").read_text() if (self.dir / "tc.log").exists() else ""
        return result, calls

    def test_probe_preserves_existing_custom_qdisc(self):
        result, calls = self.run_with_fake_tc(
            show_output="qdisc netem 8001: root refcnt 2 limit 1000 delay 5ms",
            add_ok=True)
        self.assertFalse(result)
        self.assertNotIn("qdisc add", calls)
        self.assertNotIn("qdisc del", calls)

    def test_probe_removes_only_own_temporary_qdisc(self):
        result, calls = self.run_with_fake_tc(
            show_output="qdisc noqueue 0: root refcnt 2",
            add_ok=True)
        self.assertTrue(result)
        self.assertIn("qdisc add dev lo root netem", calls)
        self.assertIn("qdisc del dev lo root", calls)
        self.assertFalse(run_experiments._INSTALLED_QDISC)

    def test_remove_is_noop_when_nothing_installed(self):
        fake_tc(self.dir, show_output="qdisc noqueue 0: root refcnt 2", add_ok=True)
        env = dict(os.environ)
        env["PATH"] = f"{self.dir}:{env.get('PATH', '')}"
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(run_experiments, "LINUX", True):
            run_experiments.remove_netem()
        calls = (self.dir / "tc.log").read_text() if (self.dir / "tc.log").exists() else ""
        self.assertNotIn("qdisc del", calls)


if __name__ == "__main__":
    unittest.main()
