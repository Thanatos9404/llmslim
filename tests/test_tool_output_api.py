"""The public tool-output API: fit_text, shorten_tool_output, TOOL_HINT, shorten_json, is_json and warmup.

fit_text reads JSON: a fact deep inside single-line JSON is kept, through ``llmslim.fit_text``, the MCP tool
``fit_context`` and ``POST /v1/context/fit``. Text that is not JSON takes the path it always took, and comes back
byte for byte as it did. Hostile JSON (huge, deeply nested, cut short, almost JSON) stays cheap and never raises.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import llmslim
from llmslim import (
    TOOL_HINT,
    count_tokens,
    fit_text,
    is_json,
    shorten_json,
    shorten_tool_output,
    warmup,
)
from llmslim import _fit as fit_module
from llmslim.tokens import token_counter_for, use_token_counter

try:
    from hypothesis import HealthCheck, given, settings
    from hypothesis import strategies as st
except ImportError:  # pragma: no cover - hypothesis is a dev dependency
    given = None

ROOT = Path(__file__).resolve().parents[1]
BOUND = 5.0  # seconds; see tests/test_security_dos.py
QUESTION = "When is the dentist appointment?"
FACT = "Clinic 4B, Baner Road"


def calendar(events: int = 300, special: int = 217, **dumps) -> str:
    """A calendar listing as an API returns it: one line of JSON, with the fact that matters deep inside it."""
    items = [
        {
            "id": f"evt_{i}",
            "summary": f"Weekly sync {i}",
            "start": f"2026-12-{1 + i % 28:02d}T10:00:00+05:30",
            "attendees": [{"email": f"person{i}@example.com", "responseStatus": "accepted"}],
            "description": "Agenda: status, blockers, and the plan for next week; " * 6,
        }
        for i in range(events)
    ]
    items[special]["summary"] = "Dentist appointment with Dr. Mehta"
    items[special]["location"] = FACT
    return json.dumps(
        {"kind": "calendar#events", "items": items, "nextPageToken": "CiAKGjB"}, **dumps
    )


def as_text(text: str, budget: int, query=None) -> str:
    """fit_text as it was before it read JSON: every text goes down the text path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(fit_module, "_shortener", lambda text, query: None)
        return fit_text(text, budget, query)


# ----------------------------------------------------------------------------- the names


def test_the_names_are_public_and_the_private_paths_still_import():
    from llmslim._fit import fit_text as private_fit
    from llmslim._json_output import is_json as private_is_json
    from llmslim._json_output import shorten_json as private_shorten_json
    from llmslim._tool_output import SHELL_HINT
    from llmslim._tool_output import TOOL_HINT as private_hint
    from llmslim._tool_output import shorten_tool_output as private_shorten

    for name in (
        "fit_text",
        "shorten_tool_output",
        "TOOL_HINT",
        "shorten_json",
        "is_json",
        "warmup",
    ):
        assert name in llmslim.__all__ and getattr(llmslim, name) is not None
    assert fit_text is private_fit and is_json is private_is_json
    assert shorten_json is private_shorten_json and shorten_tool_output is private_shorten
    assert TOOL_HINT is private_hint and isinstance(TOOL_HINT, str) and TOOL_HINT != SHELL_HINT


def test_the_names_load_on_first_use_so_importing_llmslim_costs_what_it_did():
    script = (
        "import json, sys\n"
        "import llmslim\n"
        "lazy = ('llmslim._fit', 'llmslim._json_output', 'llmslim._tool_output', 'llmslim._warmup')\n"
        "at_import = [m for m in lazy + ('llmslim.focus', 'sklearn', 'scipy') if m in sys.modules]\n"
        "from llmslim import fit_text, warmup\n"
        "namespace = {}\n"
        "exec('from llmslim import *', namespace)\n"
        "try:\n"
        "    llmslim.no_such_name\n"
        "except AttributeError as error:\n"
        "    missing = str(error)\n"
        "print(json.dumps({\n"
        "    'at_import': at_import,\n"
        "    'loaded': all(m in sys.modules for m in lazy),\n"
        "    'star': all(namespace[n] is getattr(llmslim, n) for n in llmslim.__all__),\n"
        "    'cached': llmslim.__dict__['fit_text'] is fit_text and 'warmup' in vars(llmslim),\n"
        "    'missing': missing,\n"
        "}))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, cwd=ROOT
    )
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {
        "at_import": [],
        "loaded": True,
        "star": True,
        "cached": True,
        "missing": "module 'llmslim' has no attribute 'no_such_name'",
    }


