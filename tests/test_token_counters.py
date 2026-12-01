"""Token counting per model: which counter a model name gets, the Claude estimate, counters of the caller's own,
and the tiktoken fallback warning.

Nothing here calls a provider. The Claude estimate is checked for properties that hold offline: its floor of UTF-8
bytes / 2.1 (the ratio measured against Anthropic's token counting endpoint, a measurement this suite does not
repeat), its ceiling of one token per byte, that adding text never lowers it, and that it is never below tiktoken's
own count on a fixed sample of prose, code, JSON, logs, text outside the Latin alphabet and emoji.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import llmslim
from llmslim import (
    ContextCompressor,
    compress,
    compress_chat_messages,
    compress_documents,
    count_tokens,
    count_tokens_batch,
    plan_context,
    token_counter_for,
    tokens,
    use_token_counter,
)
from llmslim._fit import fit_text
from llmslim._tool_output import shorten_tool_output
from llmslim.integrations._history import HistoryItem, fit_history
from llmslim.memory import Memory, _core, _turns
from llmslim.tokens import _claude_estimate, get_active_token_counter_name

CLAUDE = "claude-sonnet-4-5"


def _tiktoken(name: str):
    """A tiktoken encoding, or a skip when tiktoken or its file is not available here."""
    encoder = tokens._encoding(name)
    if encoder is None:
        pytest.skip(f"tiktoken's {name} is not available")
    return encoder


def by_three(text: str) -> int:
    """A counter of the caller's own: a token for every three characters, rounded up."""
    return -(-len(text) // 3)


class Calls:
    """A counter that records what it was asked to count."""

    def __init__(self) -> None:
        self.texts: list = []

    def __call__(self, text: str) -> int:
        self.texts.append(text)
        return by_three(text)


# --------------------------------------------------------------------------- which counter a model gets


@pytest.mark.parametrize(
    "model",
    [
        "claude-haiku-5-5",
        "claude-sonnet-4-5",
        "claude-opus-4-1-20250805",
        "claude-3-5-sonnet-latest",
        "CLAUDE-3-Opus",
        "claude",
        "anthropic/claude-sonnet-4-5",
        "us.anthropic.claude-3-5-sonnet-20241022-v2:0",
        "bedrock/anthropic.claude-v2",
        "vertex_ai/claude-3-5-sonnet@20240620",
        "anthropic",
        "  claude-haiku-5-5  ",
    ],
)
def test_claude_names_get_the_claude_estimate(model):
    counter = token_counter_for(model)
    assert counter is token_counter_for("claude")
    assert counter.name == "claude-estimate"
    text = "The invoice total is 1,250.00 USD."
    assert count_tokens(text, model=model) == counter(text) == _claude_estimate(text)


@pytest.mark.parametrize(
    "model",
    [
        "gpt-4o",
        "gpt-4o-mini-2024-07-18",
        "gpt-4.1",
        "gpt-4.1-nano",
        "gpt-4.5-preview",
        "gpt-5",
        "gpt-5.1-codex",
        "gpt-5-mini",
        "gpt-10",
        "o1",
        "o1-preview",
        "o3-mini",
        "o4-mini",
        "chatgpt-4o-latest",
        "codex-mini-latest",
        "gpt-oss-120b",
        "openai/gpt-4o",
        "azure/gpt-4o",
        "openrouter/openai/gpt-5",
        "openai:gpt-4.1",
        "ft:gpt-4o-mini-2024-07-18:acme::abc123",
        "GPT-4o",
    ],
)
def test_newer_openai_names_get_o200k(model):
    encoder = _tiktoken("o200k_base")
    counter = token_counter_for(model)
    assert counter.name == "tiktoken:o200k_base"
    text = "Counting tokens for the newer OpenAI models: naïve café, 42 items."
    assert count_tokens(text, model=model) == len(encoder.encode(text))


@pytest.mark.parametrize(
    "model",
    [
        "gpt-4",
        "gpt-4-turbo",
        "gpt-4-32k",
        "gpt-3.5-turbo",
        "gpt-35-turbo",
        "ft:gpt-3.5-turbo-0125:acme::abc123",
        "text-embedding-3-small",
        "text-davinci-003",
        "gemini-2.5-pro",
        "models/gemini-2.0-flash",
        "llama-3.3-70b",
        "llama3:8b",
        "mistral-large-latest",
        "sarvam-105b",
        "deepseek-chat",
        "o200k_base",
        "omni",
        "a-model-nobody-has-heard-of",
        "",
    ],
)
def test_any_other_name_counts_the_default_way(model):
    """An unknown model keeps the behaviour of before: the default count, and no error."""
    counter = token_counter_for(model)
    assert counter is token_counter_for("")
    assert counter.name == get_active_token_counter_name() in ("tiktoken", "heuristic")
    for text in ("Hello, world!", "naïve café 東京 🙂", "x" * 500):
        assert count_tokens(text, model=model) == count_tokens(text)


def test_the_openai_routing_agrees_with_tiktoken():
    """Every model name tiktoken knows gets the encoding tiktoken gives it, where LLMSlim has that encoding
    (o200k_base, which o200k_harmony extends with special tokens only, or cl100k_base as the default); the older
    encodings count the default way."""
    model = pytest.importorskip("tiktoken.model")
    names = dict(model.MODEL_TO_ENCODING)
    for prefix, encoding in model.MODEL_PREFIX_TO_ENCODING.items():
        # A dated model ("gpt-4o-2099") or a fine-tune ("ft:gpt-4o:acme::id"), as the prefix is written.
        names[prefix + ("2099" if prefix.endswith("-") else ":acme::id")] = encoding
    assert len(names) > 20
    for name, encoding in names.items():
        expected = (
            token_counter_for("gpt-4o") if encoding.startswith("o200k") else token_counter_for("")
        )
        assert token_counter_for(name) is expected, (name, encoding)


def test_a_model_must_be_a_name():
    for wrong in (None, 4, b"gpt-4o", ["claude"], len):
        with pytest.raises(TypeError, match="model must be a model name"):
            token_counter_for(wrong)
    with pytest.raises(TypeError):
        count_tokens("text", model=4)


def test_empty_text_is_zero_tokens_for_every_counter():
    for model in (None, "claude", "gpt-4o", "gpt-4", "unknown"):
        assert count_tokens("", model=model) == 0
    assert [counter("") for counter in map(token_counter_for, ("claude", "gpt-4o", "x"))] == [0] * 3
    with use_token_counter(lambda text: 99):
        assert count_tokens("") == 0


def test_batch_counts_each_text_as_the_model_does():
    texts = ["one", "", "two 2", "three: 3!"]
    assert count_tokens_batch(texts, model="claude") == [
        _claude_estimate(t) if t else 0 for t in texts
    ]
    assert count_tokens_batch(texts) == [count_tokens(t) for t in texts]


def test_o200k_falls_back_to_the_default_when_it_cannot_be_loaded(monkeypatch):
    monkeypatch.setattr(tokens, "_encoding", lambda name: None)
    counter = token_counter_for("gpt-4o")
    text = "The encoding file could not be downloaded."
    assert counter(text) == count_tokens(text, model="gpt-4o") == count_tokens(text)
    assert counter.name == get_active_token_counter_name()


def test_an_encoding_that_fails_on_one_text_falls_back_for_it(monkeypatch):
    class Broken:
        def encode(self, text, disallowed_special=()):
            raise RuntimeError("no")

    monkeypatch.setattr(tokens, "_encoding", lambda name: Broken())
    assert count_tokens("some text", model="gpt-4o") == count_tokens("some text")


def test_the_names_are_exported():
    for name in ("count_tokens", "token_counter_for", "use_token_counter", "TokenCounter"):
        assert name in llmslim.__all__ and name in tokens.__all__
        assert getattr(llmslim, name) is getattr(tokens, name)


# --------------------------------------------------------------------------- the Claude estimate

PROSE = (
    "I moved to Pune last month, and the new flat is close to the office. The rent is a little higher than in "
    "Indore, but I save an hour of travel every day. Could you remind me to call the landlord about the water "
    "filter on Saturday? Also, my sister's wedding is in December; I don't want to forget the tickets."
)
PYTHON = '''
def fit(chosen: "Selection", budget: int, prefix: str = "") -> tuple[list[str], int]:
    """Render, count, and drop the weakest pieces while the whole runs over the budget."""
    limit = int(budget * 1.02)
    while True:
        texts = chosen.render()
        tokens = count("\\n\\n".join(t for t in texts if t))
        if tokens <= limit or not chosen.kept:
            return texts, tokens
        chosen.drop_weakest()
'''
TYPESCRIPT = """
export async function search(query: string, opts: { budget?: number; userId: string }): Promise<Context> {
  const res = await fetch(`${base}/v1/memories/search`, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${key}` },
    body: JSON.stringify({ query, budget: opts.budget ?? 2000, user_id: opts.userId }),
  });
  if (!res.ok) throw new Error(`search failed: ${res.status}`);
  return (await res.json()) as Context;
}
"""
_RECORDS = [
    {
        "id": 1000 + i,
        "name": f"issue {i}",
        "state": "open" if i % 3 else "closed",
        "labels": ["bug", "p1"],
        "owner": {"login": "asha", "site_admin": False},
        "url": f"https://api.example.com/repos/acme/app/issues/{1000 + i}",
        "updated_at": f"2026-11-{1 + i % 28:02d}T10:{i % 60:02d}:00Z",
    }
    for i in range(25)
]
LOG = "\n".join(
    f"2026-11-26 10:{i % 60:02d}:{(i * 7) % 60:02d},{i * 37 % 1000:03d} INFO worker-{i % 4} "
    f"request_id={i * 7919 % 100000:05d} status=200 bytes={i * 131 % 9000} elapsed_ms={i * 17 % 400}"
    for i in range(40)
)
TRACEBACK = """Traceback (most recent call last):
  File "/app/server/routes.py", line 281, in search
    context = memory.search(payload["query"], budget=budget, **scope)
  File "/app/llmslim/memory/_core.py", line 772, in search
    raise ValueError("query must be non-empty text")
ValueError: query must be non-empty text
=== 1 failed, 600 passed in 12.34s ===
"""

# Each one is text as people and tools write it. A string of random letters (base64, a key) is not here: it is
# the known case where the estimate can come out under tiktoken's count (see the docs of llmslim.tokens).
SAMPLE = {
    "prose": PROSE,
    "chat": "[2026-10-17 (Sat) 14:05] user: Where does Asha live now?\nassistant: She moved to Pune in September.",
    "markdown": "## Limits\n\n- **Budget:** 2,000 tokens by default.\n- `Memory.search` never calls a model.\n\n"
    "| Flag | Default |\n|---|---|\n| `--budget` | 2000 |\n",
    "python": PYTHON,
    "typescript": TYPESCRIPT,
    "json, pretty": json.dumps(_RECORDS, indent=2),
    "json, one line": json.dumps(_RECORDS, separators=(",", ":")),
    "json, short keys": json.dumps(
        [{"a": "x", "b": ["p", "q"], "c": {"d": "e"}}] * 40, separators=(",", ":")
    ),
    "csv": "id,name,amount,date\n"
    + "\n".join(f"{i},item {i},{i * 3.5:.2f},2026-11-{1 + i % 28:02d}" for i in range(30)),
    "log": LOG,
    "traceback": TRACEBACK,
    "shell": '$ git -C /srv/app log --oneline | head -n 3 && echo "$?"\n$ ls -la ~/.llmslim/*.db 2>/dev/null',
    "html": "".join(
        f'<li class="item-{i}"><a href="/items/{i}">Item {i}</a></li>' for i in range(20)
    ),
    "regex": r"^(?:[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9-]+)*)@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+$",
    "numbers": " ".join(str(i * 7919) for i in range(200)),
    "uuids": " ".join(
        f"{i:08x}-{i * 3:04x}-4{i % 999:03x}-a{i % 777:03x}-{i * 99991:012x}" for i in range(20)
    ),
    "url": "https://example.com/a/b/c?x=1&y=2#frag " * 10,
    "french": "Où est la bibliothèque ? Elle a déménagé près de l'église, à côté du café « Chez Noël ».",
    "chinese": "欢迎使用压缩工具。这是第二句话,用来测试标记的数量。我们上个月搬到了浦那。",
    "japanese": "これはテストです。二番目の文です。先月プネーに引っ越しました。",
    "korean": "안녕하세요. 이것은 테스트입니다. 지난달에 푸네로 이사했습니다.",
    "hindi": "मैं पिछले महीने पुणे चला गया। नया फ्लैट दफ़्तर के पास है और किराया थोड़ा ज़्यादा है।",
    "tamil": "நான் கடந்த மாதம் புனேவுக்கு குடிபெயர்ந்தேன். புதிய வீடு அலுவலகத்திற்கு அருகில் உள்ளது.",
    "bengali": "আমি গত মাসে পুনেতে চলে এসেছি। নতুন ফ্ল্যাটটি অফিসের কাছে।",
    "arabic": "انتقلت إلى بونه الشهر الماضي. الشقة الجديدة قريبة من المكتب.",
    "hebrew": "עברתי לפונה בחודש שעבר. הדירה החדשה קרובה למשרד.",
    "russian": "Я переехал в Пуну в прошлом месяце. Новая квартира рядом с офисом.",
    "greek": "Μετακόμισα στην Πούνε τον περασμένο μήνα.",
    "thai": "ฉันย้ายไปปูเน่เมื่อเดือนที่แล้ว แฟลตใหม่อยู่ใกล้ที่ทำงาน",
    "emoji": "🙂😀🎉👍🏽🔥🚀✅❤️" * 6,
    "emoji in prose": "Shipped it 🚀🎉 and the tests are green ✅. Thanks, team 🙏! See you Monday 👋.",
    "emoji, joined": "👨‍👩‍👧‍👦 👩🏽‍💻 🏳️‍🌈 " * 5,
    "flags": "🇮🇳🇺🇸🇯🇵🇩🇪" * 6,
    "symbols": "∑ ∏ ∫ ∂ √ ∞ ≈ ≠ ≤ ≥ ± × ÷ → ← ↔ ⇒ • … — ₹ € £ ™ ©",
    "accents, combining": "é à ô ü ñ " * 8,
    "mixed": "Order #48213 for आशा (Pune) → ¥12,500 + ₹3,200; ETA 2026-12-01T09:30Z ✅ ありがとう!",
}


@pytest.mark.parametrize("kind", sorted(SAMPLE))
def test_the_estimate_is_at_least_bytes_over_2_1_and_at_most_the_bytes(kind):
    text = SAMPLE[kind]
    size = len(text.encode("utf-8"))
    estimate = count_tokens(text, model="claude")
    assert math.ceil(size * 10 / 21) <= estimate <= size


@pytest.mark.parametrize("encoding", ["cl100k_base", "o200k_base"])
@pytest.mark.parametrize("kind", sorted(SAMPLE))
def test_the_estimate_is_never_below_tiktoken_on_the_sample(kind, encoding):
    """Claude counts more tokens than tiktoken does on the same text, so an estimate under tiktoken's count would
    be under Claude's for certain. (Being over it does not prove the estimate is over Claude's.)"""
    text = SAMPLE[kind]
    assert count_tokens(text, model="claude") >= len(_tiktoken(encoding).encode(text))


@pytest.mark.parametrize("kind", sorted(SAMPLE))
def test_adding_text_never_lowers_the_estimate(kind):
    text = SAMPLE[kind]
    counts = [_claude_estimate(text[:end]) for end in range(len(text) + 1)]
    assert counts[0] == 0 and counts == sorted(counts)
    assert _claude_estimate(text + text) >= counts[-1]


@pytest.mark.parametrize("kind", sorted(SAMPLE))
def test_the_parts_never_add_up_to_less_than_the_whole(kind):
    text = SAMPLE[kind]
    for cut in range(0, len(text) + 1, 7):
        assert _claude_estimate(text[:cut]) + _claude_estimate(text[cut:]) >= _claude_estimate(text)


def _reference(text: str) -> int:
    """The estimate, one character at a time."""
    whole = plain = 0
    for char in text:
        size = len(char.encode("utf-8", "surrogatepass"))
        if size == 1:
            if char.isalpha() or char in " \t\n\r":
                plain += 1
            else:
                whole += 1
        elif size == 2:
            whole += 2 if 0x300 <= ord(char) <= 0x37F else 1
        else:
            whole += 2 if size == 3 else 4
    return whole + math.ceil(plain * 10 / 21)


def test_the_estimate_is_what_its_rules_say():
    assert (
        _claude_estimate("a") == 1 and _claude_estimate("ab") == 1 and _claude_estimate("abc") == 2
    )
    assert _claude_estimate("hello world") == math.ceil(11 / 2.1) == 6
    assert _claude_estimate("12345") == 5  # every digit
    assert _claude_estimate('{"a":1}') == 6 + 1  # six marks and a digit, and one letter
    assert _claude_estimate("é") == 1 and _claude_estimate("я") == 1  # two bytes
    assert _claude_estimate("é") == 1 + 2  # a letter and its combining accent
    assert _claude_estimate("न") == 2 and _claude_estimate("中") == 2 and _claude_estimate("€") == 2
    assert _claude_estimate("🙂") == 4 and _claude_estimate("🇮🇳") == 8
    assert _claude_estimate("\x00\x1f\x7f") == 3  # control characters
    for kind, text in SAMPLE.items():
        assert _claude_estimate(text) == _reference(text), kind


def test_the_estimate_matches_its_rules_on_random_text():
    rng = random.Random(20261126)
    pools = [
        range(0, 128),
        range(0, 0x800),
        range(0, 0xD800),
        range(0xD800, 0xE000),  # lone surrogates, as JSON can carry them
        range(0xE000, 0x110000),
        range(0x300, 0x380),
    ]
    for _ in range(3000):
        text = "".join(chr(rng.choice(rng.choice(pools))) for _ in range(rng.randrange(0, 40)))
        size = len(text.encode("utf-8", "surrogatepass"))
        estimate = _claude_estimate(text)
        assert estimate == _reference(text), ascii(text)
        assert math.ceil(size * 10 / 21) <= estimate <= size, ascii(text)


def test_a_lone_surrogate_is_counted_not_refused():
    text = 'a broken escape: \ud83d and "more"'
    with pytest.raises(UnicodeEncodeError):
        text.encode("utf-8")
    assert count_tokens(text, model="claude") == _reference(text) > 0


def test_the_estimate_is_above_the_default_count_on_ordinary_text():
    """What the change is for: the default count runs low for Claude, and the estimate must not."""
    _tiktoken("cl100k_base")
    for kind in ("prose", "chat", "python", "json, one line", "log", "hindi", "chinese"):
        text = SAMPLE[kind]
        assert count_tokens(text, model="claude") >= 1.3 * count_tokens(text), kind


def test_the_estimate_is_linear_and_cheap():
    """Twice the text takes about twice as long, and a megabyte takes milliseconds. The bounds are loose: this
    guards against a loop over characters in Python, not against a slow machine."""
    text = (PROSE + LOG + SAMPLE["hindi"] + SAMPLE["emoji"]) * 400
    assert len(text) > 1_000_000

    def best(value: str) -> float:
        times = []
        for _ in range(5):
            started = time.perf_counter()
            _claude_estimate(value)
            times.append(time.perf_counter() - started)
        return min(times)

    one, two = best(text), best(text + text)
    assert one < 0.5, f"{one:.3f} s for {len(text):,} characters"
    assert two < one * 6 + 0.05


# --------------------------------------------------------------------------- a counter set for a block of code


def test_use_token_counter_sets_the_counter_for_its_block():
    text = "Counted three ways: 123."
    default = count_tokens(text)
    assert get_active_token_counter_name() in ("tiktoken", "heuristic")
    with use_token_counter(CLAUDE):
        assert count_tokens(text) == _claude_estimate(text)
        assert get_active_token_counter_name() == "claude-estimate"
        with use_token_counter(by_three):
            assert count_tokens(text) == by_three(text)
            assert get_active_token_counter_name() == "custom"
            with use_token_counter(None):  # None changes nothing
                assert count_tokens(text) == by_three(text)
            # An explicit model wins over the block.
            assert count_tokens(text, model="claude") == _claude_estimate(text)
            assert count_tokens(text, model="unknown-model") == default
        assert count_tokens(text) == _claude_estimate(text)
    assert count_tokens(text) == default
    assert get_active_token_counter_name() in ("tiktoken", "heuristic")


def test_the_counter_is_restored_after_an_error():
    with pytest.raises(RuntimeError):
        with use_token_counter(by_three):
            raise RuntimeError("inside")
    assert get_active_token_counter_name() in ("tiktoken", "heuristic")

    def broken(text: str) -> int:
        raise RuntimeError("the counter failed")

    with pytest.raises(RuntimeError, match="the counter failed"):
        with use_token_counter(broken):
            count_tokens("text")
    assert count_tokens("text") == count_tokens("text", model="gpt-4")


def test_openai_names_work_as_a_block_counter():
    encoder = _tiktoken("o200k_base")
    with use_token_counter("gpt-4o"):
        assert get_active_token_counter_name() == "tiktoken:o200k_base"
        assert count_tokens("naïve café, 42 items") == len(encoder.encode("naïve café, 42 items"))
    with use_token_counter("some-unknown-model"):
        assert get_active_token_counter_name() in ("tiktoken", "heuristic")
        assert count_tokens("naïve café") == count_tokens("naïve café", model="gpt-4")


def test_a_counter_must_be_a_name_or_a_function():
    for wrong in (4, 2.5, ["claude"], {"model": "claude"}, b"claude"):
        with pytest.raises(TypeError, match="token_counter must be a model name or a function"):
            with use_token_counter(wrong):
                pass
        with pytest.raises(TypeError):
            Memory(token_counter=wrong)
        with pytest.raises(TypeError):
            ContextCompressor(token_counter=wrong)
        with pytest.raises(TypeError):
            compress("some text", token_counter=wrong)
        with pytest.raises(TypeError):
            fit_text("some text", 10, token_counter=wrong)


def test_what_a_counter_returns_is_checked():
    with use_token_counter(lambda text: len(text) / 4):  # a fraction rounds up, never down
        assert count_tokens("abcde") == 2
    with use_token_counter(lambda text: True):
        assert count_tokens("abc") == 1
    for value in ("12", None, [3], float("nan"), float("inf")):
        with use_token_counter(lambda text, value=value: value):
            with pytest.raises(TypeError, match="must return a number of tokens"):
                count_tokens("abc")
    with use_token_counter(lambda text: -1):
        with pytest.raises(ValueError, match="negative"):
            count_tokens("abc")


def test_a_counter_can_call_count_tokens_itself():
    """Inside a counter the default count applies, so a counter can wrap it without calling itself forever."""

    def with_margin(text: str) -> int:
        assert get_active_token_counter_name() in ("tiktoken", "heuristic")
        return count_tokens(text) + 10

    text = "A counter that adds a margin to the default count."
    with use_token_counter(with_margin):
        assert count_tokens(text) == count_tokens(text, model="gpt-4") + 10
        assert get_active_token_counter_name() == "custom"


def test_a_counter_that_cannot_be_hashed_still_counts():
    class Unhashable:
        __hash__ = None  # type: ignore[assignment]

        def __call__(self, text: str) -> int:
            return by_three(text)

    counter = Unhashable()
    with pytest.raises(TypeError):
        hash(counter)
    with use_token_counter(counter):
        assert count_tokens("abcdefg") == 3
    memory = _memory(token_counter=counter)
    context = memory.search("What is my rent?", user_id="u", budget=120)
    assert context.text and context.tokens == by_three(context.text) <= 120 * _turns.SLACK


# --------------------------------------------------------------------------- compress and fit


def test_compress_counts_with_the_counter_it_is_given():
    text = (PROSE + " ") * 12
    default = compress(text, target_ratio=0.4)
    assert default.token_counter_used in ("tiktoken", "heuristic")
    assert default.original_tokens == count_tokens(text)

    as_claude = compress(text, target_ratio=0.4, token_counter=CLAUDE)
    assert as_claude.token_counter_used == "claude-estimate"
    assert as_claude.original_tokens == _claude_estimate(text)
    assert as_claude.compressed_tokens == _claude_estimate(as_claude.compressed_text)
    assert as_claude.compressed_tokens < as_claude.original_tokens

    counter = Calls()
    custom = compress(text, target_ratio=0.4, token_counter=counter)
    assert custom.token_counter_used == "custom" and text in counter.texts
    assert custom.original_tokens == by_three(text)
    assert custom.compressed_tokens == by_three(custom.compressed_text)
    # Nothing is left set once the call returns.
    assert get_active_token_counter_name() in ("tiktoken", "heuristic")


def test_a_compressor_keeps_its_counter_and_a_call_can_override_it():
    text = (PROSE + " ") * 12
    compressor = ContextCompressor(token_counter=by_three)
    assert compressor.token_counter is by_three
    assert compressor.compress(text, target_ratio=0.5).original_tokens == by_three(text)
    assert compressor.compress(
        text, target_ratio=0.5, token_counter="claude"
    ).original_tokens == _claude_estimate(text)
    # The compressor's own counter wins over a block's; an argument wins over both.
    with use_token_counter("claude"):
        assert compressor.compress(text).token_counter_used == "custom"
        assert ContextCompressor().compress(text).token_counter_used == "claude-estimate"
        assert compress(text, token_counter=by_three).token_counter_used == "custom"
    assert ContextCompressor().compress(text).token_counter_used in ("tiktoken", "heuristic")
    assert ContextCompressor().token_counter is None


def test_the_other_strategies_count_with_the_counter_too():
    text = (PROSE + " ") * 12
    shorter = " ".join(text.split()[: len(text.split()) // 2])
    for strategy in ("rewrite", "hybrid"):
        result = compress(
            text, strategy=strategy, provider=lambda prompt: shorter, token_counter=by_three
        )
        assert result.token_counter_used == "custom"
        assert result.original_tokens == by_three(text)
        assert result.compressed_tokens == by_three(result.compressed_text)
    structured = json.dumps(_RECORDS, indent=2)
    result = compress(structured, detect_content=True, mode="auto", token_counter="claude")
    assert result.token_counter_used == "claude-estimate"
    assert result.original_tokens == _claude_estimate(structured)


def test_the_pipelines_pass_the_counter_on():
    documents = [(PROSE + " ") * 6, (LOG + "\n") * 3, "A short note about the rent in Pune. " * 20]
    for query in (None, "What is the rent in Pune?"):
        results = compress_documents(
            documents, query=query, target_ratio=0.5, token_counter=by_three
        )
        assert [r.original_tokens for r in results] == [by_three(d) for d in documents]
        assert {r.token_counter_used for r in results} == {"custom"}
        for result in results:
            assert result.compressed_tokens == (
                by_three(result.compressed_text) if result.compressed_text else 0
            )
    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": (PROSE + " ") * 8},
    ]
    counter = Calls()
    out = compress_chat_messages(messages, target_ratio=0.4, token_counter=counter)
    assert out[0] == messages[0] and len(out[1]["content"]) < len(messages[1]["content"])
    assert messages[1]["content"] in counter.texts


@pytest.mark.parametrize("budget", [40, 150, 600])
def test_fit_text_holds_its_budget_in_the_counter_it_is_given(budget):
    for text in (
        (PROSE + "\n\n") * 30,
        (LOG + "\n") * 12,
        json.dumps(_RECORDS * 6),
        "word " * 3000,
    ):
        for counter, count in (("claude", _claude_estimate), (by_three, by_three)):
            fitted = fit_text(text, budget, "What is the rent in Pune?", token_counter=counter)
            assert 0 < count(fitted) <= budget * 1.02
            assert fitted != text


def test_fit_text_by_the_default_count_runs_over_a_claude_budget():
    """The reason for the change: prose fitted to a budget the default way holds more tokens than that for
    Claude, and fitted with the Claude counter it does not."""
    text = (PROSE + "\n\n") * 30
    for budget in (150, 600, 1200):
        assert _claude_estimate(fit_text(text, budget)) > budget * 1.2
        assert _claude_estimate(fit_text(text, budget, token_counter=CLAUDE)) <= budget * 1.02


def test_fit_text_leaves_text_that_fits_in_the_counter_alone():
    text = "Just a few words."
    assert fit_text(text, _claude_estimate(text), token_counter="claude") == text
    assert fit_text(text, _claude_estimate(text) - 1, token_counter="claude") != text
    assert fit_text(text, count_tokens(text)) == text
    with use_token_counter("claude"):  # a block's counter applies when no argument is given
        assert fit_text(text, _claude_estimate(text) - 1) != text


def test_shorten_tool_output_counts_with_the_counter_it_is_given():
    log = "\n".join(f"tests/test_api.py::test_case_{i} PASSED" for i in range(400))
    log += "\ntests/test_api.py::test_rounding FAILED\n=== 1 failed, 400 passed in 3.21s ==="
    default = shorten_tool_output(log, "pytest", min_tokens=500, min_keep=200)
    claude = shorten_tool_output(
        log, "pytest", min_tokens=500, min_keep=200, token_counter="claude"
    )
    custom = shorten_tool_output(
        log, "pytest", min_tokens=500, min_keep=200, token_counter=by_three
    )
    assert default and claude and custom
    assert default[1] == count_tokens(log) and default[2] == count_tokens(default[0])
    assert claude[1] == _claude_estimate(log) and claude[2] == _claude_estimate(claude[0])
    assert custom[1] == by_three(log) and custom[2] == by_three(custom[0])
    assert f"from {_claude_estimate(log):,} to about" in claude[0]
    # A threshold in Claude's tokens is reached by less text than the same number of default tokens.
    short = "\n".join(f"line {i}: ok" for i in range(110))
    assert count_tokens(short) <= 700 < _claude_estimate(short)
    assert shorten_tool_output(short, None, min_tokens=700, min_keep=100) is None
    assert shorten_tool_output(short, None, min_tokens=700, min_keep=100, token_counter="claude")


# --------------------------------------------------------------------------- Memory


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
                    f"prefer to pay it on day {1 + i % 28}. Please always answer in short sentences.",
                },
                {
                    "role": "assistant",
                    "content": f"Noted, the rent for month {i} is {9000 + 37 * i} rupees. " * 3,
                },
            ],
            user_id="u",
        )
    return memory


