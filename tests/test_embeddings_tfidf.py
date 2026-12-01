"""The default TF-IDF backend gives scikit-learn's TfidfVectorizer matrix, without importing scikit-learn."""

from __future__ import annotations

import json
import platform
import random
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

from llmslim import ContextCompressor
from llmslim.embeddings import (
    _ENGLISH_STOP_WORDS,
    EmbeddingBackend,
    TfidfEmbeddingBackend,
    _tfidf,
)
from llmslim.tokenization import split_sentences

ROOT = Path(__file__).resolve().parents[1]


def _corpora():
    """Sentence lists from the docs and sources, and random texts with digits, underscores, accents and Indic and
    CJK scripts."""
    corpora = []
    for path in [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "llmslim" / "core.py"]:
        sentences = [s for s in split_sentences(path.read_text(encoding="utf-8")) if s.strip()]
        corpora.extend(sentences[start : start + 300] for start in range(0, 1500, 300))
    rng = random.Random(7)
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789_ éüßçअआकखगघ中文字日本語ÀÉ'-.,"
    for _ in range(60):
        corpora.append(
            [
                "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 160)))
                for _ in range(rng.randint(1, 40))
            ]
        )
    corpora.append(["Only one sentence here."])
    corpora.append(["", "Two texts, one empty."])
    corpora.append(["the and of", "a an the"])  # stop words only
    return [c for c in corpora if c]


def test_the_stop_words_are_scikit_learn_s():
    sklearn_text = pytest.importorskip("sklearn.feature_extraction.text")
    assert _ENGLISH_STOP_WORDS == sklearn_text.ENGLISH_STOP_WORDS


def test_tfidf_matches_scikit_learn_to_the_last_bit_on_x86_64():
    """The same vocabulary, columns and zeros everywhere. The values are equal to the last bit on x86-64. On
    other machines they may differ in their last digits (they do on Apple silicon, most likely in scikit-learn's
    compiled row norm), so there they must agree to one part in 10^12."""
    sklearn_text = pytest.importorskip("sklearn.feature_extraction.text")
    compared = 0
    for texts in _corpora():
        try:
            expected = (
                sklearn_text.TfidfVectorizer(stop_words="english").fit_transform(texts).toarray()
            )
        except ValueError:  # empty vocabulary
            assert _tfidf(texts) is None
            continue
        rows = _tfidf(texts)
        assert rows is not None
        got = rows.dense()
        assert got.shape == expected.shape
        assert np.array_equal(got == 0, expected == 0)
        if platform.machine().lower() in ("x86_64", "amd64"):
            assert np.array_equal(got, expected)  # exact, not approximately equal
        else:
            assert np.allclose(got, expected, rtol=1e-12, atol=0.0)
        compared += len(texts)
    assert compared > 1000


def test_encode_of_one_text_matches_scikit_learn_with_its_padding():
    sklearn_text = pytest.importorskip("sklearn.feature_extraction.text")
    backend = TfidfEmbeddingBackend()
    for texts in (["A single sentence about Redis caching."], ["the of and"], []):
        try:
            matrix = sklearn_text.TfidfVectorizer(stop_words="english").fit_transform(texts + [""])
            expected = matrix.toarray()[: len(texts)]
        except ValueError:
            expected = np.ones((len(texts), 1))
        got = backend.encode(texts)
        assert got.shape == expected.shape and np.allclose(got, expected, rtol=1e-12, atol=0.0)


def test_compression_keeps_the_same_text_as_with_scikit_learn():
    """The backend of 0.12, which called scikit-learn, and the NumPy one select the same sentences."""
    sklearn_text = pytest.importorskip("sklearn.feature_extraction.text")

    class ScikitLearnBackend(EmbeddingBackend):
        name = "tfidf"

        def encode(self, texts):
            texts = list(texts)
            padded = texts + [""] if len(texts) < 2 else texts
            try:
                matrix = sklearn_text.TfidfVectorizer(stop_words="english").fit_transform(padded)
            except ValueError:
                return np.ones((len(texts), 1))
            return matrix.toarray()[: len(texts)]

    rng = random.Random(11)
    words = (
        "server cache timeout error retry queue worker deploy region latency budget token memory "
        "index shard replica the of and to in is it that was for"
    ).split()
    texts = []
    for path in [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "docs" / "MEMORY.md"]:
        whole = path.read_text(encoding="utf-8")
        texts.extend(whole[start : start + 5000] for start in range(0, 40_000, 8000))
    for _ in range(15):
        texts.append(
            " ".join(
                " ".join(rng.choice(words) for _ in range(rng.randint(3, 18))).capitalize() + "."
                for _ in range(rng.randint(2, 150))
            )
        )
    texts += [
        "One sentence only.",
        "The of and. A an the.",
        "Two sentences here. And a second one.",
    ]
    compared = 0
    for selection, query in (
        ("auto", None),
        ("proportional", None),
        ("proportional", "cache timeout"),
    ):
        ours = ContextCompressor(selection=selection)
        theirs = ContextCompressor(selection=selection, embedding_backend=ScikitLearnBackend())
        for text in texts:
            for ratio in (0.2, 0.5, 0.8):
                got = ours.compress(text, target_ratio=ratio, query=query)
                expected = theirs.compress(text, target_ratio=ratio, query=query)
                assert got.compressed_text == expected.compressed_text
                assert got.sentences_kept == expected.sentences_kept
                compared += 1
    assert compared > 250


def test_importing_llmslim_and_the_default_calls_do_not_import_scikit_learn():
    """scikit-learn and SciPy made the first compression in a process take seconds; the default path needs neither.

    NLTK is hidden from the child process, as in an install without the ``nlp`` extra: ``import nltk`` loads
    scikit-learn and SciPy itself when they are installed, and sentence splitting tries NLTK first.
    """
    script = textwrap.dedent(
        """
        import json, sys
        sys.modules["nltk"] = None  # "import nltk" now raises ImportError
        import llmslim
        heavy = lambda: sorted(m for m in ("sklearn", "scipy") if m in sys.modules)
        after_import = heavy()
        text = " ".join(f"Sentence {i} is about topic {i % 7} and the build server." for i in range(300))
        log = "\\n".join(f"2026-11-20 INFO step {i} done in {i * 3} ms" for i in range(600))
        rows = json.dumps([{"id": i, "title": f"item {i}"} for i in range(400)])
        llmslim.compress(text, target_ratio=0.3)
        llmslim.compress(text, target_ratio=0.3, detect_content=True)
        llmslim.compress(text, target_ratio=0.3, query="topic 3")
        llmslim.ContextCompressor(selection="proportional").compress(text, target_ratio=0.3, query="topic 3")
        llmslim.compress_documents([text, log], query="topic 3", target_ratio=0.5)
        llmslim.fit_text(text, 200, "build server")
        llmslim.fit_text(rows, 200)
        llmslim.shorten_tool_output(log, "step 7")
        llmslim.shorten_tool_output(rows, "item 7", compress_json=True)
        llmslim.shorten_json(rows, 200, "item 7")
        llmslim.warmup()
        print(json.dumps({"after_import": after_import, "after_calls": heavy()}))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, cwd=ROOT
    )
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {
        "after_import": [],
        "after_calls": [],
    }
