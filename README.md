# OneSend Sentinel · MCP retries

**The client is set to wait 250 ms. How soon does the next tool request arrive?**

An in-memory peer returns a complete JSON-RPC error for a read-only tool.
The test records the gap in milliseconds between two `tools/call` requests with one retry enabled.

| SDK | -32000 | -32001 | -32603 |
| --- | ---: | ---: | ---: |
| 0.28.0 | 2.40 | 1.74 | 251.55 |
| 0.29.0 | 255.24 | 254.17 | 251.31 |
| 0.30.0 | 255.36 | 254.66 | 251.97 |

[45 measurements](samples.txt) · [Test](test_mcp_backoff.py) · [CI runs](https://github.com/svsd-0001/onesend-retry-after/actions/workflows/retry.yml)

Each cell is the median of five runs with OpenAI Agents Python on Python 3.12.16 and MCP 2.4.0. Error `-32603` is the control.
The fixture creates a fresh peer for each run. A monotonic clock measures
arrival times, including any session setup between requests.

[svsd-0001 reported the issue](https://github.com/openai/openai-agents-python/issues/6840) and
[retested the patch](https://github.com/openai/openai-agents-python/pull/6842#issuecomment-7894726446).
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

## Checkout experiment · Server delay hints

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
