"""``llmslim.warmup``: pay the one-time costs of the default path before the first real call."""

from __future__ import annotations

import json
import threading

_LOCK = threading.Lock()
_WARM = False

_PROSE = " ".join(
    f"Service {i} answered in {40 + i * 7} ms after its cache was moved to region {i % 3}."
    for i in range(12)
)
_LOG = "\n".join(
    f"12:00:{i:02d} {'ERROR timeout' if i == 17 else 'INFO ok'} request {i}" for i in range(40)
)
_JSON = json.dumps({"items": [{"id": i, "title": f"Item {i}"} for i in range(40)], "next": None})


def warmup() -> None:
    """Pay the one-time costs of compressing, fitting and shortening now, so the first real call doesn't.

    The first call in a process loads the token counter (tiktoken reads its encoding from disk, when tiktoken is
    installed) and imports the modules that ``import llmslim`` leaves for later. This runs :func:`compress`,
    :func:`fit_text` and :func:`shorten_tool_output` once each on a few lines of built-in text, with and without
    a query, on prose, a log and JSON, so that all of it is loaded. Call it when a service starts, or in a
    worker's initializer.

    It calls no model, reads no file of yours and downloads nothing (tiktoken fetches its encoding the first time
    it is ever used on a machine, as it would on the first call). When NLTK is installed, this is also where
    it is imported, which takes seconds because NLTK imports scikit-learn. It covers the default path only: not
    :mod:`llmslim.memory`, and not an embedding or reranking model you opt into. It may be called from any
    thread; a second call returns at once, and a call made while another is running waits for it.

    Example:
        >>> import llmslim
        >>> llmslim.warmup()  # at start-up
        >>> llmslim.fit_text(tool_output, 2000, query="why did the build fail?")  # no first-call delay
    """
    global _WARM
    if _WARM:
        return
    with _LOCK:
        if _WARM:
            return
        from ._fit import fit_text
        from ._tool_output import shorten_tool_output
        from .core import compress
        from .tokens import count_tokens

        count_tokens(_PROSE)
        compress(_PROSE, target_ratio=0.5)
        compress(_PROSE, target_ratio=0.5, query="Which service was slow?")
        compress(_LOG, target_ratio=0.5)
        fit_text(_LOG, 60, "timeout")
        fit_text(_JSON, 250, "item 7")
        shorten_tool_output(_LOG, "request 17", min_tokens=0, min_keep=60)
        _WARM = True
