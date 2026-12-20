# OneSend Sentinel

An offline test of MCP checkout retries in OpenAI Agents Python 0.28.0.
The 3 s and 10 s delays come from the [experiment in ACP #344](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-7891146744).

## Run locally

Python 3.12. The tests run offline after installation.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -IB test_sdk_retry.py -q
```

## Requests before the first error callback

A scripted agent calls `complete_checkout_session` once through OpenAI Agents
Python 0.28.0 and MCP 2.4.0. The in-memory store returns a JSON-RPC error
with `error.data.code = idempotency_in_flight` and `error.data.retry_after`
on every attempt. The test counts completion requests at the instant
`failure_error_function` first runs.

| Delay | SDK retry setting | Requests before callback | Second request |
|---:|:---|---:|:---|
| 3 s | default | 1 | none |
| 3 s | `max_retry_attempts=1` | 2 | before 3 s |
| 10 s | default | 1 | none |
| 10 s | `max_retry_attempts=1` | 2 | before 10 s |

In both opt-in cases, the mock received two requests with identical
arguments and the same idempotency key, but different JSON-RPC IDs.
Both attempts returned errors. The test prints the measured interval
between arrivals using a monotonic clock. The exact time varies.

The SDK uses Streamable HTTP with an in-memory `httpx2.MockTransport`.
No model inference, live store, credentials or payments are involved.


[Results in ACP #344](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/issues/344#issuecomment-7891762574) · [Retry semantics in ACP #345](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol/pull/345#issuecomment-7891800758)