QUESTIONS = [
    "What is my rent?",  # a lookup
    "Can you help me plan when to pay the rent?",  # advice: the requests and preferences sections
    "Summarize what we discussed about the rent.",  # an overview
    "Have I ever paid the rent late?",  # a history check
]


@pytest.mark.parametrize("query", QUESTIONS)
@pytest.mark.parametrize("budget", [120, 400, 1500])
def test_search_holds_its_budget_in_the_counter_it_is_given(query, budget):
    memory = _memory()
    for counter, count in ((CLAUDE, _claude_estimate), (by_three, by_three)):
        context = memory.search(query, user_id="u", budget=budget, token_counter=counter)
        assert context.text
        assert context.tokens == count(context.text) <= budget * _turns.SLACK
        assert context.history_tokens > budget
    # The same budget counted the default way holds more text than Claude's tokens allow.
    default = memory.search(query, user_id="u", budget=budget)
    assert default.tokens == count_tokens(default.text) <= budget * _turns.SLACK
    assert _claude_estimate(default.text) > budget
    claude = memory.search(query, user_id="u", budget=budget, token_counter=CLAUDE)
    assert len(claude.text) < len(default.text)


def test_a_memory_keeps_its_counter_and_a_search_can_override_it():
    plain, claude = _memory(), _memory(token_counter=CLAUDE)
    assert plain.token_counter is None and claude.token_counter == CLAUDE
    query = QUESTIONS[0]
    expected = plain.search(query, user_id="u", budget=300, token_counter=CLAUDE)
    found = claude.search(query, user_id="u", budget=300)
    assert found.text == expected.text and found.tokens == expected.tokens
    assert found.history_tokens == expected.history_tokens
    # An argument wins over the memory's counter, and the memory's wins over a block's.
    other = claude.search(query, user_id="u", budget=300, token_counter=by_three)
    assert other.tokens == by_three(other.text)
    with use_token_counter(by_three):
        assert claude.search(query, user_id="u", budget=300).text == expected.text
        assert plain.search(query, user_id="u", budget=300).text == other.text
    # A default-count name given to a search overrides the memory's Claude counter.
    as_default = claude.search(query, user_id="u", budget=300, token_counter="gpt-4")
    assert as_default.text == plain.search(query, user_id="u", budget=300).text


