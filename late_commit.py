"""Enumerate delivery and recovery orders for one simulated reservation."""

import argparse
import sqlite3
from collections import Counter
from contextlib import closing
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

# Each worker takes a copy of the same job, then tries to record the reservation.
# Each recovery strategy gets two steps and a separate, observable report.
STRATEGIES = {
    "guess": ("read", "wait", "report"),
    "observe": ("read", "wait", "report"),
    "dequeue_read": ("dequeue", "read", "report"),
    "read_seal": ("read", "seal", "report"),
    "seal_read": ("seal", "read", "report"),
}


def schedules():
    """Choose three recovery slots, then two slots for the original delivery."""
    for recovery in combinations(range(7), 3):
        others = [i for i in range(7) if i not in recovery]
        for original in combinations(others, 2):
            yield "".join(
                "R" if i in recovery else "A" if i in original else "B"
                for i in range(7)
            )


class Result(NamedTuple):
    report: str
    receipt: str | None
    at_report: str | None
    final: str | None

    @property
    def verdict(self):
        if self.report == "applied":
            if self.receipt and self.receipt == self.at_report == self.final:
                return "applied"
            return "invalid"
        if self.receipt is not None:
            return "invalid"
        if self.report == "unknown":
            return "unknown"
        if self.report != "not_applied":
            return "invalid"
        if self.at_report is not None:
            return "already applied"
        return "applied later" if self.final is not None else "absent"


def lookup(db):
    row = db.execute("SELECT receipt FROM reservations WHERE id = 1").fetchone()
    return row[0] if row else None


def simulate(strategy, order, trace=None):
    """Run one schedule. The auditor can see the journal, the reporter only its read."""
    if Counter(order) != Counter("AABBRRR"):
        raise ValueError("Use exactly two A, two B and three R steps")
    recovery = iter(STRATEGIES[strategy])
    claimed = {}
    receipt = None

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "inventory.db"
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.executescript("""
                CREATE TABLE work (queued INTEGER, sealed INTEGER);
                INSERT INTO work VALUES (1, 0);
                CREATE TABLE reservations (id INTEGER PRIMARY KEY, receipt TEXT NOT NULL);
            """)
            if trace is not None:
                trace.append("   queued, initial lookup " + (lookup(db) or "empty"))
            for actor in order:
                if actor != "R" and actor not in claimed:
                    claimed[actor] = db.execute("SELECT queued FROM work").fetchone()[0]
                    event = "claimed" if claimed[actor] else "no job"
                elif actor != "R":
                    # Checking the seal and recording the effect are ONE SQL statement.
                    # At most one reservation per ID, even with two deliveries.
                    saved = db.execute("""
                        INSERT INTO reservations (id, receipt)
                        SELECT 1, ? FROM work WHERE sealed = 0 AND ?
                        ON CONFLICT(id) DO NOTHING
                    """, ("receipt-" + actor, claimed[actor]))
                    event = "reserved" if saved.rowcount else "no write"
                else:
                    event = next(recovery)
                    match event:
                        case "dequeue":
                            db.execute("UPDATE work SET queued = 0")
                        case "seal":
                            db.execute("UPDATE work SET queued = 0, sealed = 1")
                        case "read":
                            receipt = lookup(db)
                            event = "read " + (receipt or "empty")
                        case "report":
                            if receipt:
                                report = "applied"
                            elif strategy == "observe":
                                report = "unknown"
                            else:
                                report = "not_applied"
                            at_report = lookup(db)  # Auditor only, after the decision.
                            event = "report " + report
                if trace is not None:
                    trace.append(f"{actor}  {event}")

        # Finish both deliveries and reopen the database before judging the report.
        with closing(sqlite3.connect(path)) as auditor:
            return Result(report, receipt, at_report, lookup(auditor))


def counts(strategy):
    return Counter(simulate(strategy, order).verdict for order in schedules())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order", help="e.g. ARARRBB (A and B deliver, R recovers)")
    parser.add_argument("--strategy", choices=STRATEGIES, default="read_seal")
    args = parser.parse_args()
    if args.order is not None:
        trace = []
        try:
            result = simulate(args.strategy, args.order, trace)
        except ValueError as exc:
            parser.error(str(exc))
        print(*trace, sep="\n")
        print(f"Final receipt: {result.final or 'none'} ({result.verdict})")
        return

    columns = ["applied", "absent", "unknown", "already applied", "applied later", "invalid"]
    print(f"{'strategy':<14}", *(f"{name:>15}" for name in columns))
    for strategy in STRATEGIES:
        tally = counts(strategy)
        print(f"{strategy:<14}", *(f"{tally[name]:15}" for name in columns))


if __name__ == "__main__":
    main()
