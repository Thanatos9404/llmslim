"""Token counting.

By default :func:`count_tokens` counts with ``tiktoken``'s ``cl100k_base`` encoding when ``tiktoken`` is installed
and its encoding files can be loaded (which needs a local cache or network access), and otherwise estimates about 4
characters per token. That default is an OpenAI encoding, not every model's tokenizer. Claude counts more tokens
for the same text (1.4 to 1.9 times as many in one measurement on ``claude-haiku-5-5``), so a budget counted the
default way can come out well over the budget in a Claude prompt.

Pass ``model=`` to count the way a model family does (:func:`token_counter_for` has the exact rules):

- **OpenAI models on** ``o200k_base`` (``gpt-4o``, ``gpt-4.1``, ``gpt-4.5``, ``gpt-5`` and later, the ``o`` series,
  ``chatgpt-*``, ``codex*``): that tiktoken encoding, when tiktoken is installed and the encoding loads. Otherwise
  the default count.
- **Claude** (any name with ``claude`` or ``anthropic`` in it): an estimate made to count high rather than low,
  since Anthropic publishes no tokenizer to run locally. ASCII letters and white space count 1/2.1 of a token for
  each byte; every other ASCII character (a digit, a punctuation mark) counts one token; a character outside ASCII
  counts 1, 2 or 4 tokens by its length in UTF-8. The total is never below UTF-8 bytes / 2.1, the ratio that did
  not count low in 731 checks against Anthropic's token counting endpoint for ``claude-haiku-5-5`` (chat history
  and task logs in English), and never above the number of bytes. Digits and punctuation count in full because
  they tokenize into short pieces: bytes / 2.1 alone comes out below even tiktoken's count on dense JSON, code
  and emoji. The estimate as it is was checked against real Claude token counts, tool output included, and never
  counted low in those checks. It is an estimate, not a bound: it was not measured on source code, on text outside the Latin
  alphabet or on other Claude models, and long random strings (base64, keys) can still count low. It runs high
  on ordinary English text, on purpose, so a budget holds fewer real tokens than its number. Pass your own
  counter where the exact number matters.
- **Every other model**, Gemini and the older OpenAI models included (``gpt-4``, ``gpt-3.5``): the default count.

Every function that takes a token budget counts with the default unless it is given a counter. ``compress``,
``ContextCompressor``, ``fit_text``, ``shorten_tool_output``, ``Memory`` and ``Memory.search`` take one as
``token_counter``: a model name, or any function from text to a number of tokens (one that calls Anthropic's token
counting endpoint, say). For everything else, :func:`use_token_counter` sets the counter for the code run inside it.

When tiktoken is unavailable, a warning is logged once per process. Set ``LLMSLIM_QUIET_TOKENIZER=1`` to turn it
off.
"""

from __future__ import annotations

import functools
import logging
import math
import os
import re
import string
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Callable, Iterator, List, Optional, TypeVar, Union, cast

__all__ = [
    "TokenCounter",
    "count_tokens",
    "count_tokens_batch",
    "get_active_token_counter_name",
    "token_counter_for",
    "use_token_counter",
]

TokenCounter = Callable[[str], int]
"""A function from a text to its number of tokens. It must give the same number for the same text, since counts are
cached, and it is called from whichever thread runs the count."""

_ENCODER = None
_ENCODER_LOAD_ATTEMPTED = False

# Tracks whether the one-time heuristic-fallback warning has been emitted
# for this process, so we warn once rather than on every ``count_tokens``
# call.
_FALLBACK_WARNING_EMITTED = False
_WARNING_LOCK = threading.Lock()

# Set to 1 (or true, yes, on) to keep the fallback warning out of the log.
_QUIET_ENV = "LLMSLIM_QUIET_TOKENIZER"
_TRUE = frozenset({"1", "true", "yes", "on"})

_LOGGER = logging.getLogger("llmslim")

_HEURISTIC = "heuristic"
_TIKTOKEN = "tiktoken"
_CLAUDE_ESTIMATE = "claude-estimate"
_CUSTOM = "custom"


def _get_encoder():
    global _ENCODER, _ENCODER_LOAD_ATTEMPTED
    if not _ENCODER_LOAD_ATTEMPTED:
        _ENCODER_LOAD_ATTEMPTED = True
        try:
            import tiktoken

            _ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _ENCODER = None
    return _ENCODER