def test_a_history_that_fits_is_judged_in_the_counter():
    memory = _memory(turns=3)
    whole = memory.search("What is my rent?", user_id="u", budget=100_000)
    as_claude = memory.search("What is my rent?", user_id="u", budget=100_000, token_counter=CLAUDE)
    assert as_claude.text == whole.text
    assert whole.history_tokens == count_tokens(whole.text)
    assert as_claude.history_tokens == as_claude.tokens == _claude_estimate(whole.text)
    # Between the two counts the history fits one way and not the other.
    between = (whole.history_tokens + as_claude.history_tokens) // 2
    assert memory.search("What is my rent?", user_id="u", budget=between).text == whole.text
    assert (
        memory.search("What is my rent?", user_id="u", budget=between, token_counter=CLAUDE).text
        != whole.text
    )


def test_search_with_an_explanation_adds_up_in_the_counter():
    memory = _memory()
    for query in QUESTIONS:
        context = memory.search(query, user_id="u", budget=400, token_counter=CLAUDE, explain=True)
        plain = memory.search(query, user_id="u", budget=400, token_counter=CLAUDE)
        assert context.text == plain.text
        explanation = context.explanation
        assert explanation.tokens == context.tokens == _claude_estimate(context.text)
        total = sum(turn.tokens for turn in explanation.turns)
        total += sum(section.tokens for section in explanation.sections)
        assert total + explanation.unattributed_tokens == context.tokens


