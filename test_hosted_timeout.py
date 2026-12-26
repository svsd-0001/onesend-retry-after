"""Count Responses POSTs for the same read timeout with and without a hosted tool."""

import json
import logging
import sys
import unittest
from importlib.metadata import version
from unittest.mock import patch

import httpx2
from agents import (
    Agent,
    HostedMCPTool,
    ModelRetrySettings,
    ModelSettings,
    OpenAIResponsesModel,
    RunConfig,
    Runner,
    retry_policies,
)
from agents.tracing import setup
from agents.tracing.provider import DefaultTraceProvider
from openai import APITimeoutError, AsyncOpenAI

BASE = "https://responses.invalid/v1"
TOOL = {
    "type": "mcp",
    "server_label": "inventory",
    "server_url": "https://inventory.invalid/mcp",
}
APPROVAL = {
    "type": "mcp_approval_response",
    "approval_request_id": "mcpr_fixture",
    "approve": True,
}


async def observe_timeout(*, hosted=False, approval=False):
    """Record serialized model requests. The mock never dispatches a tool."""
    posts = []

    def respond(request):
        if request.method != "POST" or str(request.url) != BASE + "/responses":
            raise AssertionError("Unexpected HTTP request")
        posts.append(json.loads(request.content))
        raise httpx2.ReadTimeout("No response after dispatch", request=request)

    transport = httpx2.MockTransport(respond)
    async with AsyncOpenAI(
        api_key="offline",
        base_url=BASE,
        http_client=httpx2.AsyncClient(transport=transport, trust_env=False),
        max_retries=0,  # Only the runner can retry.
    ) as client:
        retry = ModelRetrySettings(
            max_retries=1,
            policy=retry_policies.network_error(),
            backoff={"initial_delay": 0.0, "max_delay": 0.0, "jitter": False},
        )
        agent = Agent(
            name="inventory",
            model=OpenAIResponsesModel(model="gpt-4.1", openai_client=client),
            model_settings=ModelSettings(retry=retry),
            tools=[HostedMCPTool(tool_config=dict(TOOL))] if hosted else [],
        )
        # Prevent lazy initialization of the default HTTP trace exporter.
        provider = DefaultTraceProvider()
        provider.set_disabled(True)
        try:
            with patch.object(setup, "GLOBAL_TRACE_PROVIDER", provider):
                await Runner.run(
                    agent,
                    [dict(APPROVAL)] if approval else "Check the reservation.",
                    run_config=RunConfig(tracing_disabled=True),
                )
        except APITimeoutError as exc:
            if not isinstance(exc.__cause__, httpx2.ReadTimeout):
                raise
            return posts
        raise AssertionError("Expected the mocked read timeout")


class HostedTimeout(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_by_request_shape(self):
        plain = await observe_timeout()
        hosted = await observe_timeout(hosted=True)
        approval = await observe_timeout(approval=True)
        print(
            f"Agents {version('openai-agents')} | Responses POSTs | "
            f"plain={len(plain)} hosted={len(hosted)} approval={len(approval)}"
        )
        self.assertEqual(len(plain), 2)
        self.assertEqual(plain[0], plain[1])
        self.assertFalse(plain[0].get("tools"))
        # Change only one field at a time in the first serialized request.
        self.assertEqual(hosted, [dict(plain[0], tools=[TOOL])])
        self.assertEqual(approval, [dict(plain[0], input=[APPROVAL])])


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise PermissionError("This test runs offline")


if __name__ == "__main__":
    sys.addaudithook(offline)
    logging.getLogger("openai.agents").setLevel(logging.CRITICAL)
    unittest.main()