@lru_cache(maxsize=None)
def _encoding(name: str) -> Any:
    """tiktoken's ``name`` encoding, or ``None`` when tiktoken or the encoding's files are unavailable. Loaded on
    first use and kept, like the default encoding."""
    try:
        import tiktoken

        return tiktoken.get_encoding(name)
    except Exception:
        return None


def _quiet() -> bool:
    return os.environ.get(_QUIET_ENV, "").strip().lower() in _TRUE


def _warn_heuristic_fallback_once() -> None:
    """Log the fallback warning the first time the heuristic is used in this process, unless it is turned off.

    At most one line per process, also when several threads reach the fallback together. The environment variable
    is read at that first use, so it can be set any time before it.
    """
    global _FALLBACK_WARNING_EMITTED
    if _FALLBACK_WARNING_EMITTED:
        return
    with _WARNING_LOCK:
        if _FALLBACK_WARNING_EMITTED:
            return
        _FALLBACK_WARNING_EMITTED = True
    if _quiet():
        return
    _LOGGER.warning(
        "tiktoken unavailable; falling back to character-based token count "
        "heuristic (~4 chars/token). Token counts for non-English or code "
        "content may be imprecise. Install the 'tiktoken' extra for exact "
        "counts: pip install llmslim[fast-tokens]. Set %s=1 to hide this message.",
        _QUIET_ENV,
    )


def _default_count(text: str) -> int:
    """The default count: ``cl100k_base`` when tiktoken loads, otherwise about 4 characters per token."""
    encoder = _get_encoder()
    if encoder is not None:
        try:
            return len(encoder.encode(text, disallowed_special=()))
        except Exception:
            # Extremely rare: the encoder loaded but failed on this
            # specific string.  Fall through to the heuristic and warn.
            pass

    # Heuristic fallback: ~4 characters per token for English text.
    _warn_heuristic_fallback_once()
    return max(1, round(len(text) / 4))


def _default_name() -> str:
    return _TIKTOKEN if _get_encoder() is not None else _HEURISTIC


# ------------------------------------------------------------------ built-in counters


class _Counter:
    """A built-in counter: callable on a text, with the name ``token_counter_used`` reports."""

    __slots__ = ()

    @property
    def name(self) -> str:
        raise NotImplementedError

    def __call__(self, text: str) -> int:
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<llmslim token counter {self.name}>"


class _Default(_Counter):
    __slots__ = ()

    @property
    def name(self) -> str:
        return _default_name()

    def __call__(self, text: str) -> int:
        return _default_count(text) if text else 0


class _Encoding(_Counter):
    """A tiktoken encoding, or the default count when the encoding cannot be loaded."""

    __slots__ = ("encoding",)

    def __init__(self, encoding: str) -> None:
        self.encoding = encoding

    @property
    def name(self) -> str:
        if _encoding(self.encoding) is not None:
            return f"{_TIKTOKEN}:{self.encoding}"
        return _default_name()

    def __call__(self, text: str) -> int:
        if not text:
            return 0
        encoder = _encoding(self.encoding)
        if encoder is not None:
            try:
                return len(encoder.encode(text, disallowed_special=()))
            except Exception:
                pass
        return _default_count(text)


# The Claude estimate, in tokens per character:
#
# - ASCII letters, spaces, tabs and line breaks: 1/2.1 of a token for each byte, rounded up over the text.
# - Every other ASCII character (digits, punctuation, symbols, control characters): 1 token, the most a tokenizer
#   that works on bytes can spend on a byte.
# - Characters outside ASCII, by their length in UTF-8: 1 token for 2 bytes (2 for a combining accent), 2 tokens for
#   3 bytes, 4 tokens for 4 bytes.
#
# Each class is counted by deleting its bytes and taking the difference in length, which runs in C: no tokenizer and
# no loop over characters in Python. Integers keep the rounding exact: ceil(n / 2.1) is (10 * n + 20) // 21.
_CLAUDE_BYTES_PER_TOKEN_X10 = 21
_PLAIN = (string.ascii_letters + " \t\n\r").encode("ascii")
_CONTINUATION = bytes(range(0x80, 0xC0))
_LEAD_COMBINING = bytes((0xCC, 0xCD))  # U+0300 to U+037F: the combining accents
_LEAD_3 = bytes(range(0xE0, 0xF0))
_LEAD_4 = bytes(range(0xF0, 0xF8))