def test_counts_are_cached_per_counter_and_never_mixed():
    """The same texts counted with one counter and then another: each gets its own numbers, whatever ran first."""
    text = "A sentence that every counter measures differently: 12,345 rupees!"
    for function in (_turns.tokens_of, _core._document_tokens):
        function.cache_clear()
        default = function(text)
        with use_token_counter("claude"):
            assert function(text) == _claude_estimate(text)
        with use_token_counter(by_three):
            assert function(text) == by_three(text)
        assert function(text) == default == count_tokens(text)
        assert function.cache_info().currsize == 3
    # Sections cut to a number of tokens are cached too: what one counter cut is not served to another.
    turn = (
        "From now on, always " + "remember to mention the monsoon schedule and " * 30 + "be brief."
    )
    _core._requests_in.cache_clear()
    default_cut = _core._requests_in(turn)
    with use_token_counter(lambda t: len(t)):  # a token per character: the cut must be much shorter
        tight = _core._requests_in(turn)
    assert default_cut and tight and len(tight) < len(default_cut)
    assert _core._requests_in(turn) == default_cut

    memory = _memory()
    order_a = [
        memory.search(q, user_id="u", budget=300, token_counter=c).text
        for q in QUESTIONS
        for c in (None, CLAUDE, by_three)
    ]
    for function in (
        _turns.tokens_of,
        _core._document_tokens,
        _core._requests_in,
        _core._preferences_in,
    ):
        function.cache_clear()
    order_b = [
        memory.search(q, user_id="u", budget=300, token_counter=c).text
        for q in reversed(QUESTIONS)
        for c in (by_three, CLAUDE, None)
    ]
    assert order_a == order_b[::-1]


