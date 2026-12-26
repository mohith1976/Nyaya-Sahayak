"""Provision-aware retrieval over the statute chunks stored in ChromaDB.

Statutes are organised into sections, and each section has a heading written by
the drafter. The chunk text alone rarely says which Act or section it belongs to,
so this module recovers that structure and uses it in two ways:

1. Every chunk gets a header ("Act title | Section N. Heading") that BM25, the
   cross-encoder and the answer generator can see.
2. Section headings are embedded as a small index of their own.

The dense chunk vectors in ChromaDB are not changed.
"""

import hashlib
import logging
import os
import re
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from langchain_core.documents import Document
from rank_bm25 import BM25Okapi

logger = logging.getLogger(__name__)

HEADER_KEY = "provision_header"

# "138. Dishonour of cheque for insufficiency, etc., of funds in the account.-Where any ..."
# Contents-page entries have no dash after the heading, so they do not match.
_SECTION = re.compile(
    r"(?<![\w.])(\d{1,3}[A-Z]{0,2})\. ?(?:\d?\[)?([A-Z][^.\[]{4,140}?)\.?\]?\.[ ]?[-―]"
)
_TITLE = re.compile(
    r"(?:THE )?([A-Z][A-Z ,'’()&\-]{5,150}(?:ACT|SANHITA|ADHINIYAM|CODE)[A-Z ]{0,20}, ?\d{4})"
    r"|(?:The )([A-Z][A-Za-z ,'’()&\-]{5,150}(?:Act|Sanhita|Adhiniyam|Code), ?\d{4})"
)
# Files whose title page does not follow the usual "THE ... ACT, YYYY" form.
_KNOWN_TITLES = {"englishconstitution.pdf": "Constitution of India"}

_TITLE_WINDOW = 2500
_MAX_SECTION = 8000
_LAST_SECTION = 3000


def tokenize(text: str) -> List[str]:
    """Lower-cased word tokens, so that "138." and "138" are the same term."""
    return re.findall(r"\w+", text.lower())


def with_header(doc: Document) -> str:
    """Chunk text prefixed with its Act and section heading, when known."""
    header = doc.metadata.get(HEADER_KEY)
    return f"{header} | {doc.page_content}" if header else doc.page_content


def _join_chunks(chunks: List[str]) -> Tuple[str, List[Tuple[int, int]]]:
    """Rebuild the document from overlapping chunks; return it with each chunk's span."""
    text = ""
    spans: List[Tuple[int, int]] = []
    for chunk in chunks:
        start = -1
        if text:
            window = max(0, len(text) - len(chunk) - 1)
            probe = chunk[:80]
            pos = text.find(probe, window)
            while pos >= 0:
                if chunk.startswith(text[pos:]):
                    start = pos
                    break
                pos = text.find(probe, pos + 1)
        if start < 0:
            # No overlap. The splitter breaks before ". ", so "...138" and ". Dishonour"
            # must be joined without a space or the section start is lost.
            if text and not chunk.startswith("."):
                text += " "
            start = len(text)
        text = text[:start] + chunk
        spans.append((start, start + len(chunk)))
    return text, spans


def _parse_title(filename: str, text: str) -> str:
    if filename in _KNOWN_TITLES:
        return _KNOWN_TITLES[filename]
    match = _TITLE.search(text[:_TITLE_WINDOW])
    if not match:
        return ""
    title = re.sub(r"\s+", " ", match.group(1) or match.group(2)).upper().replace("’", "'")
    return title.replace(" ,", ",").removeprefix("THE ").title()


def _parse_sections(text: str) -> List[Tuple[int, int, str, str]]:
    """Return (start, end, number, heading) for each section found in the text."""
    matches = list(_SECTION.finditer(text))
    sections = []
    for i, m in enumerate(matches):
        if i + 1 < len(matches):
            end = matches[i + 1].start()
        else:
            end = min(len(text), m.start() + _LAST_SECTION)
        sections.append((m.start(), min(end, m.start() + _MAX_SECTION), m.group(1), m.group(2)))
    return sections