def _without(data: bytes, delete: bytes) -> int:
    """How many bytes of ``data`` are in ``delete``."""
    return len(data) - len(data.translate(None, delete))


def _claude_estimate(text: str) -> int:
    """An estimate of Claude's token count for ``text``, made to run high (see the module docs).

    Linear in the length of the text and cheap: one encoding to UTF-8 and a few passes over the bytes. It is never
    below ``ceil(utf8_bytes / 2.1)`` and never above the number of bytes. Each character adds a fixed amount, so
    adding text never lowers the estimate (the longest head of a text within a budget can be found by bisection),
    and the parts of a text never add up to less than the whole.
    """
    # "surrogatepass": text from JSON can hold a lone surrogate, which strict UTF-8 refuses to encode.
    data = text.encode("utf-8", "surrogatepass")
    size = len(data)
    plain = _without(data, _PLAIN)
    if size == len(text):  # all ASCII
        whole = size - plain
    else:
        # Characters of two, three and four bytes. A character of k bytes has k - 1 continuation bytes, so the
        # two-byte ones are what the continuation bytes leave after the longer characters'.
        three, four = _without(data, _LEAD_3), _without(data, _LEAD_4)
        two = _without(data, _CONTINUATION) - 2 * three - 3 * four
        ascii_other = len(text) - two - three - four - plain
        whole = ascii_other + two + _without(data, _LEAD_COMBINING) + 2 * three + 4 * four
    return whole + (10 * plain + _CLAUDE_BYTES_PER_TOKEN_X10 - 1) // _CLAUDE_BYTES_PER_TOKEN_X10


class _Claude(_Counter):
    __slots__ = ()

    @property
    def name(self) -> str:
        return _CLAUDE_ESTIMATE

    def __call__(self, text: str) -> int:
        return _claude_estimate(text) if text else 0


_DEFAULT = _Default()
_CLAUDE = _Claude()
_O200K = _Encoding("o200k_base")

# OpenAI model names on o200k_base, matched after any provider prefix ("openai/", "azure/", "openai:") and any
# fine-tune prefix ("ft:"). Every other OpenAI chat and embedding model is on cl100k_base, which is the default.
# "gpt-35-turbo" is Azure's name for gpt-3.5-turbo, not a two-digit generation.
_O200K_MODELS = re.compile(
    r"(?:gpt-4o|gpt-4\.1|gpt-4\.5|gpt-(?!35)(?:[5-9]|\d{2})|gpt-oss|gpt-realtime|gpt-audio|gpt-image|chatgpt-|"
    r"o\d+(?:$|-)|codex|computer-use|omni-moderation)"
)
_PROVIDER_PREFIX = re.compile(r"(?:ft:|[a-z_]+:)+")


def token_counter_for(model: str) -> TokenCounter:
    """The counter ``count_tokens(text, model=model)`` uses.

    ``model`` is a model name as the provider writes it, with or without a provider prefix (``"gpt-4o"``,
    ``"openai/gpt-5"``, ``"claude-haiku-5-5"``, ``"us.anthropic.claude-..."``), or just a family name
    (``"claude"``). Matching ignores case:

    - A name with ``claude`` or ``anthropic`` anywhere in it gets the Claude estimate, which is made to count high
      rather than low (see the module docs for what it was measured on).
    - An OpenAI model on ``o200k_base`` (``gpt-4o``, ``gpt-4.1``, ``gpt-4.5``, ``gpt-5`` and later, ``o1``, ``o3``,
      ``o4-mini``, ``chatgpt-*``, ``codex*``, ``gpt-oss``) gets that tiktoken encoding, or the default count when
      tiktoken is not installed or the encoding cannot be loaded.
    - Any other name gets the default count: ``cl100k_base`` with tiktoken (the encoding of ``gpt-4`` and
      ``gpt-3.5``), otherwise about 4 characters per token. That covers Gemini, open models and names LLMSlim does
      not know, so a name it cannot place never raises and counts as it did before.

    The counter can be passed as ``token_counter`` wherever a budget is taken, called on a text, or wrapped in a
    function of your own (to add a margin, say).

    Raises:
        TypeError: ``model`` is not a string.
    """
    if not isinstance(model, str):
        raise TypeError(f"model must be a model name, not {type(model).__name__}")
    name = model.strip().lower()
    if "claude" in name or "anthropic" in name:
        return _CLAUDE
    base = name.rsplit("/", 1)[-1]
    prefix = _PROVIDER_PREFIX.match(base)
    if prefix is not None:
        base = base[prefix.end() :]
    if _O200K_MODELS.match(base):
        return _O200K
    return _DEFAULT