# --------------------------------------------------------------------------- everything else, through the block


def test_the_planner_counts_with_the_block_counter():
    documents = [(PROSE + " ") * 4, (LOG + "\n") * 2, "The rent in Pune is 9,000 rupees. " * 10]
    arguments = {
        "messages": [{"role": "user", "content": "What is the rent in Pune?"}],
        "documents": documents,
        "query": "What is the rent in Pune?",
        "max_input_tokens": 6000,
        "reserve_output_tokens": 500,
    }
    default = plan_context(**arguments)
    assert default.metrics.token_counter in ("tiktoken", "heuristic")
    with use_token_counter(CLAUDE):
        claude = plan_context(**arguments)
    assert claude.metrics.token_counter == "claude-estimate"
    assert claude.metrics.original_tokens > default.metrics.original_tokens
    counter = Calls()
    with use_token_counter(counter):
        custom = plan_context(**arguments)
    assert custom.metrics.token_counter == "custom" and counter.texts


def test_the_history_helper_counts_with_the_block_counter():
    items = [HistoryItem((PROSE + " ") * 8, "user") for _ in range(6)]
    default = fit_history(items, None)
    with use_token_counter(by_three):
        measured = fit_history(items, None)
        fitted = fit_history(items, measured.tokens // 2)
    assert measured.tokens == sum(by_three(item.text) for item in items) != default.tokens
    assert fitted.fits and fitted.tokens <= measured.tokens // 2


# --------------------------------------------------------------------------- threads and tasks


def test_a_block_counter_stays_in_its_thread():
    seen = {}
    ready, release = threading.Event(), threading.Event()

    def other():
        ready.wait(5)
        seen["other"] = (get_active_token_counter_name(), count_tokens("abcdefghi"))
        release.set()

    thread = threading.Thread(target=other)
    thread.start()
    with use_token_counter(by_three):
        ready.set()
        assert release.wait(5)
        seen["here"] = (get_active_token_counter_name(), count_tokens("abcdefghi"))
    thread.join(5)
    assert seen["here"] == ("custom", 3)
    assert seen["other"][0] in ("tiktoken", "heuristic")
    assert seen["other"][1] == count_tokens("abcdefghi")


def test_a_block_counter_stays_in_its_task():
    async def counted(counter, text):
        with use_token_counter(counter):
            await asyncio.sleep(0.01)
            first = count_tokens(text)
            await asyncio.sleep(0.01)
            return first, count_tokens(text), get_active_token_counter_name()

    async def run():
        return await asyncio.gather(
            counted("claude", "abcdefghi 123"),
            counted(by_three, "abcdefghi 123"),
            counted(None, "abcdefghi 123"),
        )

    claude, custom, default = asyncio.run(run())
    assert claude == (_claude_estimate("abcdefghi 123"),) * 2 + ("claude-estimate",)
    assert custom == (by_three("abcdefghi 123"),) * 2 + ("custom",)
    assert default[0] == default[1] == count_tokens("abcdefghi 123")


def test_searches_with_different_counters_run_together():
    """Eight threads search one memory with three counters at once: every result is the one a search alone gives,
    so the caches of counts are neither corrupted nor shared between counters."""
    memory = _memory(turns=30)
    counters = (None, CLAUDE, by_three)
    alone = {
        (query, i): memory.search(query, user_id="u", budget=300, token_counter=counter).text
        for query in QUESTIONS
        for i, counter in enumerate(counters)
    }
    for function in (
        _turns.tokens_of,
        _core._document_tokens,
        _core._requests_in,
        _core._preferences_in,
    ):
        function.cache_clear()
    jobs = [(query, i) for query in QUESTIONS for i in range(len(counters))] * 6
    random.Random(7).shuffle(jobs)

    def search(job):
        query, i = job
        return job, memory.search(query, user_id="u", budget=300, token_counter=counters[i]).text

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(search, jobs))
    assert len(results) == len(jobs)
    for job, text in results:
        assert text == alone[job], job


