"""Cross-check every SQLite run against event positions alone."""

import unittest
from collections import Counter
from itertools import permutations

from late_commit import STRATEGIES, Result, schedules, simulate


def expected(strategy, order):
    """The first eligible finish wins. Derive eligibility without executing any steps."""
    first, second, report = [i for i, actor in enumerate(order) if actor == "R"]
    finishes = []
    for worker in "AB":
        start, end = order.index(worker), order.rindex(worker)
        if strategy == "dequeue_read" and start > first:
            continue
        if strategy == "read_seal" and end > second:
            continue
        if strategy == "seal_read" and end > first:
            continue
        finishes.append((end, "receipt-" + worker))
    end, final = min(finishes, default=(len(order), None))
    read = second if strategy in {"dequeue_read", "seal_read"} else first
    seen = final if end < read else None
    missing = "unknown" if strategy == "observe" else "not_applied"
    return Result("applied" if seen else missing, seen, final if end < report else None, final)


class Recovery(unittest.TestCase):
    def test_orders_are_complete_and_unique(self):
        orders = list(schedules())
        self.assertEqual(len(orders), 210)
        self.assertEqual(set(orders), {"".join(p) for p in permutations("AABBRRR")})

    def test_same_initial_read_opposite_outcomes(self):
        writes_first, seals_first = [], []
        applied = simulate("seal_read", "AARRRBB", writes_first)
        absent = simulate("seal_read", "ARARRBB", seals_first)
        self.assertEqual(writes_first[:2], seals_first[:2])
        self.assertIn("initial lookup empty", writes_first[0])
        self.assertEqual(applied, Result("applied", "receipt-A", "receipt-A", "receipt-A"))
        self.assertEqual(absent, Result("not_applied", None, None, None))

    def test_seal_does_not_make_an_earlier_read_current(self):
        self.assertEqual(simulate("read_seal", "ARARRBB").verdict, "already applied")
        self.assertEqual(simulate("seal_read", "ARARRBB").verdict, "absent")

    def test_claim_survives_queue_removal(self):
        self.assertEqual(simulate("dequeue_read", "ARRRABB").verdict, "applied later")
        self.assertEqual(simulate("seal_read", "ARRRABB").verdict, "absent")

    def test_invalid_claims_and_orders(self):
        self.assertEqual(Result("applied", "other", "x", "x").verdict, "invalid")
        self.assertEqual(Result("typo", None, None, None).verdict, "invalid")
        for order in ["", "RRAABB", "AABBRRX", "AAABRRR"]:
            with self.assertRaises(ValueError):
                simulate("observe", order)

    def test_every_result_and_published_counts(self):
        columns = ["applied", "absent", "unknown", "already applied", "applied later"]
        totals = {
            "guess": [36, 0, 0, 126, 48],
            "observe": [36, 0, 174, 0, 0],
            "dequeue_read": [68, 90, 0, 28, 24],
            "read_seal": [36, 114, 0, 60, 0],
            "seal_read": [36, 174, 0, 0, 0],
        }
        self.assertEqual(set(totals), set(STRATEGIES))
        for strategy in STRATEGIES:
            tally = Counter()
            for order in schedules():
                with self.subTest(strategy=strategy, order=order):
                    observed = simulate(strategy, order)
                    self.assertEqual(observed, expected(strategy, order))
                    tally[observed.verdict] += 1
            self.assertEqual(tally, Counter(dict(zip(columns, totals[strategy], strict=True))))


if __name__ == "__main__":
    unittest.main()