def test_fit_text_of_the_mcp_server_module_is_the_same_function():
    pytest.importorskip("mcp")
    from llmslim import mcp_server

    assert mcp_server.fit_text is fit_text


def _parameters(function):
    return [
        (p.name, p.kind.name, None if p.default is inspect.Parameter.empty else p.default)
        for p in inspect.signature(function).parameters.values()
    ]


def test_the_signatures_1_x_keeps():
    text_budget_query = [
        ("text", "POSITIONAL_OR_KEYWORD", None),
        ("budget", "POSITIONAL_OR_KEYWORD", None),
        ("query", "POSITIONAL_OR_KEYWORD", None),
    ]
    counter = ("token_counter", "KEYWORD_ONLY", None)
    assert _parameters(fit_text) == [*text_budget_query, counter]
    assert _parameters(shorten_json) == [*text_budget_query, counter]
    assert _parameters(is_json) == [("text", "POSITIONAL_OR_KEYWORD", None)]
    assert _parameters(warmup) == []
    assert _parameters(shorten_tool_output) == [
        ("text", "POSITIONAL_OR_KEYWORD", None),
        ("query", "POSITIONAL_OR_KEYWORD", None),
        ("min_tokens", "KEYWORD_ONLY", 1500),
        ("keep_ratio", "KEYWORD_ONLY", 0.35),
        ("min_keep", "KEYWORD_ONLY", 1000),
        ("hint", "KEYWORD_ONLY", "Run a narrower command to see more."),
        ("compress_json", "KEYWORD_ONLY", False),
        counter,
    ]
    for function in (fit_text, shorten_json, is_json, warmup, shorten_tool_output):
        assert inspect.getdoc(function)
        assert all(
            p.annotation is not p.empty for p in inspect.signature(function).parameters.values()
        )
        assert inspect.signature(function).return_annotation is not inspect.Signature.empty


# ----------------------------------------------------------------------------- JSON through fit_text


def test_a_fact_deep_inside_single_line_json_survives_fit_text():
    text = calendar()
    assert "\n" not in text and count_tokens(text) > 30_000
    fitted = fit_text(text, 3000, QUESTION)
    assert count_tokens(fitted) <= 3000 * 1.02
    assert FACT in fitted and "Dentist appointment with Dr. Mehta" in fitted
    # the related event is whole, every other event is still there by its id, and so is the page token
    whole = next(json.loads(line) for line in fitted.splitlines() if FACT in line)
    assert whole["id"] == "evt_217" and whole["attendees"][0]["email"] == "person217@example.com"
    assert all(f'"evt_{i}"' in fitted for i in range(300))
    assert "nextPageToken" in fitted and fitted.startswith("JSON list at .items: 300 items")
    # the same JSON, taken as text, keeps the start of the line and loses the fact
    assert FACT not in as_text(text, 3000, QUESTION)


def test_a_tight_budget_drops_other_items_by_name_and_keeps_the_fact():
    text = calendar()
    for budget in (400, 1200, 2000):
        fitted = fit_text(text, budget, QUESTION)
        assert count_tokens(fitted) <= budget * 1.02
        assert FACT in fitted and "more items not shown: evt_" in fitted
        assert FACT not in as_text(text, budget, QUESTION)


def test_without_a_query_the_fact_survives_when_the_short_fields_of_every_event_fit():
    fitted = fit_text(calendar(), 20_000)
    assert count_tokens(fitted) <= 20_000 * 1.02
    assert FACT in fitted and "Dentist appointment with Dr. Mehta" in fitted
    assert len([line for line in fitted.splitlines() if line.startswith("{")]) == 300


