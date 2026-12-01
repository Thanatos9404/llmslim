"""Token counting per model where a model can only be named: the HTTP server, the MCP server, the chat endpoint and
the proxy. The Python side is in ``test_token_counters.py``."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from llmslim import count_tokens
from llmslim.memory import Memory
from llmslim.tokens import _claude_estimate

KEY = "k" * 32
AUTH = {"Authorization": f"Bearer {KEY}"}
CLAUDE = "claude-sonnet-4-5"
QUESTION = "What is my rent?"


def _clock():
    moments = iter(
        datetime(2026, 10, 1, 9, tzinfo=timezone.utc) + timedelta(minutes=m) for m in range(100_000)
    )
    return lambda: next(moments)


def _memory(turns: int = 40, **options) -> Memory:
    memory = Memory(clock=_clock(), **options)
    for i in range(turns):
        memory.add(
            [
                {
                    "role": "user",
                    "content": f"Note {i}: in month {i} my rent in Pune was {9000 + 37 * i} rupees, and I "
                    f"pay it on day {1 + i % 28}.",
                },
                {
                    "role": "assistant",
                    "content": f"Noted, the rent for month {i} is {9000 + 37 * i} rupees. " * 3,
                },
            ],
            user_id="asha",
        )
    return memory


LONG_TEXT = (
    "I moved to Pune last month, and the new flat is close to the office. The rent is a little higher than in "
    "Indore, but I save an hour of travel every day.\n\n"
) * 40


# --------------------------------------------------------------------------- llmslim serve


@pytest.fixture
def client():
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from starlette.testclient import TestClient

    from llmslim.server import create_app

    return TestClient(create_app(_memory(), api_keys=[KEY]))


def _search(client, **body):
    return client.post(
        "/v1/memories/search",
        json={"query": QUESTION, "user_id": "asha", "budget": 300, **body},
        headers=AUTH,
    )


def test_search_counts_its_budget_as_the_named_model_does(client):
    default = _search(client).json()
    assert "token_counter" not in default  # the answer is as before when no model is named
    assert default["tokens"] == count_tokens(default["text"]) <= 300

    claude = _search(client, model=CLAUDE).json()
    assert claude["token_counter"] == "claude-estimate"
    assert claude["tokens"] == _claude_estimate(claude["text"]) <= 300
    assert claude["history_tokens"] > default["history_tokens"]
    assert len(claude["text"]) < len(default["text"])
    assert _claude_estimate(default["text"]) > 300  # the default count ran over a Claude budget

    # A name that is not recognised counts the default way, and the answer says so.
    unknown = _search(client, model="a-model-nobody-has-heard-of").json()
    assert unknown["token_counter"] in ("tiktoken", "heuristic")
    assert unknown["text"] == default["text"] and unknown["tokens"] == default["tokens"]


def test_fit_counts_its_budget_as_the_named_model_does(client):
    def fit(**body):
        return client.post(
            "/v1/context/fit", json={"text": LONG_TEXT, "budget": 200, **body}, headers=AUTH
        )

    default = fit().json()
    assert set(default) == {"text", "tokens", "original_tokens"}
    assert default["original_tokens"] == count_tokens(LONG_TEXT)

    claude = fit(model=CLAUDE).json()
    assert claude["token_counter"] == "claude-estimate"
    assert claude["original_tokens"] == _claude_estimate(LONG_TEXT)
    assert claude["tokens"] == _claude_estimate(claude["text"]) <= 200 * 1.02
    assert len(claude["text"]) < len(default["text"])

    newer = fit(model="gpt-4o").json()
    assert newer["token_counter"] in ("tiktoken:o200k_base", "tiktoken", "heuristic")
    assert newer["tokens"] == count_tokens(newer["text"], model="gpt-4o") <= 200 * 1.02


@pytest.mark.parametrize("model", [4, True, ["claude"], {"name": "claude"}, "", "   ", "m" * 201])
def test_a_model_that_is_not_a_name_is_a_400(client, model):
    for response in (
        _search(client, model=model),
        client.post(
            "/v1/context/fit", json={"text": LONG_TEXT, "budget": 200, "model": model}, headers=AUTH
        ),
    ):
        assert response.status_code == 400
        error = response.json()["error"]
        assert (
            error["type"] == "invalid_request" and "model must be a model name" in error["message"]
        )


def test_a_null_model_is_no_model(client):
    found = _search(client, model=None).json()
    assert "token_counter" not in found
    assert found["text"] == _search(client).json()["text"]


def test_a_server_started_for_a_model_counts_that_way_by_default():
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from starlette.testclient import TestClient

    from llmslim.server import create_app

    client = TestClient(create_app(_memory(token_counter=CLAUDE), api_keys=[KEY]))
    found = _search(client).json()
    assert "token_counter" not in found
    assert found["tokens"] == _claude_estimate(found["text"]) <= 300
    fitted = client.post(
        "/v1/context/fit", json={"text": LONG_TEXT, "budget": 200}, headers=AUTH
    ).json()
    assert fitted["original_tokens"] == _claude_estimate(LONG_TEXT)
    assert fitted["tokens"] == _claude_estimate(fitted["text"]) <= 200 * 1.02
    # A request can still name another model.
    other = _search(client, model="gpt-4").json()
    assert (
        other["tokens"] == count_tokens(other["text"])
        and other["token_counter"] != "claude-estimate"
    )


def test_the_serve_and_mcp_commands_take_a_model(tmp_path):
    pytest.importorskip("starlette")
    from llmslim import server

    assert server.build_parser().parse_args([]).model is None
    assert server.build_parser().parse_args(["--model", CLAUDE]).model == CLAUDE
    db = str(tmp_path / "memory.db")
    assert server.open_memory(db, budget=500, program="test").token_counter is None
    named = server.open_memory(db, budget=500, program="test", model=CLAUDE)
    assert named.token_counter == CLAUDE and named.budget == 500
    assert server.open_memory(db, budget=500, program="test", model="").token_counter is None

    pytest.importorskip("mcp")
    from llmslim import mcp_server

    assert mcp_server.build_parser().parse_args([]).model is None
    assert mcp_server.build_parser().parse_args(["--model", "claude"]).model == "claude"


# --------------------------------------------------------------------------- llmslim mcp


def _call(server, tool, arguments):
    from mcp import Client

    async def run():
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    assert not result.is_error, result
    return "\n".join(block.text for block in result.content if getattr(block, "text", None))


def _recalled(text: str) -> str:
    """The history a ``recall`` answer carries, after its one-line note."""
    return text.split("\n\n", 1)[1]


def test_the_mcp_tools_count_as_the_named_model_does():
    pytest.importorskip("mcp")
    from llmslim.mcp_server import build_server

    server = build_server(_memory(), user_id="asha")
    default = _recalled(_call(server, "recall", {"query": QUESTION, "budget": 300}))
    claude = _recalled(_call(server, "recall", {"query": QUESTION, "budget": 300, "model": CLAUDE}))
    assert count_tokens(default) <= 300 < _claude_estimate(default)
    assert _claude_estimate(claude) <= 300 and len(claude) < len(default)
    unknown = _call(server, "recall", {"query": QUESTION, "budget": 300, "model": "who-knows"})
    assert _recalled(unknown) == default

    fitted = _call(server, "fit_context", {"text": LONG_TEXT, "budget": 200})
    as_claude = _call(server, "fit_context", {"text": LONG_TEXT, "budget": 200, "model": CLAUDE})
    assert count_tokens(fitted) <= 200 * 1.02 < _claude_estimate(fitted)
    assert _claude_estimate(as_claude) <= 200 * 1.02


def test_the_mcp_tools_list_the_model_argument():
    pytest.importorskip("mcp")
    from llmslim.mcp_server import build_server
    from mcp import Client

    async def run():
        async with Client(build_server(_memory(turns=1), user_id="asha")) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    tools = asyncio.run(run())
    for name in ("recall", "fit_context"):
        schema = tools[name].input_schema
        assert "model" in schema["properties"] and "model" not in schema.get("required", [])
    for name in ("remember", "list_memories", "forget"):
        assert "model" not in tools[name].input_schema["properties"]


def test_an_mcp_server_started_for_a_model_counts_that_way_by_default():
    pytest.importorskip("mcp")
    from llmslim.mcp_server import build_server

    server = build_server(_memory(token_counter=CLAUDE), user_id="asha")
    recalled = _recalled(_call(server, "recall", {"query": QUESTION, "budget": 300}))
    assert _claude_estimate(recalled) <= 300
    fitted = _call(server, "fit_context", {"text": LONG_TEXT, "budget": 200})
    assert _claude_estimate(fitted) <= 200 * 1.02
    # A call can still name another model.
    other = _recalled(_call(server, "recall", {"query": QUESTION, "budget": 300, "model": "gpt-4"}))
    assert count_tokens(other) <= 300 < _claude_estimate(other)


# --------------------------------------------------------------------------- the chat endpoint


def _plan(model, **options):
    from llmslim._openai_chat import ChatUpstream, plan_request

    payload = {"messages": [{"role": "user", "content": QUESTION}]}
    if model is not None:
        payload["model"] = model
    config = ChatUpstream("http://127.0.0.1:11434/v1", **options)
    return plan_request(payload, {"x-llmslim-user-id": "asha"}, config, max_budget=100_000)


@pytest.mark.parametrize(
    ("model", "counted"),
    [
        ("claude-sonnet-4-5", True),
        ("anthropic/claude-haiku-5-5", True),
        ("us.anthropic.claude-3-5-sonnet-20241022-v2:0", True),
        ("gpt-4o", False),
        ("openai/gpt-5", False),
        ("gpt-4", False),
        ("llama3:8b", False),
        ("my-deployment", False),
        (None, False),
        (7, False),
        ("claude" * 60, False),
    ],
)
def test_a_chat_request_for_a_claude_model_is_counted_as_claude_counts(model, counted):
    pytest.importorskip("httpx")
    plan = _plan(model)
    assert plan.model == (model if counted else None)


def test_chat_recall_holds_its_budget_in_the_requested_models_tokens():
    pytest.importorskip("httpx")
    from llmslim._openai_chat import search_memory

    memory = _memory()
    messages = [{"role": "user", "content": QUESTION}]
    default = search_memory(memory, _plan("my-deployment", memory_budget=300), messages)
    claude = search_memory(memory, _plan(CLAUDE, memory_budget=300), messages)
    assert default.tokens == count_tokens(default.text) <= 300 < _claude_estimate(default.text)
    assert claude.tokens == _claude_estimate(claude.text) <= 300
    # A name LLMSlim cannot place leaves the memory's own counter in charge.
    for_claude = _memory(token_counter=CLAUDE)
    kept = search_memory(for_claude, _plan("my-deployment", memory_budget=300), messages)
    assert kept.tokens == _claude_estimate(kept.text) <= 300


# --------------------------------------------------------------------------- the proxy


def _log(lines: int) -> str:
    body = "\n".join(f"tests/test_api.py::test_case_{i} PASSED" for i in range(lines))
    return body + "\ntests/test_api.py::test_rounding FAILED\n=== 1 failed in 3.21s ==="


def _request(text: str):
    return {
        "model": "claude-sonnet-4-5",
        "messages": [
            {"role": "user", "content": "Run the tests."},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "pytest"}}
                ],
            },
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "c1", "content": text}],
            },
        ],
    }


class _Blocks(dict):
    """A block cache in memory."""

    def put(self, key, *, tool, original, compressed, before, after):
        self[key] = (compressed, before, after)


def test_the_proxy_counts_tool_output_as_claude_does():
    pytest.importorskip("starlette")
    from llmslim.proxy import Policy, rewrite_request

    assert Policy().token_counter == "claude"
    log = _log(400)
    body, report = rewrite_request(_request(log), _Blocks())
    text = body["messages"][-1]["content"][0]["content"]
    assert report.compressed == 1
    assert report.tokens_before == _claude_estimate(log) > count_tokens(log)
    assert report.tokens_after == _claude_estimate(text)
    assert f"from {_claude_estimate(log):,} to about" in text

    # The default thresholds are 0.12's cut-off in Claude's tokens: what 0.12 left alone is left alone, and what
    # it shortened is shortened. (Sizes well clear of the cut-off; right at it the two counts can disagree.)
    assert (Policy().min_tokens, Policy().min_keep) == (3000, 2000)
    as_0_12 = Policy(min_tokens=1500, min_keep=1000, token_counter=count_tokens)
    for lines, shortened in ((40, 0), (100, 0), (160, 1), (250, 1), (400, 1)):
        output = _log(lines)
        assert rewrite_request(_request(output), _Blocks())[1].compressed == shortened, lines
        assert rewrite_request(_request(output), _Blocks(), as_0_12)[1].compressed == shortened, (
            lines
        )
    # The thresholds are in the counter's tokens: 0.12's numbers, counted as Claude counts, cut sooner.
    between = _log(100)
    assert count_tokens(between) <= 1500 < _claude_estimate(between) <= 3000
    sooner = Policy(min_tokens=1500, min_keep=1000)
    assert rewrite_request(_request(between), _Blocks(), sooner)[1].compressed == 1
    body, report = rewrite_request(_request(log), _Blocks(), as_0_12)
    assert report.tokens_before == count_tokens(log)
    assert report.tokens_after == count_tokens(body["messages"][-1]["content"][0]["content"])
    # A counter that cannot count is refused when the policy is made, not on every request.
    for wrong in (None, 4, ["claude"]):
        with pytest.raises(TypeError):
            Policy(token_counter=wrong)
