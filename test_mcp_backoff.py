"""Measure the actual interval between two MCP tools/call requests.

Use Python 3.12 with one of the pinned SDK releases in the README.
The model, Runner and checkout fixture are outside this measurement.
No retry_after hint or simulated clock is used.
"""

import asyncio
import json
import logging
import os
import statistics
import sys
import time
import unittest
from importlib.metadata import version

import httpx2
from agents import set_trace_provider
from agents.tracing.provider import DefaultTraceProvider
from agents.mcp import MCPServerStreamableHttp
from mcp.shared.exceptions import MCPError

BACKOFF_MS = 250
REPEATS = 5
AMBIGUOUS = (-32000, -32001)
CONTROL = -32603
SDK = version("openai-agents")
TOOL = "read_sample"


class Peer:
    """Return a complete JSON-RPC error for every call to a read-only tool."""

    def __init__(self, code):
        self.code = code
        self.arrivals = []
        self.initializations = 0

    def __call__(self, request):
        if request.method != "POST":
            return httpx2.Response(405)
        msg = json.loads(request.content)
        if "id" not in msg:
            return httpx2.Response(202)
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        match msg["method"]:
            case "initialize":
                self.initializations += 1
                reply["result"] = {
                    "protocolVersion": msg["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "local-peer", "version": "1"},
                }
            case "tools/list":
                reply["result"] = {
                    "tools": [{"name": TOOL, "inputSchema": {"type": "object"}}]
                }
            case "tools/call":
                self.arrivals.append((time.monotonic_ns(), msg["params"]))
                reply["error"] = {"code": self.code, "message": "fixture error"}
            case _:
                reply["error"] = {"code": -32601, "message": "Unknown method"}
        return httpx2.Response(200, json=reply)


async def attempt(code, retries):
    peer = Peer(code)

    def client(**kwargs):
        return httpx2.AsyncClient(
            transport=httpx2.MockTransport(peer), trust_env=False, **kwargs
        )

    async with MCPServerStreamableHttp(
        name="probe",
        params={"url": "https://peer.invalid/mcp", "httpx_client_factory": client},
        max_retry_attempts=retries,
        retry_backoff_seconds_base=BACKOFF_MS / 1000,
    ) as server:
        try:
            await server.call_tool(TOOL, {"sample": 1})
        except MCPError as error:
            if error.code != code:
                raise
        else:
            raise AssertionError("The fixture always returns a JSON-RPC error")
    return peer


class Backoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if SDK not in {"0.28.0", "0.29.0", "0.30.0"}:
            raise RuntimeError(f"No expectation defined for openai-agents {SDK}")
        pins = {"mcp": "2.4.0", "httpx2": "2.18.1", "openai": "3.74.1"}
        for package, expected in pins.items():
            if version(package) != expected:
                raise RuntimeError(f"Expected {package}=={expected}, got {version(package)}")
        print(f"openai-agents={SDK} mcp={version('mcp')} backoff={BACKOFF_MS}ms")

    def checked_attempt(self, code, retries):
        peer = asyncio.run(attempt(code, retries))
        self.assertEqual(len(peer.arrivals), 1 + retries)
        for _, params in peer.arrivals:
            self.assertEqual(params["name"], TOOL)
            self.assertEqual(params["arguments"], {"sample": 1})
        return peer

    def test_retries_disabled(self):
        for code in (*AMBIGUOUS, CONTROL):
            with self.subTest(code=code):
                self.checked_attempt(code, retries=0)

    def test_one_retry(self):
        report = [
            f"## Agents {SDK} · {BACKOFF_MS} ms configured",
            "",
            "Intervals between two tools/call requests. Five local runs per error.",
            "",
            "| JSON-RPC code | Median (ms) | All intervals (ms) |",
            "| --- | ---: | --- |",
        ]
        for code in (*AMBIGUOUS, CONTROL):
            with self.subTest(code=code):
                gaps = []
                inits = []
                for _ in range(REPEATS):
                    peer = self.checked_attempt(code, retries=1)
                    (first, _), (second, _) = peer.arrivals
                    gaps.append((second - first) / 1_000_000)
                    inits.append(peer.initializations)
                median = statistics.median(gaps)
                samples = ", ".join(f"{gap:.2f}" for gap in gaps)
                print(
                    f"code={code} calls=2 init={inits} "
                    f"gaps_ms=[{samples}] median_ms={median:.2f}",
                    flush=True,
                )
                report.append(f"| {code} | {median:.2f} | {samples} |")
                # The historical signature is an early retry for these two codes.
                # Use a wide separation and a median to tolerate scheduler stalls.
                if SDK == "0.28.0" and code in AMBIGUOUS:
                    self.assertLess(median, BACKOFF_MS / 2)
                else:
                    self.assertGreaterEqual(median, BACKOFF_MS - 5)

        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary and os.environ.get("GITHUB_ACTIONS") == "true":
            with open(summary, "a", encoding="utf-8") as out:
                print("\n".join(report), file=out)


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
