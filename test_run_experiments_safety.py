"""Safety tests for loopback qdisc capability probing."""
import subprocess
import unittest
from unittest.mock import patch

import run_experiments


NOQUEUE = "qdisc noqueue 0: root refcnt 2\n"


def completed(args, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr=stderr)


class NetemProbeSafetyTests(unittest.TestCase):
    def common_patches(self):
        return (
            patch.object(run_experiments, "LINUX", True),
            patch.object(run_experiments.shutil, "which", return_value="/sbin/tc"),
            patch.object(run_experiments.os, "geteuid", return_value=0),
        )

    def test_existing_custom_qdisc_is_never_modified(self):
        with self.common_patches()[0], self.common_patches()[1], self.common_patches()[2], \
                patch.object(run_experiments.subprocess, "run") as run:
            run.return_value = completed(
                ["tc", "qdisc", "show", "dev", "lo"],
                stdout="qdisc fq_codel 0: root refcnt 2\n",
            )

            self.assertFalse(run_experiments.netem_available())

        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], ["tc", "qdisc", "show", "dev", "lo"])

    def test_failed_kernel_probe_does_not_delete_root_qdisc(self):
        with self.common_patches()[0], self.common_patches()[1], self.common_patches()[2], \
                patch.object(run_experiments.subprocess, "run") as run:
            run.side_effect = [
                completed(["tc", "qdisc", "show", "dev", "lo"], stdout=NOQUEUE),
                completed(["tc", "qdisc", "replace", "dev", "lo", "root",
                           "netem", "delay", "1ms"], returncode=2,
                          stderr=b"Specified qdisc kind is unknown\n"),
            ]

            self.assertFalse(run_experiments.netem_available())

        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0], ["tc", "qdisc", "show", "dev", "lo"])
        self.assertEqual(run.call_args_list[1].args[0][1:3], ["qdisc", "replace"])

    def test_successful_probe_removes_its_temporary_qdisc(self):
        with self.common_patches()[0], self.common_patches()[1], self.common_patches()[2], \
                patch.object(run_experiments.subprocess, "run") as run:
            run.side_effect = [
                completed(["tc", "qdisc", "show", "dev", "lo"], stdout=NOQUEUE),
                completed(["tc", "qdisc", "replace", "dev", "lo", "root",
                           "netem", "delay", "1ms"]),
                completed(["tc", "qdisc", "del", "dev", "lo", "root"]),
                completed(["tc", "qdisc", "show", "dev", "lo"], stdout=NOQUEUE),
            ]

            self.assertTrue(run_experiments.netem_available())

        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands.count(["tc", "qdisc", "del", "dev", "lo", "root"]), 1)
        self.assertEqual(len(commands), 4)


if __name__ == "__main__":
    unittest.main()
