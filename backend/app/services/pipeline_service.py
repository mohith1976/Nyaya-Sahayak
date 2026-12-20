import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from typing import Any, Dict, Optional

import chromadb
from app.services.rag_service import reload_rag_system

VECTOR_BASE = "/app/vector-store"
PDF_DOWNLOAD_DIR = os.path.join(VECTOR_BASE, "pdf-downloading")
PREPROCESS_DIR = os.path.join(VECTOR_BASE, "pdfs_preprocessing")
ACTS_PDF_DIR = os.path.join(PREPROCESS_DIR, "acts_pdf")
PROCESSED_JSON = os.path.join(PREPROCESS_DIR, "processed_documents_acts.json")
VECTOR_CREATE_DIR = os.path.join(VECTOR_BASE, "vector_store_creation")
TARGET_JSON = os.path.join(VECTOR_CREATE_DIR, "processed_documents_acts.json")
SRC_CHROMA_DIR = os.path.join(VECTOR_CREATE_DIR, "chroma_db")
APP_CHROMA_DIR = "/app/chroma_db"

_pipeline_lock = threading.Lock()
_state: Dict[str, Any] = {
    "status": "idle",       # idle | running | completed | failed
    "stage": "none",        # none | download | preprocess | index | upload
    "message": "Ready",
    "progress": 0,
    "started_at": None,
    "finished_at": None,
    "error": None,
    "logs": deque(maxlen=100),
}


def _append_log(line: str) -> None:
    clean = line.rstrip()
    if clean:
        _state["logs"].append(clean)


def _get_corpus_stats() -> Dict[str, int]:
    pdf_count = 0
    if os.path.isdir(ACTS_PDF_DIR):
        pdf_count = len([f for f in os.listdir(ACTS_PDF_DIR) if f.lower().endswith(".pdf")])

    processed_docs = 0
    if os.path.isfile(PROCESSED_JSON):
        try:
            with open(PROCESSED_JSON, "r", encoding="utf-8") as f:
                processed_docs = len(json.load(f))
        except Exception:
            pass

    indexed_chunks = 0
    if os.path.isdir(APP_CHROMA_DIR):
        try:
            client = chromadb.PersistentClient(path=APP_CHROMA_DIR)
            col = client.get_collection("indian_law_acts")
            indexed_chunks = col.count()
        except Exception:
            pass

    return {
        "downloaded_pdfs": pdf_count,
        "processed_documents": processed_docs,
        "indexed_chunks": indexed_chunks,
    }


def get_pipeline_status() -> Dict[str, Any]:
    return {
        "status": _state["status"],
        "stage": _state["stage"],
        "message": _state["message"],
        "progress": _state["progress"],
        "started_at": _state["started_at"],
        "finished_at": _state["finished_at"],
        "error": _state["error"],
        "logs": list(_state["logs"]),
        "stats": _get_corpus_stats(),
    }


def _run_subprocess(cmd: list[str], cwd: str, stage: str) -> int:
    _append_log(f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        _append_log(line)
        # Parse progress hints from script output
        m_batch = re.search(r"Processing batch (\d+)/(\d+)", line)
        if m_batch:
            cur, tot = int(m_batch.group(1)), int(m_batch.group(2))
            _state["progress"] = min(95, int((cur / max(tot, 1)) * 100))
        elif "Successfully processed" in line or "Downloaded:" in line:
            if _state["progress"] < 90:
                _state["progress"] = min(90, _state["progress"] + 1)
    return proc.wait()


def _execute_in_background(stage: str, target_fn) -> bool:
    if not _pipeline_lock.acquire(blocking=False):
        return False

    def runner():
        try:
            _state["status"] = "running"
            _state["stage"] = stage
            _state["progress"] = 5
            _state["started_at"] = time.time()
            _state["finished_at"] = None
            _state["error"] = None
            _state["logs"].clear()
            target_fn()
            _state["status"] = "completed"
            _state["progress"] = 100
            _state["finished_at"] = time.time()
        except Exception as e:
            _state["status"] = "failed"
            _state["error"] = str(e)
            _state["message"] = f"Failed during {stage}: {e}"
            _state["finished_at"] = time.time()
            _append_log(f"ERROR: {e}")
        finally:
            _pipeline_lock.release()

    threading.Thread(target=runner, daemon=True).start()
    return True


def start_download(limit: int = 20, scope: str = "", query: str = "Act") -> bool:
    def task():
        _state["message"] = f"Downloading up to {limit or 'all'} Acts from indiacode.gov.in..."
        os.makedirs(ACTS_PDF_DIR, exist_ok=True)
        cmd = [
            "python", "-u", "download_acts.py",
            "--limit", str(limit),
            "--workers", "8",
            "--query", query,
            "--out-dir", ACTS_PDF_DIR,
        ]
        if scope:
            cmd.extend(["--scope", scope])
        rc = _run_subprocess(cmd, PDF_DOWNLOAD_DIR, "download")
        if rc != 0:
            raise RuntimeError(f"download_acts.py exited with code {rc}")
        _state["message"] = "Download completed successfully."

    return _execute_in_background("download", task)


def start_preprocess() -> bool:
    def task():
        _state["message"] = "Running PyMuPDF / Tesseract OCR & 12-stage text cleaning..."
        rc = _run_subprocess(["python", "-u", "pdf_processor.py"], PREPROCESS_DIR, "preprocess")
        if rc != 0:
            raise RuntimeError(f"pdf_processor.py exited with code {rc}")
        _state["message"] = "PDF preprocessing & cleaning completed."

    return _execute_in_background("preprocess", task)


def start_index() -> bool:
    def task():
        if not os.path.isfile(PROCESSED_JSON):
            raise RuntimeError("processed_documents_acts.json not found. Run Preprocessing first.")
        _state["message"] = "Copying processed JSON and indexing chunks into ChromaDB..."
        shutil.copy2(PROCESSED_JSON, TARGET_JSON)
        if os.path.isdir(SRC_CHROMA_DIR):
            shutil.rmtree(SRC_CHROMA_DIR)
        rc = _run_subprocess(["python", "-u", "vector_store_creator.py"], VECTOR_CREATE_DIR, "index")
        if rc != 0:
            raise RuntimeError(f"vector_store_creator.py exited with code {rc}")

        _state["message"] = "Syncing vector store and hot-reloading RAG engine..."
        _append_log("Copying chroma_db to /app/chroma_db and reloading RAG...")
        if os.path.isdir(APP_CHROMA_DIR):
            for entry in os.listdir(APP_CHROMA_DIR):
                p = os.path.join(APP_CHROMA_DIR, entry)
                if os.path.isdir(p):
                    shutil.rmtree(p)
                else:
                    os.remove(p)
        else:
            os.makedirs(APP_CHROMA_DIR, exist_ok=True)

        for entry in os.listdir(SRC_CHROMA_DIR):
            s = os.path.join(SRC_CHROMA_DIR, entry)
            d = os.path.join(APP_CHROMA_DIR, entry)
            if os.path.isdir(s):
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)

        reload_rag_system()
        _append_log("RAG engine hot-reloaded with updated ChromaDB & BM25 index.")
        _state["message"] = "ChromaDB indexing & RAG hot-reload completed."

    return _execute_in_background("index", task)