# ------------------------------------------------------------------ the active counter


class _Unhashable:
    """A counter that can't be hashed, wrapped so that it can key the caches of counts (by identity)."""

    __slots__ = ("counter",)

    def __init__(self, counter: TokenCounter) -> None:
        self.counter = counter

    def __call__(self, text: str) -> int:
        return self.counter(text)


# The counter of the innermost ``use_token_counter`` (or ``token_counter`` argument) of this thread or task; None
# for the default count. A context variable: each thread and each asyncio task has its own.
_ACTIVE: ContextVar[Optional[TokenCounter]] = ContextVar("llmslim_token_counter", default=None)


def _resolve(counter: Union[TokenCounter, str]) -> TokenCounter:
    """``counter`` as a hashable function: a model name becomes its counter. ``TypeError`` for anything else that
    can't be called."""
    if isinstance(counter, str):
        return token_counter_for(counter)
    if not callable(counter):
        raise TypeError(
            "token_counter must be a model name or a function from text to a number of tokens, "
            f"not {type(counter).__name__}"
        )
    try:
        hash(counter)
    except TypeError:
        return _Unhashable(counter)
    return counter


def _check_counter(counter: Union[TokenCounter, str, None]) -> None:
    """Raise ``TypeError`` now, at construction, for a ``token_counter`` that can't count."""
    if counter is not None:
        _resolve(counter)


@contextmanager
def use_token_counter(counter: Union[TokenCounter, str, None]) -> Iterator[None]:
    """Count tokens with ``counter`` in everything run inside the ``with`` block, in this thread or task.

    ``counter`` is a model name (see :func:`token_counter_for`) or a function from text to a number of tokens.
    ``None`` changes nothing. Inside the block, :func:`count_tokens` without ``model`` and every budget LLMSlim
    counts (``compress``, ``Memory.search``, the context planner, the framework integrations) use it, unless a
    ``token_counter`` argument, or a ``Memory`` or ``ContextCompressor`` built with one, says otherwise.

    The counter applies to the current thread or asyncio task only: code that a framework runs on another thread
    does not see it, so pass ``token_counter`` there or enter the block on that thread. A function of your own must
    return the same number for the same text (counts are cached per counter, so pass the same function object each
    time rather than a new ``lambda`` per call), and must be safe to call from the thread that counts. Inside your
    function :func:`count_tokens` counts the default way, so it can wrap the default count.

    Example:
        >>> with use_token_counter("claude-haiku-5-5"):
        ...     context = memory.search(question, user_id="u1", budget=1500)

    Raises:
        TypeError: ``counter`` is not a model name, a function or ``None``.
    """
    if counter is None:
        yield
        return
    reset = _ACTIVE.set(_resolve(counter))
    try:
        yield
    finally:
        _ACTIVE.reset(reset)


def _count_with(counter: TokenCounter, text: str) -> int:
    if isinstance(counter, _Counter):
        return counter(text)
    # A caller's counter runs with the default active, so that it can call count_tokens itself.
    reset = _ACTIVE.set(None)
    try:
        tokens = counter(text)
    finally:
        _ACTIVE.reset(reset)
    try:
        tokens = math.ceil(tokens)  # a whole number as it is; a fraction rounds up, never down
    except (TypeError, ValueError, OverflowError):
        raise TypeError(
            f"a token counter must return a number of tokens, not {type(tokens).__name__}"
        ) from None
    if tokens < 0:
        raise ValueError("a token counter returned a negative number of tokens")
    return tokens


F = TypeVar("F", bound=Callable[..., Any])


