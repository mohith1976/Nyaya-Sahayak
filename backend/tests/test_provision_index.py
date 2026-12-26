"""Run from backend/:  python -m pytest tests"""

import os
import sys

import numpy as np
from langchain_core.documents import Document

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.provision_index import HeadingVectorCache, ProvisionIndex, tokenize, with_header

BODY = " Where any cheque drawn by a person is returned by the bank unpaid, such person shall be deemed to have committed an offence." * 3


def doc(text, chunk_id, filename="a1881-26.pdf", language="EN"):
    return Document(page_content=text, metadata={"filename": filename, "chunk_id": chunk_id, "language": language})


def sample_index():
    return ProvisionIndex([
        # The splitter leaves the section number at the end of one chunk and ". Heading" in the next.
        doc("THE NEGOTIABLE INSTRUMENTS ACT, 1881 1. Short title.-This Act may be called so. 138", 0),
        doc(". Dishonour of cheque for insufficiency of funds.-" + BODY, 1),
        doc("142. Cognizance of offences.-" + BODY.replace("cheque", "complaint"), 2),
        doc("Unrelated text about fisheries.", 0, filename="other.pdf"),
    ])


def test_tokenize_ignores_case_and_punctuation():
    assert tokenize("Section 138.") == ["section", "138"]


def test_header_names_act_and_section():
    index = sample_index()
    assert with_header(index.docs[2]).startswith(
        "Negotiable Instruments Act, 1881 | Section 142. Cognizance of offences | "
    )
    assert with_header(index.docs[3]) == "Unrelated text about fisheries."


def test_section_split_across_chunks_is_found():
    assert "Dishonour of cheque for insufficiency of funds. Negotiable Instruments Act, 1881" in sample_index().heading_texts


def test_search_keeps_results_found_by_only_one_retriever():
    index = sample_index()
    vectors = np.eye(len(index.heading_texts), dtype=np.float32)
    index.set_heading_vectors(vectors)
    target = index.heading_texts.index("Cognizance of offences. Negotiable Instruments Act, 1881")
    dense_only = index.docs[3]
    found = index.search("dishonour of cheque", [dense_only], vectors[target], k=1)
    texts = [d.page_content for d in found]
    assert index.docs[1].page_content in texts  # BM25
    assert dense_only.page_content in texts  # dense
    assert index.docs[2].page_content in texts  # heading


def test_search_works_before_headings_are_ready():
    index = sample_index()
    assert not index.headings_ready
    assert index.search("dishonour of cheque", [], [0.0], k=5)


def test_cache_embeds_each_heading_once(tmp_path):
    calls = []

    def embed(texts):
        calls.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    path = str(tmp_path / "heading_index.npz")
    HeadingVectorCache(path, embed).attach(sample_index())
    first = len(calls)
    second = sample_index()
    HeadingVectorCache(path, embed).attach(second)
    assert first == len(second.heading_texts) == len(calls)
    assert second.headings_ready
