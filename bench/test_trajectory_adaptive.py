import json
import unittest

import generate_trajectory_adaptive as gen


class AdaptiveTrajectoryTest(unittest.TestCase):
    def test_fixture_is_current_and_history_only_grows(self):
        lines = gen.FIXTURE.read_text(encoding="utf-8").splitlines()
        rows = [json.loads(line) for line in lines]
        functions = lines[1].count("Return the apply_rate for plan")
        self.assertEqual(lines, gen.trajectory(functions))
        for before, after in zip(rows, rows[1:]):
            old = before["body"]["messages"]
            self.assertEqual(old, after["body"]["messages"][:len(old)])


if __name__ == "__main__":
    unittest.main()