def test_counting_from_many_threads_gives_the_same_numbers():
    texts = [f"{PROSE} {i}" for i in range(200)]
    expected = {
        model: [count_tokens(text, model=model) for text in texts]
        for model in ("claude", "gpt-4o", "gpt-4")
    }

    def count(model):
        return model, [count_tokens(text, model=model) for text in texts]

    with ThreadPoolExecutor(max_workers=8) as pool:
        for model, counts in pool.map(count, ["claude", "gpt-4o", "gpt-4"] * 8):
            assert counts == expected[model]


# --------------------------------------------------------------------------- the fallback warning


@pytest.fixture
def no_tiktoken(monkeypatch):
    """A process where tiktoken could not be loaded, with the warning not yet given."""
    monkeypatch.setattr(tokens, "_ENCODER", None)
    monkeypatch.setattr(tokens, "_ENCODER_LOAD_ATTEMPTED", True)
    monkeypatch.setattr(tokens, "_FALLBACK_WARNING_EMITTED", False)
    monkeypatch.delenv("LLMSLIM_QUIET_TOKENIZER", raising=False)
    for function in (_turns.tokens_of, _core._document_tokens):
        function.cache_clear()
    yield
    for function in (_turns.tokens_of, _core._document_tokens):
        function.cache_clear()