class ProvisionIndex:
    """BM25 over headed chunks plus a dense index of section headings."""

    def __init__(self, docs: List[Document]):
        self.docs = docs
        self.heading_texts: List[str] = []
        self._heading_chunk: List[int] = []
        self._heading_vectors: Optional[np.ndarray] = None
        self._by_key: Dict[Tuple[Any, Any], int] = {}
        self._annotate()
        self._bm25 = BM25Okapi([tokenize(with_header(d)) for d in docs]) if docs else None

    def _annotate(self) -> None:
        by_file: Dict[str, List[int]] = defaultdict(list)
        for i, doc in enumerate(self.docs):
            by_file[doc.metadata.get("filename", "")].append(i)
            self._by_key.setdefault(self._key(doc), i)

        for filename, idx in by_file.items():
            idx.sort(key=lambda i: self.docs[i].metadata.get("chunk_id", 0))
            text, spans = _join_chunks([self.docs[i].page_content for i in idx])
            english = self.docs[idx[0]].metadata.get("language", "EN") == "EN"
            title = _parse_title(filename, text) if english else ""
            sections = _parse_sections(text) if english else []

            for i, (start, _) in zip(idx, spans):
                current = [s for s in sections if s[0] <= start < s[1]]
                parts = [title] if title else []
                if current:
                    parts.append(f"Section {current[-1][2]}. {current[-1][3]}")
                if parts:
                    self.docs[i].metadata[HEADER_KEY] = " | ".join(parts)

            if not title:
                continue
            for s_start, s_end, _, heading in sections:
                if len(heading.split()) < 2 or heading.lower().startswith("short title"):
                    continue
                need = min(200, 0.5 * (s_end - s_start))
                for i, (c_start, c_end) in zip(idx, spans):
                    if min(s_end, c_end) - max(s_start, c_start) >= need:
                        self.heading_texts.append(f"{heading}. {title}")
                        self._heading_chunk.append(i)
                        break

    @staticmethod
    def _key(doc: Document) -> Tuple[Any, Any]:
        return doc.metadata.get("filename"), doc.metadata.get("chunk_id")

    @property
    def headings_ready(self) -> bool:
        return self._heading_vectors is not None

    def set_heading_vectors(self, vectors: np.ndarray) -> None:
        if len(vectors) != len(self.heading_texts):
            raise ValueError("One vector is needed for each heading.")
        self._heading_vectors = vectors

    def bm25(self, query: str, k: int) -> List[int]:
        if self._bm25 is None:
            return []
        scores = self._bm25.get_scores(tokenize(query))
        return [int(i) for i in np.argsort(scores)[::-1][:k] if scores[i] > 0]

    def headings(self, query_vector: List[float], k: int) -> List[int]:
        if self._heading_vectors is None or not len(self._heading_vectors):
            return []
        order = np.argsort(-(self._heading_vectors @ np.asarray(query_vector, dtype=np.float32)))
        found: List[int] = []
        for h in order[: k * 4]:
            chunk = self._heading_chunk[int(h)]
            if chunk not in found:
                found.append(chunk)
                if len(found) == k:
                    break
        return found

    def search(self, query: str, dense_docs: List[Document], query_vector: List[float], k: int) -> List[Document]:
        """Union of BM25, dense and heading results.

        The union is not cut to k. Weighted RRF with a cut at k = 15 and weights
        0.4 / 0.6 let through almost nothing that only BM25 had found, so the
        cross-encoder now sees every candidate (up to 3k).
        """
        picked = [self.docs[i] for i in self.bm25(query, k)]
        for doc in dense_docs:
            i = self._by_key.get(self._key(doc))
            picked.append(self.docs[i] if i is not None else doc)
        picked += [self.docs[i] for i in self.headings(query_vector, k)]

        seen, union = set(), []
        for doc in picked:
            if doc.page_content not in seen:
                seen.add(doc.page_content)
                union.append(doc)
        return union


class HeadingVectorCache:
    """Keeps heading embeddings on disk so that only new headings are embedded."""

    def __init__(self, path: str, embed: Callable[[List[str]], List[List[float]]]):
        self._path = path
        self._embed = embed
        self._lock = threading.Lock()
        self._vectors: Dict[str, np.ndarray] = {}
        self._load()

    @staticmethod
    def _hash(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def _load(self) -> None:
        if not os.path.isfile(self._path):
            return
        try:
            with np.load(self._path) as data:
                self._vectors = dict(zip(data["keys"].tolist(), data["vectors"]))
        except Exception as e:
            logger.warning("Heading cache unreadable (%s); it will be rebuilt.", e)

    def _save(self) -> None:
        try:
            tmp = self._path + ".tmp.npz"
            np.savez(tmp, keys=np.array(list(self._vectors)), vectors=np.stack(list(self._vectors.values())))
            os.replace(tmp, self._path)
        except Exception as e:
            logger.warning("Could not save heading cache: %s", e)

    def attach(self, index: ProvisionIndex) -> None:
        """Embed any missing headings, save them, and switch on heading search."""
        with self._lock:
            keys = [self._hash(t) for t in index.heading_texts]
            missing = {k: t for k, t in zip(keys, index.heading_texts) if k not in self._vectors}
            if missing:
                logger.info("Embedding %d section headings...", len(missing))
                items = sorted(missing.items(), key=lambda kt: len(kt[1]))
                for start in range(0, len(items), 256):
                    batch = items[start : start + 256]
                    vectors = np.asarray(self._embed([t for _, t in batch]), dtype=np.float32)
                    self._vectors.update({k: v for (k, _), v in zip(batch, vectors)})
            if missing or (self._vectors and not os.path.isfile(self._path)):
                self._save()
            if keys:
                index.set_heading_vectors(np.stack([self._vectors[k] for k in keys]))
            logger.info("Heading index ready (%d headings).", len(keys))
