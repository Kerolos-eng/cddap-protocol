"""Regression tests for post-run acceptance metrics."""
import unittest

from run_experiments import command_rows, count_late_executed


class ExperimentMetricTests(unittest.TestCase):
    def test_divergence_uses_estimated_server_clock_not_raw_local_clocks(self):
        logs = {
            1: [{
                "event": "action_executed", "command_id": 1,
                "execution_local_us": 1_120_000,
                "estimated_server_execution_us": 1_000_000,
                "deadline_server_us": 1_000_000,
            }],
            2: [{
                "event": "action_executed", "command_id": 1,
                "execution_local_us": 920_000,
                "estimated_server_execution_us": 1_000_200,
                "deadline_server_us": 1_000_000,
            }],
        }

        row = command_rows(logs, 1)[0]

        self.assertAlmostEqual(row["execution_divergence_ms"], 0.2)
        self.assertAlmostEqual(row["target_error_ms"], 0.2)

    def test_late_executed_counts_only_late_drop_then_execution(self):
        events = [
            {"event": "deadline_miss", "command_id": 7,
             "reason": "packet_arrived_after_deadline"},
            {"event": "action_executed", "command_id": 7},
            {"event": "deadline_miss", "command_id": 8,
             "reason": "not_synchronized"},
            {"event": "action_executed", "command_id": 9},
        ]

        self.assertEqual(count_late_executed(events), 1)


if __name__ == "__main__":
    unittest.main()