def save_uploaded_pdf(filename: str, content: bytes) -> str:
    os.makedirs(ACTS_PDF_DIR, exist_ok=True)
    safe_name = os.path.basename(filename).replace(" ", "_")
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Only .pdf files are supported.")
    dest = os.path.join(ACTS_PDF_DIR, safe_name)
    with open(dest, "wb") as f:
        f.write(content)
    return safe_name


def start_ingest_single_pdf(filename: str) -> bool:
    """Extract, clean, chunk, and incrementally append a single uploaded PDF into ChromaDB."""
    def task():
        import sys
        if PREPROCESS_DIR not in sys.path:
            sys.path.insert(0, PREPROCESS_DIR)
        if VECTOR_CREATE_DIR not in sys.path:
            sys.path.insert(0, VECTOR_CREATE_DIR)

        import pdf_processor
        import vector_store_creator
        from langchain_chroma import Chroma

        pdf_path = os.path.join(ACTS_PDF_DIR, filename)
        if not os.path.isfile(pdf_path):
            raise RuntimeError(f"Uploaded PDF not found: {filename}")

        _state["message"] = f"Extracting & cleaning {filename}..."
        _state["progress"] = 25
        _append_log(f"Extracting text/OCR from {filename}...")
        _, docs, err = pdf_processor.process_single_file((filename, pdf_path))
        if err or not docs:
            raise RuntimeError(err or f"No text extracted from {filename}")

        _state["message"] = f"Chunking & embedding {filename}..."
        _state["progress"] = 60
        splitter = vector_store_creator.JSONDocumentProcessor()
        raw_dicts = [{"page_content": d.page_content, "metadata": d.metadata} for d in docs]

        # Save to a temp single-file JSON so we reuse exact JSONDocumentProcessor chunking + metadata
        tmp_json = os.path.join(VECTOR_CREATE_DIR, "_single_upload.json")
        with open(tmp_json, "w", encoding="utf-8") as f:
            json.dump(raw_dicts, f, ensure_ascii=False)
        chunks = splitter.process_json_documents(tmp_json)
        if not chunks:
            raise RuntimeError(f"No EN/HI chunks generated for {filename} (detected language may not be EN/HI).")

        _append_log(f"Generated {len(chunks)} chunks for {filename}. Adding to ChromaDB...")
        manager = vector_store_creator.VectorStoreManager(APP_CHROMA_DIR)
        vs = Chroma(
            persist_directory=APP_CHROMA_DIR,
            embedding_function=manager.embeddings,
            collection_name="indian_law_acts",
        )
        vs.add_documents(chunks)
        _append_log(f"Stored {len(chunks)} chunks in ChromaDB.")

        # Update processed_documents_acts.json & progress
        if os.path.isfile(PROCESSED_JSON):
            with open(PROCESSED_JSON, "r", encoding="utf-8") as f:
                existing = json.load(f)
        else:
            existing = []
        existing.extend(raw_dicts)
        with open(PROCESSED_JSON, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False)

        _state["progress"] = 90
        _state["message"] = "Hot-reloading RAG & BM25 index..."
        reload_rag_system()
        _append_log(f"Done! {filename} ({len(chunks)} chunks) is now live in Nyaya Sahayak.")
        _state["message"] = f"Ingested {filename} ({len(chunks)} chunks) and reloaded RAG."

    return _execute_in_background("upload", task)