@pytest.mark.parametrize(
    "dumps", [{}, {"indent": 2}, {"separators": (",", ":")}, {"ensure_ascii": False}]
)
def test_json_on_one_line_or_many_is_read_the_same_way(dumps):
    text = "\n  " + calendar(**dumps) + "\n"
    fitted = fit_text(text, 2000, QUESTION)
    assert FACT in fitted and count_tokens(fitted) <= 2000 * 1.02
    assert fitted == fit_text(calendar(), 2000, QUESTION)


def test_json_that_fits_comes_back_unchanged_and_fitting_is_deterministic():
    small = json.dumps({"items": [{"id": i} for i in range(5)]})
    assert fit_text(small, 500) is small
    text = calendar()
    assert fit_text(text, 1500, QUESTION) == fit_text(text, 1500, QUESTION)
    with pytest.raises(ValueError, match="budget must be a positive number of tokens"):
        fit_text(text, 0)


def test_json_without_a_list_takes_the_text_path():
    nested = json.dumps(
        {f"key{i}": {"name": f"value {i}", "note": "words " * 20} for i in range(300)}
    )
    scalars = json.dumps({"a": 1, "b": "two " * 4000})
    two_items = json.dumps([{"note": "words " * 3000}, {"note": "more " * 3000}])
    for text in (nested, scalars, two_items):
        assert is_json(text) and shorten_json(text, 500) is None
        for query in (None, "value 150"):
            fitted = fit_text(text, 500, query)
            assert fitted == as_text(text, 500, query)
            assert count_tokens(fitted) <= 500 * 1.02


@pytest.mark.parametrize("budget", [1, 2, 5, 17, 40, 90, 400])
def test_fit_holds_the_budget_for_json_at_any_budget(budget):
    wide = {f"field{i}": "value " * 12 for i in range(400)}
    documents = [
        calendar(),
        json.dumps(list(range(5000))),
        json.dumps(
            {**wide, "items": [1, 2, 3]}
        ),  # the fields around the list alone are over the budget
        json.dumps([[], [], [], []] * 50),
        json.dumps(
            {"data": {"rows": [{"id": i, "name": "n" * 300} for i in range(200)], "total": 200}}
        ),
    ]
    for text in documents:
        for query in (None, QUESTION):
            fitted = fit_text(text, budget, query)
            assert 0 < count_tokens(fitted) <= budget * 1.02, (budget, text[:40])


def test_shorten_json_aims_for_its_budget_and_refuses_a_budget_of_zero():
    text = calendar()
    for budget in (3000, 6000):
        out = shorten_json(text, budget, QUESTION)
        assert out is not None and FACT in out and count_tokens(out) <= budget * 1.1
    for budget in (0, -5):
        with pytest.raises(ValueError, match="budget must be a positive number of tokens"):
            shorten_json(text, budget)
    assert shorten_json("not json", 100) is None and shorten_json("", 100) is None


def test_is_json_is_true_for_one_object_or_array_only():
    for text in (
        '{"a": 1}',
        "[]",
        "{}",
        " \n[1, 2]\t",
        calendar(),
        '[{"a": [{"b": {}}]}]',
        "[NaN]",
    ):
        assert is_json(text) is True, text
    for text in (
        "",
        "   ",
        "42",
        '"text"',
        "true",
        "null",
        "[1, 2",
        "{'a': 1}",
        "[1, 2,]",
        '{"a": 1}\n{"a": 2}',
        "[INFO] started",
        "{braces} in prose",
        "\ufeff[1]",
        "[" * 100_000,
        "[" + "9" * 6000 + "]",
    ):
        assert is_json(text) is False, text[:30]


# ----------------------------------------------------------------------------- JSON through the tool-output function


def test_shorten_tool_output_still_leaves_json_alone_unless_asked():
    text = calendar()
    assert shorten_tool_output(text, QUESTION) is None
    new_text, before, after = shorten_tool_output(
        text, QUESTION, hint=TOOL_HINT, compress_json=True
    )
    assert FACT in new_text and before == count_tokens(text) and after == count_tokens(new_text)
    note = new_text.splitlines()[0]
    assert note.startswith("[LLMSlim shortened this tool output from") and note.endswith(
        TOOL_HINT + "]"
    )
    assert "every list item" in note