def _with_token_counter(function: F) -> F:
    """Run a function with its keyword-only ``token_counter`` argument active (see :func:`use_token_counter`)."""

    @functools.wraps(function)
    def run(*args: Any, **kwargs: Any) -> Any:
        counter = kwargs.get("token_counter")
        if counter is None:
            return function(*args, **kwargs)
        with use_token_counter(counter):
            return function(*args, **kwargs)

    return cast(F, run)


def _with_own_token_counter(method: F) -> F:
    """Run a method with its keyword-only ``token_counter`` argument active, or else the instance's own
    ``token_counter`` (see :func:`use_token_counter`)."""

    @functools.wraps(method)
    def run(self: Any, *args: Any, **kwargs: Any) -> Any:
        counter = kwargs.get("token_counter")
        if counter is None:
            counter = getattr(self, "token_counter", None)
        if counter is None:
            return method(self, *args, **kwargs)
        with use_token_counter(counter):
            return method(self, *args, **kwargs)

    return cast(F, run)


def _cache_per_counter(maxsize: Optional[int]) -> Callable[[F], F]:
    """``functools.lru_cache`` for a function whose result depends on token counts: the active counter is part of
    the key, so a result computed with one counter is never returned for another. ``cache_clear`` and ``cache_info``
    are those of the underlying cache."""

    def decorate(function: F) -> F:
        @lru_cache(maxsize=maxsize)
        def cached(counter: Optional[TokenCounter], *args: Any) -> Any:
            return function(*args)

        @functools.wraps(function)
        def run(*args: Any) -> Any:
            return cached(_ACTIVE.get(), *args)

        run.cache_clear = cached.cache_clear  # type: ignore[attr-defined]
        run.cache_info = cached.cache_info  # type: ignore[attr-defined]
        return cast(F, run)

    return decorate


# ------------------------------------------------------------------ public functions


def get_active_token_counter_name() -> str:
    """Return the name of the token counter currently in effect.

    Without a counter set (by :func:`use_token_counter` or a ``token_counter`` argument), returns ``"tiktoken"``
    when the ``tiktoken`` encoder loaded successfully, otherwise ``"heuristic"`` (the ~4 chars/token
    character-based fallback). With one set: ``"claude-estimate"`` for Claude models, ``"tiktoken:o200k_base"`` for
    OpenAI models on that encoding, ``"tiktoken"`` or ``"heuristic"`` for the default, and ``"custom"`` for a
    function of the caller's.

    The default tokenizer is a cached module singleton, so the value is stable across a run once resolved.  A rare
    per-call ``encode()`` failure for one specific string is not separately reported here (see the note in
    ``count_tokens``); this function answers "which tokenizer is active", which is what
    :class:`~llmslim.core.CompressionResult.token_counter_used` records.
    """
    active = _ACTIVE.get()
    if active is None:
        return _default_name()
    if isinstance(active, _Counter):
        return active.name
    return _CUSTOM


def count_tokens(text: str, model: Optional[str] = None) -> int:
    """Count the number of tokens in ``text``.

    Args:
        text: The text to count tokens for.
        model: Count as this model's family does (see :func:`token_counter_for`): a tiktoken encoding for OpenAI
            models, an estimate made to count high rather than low for Claude, and the default count for Gemini and
            any other model. ``None`` (the default) counts with the counter set by :func:`use_token_counter` or a
            ``token_counter`` argument, if any, and otherwise with ``cl100k_base``. ``cl100k_base`` is an OpenAI
            encoding and not Claude's tokenizer: Claude counted 1.4 to 1.9 times as many tokens on the same text
            when it was measured.

    Returns:
        Token count (>= 0, or >= 1 for non-empty text with the built-in counters).

    Note:
        When ``tiktoken`` is unavailable the default count falls back to a character-based heuristic and emits a
        single ``logging.warning`` (once per process; ``LLMSLIM_QUIET_TOKENIZER=1`` turns it off).  Use
        :func:`get_active_token_counter_name` to query which counter is in effect.
    """
    if not text:
        return 0
    if model is not None:
        return token_counter_for(model)(text)
    active = _ACTIVE.get()
    if active is not None:
        return _count_with(active, text)
    return _default_count(text)


def count_tokens_batch(texts: List[str], model: Optional[str] = None) -> List[int]:
    """Count tokens for a list of texts, each as :func:`count_tokens` does."""
    return [count_tokens(text, model=model) for text in texts]
