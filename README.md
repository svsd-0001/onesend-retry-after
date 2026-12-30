# MCP retry timing

[SDK release comparison](#reproduce-the-comparison) · [Late commit](#late-commit) · [Checkout timing simulator](#checkout-replay) · [Checkout callback](#server-delay-hints)

**250 ms configured. A 1.74 ms median gap on 0.28.0.**

I measured the time between two `tools/call` requests to an in-memory peer. On error `-32001`, the median gap rose to **254.17 ms** on 0.29.0.

[![Median gap in ms for errors -32000, -32001 and control -32603. On version 0.28.0 the gaps were 2.40, 1.74 and 251.55. All three exceeded 250 ms on 0.29.0 and 0.30.0.](retry-gap.svg?v=f0442e)](samples.txt)

<details>
<summary>Median retry gaps in milliseconds</summary>

| SDK | -32000 | -32001 | -32603 |
| --- | ---: | ---: | ---: |
| 0.28.0 | 2.40 | 1.74 | 251.55 |
| 0.29.0 | 255.24 | 254.17 | 251.31 |
| 0.30.0 | 255.36 | 254.66 | 251.97 |

</details>

[45 measurements](samples.txt) · [Test](test_mcp_backoff.py) · [CI runs](https://github.com/svsd-0001/onesend-retry-after/actions/workflows/retry.yml)

Each cell is the median of five runs with OpenAI Agents Python on Python 3.12.16 and MCP 2.4.0. Error `-32603` is the control.
The fixture creates a fresh peer for each run. A monotonic clock measures
arrival times, including any session setup between requests.

[My report](https://github.com/openai/openai-agents-python/issues/6840) · [Patch retest](https://github.com/openai/openai-agents-python/pull/6842#issuecomment-7894726446) · [Maintainer response](https://github.com/openai/openai-agents-python/issues/6840#issuecomment-7899872880)

The original example succeeded on the second request. This release comparison
returns an error on both attempts and measures when the second request arrives.

The two early retries disappeared in [0.29.0](https://github.com/openai/openai-agents-python/releases/tag/v0.29.0),
the first stable release with [markstuart-oai’s fix](https://github.com/openai/openai-agents-python/pull/6842).
The control stayed close to 250 ms on all three releases.

With retries disabled, each code produced one tool request. With one retry,
the peer saw two initialization requests for the first two codes and one
for the control on all three versions. The delay changed even though the
initialization counts stayed the same.

## Reproduce the comparison

Run from the repository root on Linux or macOS with Python 3.12.
The three environments share the same pinned dependencies. Installation
requires access to the packages. The tests use an in-memory transport.

```sh
(
set -e
for sdk in 0.28.0 0.29.0 0.30.0; do
  python3.12 -m venv ".venv-$sdk"
  py=".venv-$sdk/bin/python"
  "$py" -m pip install -r requirements-common.txt "openai-agents==$sdk"
  "$py" -m pip check
  "$py" -IB test_mcp_backoff.py -q
done
)
```

The test prints all intervals. The historical signature requires a median
below 125 ms for the first two codes on 0.28.0. All other medians must reach
245 ms, allowing 5 ms of timing slack. Local scheduling can inflate intervals.
The test checks complete error replies. It sends no server delay hint and
makes no claim about lost connections or whether a real tool finished.

## Late commit

**A fresh read can go out of date before the service closes the operation.** In 60 of 210 simulated orders, a worker recorded a reservation after an empty lookup but before closure. Reading after closure classified all 210 correctly, including 36 where the worker had already finished.

[![Reading before closure can miss a reservation. Closing first blocks an unfinished write and preserves any earlier receipt.](late-commit.svg?v=f0442e)](late-commit.md)

[Replay both orders](late-commit.md) · [Check all 1,050 cases](test_late_commit.py) · [Hosted MCP timeouts on three SDK releases](late-commit.md#what-the-sdk-retries)

## Checkout replay

**Two scheduled reads can match the worst reporting delay of five-second polling.** In this simulation, checking at seconds 15 and 25 uses 264 reads across 176 cases. Polling uses 534. Both confirm 168 outcomes with a worst delay of 10 seconds. Polling cuts the mean delay from 4.76 to 2.32 seconds.

[![Reading at the deadline costs 176 reads with a mean lag of 10 seconds. Two scheduled reads cost 264 and average 4.76 seconds. Polling costs 534 and averages 2.32 seconds.](checkout-lag.svg?v=f0442e)](checkout_replay.py)

[Simulation](checkout_replay.py) · [Tests](test_checkout_replay.py) · [Discussion in ACP #344](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-8095074016)

### Try the one-second difference

Run from the repository root with Python 3.12. This experiment uses only the standard library.

```sh
python3.12 -IB checkout_replay.py --transition 25
python3.12 -IB checkout_replay.py --transition 26
python3.12 -IB checkout_replay.py
python3.12 -B -m unittest -v test_checkout_replay
```

At **25** the last read distinguishes a completed session from a canceled one. At **26** the two possible outcomes have identical histories up to the deadline. The client must leave the answer open. Compare both timelines with `--strategy poll`.

### What two reads buy

The simulation starts at second 5. A single check at 25 catches every visible outcome but reports an immediate transition 20 seconds late. To keep that delay at 10 seconds or less, a first check must occur by 15. One of the four error settings also makes the client wait until 15. A common two-check schedule therefore needs exactly 15 and 25. The client stops as soon as the bound session reaches a terminal state.

The tests consider all one- and two-check schedules on integer seconds subject to that waiting rule. They also check early reads, silence, guessed cancellations, and attempts to write again. Among the 168 outcomes visible by the deadline, one early read verifies 28. Silence verifies zero.

### Why four pairs remain tied

The fixture crosses two error codes with two hints (absent or 10 seconds),
22 transition times (every integer second from 5 through 26), and two final
session states (`completed` or `canceled`). Each of the 176 scenarios has equal
weight. The original session becomes terminal just before a read at its
transition time. The client sees only the error fields and requested snapshots.

At t=5 the client can read immediately, except for `idempotency_in_flight`
with a 10 s hint, when the first early read is at t=15. A stray hint on
`idempotency_conflict` does not delay a read. Polling stops at the first
terminal observation for the bound session or at t=25 inclusive.

Pair each scenario with its opposite outcome at the same time and error
settings. For a transition at t=26, both histories are identical through t=25.
Any deterministic client forced to choose a terminal state must be wrong at
least once per such pair. The test also checks that another session's
`completed` response cannot settle the original session.

A verified report requires a matching observation. Lag runs from transition to
verified report. The mean includes only verified outcomes.
Two negative controls start with one early read. Guessing cancellation on
an unresolved read produced 148 unsupported claims, 74 of them wrong.
Logging a fresh-key write intent instead produced 148 write events.
Those events are counters only and never change the simulated session.

### Scope

[Discussion #344](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-8095074016)
and [Daniel's experiment](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-7961694864)
motivated this independent fixture. [Proposal #345](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/pull/345)
distinguishes a permanent conflict from a retryable in-flight request in
[§6.4](https://github.com/KomalSrinivasan/agentic-commerce-protocol/blob/d318839a1c014910da2a34234a722de59759f968/rfcs/rfc.agentic_checkout.md#L271-L300).
The read schedule is an experimental choice. The
[session lookup](https://github.com/KomalSrinivasan/agentic-commerce-protocol/blob/d318839a1c014910da2a34234a722de59759f968/spec/unreleased/openapi/openapi.agentic_checkout.yaml#L199-L209)
supplies status for a known session. This simplified peer assumes zero latency
and fresh reads. The result concerns session status only. No network, SDK,
model or payment service runs. Counts on this grid do not estimate real-world rates.

## Server delay hints

The separate [checkout test](test_sdk_retry.py) asks how many requests
arrive before the application sees a server-supplied `retry_after` hint.
The 3 s and 10 s hints come from [ACP #344](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-7891146744).

```sh
.venv-0.28.0/bin/python -IB test_sdk_retry.py -q
```

A scripted agent calls `complete_checkout_session` once through OpenAI Agents
Python 0.28.0 and MCP 2.4.0. The in-memory store returns a JSON-RPC error
with `error.data.code = idempotency_in_flight` and `error.data.retry_after`
on every attempt. The test counts completion requests at the instant
`failure_error_function` first runs.

| Hint | Retries | Requests | Retry |
|---:|:---|---:|:---|
| 3 s | default | 1 | none |
| 3 s | 1 | 2 | before 3 s |
| 10 s | default | 1 | none |
| 10 s | 1 | 2 | before 10 s |

In both opt-in cases, the mock received two requests with identical
arguments and the same idempotency key, but different JSON-RPC IDs.
Both attempts returned errors. The test prints the measured interval
between arrivals using a monotonic clock. The exact time varies.

The SDK uses Streamable HTTP with an in-memory `httpx2.MockTransport`.
No model inference, live store, credentials or payments are involved.

[Results in ACP #344](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-7891762574) · [Retry semantics in ACP #345](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/pull/345#issuecomment-7891800758)

---

Independent tests prepared with AI assistance.