def test_shorten_tool_output_leaves_short_output_alone_and_takes_any_limits():
    log = "\n".join(f"12:00:{i % 60:02d} INFO request {i} ok" for i in range(3000))
    log += "\nERROR: disk full on /var"
    assert shorten_tool_output("short", "x") is None
    assert shorten_tool_output(log, "x", min_tokens=10**9) is None
    assert shorten_tool_output(log, "x", keep_ratio=1.0) is None
    assert shorten_tool_output(log, "x", min_keep=10**9) is None
    new_text, before, after = shorten_tool_output(log, "why did it fail?")
    assert "ERROR: disk full on /var" in new_text and after < before
    assert new_text.splitlines()[0].endswith("Run a narrower command to see more.]")
    # limits that leave nothing to keep still give a shorter text, never an error
    for limits in ({"keep_ratio": 0.0, "min_keep": 0}, {"keep_ratio": -1.0, "min_keep": -10}):
        result = shorten_tool_output(log, "why did it fail?", **limits)
        assert result is not None and result[2] < result[1]
        assert shorten_tool_output(calendar(), None, compress_json=True, **limits) is not None


# ----------------------------------------------------------------------------- JSON through MCP and HTTP


def test_a_fact_deep_inside_single_line_json_survives_the_mcp_fit_context_tool():
    pytest.importorskip("mcp")
    from llmslim.mcp_server import build_server
    from llmslim.memory import Memory
    from mcp import Client

    async def run(arguments):
        async with Client(build_server(Memory())) as client:
            return await client.call_tool("fit_context", arguments)

    text = calendar()
    result = asyncio.run(run({"text": text, "budget": 2000, "query": QUESTION}))
    fitted = "\n".join(block.text for block in result.content if getattr(block, "text", None))
    assert FACT in fitted and count_tokens(fitted) <= 2000 * 1.02
    assert fitted == fit_text(text, 2000, QUESTION)


@pytest.fixture
def client():
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from starlette.testclient import TestClient

    from llmslim.memory import Memory
    from llmslim.server import create_app

    return TestClient(create_app(Memory(), api_keys=["k" * 32]))


AUTH = {"Authorization": "Bearer " + "k" * 32}


def test_a_fact_deep_inside_single_line_json_survives_the_http_fit_route(client):
    text = calendar()
    response = client.post(
        "/v1/context/fit", json={"text": text, "budget": 2000, "query": QUESTION}, headers=AUTH
    )
    body = response.json()
    assert response.status_code == 200 and FACT in body["text"]
    assert body["tokens"] == count_tokens(body["text"]) <= 2000 * 1.02
    assert body["original_tokens"] == count_tokens(text)
    assert body["text"] == fit_text(text, 2000, QUESTION)


def test_hostile_json_over_http_is_a_200_within_the_budget(client):
    for text in hostile_json().values():
        response = client.post("/v1/context/fit", json={"text": text, "budget": 60}, headers=AUTH)
        assert response.status_code == 200, text[:40]
        assert 0 < response.json()["tokens"] <= 60 * 1.02


# ----------------------------------------------------------------------------- hostile and almost-JSON input


def _rows(n: int = 300) -> list:
    return [{"id": i, "name": f"row {i}", "note": "some words here " * 4} for i in range(n)]


def _nested(depth: int):
    value: object = "bottom"
    for _ in range(depth):
        value = [value]
    return value


