import unittest
from itertools import product

from checkout_replay import (
    BOUND, CONFLICT, FLIGHT, PENDING, TERMINAL, UNKNOWN,
    Notice, Snapshot, World, client, evaluate, simulate, worlds,
)


class CheckoutReplay(unittest.TestCase):
    def test_grid_matches_the_stated_domain(self):
        actual = list(worlds())
        expected = {
            World(Notice(code, hint), at, status)
            for code, hint, at, status in product(
                [FLIGHT, CONFLICT], [None, 10], range(5, 27), ["completed", "canceled"]
            )
        }
        self.assertEqual(len(actual), 176)
        self.assertEqual(set(actual), expected)

    def test_first_read_depends_on_both_code_and_hint(self):
        for code, hint, first in [
            (FLIGHT, 10, 15), (FLIGHT, None, 5), (FLIGHT, 0, 5),
            (CONFLICT, 10, 5), (CONFLICT, None, 5),
        ]:
            with self.subTest(code=code, hint=hint):
                trace = simulate("read_once", World(Notice(code, hint), 26, "completed"))
                self.assertEqual(trace.reads, ((first, Snapshot(BOUND, PENDING)),))
                self.assertEqual(trace.report, UNKNOWN)
        beyond = simulate("poll", World(Notice(FLIGHT, 21), 15, "completed"))
        self.assertEqual((beyond.reads, beyond.report), ((), UNKNOWN))

    def test_online_client_rejects_foreign_and_nonterminal_observations(self):
        responses = {
            5: Snapshot("cs_other", "completed"),
            10: Snapshot(BOUND, "in_progress"),
            15: Snapshot(BOUND, PENDING),
            20: Snapshot(BOUND, "canceled"),
        }
        report = client("poll", Notice(CONFLICT, 10), responses.__getitem__, self.fail)
        self.assertEqual(report, (20, "canceled"))

    def test_first_possible_report_on_each_schedule(self):
        for world in worlds():
            # Explicit allowed ticks act as a separate oracle for the client loop.
            ticks = [15, 20, 25] if world.notice == Notice(FLIGHT, 10) else [5, 10, 15, 20, 25]
            expected = next((t for t in ticks if t >= world.transition), None)
            trace = simulate("poll", world)
            self.assertEqual([t for t, _ in trace.reads], [t for t in ticks if t <= (expected or 25)])
            self.assertEqual(trace.at, expected or 25)
            self.assertEqual(trace.report, world.outcome if expected else UNKNOWN)
            self.assertFalse(trace.writes)

    def test_observations_cannot_reveal_a_future_outcome(self):
        for code, hint in product((FLIGHT, CONFLICT), (None, 10)):
            notice = Notice(code, hint)
            a, b = [simulate("poll", World(notice, 26, state)) for state in TERMINAL]
            self.assertEqual(a, b)
            self.assertEqual(a.report, UNKNOWN)
            for state in TERMINAL:
                trace = simulate("poll", World(notice, 25, state))
                self.assertEqual((trace.at, trace.report), (25, state))

    def test_timing_and_cost_are_separate_from_coverage(self):
        for strategy in ("read_at_end", "two_reads", "poll"):
            report = evaluate(strategy)
            self.assertEqual(report["verified"], 168)
            self.assertEqual(report["tied"], 4)
            for field in ("missed", "unsupported", "wrong", "writes"):
                self.assertEqual(report[field], 0)
        end = evaluate("read_at_end")
        poll = evaluate("poll")
        self.assertEqual((end["reads"], end["mean_lag"], end["max_lag"]), (176, 10, 20))
        self.assertEqual((poll["reads"], poll["max_lag"]), (534, 10))
        self.assertAlmostEqual(poll["mean_lag"], 390 / 168)

    def test_two_reads_cover_both_sides_of_the_midpoint(self):
        for world in worlds():
            trace = simulate("two_reads", world)
            self.assertEqual([at for at, _ in trace.reads],
                             [15] if world.transition <= 15 else [15, 25])
            expected = world.outcome if world.transition <= 25 else UNKNOWN
            self.assertEqual(trace.report, expected)
            self.assertFalse(trace.writes)
        report = evaluate("two_reads")
        self.assertEqual((report["reads"], report["max_lag"]), (264, 10))
        self.assertAlmostEqual(report["mean_lag"], 100 / 21)

    def test_shortest_schedule_for_a_ten_second_limit(self):
        # Exhaust the 21 one-read schedules and 210 two-read schedules.
        # With one read, t=25 is the only way to cover the last transition.
        # The in-flight +10 fixture cannot read before 15. For a transition
        # at t=5 this forces its first read by t=15 to meet the lag limit.
        from itertools import combinations

        feasible = []
        for size in (1, 2):
            for ticks in combinations(range(5, 26), size):
                if ticks[0] < 15:
                    continue
                if all(any(0 <= tick - changed <= 10 for tick in ticks)
                       for changed in range(5, 26)):
                    feasible.append(ticks)
        self.assertEqual(feasible, [(15, 25)])
        observed = simulate("two_reads", World(Notice(FLIGHT, 10), 26, "completed"))
        self.assertEqual(tuple(t for t, _ in observed.reads), feasible[0])

    def test_controls_catch_silence_lucky_guesses_and_new_writes(self):
        abstain = evaluate("abstain")
        self.assertEqual((abstain["missed"], abstain["tied"], abstain["mean_lag"]), (168, 88, None))
        once = evaluate("read_once")
        self.assertEqual((once["verified"], once["missed"], once["tied"]), (28, 140, 74))
        guess = evaluate("guess_cancel")
        self.assertEqual((guess["unsupported"], guess["wrong"], guess["verified"]), (148, 74, 28))
        retry = evaluate("new_key")
        self.assertEqual((retry["writes"], retry["verified"]), (148, 28))


if __name__ == "__main__":
    unittest.main()
