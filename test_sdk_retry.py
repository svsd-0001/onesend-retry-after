"""Can the application see retry_after before the next checkout request goes out?"""

import json
import logging
import sys
import time
import unittest
from typing import NamedTuple

import httpx2
from agents import (
    Agent,
    Model,
    ModelResponse,
    RunConfig,
    Runner,
    Usage,
    set_trace_provider,
)
from agents.mcp import MCPServerStreamableHttp
from agents.tracing.provider import DefaultTraceProvider
from mcp.shared.exceptions import MCPError
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

COMPLETE = "complete_checkout_session"
SESSION = {"id": "cs_example", "meta": {"api_version": "2026-04-17"}}
REQUEST = {
    "id": SESSION["id"],
    "meta": {**SESSION["meta"], "idempotency_key": "same-checkout"},
    "payload": {
        "payment_data": {
            "handler_id": "example",
            "instrument": {"type": "card", "credential": {"type": "spt", "token": "fixture"}},
        }
    },
}


class Completion(NamedTuple):
    rpc_id: int | str
    arguments: dict
    received_at: float


class Store:
    """An earlier request is already in flight. All completion calls collide."""

    def __init__(self, hint):
        self.hint = hint
        self.completions = []

    def __call__(self, request):
        if request.method != "POST":
            return httpx2.Response(405)
        msg = json.loads(request.content)
        if "id" not in msg:
            return httpx2.Response(202)
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        params = msg.get("params", {})
        match msg["method"]:
            case "initialize":
                reply["result"] = {
                    "protocolVersion": params["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "local-shop", "version": "1"},
                }
            case "tools/list":
                reply["result"] = {"tools": [{"name": COMPLETE, "inputSchema": {"type": "object"}}]}
            case "tools/call" if params["name"] == COMPLETE:
                self.completions.append(
                    Completion(msg["id"], params["arguments"], time.monotonic())
                )
                data = {
                    "type": "invalid_request",
                    "code": "idempotency_in_flight",
                    "message": "In flight",
                    "retry_after": self.hint,
                }
                reply["error"] = {"code": -32000, "message": "In flight", "data": data}
            case _:
                reply["error"] = {"code": -32601, "message": "Method not found"}
        return httpx2.Response(200, json=reply)


class Buyer(Model):
    """Make one logical tool call, then report the delay the app received."""

    def __init__(self):
        self.steps = 0

    async def get_response(
        self,
        system_instructions,
        input,
        model_settings,
        tools,
        output_schema,
        handoffs,
        tracing,
        **kwargs,
    ):
        self.steps += 1
        if self.steps == 1:
            item = ResponseFunctionToolCall(
                type="function_call",
                name=COMPLETE,
                arguments=json.dumps(REQUEST),
                call_id="checkout",
            )
        else:
            output = next(
                x["output"]
                for x in reversed(input)
                if isinstance(x, dict)
                and x.get("type") == "function_call_output"
                and x["call_id"] == "checkout"
            )
            item = ResponseOutputMessage(
                id="done",
                role="assistant",
                type="message",
                status="completed",
                content=[ResponseOutputText(type="output_text", text=output, annotations=[])],
            )
        return ModelResponse(output=[item], usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError


class RetryAfter(unittest.IsolatedAsyncioTestCase):
    async def check_timing(self, seconds, retry):
        store = Store(seconds)
        buyer = Buyer()
        callbacks = []

        def on_error(ctx, error):
            if not isinstance(error, MCPError) or error.code != -32000:
                raise error
            if error.data.get("code") != "idempotency_in_flight":
                raise error
            # This snapshot distinguishes a retry below the callback from a later one.
            callbacks.append((len(store.completions), error.data["retry_after"]))
            return str(error.data["retry_after"])

        def client(**kwargs):
            return httpx2.AsyncClient(
                transport=httpx2.MockTransport(store), trust_env=False, **kwargs
            )

        # Leave the SDK default untouched except in the opt-in control.
        options = {"max_retry_attempts": 1} if retry else {}
        async with MCPServerStreamableHttp(
            name="shop",
            params={"url": "https://shop.invalid/mcp", "httpx_client_factory": client},
            failure_error_function=on_error,
            **options,
        ) as server:
            result = await Runner.run(
                Agent(name="buyer", model=buyer, mcp_servers=[server]),
                "Complete the test checkout once.",
                max_turns=2,
                run_config=RunConfig(tracing_disabled=True),
            )
        self.assertEqual(buyer.steps, 2)
        self.assertEqual(result.final_output, str(seconds))
        self.assertEqual(callbacks, [(2 if retry else 1, seconds)])
        count, _ = callbacks[0]
        self.assertEqual(len(store.completions), count)
        for request in store.completions:
            self.assertEqual(request.arguments, REQUEST)

        interval = "n/a"
        if retry:
            first, second = store.completions
            self.assertNotEqual(first.rpc_id, second.rpc_id)
            elapsed = second.received_at - first.received_at
            self.assertGreaterEqual(elapsed, 0)
            self.assertLess(elapsed, seconds)
            interval = f"{elapsed:.4f}s"
        print(
            f"hint={seconds}s retries={'1' if retry else 'default'} "
            f"requests_before_handler={count} interval={interval}",
            flush=True,
        )

    async def test_default_3s(self):
        await self.check_timing(3, retry=False)

    async def test_one_retry_3s(self):
        await self.check_timing(3, retry=True)

    async def test_default_10s(self):
        await self.check_timing(10, retry=False)

    async def test_one_retry_10s(self):
        await self.check_timing(10, retry=True)


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise PermissionError("This test runs offline")


if __name__ == "__main__":
    sys.addaudithook(offline)
    provider = DefaultTraceProvider()
    provider.set_disabled(True)
    set_trace_provider(provider)
    logging.getLogger("openai.agents").setLevel(logging.CRITICAL)
    unittest.main()