def hostile_json() -> dict:
    """Valid JSON, or text Python's parser takes for it, that a shortener could trip over."""
    half_pair = ",".join(
        '{"id": %d, "note": "half a pair \\ud83d here %d"}' % (i, i) for i in range(600)
    )
    return {
        "lone surrogates": f"[{half_pair}]",
        "lone surrogates in keys and ids": json.dumps(
            {"bad\ud800key": [{"id": f"\udfff{i}", "name": "n" * 90} for i in range(600)]}
        ),
        "nan and infinity": "["
        + ",".join('{"id": %d, "v": NaN, "w": -Infinity}' % i for i in range(900))
        + "]",
        "duplicate keys": "["
        + ",".join('{"id": 1, "id": %d, "id": "x"}' % i for i in range(900))
        + "]",
        "items nested 200 deep": json.dumps([{"id": i, "deep": _nested(200)} for i in range(40)]),
        "three items nested 900 deep": "[" + ",".join(["[" * 900 + "1" + "]" * 900] * 3) + "]",
        "nested deeper than python parses": "[" * 30_000 + "1" + "]" * 30_000,
        "nothing but brackets": json.dumps([[], {}, [[]], [{}]] * 400),
        "mixed item types": json.dumps(
            [1, "a", None, True, 2.5, {"id": 1}, [1, 2], "x" * 500] * 150
        ),
        "three huge strings": json.dumps(["a " * 20_000, "b " * 20_000, "c " * 20_000]),
        "keys with newlines and controls": json.dumps(
            {"a\nb\x00\x1f": {"c\td": [{"k\n": f"v\n{i}", "id": i} for i in range(700)]}}
        ),
        "a wide object around a small list": json.dumps(
            {**{f"field{i}": "value " * 12 for i in range(600)}, "items": [1, 2, 3]}
        ),
        "padded with whitespace": " \n\t" * 500 + json.dumps(_rows()) + "\n" * 500,
        "ids as long as paragraphs": json.dumps([{"id": "x" * 3000, "n": i} for i in range(60)]),
    }


