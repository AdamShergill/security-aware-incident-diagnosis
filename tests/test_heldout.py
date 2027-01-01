import unittest

from diagnosis.heldout import SEEDS, summarize, verify_freeze


def row(condition, correct, false_security=False, eligible=True):
    return dict(condition=condition, joint_correct=correct, false_security=false_security, eligible=eligible)


class AcceptanceTests(unittest.TestCase):
    def test_no_confirmation_data(self):
        self.assertEqual(summarize([])["P"]["status"], "unevaluated")

    def test_four_correct_one_miss_meets_threshold(self):
        rows = [row("B", True)] * 4 + [row("B", False, True)]
        result = summarize(rows)
        self.assertEqual(result["B"]["status"], "met")
        self.assertEqual(result["operational_false_security"]["status"], "met")

    def test_two_false_attributions_miss_both_targets(self):
        rows = [row("B", True)] * 3 + [row("B", False, True)] * 2
        result = summarize(rows)
        self.assertEqual(result["B"]["status"], "missed")
        self.assertEqual(result["operational_false_security"]["status"], "missed")

    def test_invalid_slot_does_not_complete_cohort(self):
        rows = [row("P", True)] * 4 + [row("P", False, eligible=False)]
        self.assertEqual(summarize(rows)["P"]["status"], "unevaluated")

    def test_freeze_and_fresh_seeds(self):
        self.assertIn("diagnosis/engine.py", verify_freeze())
        self.assertEqual(len(set(SEEDS) - {1, 17, 43, 192}), 5)
