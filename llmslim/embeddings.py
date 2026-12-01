"""Pluggable embedding backends used for semantic chunking and ranking.

``llmslim`` works fully offline out of the box via a TF-IDF
backend (no model downloads required). If ``sentence-transformers`` is
installed and a model can be downloaded, it is used automatically for
higher-quality semantic embeddings.

The TF-IDF backend is computed here with NumPy alone. It gives the matrix that scikit-learn's
``TfidfVectorizer(stop_words="english")`` gives (the same vocabulary, column order and float64 values), without
importing scikit-learn: that import took 2 to 3 seconds and about 80 MB on the first compression in a process.
On x86-64 the values are equal to the last bit. On Apple silicon they were seen to differ in their last digits,
most likely because scikit-learn's compiled row norm rounds differently there.
``tests/test_embeddings_tfidf.py`` checks the two against each other, and that compression keeps the same text.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any, Dict, List, Optional, Union

import numpy as np

# scikit-learn's default token pattern: words of two or more word characters.
_TOKEN = r"(?u)\b\w\w+\b"

# The English stop words of scikit-learn (sklearn.feature_extraction.text.ENGLISH_STOP_WORDS), which took them from
# the Glasgow Information Retrieval Group (http://ir.dcs.gla.ac.uk/resources/linguistic_utils/stop_words). The list
# is reproduced here under scikit-learn's license:
#
#   BSD 3-Clause License
#
#   Copyright (c) 2007-2026 The scikit-learn developers.
#   All rights reserved.
#
#   Redistribution and use in source and binary forms, with or without
#   modification, are permitted provided that the following conditions are met:
#
#   * Redistributions of source code must retain the above copyright notice, this
#     list of conditions and the following disclaimer.
#
#   * Redistributions in binary form must reproduce the above copyright notice,
#     this list of conditions and the following disclaimer in the documentation
#     and/or other materials provided with the distribution.
#
#   * Neither the name of the copyright holder nor the names of its
#     contributors may be used to endorse or promote products derived from
#     this software without specific prior written permission.
#
#   THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
#   AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
#   IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
#   DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
#   FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
#   DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
#   SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
#   CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
#   OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
#   OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
_ENGLISH_STOP_WORDS = frozenset(
    (
        "a about above across after afterwards again against all almost alone along already "
        "also although always am among amongst amoungst amount an and another any anyhow anyone "
        "anything anyway anywhere are around as at back be became because become becomes "
        "becoming been before beforehand behind being below beside besides between beyond bill "
        "both bottom but by call can cannot cant co con could couldnt cry de describe detail do "
        "done down due during each eg eight either eleven else elsewhere empty enough etc even "
        "ever every everyone everything everywhere except few fifteen fifty fill find fire "
        "first five for former formerly forty found four from front full further get give go "
        "had has hasnt have he hence her here hereafter hereby herein hereupon hers herself him "
        "himself his how however hundred i ie if in inc indeed interest into is it its itself "
        "keep last latter latterly least less ltd made many may me meanwhile might mill mine "
        "more moreover most mostly move much must my myself name namely neither never "
        "nevertheless next nine no nobody none noone nor not nothing now nowhere of off often "
        "on once one only onto or other others otherwise our ours ourselves out over own part "
        "per perhaps please put rather re same see seem seemed seeming seems serious several "
        "she should show side since sincere six sixty so some somehow someone something "
        "sometime sometimes somewhere still such system take ten than that the their them "
        "themselves then thence there thereafter thereby therefore therein thereupon these they "
        "thick thin third this those though three through throughout thru thus to together too "
        "top toward towards twelve twenty two un under until up upon us very via was we well "
        "were what whatever when whence whenever where whereafter whereas whereby wherein "
        "whereupon wherever whether which while whither who whoever whole whom whose why will "
        "with within without would yet you your yours yourself yourselves"
    ).split()
)


class EmbeddingBackend:
    """Base class for embedding backends.

    Implementations must provide :meth:`encode`, which maps a list of
    strings to a 2D numpy array of shape ``(len(texts), dim)``.
    """

    name = "base"

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        raise NotImplementedError


class _SparseRows:
    """The rows of a sparse matrix, each made dense only when it is read.

    ``rows[i]`` is row ``i`` and ``rows[[i, j]]`` those rows, exactly as the dense matrix holds them, and a slice is
    the rows it selects, still sparse. The whole dense matrix is sentences by vocabulary: for a long text with many
    distinct words (a 1 MB request to ``llmslim serve``'s fit, say) that is gigabytes, while the compressor only ever
    reads one chunk of sentences at a time.

    The matrix is kept in CSR form: row ``r`` holds ``data[indptr[r]:indptr[r + 1]]`` in the columns
    ``indices[indptr[r]:indptr[r + 1]]``. ``rows`` maps this view's positions to rows of that matrix, so a slice
    shares the arrays.
    """

    def __init__(
        self,
        data: np.ndarray,
        indices: np.ndarray,
        indptr: np.ndarray,
        columns: int,
        rows: Optional[np.ndarray] = None,
    ) -> None:
        self._data = data
        self._indices = indices
        self._indptr = indptr
        self._columns = columns
        self._rows = np.arange(len(indptr) - 1) if rows is None else rows

    def __len__(self) -> int:
        return int(len(self._rows))

    def _fill(self, out: np.ndarray, row: int) -> None:
        start, end = self._indptr[row], self._indptr[row + 1]
        out[self._indices[start:end]] = self._data[start:end]

    def __getitem__(self, index: Any) -> Any:
        if isinstance(index, slice):
            return _SparseRows(
                self._data, self._indices, self._indptr, self._columns, self._rows[index]
            )
        if isinstance(index, (int, np.integer)):
            one = np.zeros(self._columns)
            self._fill(one, int(self._rows[int(index)]))
            return one
        picked = self._rows[np.asarray(index, dtype=np.intp)]
        several = np.zeros((len(picked), self._columns))
        for position, row in enumerate(picked):
            self._fill(several[position], int(row))
        return several

    def dense(self) -> np.ndarray:
        return self[np.arange(len(self._rows))]


def _tfidf(texts: Sequence[str]) -> Optional[_SparseRows]:
    """The TF-IDF matrix of ``texts``, as ``TfidfVectorizer(stop_words="english").fit_transform`` gives it,
    or ``None`` when no text has a word that is not a stop word (where scikit-learn raises "empty vocabulary").

    Every step, and the order of every floating-point operation, follows scikit-learn so that the values match to
    the last bit: lowercase; words of two or more word characters; English stop words dropped; each word counted per
    text; columns are the words in sorted order; ``idf = ln((n + 1) / (df + 1)) + 1``; each count times its word's
    idf; each row divided by its L2 norm, whose squares are added one at a time in the order scikit-learn stores the
    row (the order in which its words were first seen in ``texts``).
    """
    vocabulary: Dict[str, int] = {}
    first_seen: List[int] = []
    counts: List[int] = []
    indptr = [0]
    find_tokens = re.compile(_TOKEN).findall  # compiled once: re keeps it
    for text in texts:
        counter: Dict[int, int] = {}
        for token in find_tokens(text.lower()):
            if token in _ENGLISH_STOP_WORDS:
                continue
            index = vocabulary.setdefault(token, len(vocabulary))
            counter[index] = counter.get(index, 0) + 1
        for index in sorted(counter):
            first_seen.append(index)
            counts.append(counter[index])
        indptr.append(len(first_seen))
    if not vocabulary:
        return None
    column = np.empty(len(vocabulary), dtype=np.intp)
    for position, term in enumerate(sorted(vocabulary)):
        column[vocabulary[term]] = position
    indices = column[np.asarray(first_seen, dtype=np.intp)]
    data = np.asarray(counts, dtype=np.float64)

    document_frequency = np.bincount(indices, minlength=len(vocabulary)).astype(np.float64)
    document_frequency += 1.0
    idf = np.full_like(document_frequency, fill_value=len(texts) + 1, dtype=np.float64)
    idf /= document_frequency
    np.log(idf, out=idf)
    idf += 1.0
    data *= idf[indices]

    # One at a time, in stored order, as scikit-learn adds them; numpy's and the builtin sum() round differently.
    squares = (data * data).tolist()
    norms: List[float] = []
    for row in range(len(indptr) - 1):
        total = 0.0
        for square in squares[indptr[row] : indptr[row + 1]]:
            total += square
        norms.append(math.sqrt(total) if total != 0.0 else 1.0)
    data /= np.repeat(np.asarray(norms, dtype=np.float64), np.diff(indptr))
    return _SparseRows(data, indices, np.asarray(indptr, dtype=np.intp), len(vocabulary))


class TfidfEmbeddingBackend(EmbeddingBackend):
    """Lightweight, fully offline embedding backend using TF-IDF vectors.

    This is the default backend. It requires no model downloads, is fast, fully deterministic, and needs nothing
    beyond NumPy. Its vectors are those of scikit-learn's ``TfidfVectorizer(stop_words="english")``.
    """

    name = "tfidf"

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        texts = list(texts)
        if len(texts) < 2:
            # Two documents are needed for a meaningful idf; pad with an empty string and drop it after.
            rows = _tfidf(texts + [""])
            if rows is None:
                return np.ones((len(texts), 1))
            return rows.dense()[: len(texts)]

        encoded = self._encode_rows(texts)
        return encoded if isinstance(encoded, np.ndarray) else encoded.dense()

    def _encode_rows(self, texts: Sequence[str]) -> Union[np.ndarray, _SparseRows]:
        """:meth:`encode`, with the matrix kept sparse when it has two rows or more (see :class:`_SparseRows`), for
        the compressor, which reads a few rows at a time."""
        texts = list(texts)
        if len(texts) < 2:
            return self.encode(texts)
        rows = _tfidf(texts)
        if rows is None:
            # Empty vocabulary (e.g. all-stopword input): fall back to a
            # uniform embedding so downstream similarity math still works.
            return np.ones((len(texts), 1))
        return rows


class SentenceTransformerEmbeddingBackend(EmbeddingBackend):
    """High-quality semantic embeddings via ``sentence-transformers``.

    Requires the optional ``sentence-transformers`` dependency and (on
    first use) network access to download the model weights.
    Explicit opt-in backend for semantic precision.
    """

    name = "sentence-transformers"

    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.model = SentenceTransformer(model_name)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        return np.asarray(self.model.encode(list(texts), show_progress_bar=False))


_DEFAULT_BACKEND: EmbeddingBackend | None = None


def get_default_backend() -> EmbeddingBackend:
    """Return the shared default embedding backend (TF-IDF).

    Speed and determinism are the defaults in llmslim. TF-IDF is fast,
    requires zero network downloads, and operates in <1ms. For deep semantic
    embeddings, pass ``SentenceTransformerEmbeddingBackend()`` explicitly.
    """
    global _DEFAULT_BACKEND
    if _DEFAULT_BACKEND is not None:
        return _DEFAULT_BACKEND

    _DEFAULT_BACKEND = TfidfEmbeddingBackend()
    return _DEFAULT_BACKEND


def get_backend(backend: str | EmbeddingBackend | None = None) -> EmbeddingBackend:
    """Resolve an embedding backend by name or instance.

    Args:
        backend: Name of backend ('tfidf' / 'fast' / 'semantic' / 'sentence-transformers')
                 or an EmbeddingBackend instance. Defaults to TF-IDF.
    """
    if backend is None:
        return get_default_backend()
    if isinstance(backend, EmbeddingBackend):
        return backend
    if isinstance(backend, str):
        name = backend.lower().strip()
        if name in ("tfidf", "fast", "default"):
            return TfidfEmbeddingBackend()
        if name in ("semantic", "sentence-transformers", "transformer"):
            return SentenceTransformerEmbeddingBackend()
    raise ValueError(f"Unknown embedding backend: {backend!r}")


def reset_default_backend() -> None:
    """Clear the cached default backend (mainly useful for testing)."""
    global _DEFAULT_BACKEND
    _DEFAULT_BACKEND = None