def not_json() -> dict:
    """Text that starts like JSON, or nearly is JSON, and is not."""
    rows = json.dumps(_rows())
    return {
        "cut short": rows[:-1],
        "cut in the middle": rows[: len(rows) // 2],
        "cut inside a string": rows[: rows.index("row 150") + 3],
        "trailing comma": rows[:-1] + ",]",
        "single quotes": rows.replace('"', "'"),
        "python repr": repr([{"id": i, "ok": True, "note": None} for i in range(900)]),
        "unquoted keys": "["
        + ",".join("{id: %d, name: 'row %d'}" % (i, i) for i in range(900))
        + "]",
        "json lines": "\n".join(json.dumps(row) for row in _rows()),
        "two documents": rows + rows,
        "json then a log line": rows + "\nDone in 3.2 s.",
        "a log line then json": "Response body:\n" + rows,
        "byte order mark": "\ufeff" + rows,
        "comments": "// rows\n" + rows,
        "bracketed log": "\n".join(f"[worker {i}] processed batch {i} ok" for i in range(1500)),
        "braces in prose": "{note} " + "The build server was slow again today. " * 600,
        "a json string": json.dumps("word " * 5000),
        "a number too long to read": "[" + "9" * 6000 + ",1,2,3]",
        "open brackets": "[" * 30_000,
        "open objects": '{"a":' * 8_000,
        "an object key without a value": '{"items": [1, 2, 3], "rest"}' + " word" * 3000,
    }


@pytest.mark.parametrize("name", list(hostile_json()))
def test_hostile_json_is_fitted_without_an_error(name):
    text = hostile_json()[name]
    assert is_json(text) in (True, False)  # never raises; very deep nesting may or may not parse
    for budget in (7, 60, 900):
        for query in (None, "row 300 note"):
            fitted = fit_text(text, budget, query)
            assert 0 < count_tokens(fitted) <= budget * 1.02
            fitted.encode("utf-8")  # a server can send it
            out = shorten_json(text, budget, query)
            assert out is None or out.encode("utf-8")
    result = shorten_tool_output(text, "row 300", min_tokens=50, min_keep=60, compress_json=True)
    assert result is None or result[0].encode("utf-8")


@pytest.mark.parametrize("name", list(not_json()))
def test_almost_json_falls_back_to_the_text_path_unchanged(name):
    text = not_json()[name]
    assert is_json(text) is False and shorten_json(text, 500) is None
    for budget in (60, 900):
        for query in (None, "row 300 note"):
            fitted = fit_text(text, budget, query)
            assert fitted == as_text(text, budget, query)
            assert 0 < count_tokens(fitted) <= budget * 1.02
    # and the tool-output function treats it as text whether or not it may shorten JSON
    plain = shorten_tool_output(text, "row 300", min_tokens=50, min_keep=60)
    assert plain == shorten_tool_output(
        text, "row 300", min_tokens=50, min_keep=60, compress_json=True
    )


def _seconds(function, *args) -> float:
    started = time.perf_counter()
    function(*args)
    return time.perf_counter() - started


def test_huge_json_and_huge_almost_json_stay_cheap():
    from llmslim._json_output import _shortener

    warmup()
    many_small = json.dumps([{"id": i, "ok": True} for i in range(60_000)])  # 60,000 items
    few_large = json.dumps({"rows": [{"id": i, "body": "word " * 4000} for i in range(50)]})
    scalars = json.dumps(list(range(150_000)))
    for text in (many_small, few_large, scalars):
        assert len(text) > 800_000  # about 1 MB each
        assert _seconds(fit_text, text, 2000, "id 31337") < BOUND
        assert _seconds(is_json, text) < BOUND
        # one character short of JSON: read once and refused, then it is the text path's, as before
        assert _seconds(_shortener, text[:-1], "id 31337") < BOUND
    # brackets that never close are refused at once, however many there are
    for text in ("[" * 1_000_000, '{"a":[' * 150_000, "[" * 500_000 + "]" * 500_000):
        assert _seconds(_shortener, text, "x") < 1.0
        assert _seconds(is_json, text) < 1.0


# ----------------------------------------------------------------------------- text that is not JSON is unchanged


def _varied_texts() -> dict:
    rng = random.Random(20261201)
    words = (
        "server cache timeout error retry queue worker deploy region latency budget token memory index "
        "shard replica the of and to in is it that was for with on at by from"
    ).split()

    def sentence() -> str:
        picked = " ".join(rng.choice(words) for _ in range(rng.randint(3, 18)))
        return picked.capitalize() + rng.choice(".?!")

    texts = {
        "readme": (ROOT / "README.md").read_text(encoding="utf-8"),
        "changelog": (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"),
        "python source": (ROOT / "llmslim" / "core.py").read_text(encoding="utf-8"),
        "toml": (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        "log": "\n".join(
            f"2026-11-{1 + i % 28:02d} {rng.choice(['INFO', 'WARN', 'ERROR', 'DEBUG'])} "
            f"{rng.choice(words)} {rng.choice(words)} {rng.randint(0, 9999)}"
            for i in range(600)
        ),
        "pytest output": "\n".join(
            f"tests/test_m{i % 40}.py::test_case_{i} PASSED" for i in range(400)
        )
        + "\nFAILED tests/test_m7.py::test_case_307 - AssertionError: expected 3, got 4\n",
        "traceback": "Traceback (most recent call last):\n"
        + "".join(
            f'  File "app/m{i}.py", line {i * 7}, in f{i}\n    step_{i}()\n' for i in range(300)
        )
        + "ValueError: bad input\n",
        "csv": "id,name,score\n" + "\n".join(f"{i},name{i},{i * 7 % 100}" for i in range(1200)),
        "markdown table": "| id | name |\n|---|---|\n"
        + "\n".join(f"| {i} | n{i} |" for i in range(900)),
        "yaml": "\n".join(
            f"service_{i}:\n  image: app:{i}\n  replicas: {i % 5}" for i in range(400)
        ),
        "xml": "<rows>" + "".join(f"<row id='{i}'>value {i}</row>" for i in range(600)) + "</rows>",
        "html": "<html><body>"
        + "".join(f"<p>Paragraph {i} about caching.</p>" for i in range(500))
        + "</body></html>",
        "one long line": " ".join(sentence() for _ in range(300)),
        "paragraphs": "\n\n".join(" ".join(sentence() for _ in range(6)) for _ in range(50)),
        "one word": "word " * 4000,
        "code block": "```python\n" + "x = compute(x)\n" * 1200 + "```",
        "hindi": "यह एक परीक्षण वाक्य है। सर्वर ने उत्तर नहीं दिया। " * 150,
        "chinese": "这是一个测试句子。服务器没有响应。缓存已清除。" * 300,
        "emoji and accents": ("Café déjà vu naïve 👩‍💻 résumé. " * 150)
        + "The build failed at step 7. " * 150,
        "chat transcript": "\n".join(
            f"{'user' if i % 2 == 0 else 'assistant'}: {sentence()} {sentence()}"
            for i in range(200)
        ),
        "diff": "\n".join(
            f"@@ -{i},3 +{i},4 @@\n-old line {i}\n+new line {i}\n context {i}" for i in range(400)
        ),
        "whitespace": " \n\t" * 2000 + "A sentence at the end. " * 300,
        "starts with a quote": '"quoted" ' + " ".join(sentence() for _ in range(300)),
        "a json scalar": json.dumps("word " * 4000),
        "starts with a bracket": "[note] " + " ".join(sentence() for _ in range(300)),
        "starts with a brace": "{draft} " + " ".join(sentence() for _ in range(300)),
    }
    for i in range(6):
        texts[f"random prose {i}"] = " ".join(sentence() for _ in range(rng.randint(40, 400)))
    return {name: text[:12_000] for name, text in texts.items()}


def test_text_that_is_not_json_is_fitted_byte_for_byte_as_before():
    """The JSON reader leaves every other text to the path it always took: the same bytes, for prose, logs, code,
    tables, markup, other scripts, and text that only starts like JSON. (Text that is almost JSON is checked the
    same way in test_almost_json_falls_back_to_the_text_path_unchanged.)"""
    compared = 0
    for name, text in _varied_texts().items():
        assert is_json(text) is False, name
        for budget in (25, 300, 1500):
            for query in (None, "Why did the build server time out?"):
                assert fit_text(text, budget, query) == as_text(text, budget, query), (name, budget)
                compared += 1
        assert shorten_tool_output(
            text, "timeout", min_tokens=200, min_keep=150
        ) == shorten_tool_output(
            text, "timeout", min_tokens=200, min_keep=150, compress_json=True
        ), name
    assert compared >= 180


def test_the_text_path_never_parses_text_that_does_not_start_like_json(monkeypatch):
    import llmslim._json_output as json_output

    def refuse(*args, **kwargs):
        raise AssertionError("parsed text that does not start with [ or {")

    monkeypatch.setattr(json_output.json, "loads", refuse)
    log = "\n".join(f"12:00:{i % 60:02d} INFO request {i} ok" for i in range(3000))
    assert count_tokens(fit_text(log, 300)) <= 300 * 1.02
    assert is_json(log) is False and is_json("   ") is False and shorten_json(log, 300) is None


if given is not None:
    _SCALARS = st.one_of(
        st.none(),
        st.booleans(),
        st.integers(-(10**12), 10**12),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(max_size=60),
    )
    _VALUES = st.recursive(
        _SCALARS,
        lambda inner: st.one_of(
            st.lists(inner, max_size=6), st.dictionaries(st.text(max_size=8), inner, max_size=5)
        ),
        max_leaves=25,
    )
    _ITEMS = st.lists(_VALUES, min_size=3, max_size=60)
    _DOCUMENTS = st.one_of(
        _ITEMS,
        st.dictionaries(st.text(max_size=8), st.one_of(_ITEMS, _VALUES), min_size=1, max_size=5),
        st.dictionaries(
            st.text(max_size=8),
            st.dictionaries(st.text(max_size=8), _ITEMS, max_size=3),
            max_size=3,
        ),
    )

    @settings(max_examples=200, deadline=None, suppress_health_check=list(HealthCheck))
    @given(
        _DOCUMENTS,
        st.integers(1, 250),
        st.one_of(st.none(), st.text(max_size=30)),
        st.booleans(),
        st.sampled_from([None, 0, 2]),
        st.sampled_from([None, "claude", "gpt-4o"]),
    )
    def test_fit_is_at_most_two_percent_over_for_any_json(
        document, budget, query, ascii_only, indent, model
    ):
        count = count_tokens if model is None else token_counter_for(model)
        text = json.dumps(document, ensure_ascii=ascii_only, indent=indent)
        fitted = fit_text(text, budget, query, token_counter=model)
        assert count(fitted) <= budget * 1.02
        if count(text) <= budget:
            assert fitted == text
        else:
            assert fitted == fit_text(text, budget, query, token_counter=model)
        fitted.encode("utf-8")
        shortened = shorten_json(text, budget, query, token_counter=model)
        assert shortened is None or isinstance(shortened, str)


# ----------------------------------------------------------------------------- the token counter asked for


def test_json_is_fitted_in_the_tokens_of_the_counter_asked_for():
    """With a model named, the budget of the JSON path is in that model's tokens, as on the text path."""
    claude = token_counter_for("claude")
    text = calendar()
    for budget in (1000, 2000, 6000, 30_000):
        fitted = fit_text(text, budget, QUESTION, token_counter="claude-sonnet-4-5")
        assert fitted.startswith("JSON list at .items: 300 items") and FACT in fitted
        assert claude(fitted) <= budget * 1.02
        with use_token_counter("claude"):  # the active counter, without the argument
            assert fit_text(text, budget, QUESTION) == fitted
        assert fit_text(text, budget, QUESTION, token_counter=claude) == fitted
    # Claude's count runs higher than the default one, so the same budget holds less text
    default = fit_text(text, 2000, QUESTION)
    assert count_tokens(default) <= 2000 * 1.02 < claude(default)
    assert len(fit_text(text, 2000, QUESTION, token_counter="claude")) < len(default)
    # the argument is not left active afterwards
    assert fit_text(text, 2000, QUESTION) == default


def test_a_counter_of_your_own_bounds_json_too():
    calls = []

    def characters(text: str) -> int:
        calls.append(len(text))
        return len(text)

    text = calendar()
    for budget in (300, 5000, 40_000):
        fitted = fit_text(text, budget, QUESTION, token_counter=characters)
        assert 0 < len(fitted) <= budget * 1.02
    assert FACT in fit_text(text, 5000, QUESTION, token_counter=characters) and calls
    with pytest.raises(ValueError, match="budget must be a positive number of tokens"):
        fit_text(text, 0, token_counter=characters)


def test_shorten_json_and_shorten_tool_output_count_with_the_counter_asked_for():
    claude = token_counter_for("claude")
    text = calendar()
    in_claude_tokens = shorten_json(text, 2000, QUESTION, token_counter="claude")
    assert in_claude_tokens is not None and FACT in in_claude_tokens
    assert claude(in_claude_tokens) <= 2000 * 1.1
    with use_token_counter("claude"):
        assert shorten_json(text, 2000, QUESTION) == in_claude_tokens
    assert shorten_json(text, 2000, QUESTION) != in_claude_tokens
    new_text, before, after = shorten_tool_output(
        text, QUESTION, compress_json=True, token_counter="claude"
    )
    assert FACT in new_text and (before, after) == (claude(text), claude(new_text))
    assert before > count_tokens(text)


# ----------------------------------------------------------------------------- warmup


def test_warmup_runs_once_from_any_number_of_threads(monkeypatch):
    import llmslim._warmup as warmup_module
    import llmslim.core as core

    calls = []
    real = core.compress

    def counted(*args, **kwargs):
        calls.append(threading.get_ident())
        return real(*args, **kwargs)

    monkeypatch.setattr(core, "compress", counted)
    monkeypatch.setattr(warmup_module, "_WARM", False)
    threads = [threading.Thread(target=warmup) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert warmup_module._WARM is True
    assert (
        len(calls) == 3 and len(set(calls)) == 1
    )  # one thread did the work, the others waited for it
    assert warmup() is None and len(calls) == 3


def test_warmup_leaves_results_as_they_are():
    text = " ".join(f"Service {i} answered in {40 + i} ms from region {i % 4}." for i in range(200))
    before = fit_text(text, 300, "Which region was slow?")
    warmup()
    assert fit_text(text, 300, "Which region was slow?") == before


# ----------------------------------------------------------------------------- JSON too deep to write back


@pytest.mark.parametrize("stage", ["_related", "_render"])
def test_json_that_parses_but_is_too_deep_to_write_out_takes_the_text_path(monkeypatch, stage):
    """How deep Python can read and write JSON differs between versions; whichever step gives up, fit falls back."""
    import llmslim._json_output as json_output

    def too_deep(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    text = calendar()
    expected = as_text(text, 900, QUESTION)
    monkeypatch.setattr(json_output, stage, too_deep)
    assert shorten_json(text, 900, QUESTION) is None
    assert fit_text(text, 900, QUESTION) == expected
    assert shorten_tool_output(text, QUESTION, compress_json=True) is not None