def _fallback_warnings(caplog) -> list:
    return [r for r in caplog.records if "tiktoken unavailable" in r.getMessage()]


def test_the_fallback_warns_once_however_much_is_counted(no_tiktoken, caplog):
    with caplog.at_level(logging.WARNING, logger="llmslim"):
        assert count_tokens("some text to count") == 4  # 18 characters over four, rounded
        assert get_active_token_counter_name() == "heuristic"
        compress((PROSE + " ") * 10, target_ratio=0.5)
        fit_text("word " * 400, 50)
        _memory(turns=5).search("What is my rent?", user_id="u", budget=60)
        count_tokens("more text", model="an-unknown-model")
    (record,) = _fallback_warnings(caplog)
    assert record.levelno == logging.WARNING and record.name == "llmslim"
    assert "LLMSLIM_QUIET_TOKENIZER=1" in record.getMessage()
    assert "pip install llmslim[fast-tokens]" in record.getMessage()


def test_the_fallback_warns_once_across_threads(no_tiktoken, caplog):
    start = threading.Barrier(16)

    def count(i):
        start.wait(5)
        return [count_tokens(f"text number {i} {j}") for j in range(50)]

    with caplog.at_level(logging.WARNING, logger="llmslim"):
        with ThreadPoolExecutor(max_workers=16) as pool:
            assert all(all(n > 0 for n in counts) for counts in pool.map(count, range(16)))
    assert len(_fallback_warnings(caplog)) == 1


