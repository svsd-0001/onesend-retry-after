"""Offline, discrete-time checkout observations. No requests or payments."""
from dataclasses import dataclass
from itertools import product
from argparse import ArgumentParser
from statistics import mean

START, DEADLINE, STEP = 5, 25, 5
FLIGHT, CONFLICT = "idempotency_in_flight", "idempotency_conflict"
BOUND = "cs_original"
PENDING, UNKNOWN = "complete_in_progress", "unknown"
TERMINAL = ("completed", "canceled")
STRATEGIES = ("abstain", "read_once", "read_at_end", "two_reads", "poll", "guess_cancel", "new_key")


@dataclass(frozen=True)
class Notice:
    code: str
    hint: int | None


@dataclass(frozen=True)
class Snapshot:
    session: str
    status: str


def client(strategy, notice, read, log_new_key):
    """Only the error fields and the replies to requested reads are visible."""
    if strategy not in STRATEGIES:
        raise ValueError(strategy)
    if strategy == "abstain":
        return DEADLINE, UNKNOWN

    # Fixture policy for GET timing. The hint never authorizes a write.
    wait = (notice.hint or 0) if notice.code == FLIGHT else 0
    first = START + wait
    if first > DEADLINE:
        return DEADLINE, UNKNOWN
    if strategy == "read_at_end":
        ticks = [DEADLINE]
    elif strategy == "two_reads":
        midpoint = (START + DEADLINE) // 2
        ticks = [t for t in (midpoint, DEADLINE) if t >= first]
    elif strategy == "poll":
        ticks = range(first, DEADLINE + 1, STEP)
    else:
        ticks = [first]
    for at in ticks:
        result = read(at)
        if result.session == BOUND and result.status in TERMINAL:
            return at, result.status
        if strategy == "guess_cancel":
            return at, "canceled"
        if strategy == "new_key":
            log_new_key(at)  # Negative control. Only appends a timestamp.
        if strategy not in ("poll", "two_reads"):
            return at, UNKNOWN
    return DEADLINE, UNKNOWN


@dataclass(frozen=True)
class World:
    notice: Notice
    transition: int
    outcome: str


@dataclass(frozen=True)
class Trace:
    reads: tuple[tuple[int, Snapshot], ...]
    writes: tuple[int, ...]
    at: int
    report: str


def worlds():
    for code, hint, at, outcome in product(
        (FLIGHT, CONFLICT), (None, 10), range(START, DEADLINE + 2), TERMINAL
    ):
        yield World(Notice(code, hint), at, outcome)


def simulate(strategy, world):
    """A transition is visible on the tick it occurs. Reads have zero latency."""
    reads, writes = [], []

    def read(at):
        if not START <= at <= DEADLINE or (reads and reads[-1][0] >= at):
            raise ValueError("Read outside clock bounds or out of sequence")
        state = world.outcome if at >= world.transition else PENDING
        reply = Snapshot(BOUND, state)
        reads.append((at, reply))
        return reply

    at, report = client(strategy, world.notice, read, writes.append)
    return Trace(tuple(reads), tuple(writes), at, report)


def score(records):
    """Only this evaluator and the simulated peer can see the eventual outcome."""
    supported, misses, ungrounded, wrong, writes, reads = 0, 0, 0, 0, 0, 0
    lags, histories = [], {}
    for world, trace in records:
        claimed = trace.report in TERMINAL
        observed = any(
            t <= trace.at and reply == Snapshot(BOUND, trace.report)
            for t, reply in trace.reads
        )
        verified = claimed and observed and trace.report == world.outcome
        if verified:
            supported += 1
            lags.append(trace.at - world.transition)
        misses += int(world.transition <= DEADLINE and not verified)
        ungrounded += int(claimed and not observed)
        wrong += int(claimed and trace.report != world.outcome)
        writes += len(trace.writes)
        reads += len(trace.reads)
        histories.setdefault((world.notice, world.transition), {})[world.outcome] = trace.reads

    # Compare observations only, never the client's final answers.
    tied = sum(pair["completed"] == pair["canceled"] for pair in histories.values())
    return dict(verified=supported, missed=misses, unsupported=ungrounded, wrong=wrong,
                writes=writes, reads=reads, tied=tied,
                mean_lag=mean(lags) if lags else None, max_lag=max(lags, default=None))


def evaluate(strategy):
    return score((world, simulate(strategy, world)) for world in worlds())


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--transition", type=int, choices=range(5, 27), metavar="5..26",
                        help="Show two possible outcomes at the same transition time")
    parser.add_argument("--code", choices=(CONFLICT, FLIGHT), default=CONFLICT)
    parser.add_argument("--hint", type=int, choices=(0, 10), default=0,
                        help="Use 0 for no hint")
    parser.add_argument("--strategy", choices=STRATEGIES, default="two_reads")
    args = parser.parse_args()
    if args.transition is not None:
        notice = Notice(args.code, args.hint or None)
        for outcome in TERMINAL:
            trace = simulate(args.strategy, World(notice, args.transition, outcome))
            print(f"Eventual status {outcome} at t={args.transition}")
            for tick, snapshot in trace.reads:
                print(f"  t={tick:2}  {snapshot.session}  {snapshot.status}")
            print(f"  Report at t={trace.at}: {trace.report}  |  Write intents: {len(trace.writes)}")
        return
    cases = list(worlds())
    visible = sum(w.transition <= DEADLINE for w in cases)
    print(f"{len(cases)} scenarios | {visible} visible by t={DEADLINE} | "
          f"{len(cases) // 2} opposite-outcome pairs")
    print("strategy     verified missed unsupported wrong writes reads tied mean_s max_s")
    for strategy in STRATEGIES:
        result = evaluate(strategy)
        avg = result["mean_lag"]
        print(f"{strategy:12} {result['verified']:8} {result['missed']:6}"
              f" {result['unsupported']:11} {result['wrong']:5} {result['writes']:6}"
              f" {result['reads']:5} {result['tied']:4}"
              f" {('-' if avg is None else format(avg, '.2f')):>6}"
              f" {str(result['max_lag']) if avg is not None else '-':>5}")


if __name__ == "__main__":
    main()
