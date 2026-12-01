"""The default TF-IDF backend matches scikit-learn's TfidfVectorizer exactly, without importing scikit-learn."""

from __future__ import annotations

import random
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

from llmslim.embeddings import TfidfEmbeddingBackend, _tfidf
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


def test_tfidf_matches_scikit_learn_to_the_last_bit():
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
        assert np.array_equal(got, expected)  # exact, not approximately equal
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
        assert np.array_equal(backend.encode(texts), expected)


def test_compress_fit_and_shortening_do_not_import_scikit_learn():
    """scikit-learn and SciPy took 2 to 3 s and about 80 MB on the first call; the default path needs neither."""
    script = textwrap.dedent(
        """
        import json, sys
        import llmslim
        text = " ".join(f"Sentence {i} is about topic {i % 7} and the build server." for i in range(300))
        log = "\\n".join(f"2026-11-20 INFO step {i} done in {i * 3} ms" for i in range(600))
        llmslim.compress(text, target_ratio=0.3)
        llmslim.compress(text, target_ratio=0.3, query="topic 3")
        llmslim.fit_text(text, 200, "build server")
        llmslim.fit_text(json.dumps([{"id": i, "title": f"item {i}"} for i in range(400)]), 200)
        llmslim.shorten_tool_output(log, "step 7")
        llmslim.warmup()
        print(sorted(m for m in ("sklearn", "scipy") if m in sys.modules))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, cwd=ROOT
    )
    assert result.stdout.strip().splitlines()[-1] == "[]"