@pytest.mark.parametrize("value", ["1", "true", "TRUE", " yes ", "on"])
def test_the_environment_variable_silences_the_warning(no_tiktoken, caplog, monkeypatch, value):
    monkeypatch.setenv("LLMSLIM_QUIET_TOKENIZER", value)
    with caplog.at_level(logging.WARNING, logger="llmslim"):
        assert count_tokens("some text to count") == 4
        assert count_tokens("counted again") > 0
    assert _fallback_warnings(caplog) == []
    # Still at most one line for the process: unsetting it later does not bring the warning back.
    monkeypatch.delenv("LLMSLIM_QUIET_TOKENIZER")
    with caplog.at_level(logging.WARNING, logger="llmslim"):
        count_tokens("and again")
    assert _fallback_warnings(caplog) == []


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "quiet"])
def test_other_values_leave_the_warning_on(no_tiktoken, caplog, monkeypatch, value):
    monkeypatch.setenv("LLMSLIM_QUIET_TOKENIZER", value)
    with caplog.at_level(logging.WARNING, logger="llmslim"):
        count_tokens("some text to count")
    assert len(_fallback_warnings(caplog)) == 1


def test_the_claude_estimate_needs_no_tiktoken_and_gives_no_warning(no_tiktoken, caplog):
    with caplog.at_level(logging.WARNING, logger="llmslim"):
        assert count_tokens(PROSE, model="claude") == _claude_estimate(PROSE)
        with use_token_counter("claude"):
            context = _memory(turns=8).search("What is my rent?", user_id="u", budget=100)
        assert context.tokens == _claude_estimate(context.text)
        with use_token_counter(by_three):
            assert count_tokens(PROSE) == by_three(PROSE)
    assert _fallback_warnings(caplog) == []


def test_no_warning_when_tiktoken_is_loaded(caplog):
    if tokens._get_encoder() is None:
        pytest.skip("tiktoken is not available here")
    with caplog.at_level(logging.WARNING, logger="llmslim"):
        assert count_tokens("some text to count") > 0
    assert _fallback_warnings(caplog) == []


# --------------------------------------------------------------------------- what the docs may claim


def test_nothing_calls_the_default_count_a_close_match_for_claude():
    for function in (count_tokens, token_counter_for, use_token_counter):
        assert "close match" not in (function.__doc__ or "")
    assert "close match" not in (tokens.__doc__ or "")
    assert "not Claude's tokenizer" in count_tokens.__doc__
