# 📘 Nyaya Sahayak — Complete Project Documentation

## 1. Project Concept & Problem Statement

**Nyaya Sahayak** (*"Justice Assistant"*) is a production-grade Retrieval-Augmented Generation (RAG) legal research system designed for **Indian lawyers, law students, and citizens**.

### Why Build a Strict Legal RAG Instead of Using a Standard LLM?
1. **Zero Hallucination Requirement**: General-purpose LLMs often invent section numbers, cite repealed laws, or mix jurisdictions when answering legal questions. Nyaya Sahayak restricts generation **exclusively** to verified statutory excerpts retrieved from Indian legislation.
2. **Up-to-Date Indian Criminal & Statutory Codes**: India replaced the IPC (1860), CrPC (1973), and Indian Evidence Act (1872) with **Bharatiya Nyaya Sanhita (BNS), 2023**, **Bharatiya Nagarik Suraksha Sanhita (BNSS), 2023**, and **Bharatiya Sakshya Adhiniyam (BSA), 2023**. Nyaya Sahayak indexes the live active corpus directly from India Code (`indiacode.gov.in`).
3. **Traceable Citations**: Every legal claim is linked back to the exact **PDF filename** and **Chunk #** in ChromaDB so lawyers and students can verify the primary statutory text.

---

## 2. What Nyaya Sahayak Does

- **Intent-Aware Legal Routing (LangGraph)**: Distinguishes between greetings, non-legal/off-topic queries (strictly declined), vague queries (asks targeted clarification), and real legal questions/scenarios.
- **Casual-to-Statutory Query Translation**: Converts everyday language (e.g., *"someone stole my bike"*, *"cheque bounced"*) into formal Indian statutory search terms before retrieval.
- **Hybrid + Reranked Statutory Retrieval**: Combines lexical **BM25** (exact section/article numbers) and **Dense Vector Search** (semantic meaning), then re-scores with a **Cross-Encoder** to keep only the top-5 most relevant chunks.
- **Multi-User Conversational Workspace**: Full JWT authentication, MongoDB persistence for users/conversations/messages/sources, Redis caching & isolated per-session memory, and automatic LLM-generated conversation titles.

---

## 3. System Architecture & Tech Stack

```mermaid
flowchart TD
    U[User / React Frontend :3000] -->|JWT + SSE / REST| API[FastAPI Backend :8000]
    API --> LG[LangGraph Adaptive RAG]
    LG --> RC{Redis Cache :6380}
    RC -->|Hit| API
    RC -->|Miss| CL[Intent Classifier & Query Rewriter - Azure OpenAI gpt-5-mini]
    CL -->|greeting / vague / irrelevant| API
    CL -->|legal| HYB[Hybrid EnsembleRetriever RRF - Top 15]
    HYB --> BM25[BM25Retriever - rank_bm25]
    HYB --> VEC[Dense ChromaDB - all-MiniLM-L6-v2]
    HYB --> CE[CrossEncoder Reranker - ms-marco-MiniLM-L-6-v2 - Top 5]
    CE -->|No relevant chunks & retry < 1| RW[Query Rewriter] --> HYB
    CE -->|Top 5 chunks| GEN[Strict Grounded Generator - Azure OpenAI gpt-5-mini]
    GEN --> SAVE[Save to Redis Cache/Session & MongoDB :27019] --> API
```

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **LLM** | Azure OpenAI (`gpt-5-mini`, API `2024-10-21`) | Intent classification, query rewriting, title generation, grounded answer synthesis |
| **Orchestration** | LangGraph (`StateGraph`) + LangChain | Stateful Adaptive RAG workflow with conditional routing and retry loop |
| **Sparse Search** | `BM25Retriever` (`rank-bm25`) | Exact lexical matching for section numbers (`Section 138`, `Article 320`) and Act titles |
| **Dense Embeddings** | `sentence-transformers/all-MiniLM-L6-v2` (384-dim) | Semantic similarity search over English & Hindi legal text |
| **Reranker** | `CrossEncoder` (`cross-encoder/ms-marco-MiniLM-L-6-v2`) | Joint `[query, chunk]` precision scoring (top-15 → top-5) |
| **Vector Database** | ChromaDB (`indian_law_acts` collection) | Persistent HNSW + SQLite vector & metadata storage |
| **Cache & Session** | Redis 7 (`redis:7-alpine`) | 1h query cache, 24h per-conversation history, retry metrics |
| **Primary Database** | MongoDB 7.0 (`Motor` async driver) | Users, conversations, messages, and retrieved source documents |
| **Backend API** | FastAPI + Uvicorn + JWT (`python-jose`, `passlib[bcrypt]`) | Async REST & streaming endpoints with Swagger docs (`/docs`) |
| **Frontend UI** | React 18, TypeScript, Vite, Tailwind CSS, Shadcn/ui, Nginx | Responsive chat UI with Covered Topics banner & Markdown renderer |
| **Data Pipeline** | Python 3.10, PyMuPDF (`fitz`), Pytesseract (`eng+hin`), Poppler, `lingua` | Scraping, language detection, dual-path extraction, 12-stage cleaning |

---

## 4. Module-by-Module Implementation Details

### 4.1 Backend (`backend/app/`)
- **`main.py`**: Initializes FastAPI, configures CORS, registers routers, exposes `GET /` health check, and pre-warms `get_rag_system()` on startup.
- **`core/security.py` & `utils/`**: Password hashing (`bcrypt`) and JWT token creation/verification for protected routes.
- **`db/mongodb.py`**: Async Motor client connecting to `nyaya_sahayak` database in MongoDB.
- **`models/` & `schemas/`**: Pydantic validation and ODM models for `User`, `Conversation`, `Message`, and `Source`.
- **`routes/` & `controllers/`**:
  - `auth_routes.py` / `auth_controller.py`: `POST /auth/login`
  - `user_routes.py` / `user_controller.py`: `POST /users/register`, `GET /users/me`
  - `conversation_routes.py` / `conversation_controller.py`: CRUD for conversations
  - `message_routes.py` / `message_controller.py`: Fetch messages by conversation
  - `chat_routes.py` / `chat_controller.py`: `POST /chat/` and `POST /chat/stream` (passes `conversationId` + `chat_history` to `rag_service`, persists user/AI messages & sources, and triggers LLM title generation on the first message).
  - `pipeline_routes.py` / `services/pipeline_service.py`: `GET /pipeline/status`, `POST /pipeline/download`, `POST /pipeline/preprocess`, `POST /pipeline/index`, and `POST /pipeline/upload` (single-PDF upload + extraction + chunking + ChromaDB append + BM25 hot-reload).
- **`services/rag_service.py`**:
  - Thread-safe `threading.Lock()` singleton for `ConversationalRAGSystem` and `reload_rag_system()` (calls `refresh_indexes()` to refresh BM25 + flush Redis cache in seconds without reloading heavy models).
  - `ThreadPoolExecutor(max_workers=4)` for non-blocking RAG execution.
  - Token-level streaming (`re.findall(r'\S+[ \t]*|\n+', answer)`) preserving all Markdown newlines.
- **`services/retrieval_service.py`**:
  - Core **LangGraph + Hybrid Search + CrossEncoder + Redis** engine (`ConversationalRAGSystem`).
  - `generate_title()` creates concise 3–5 word legal session titles.

### 4.2 Frontend (`frontend/src/`)
- **`components/Chat.tsx`**:
  - Responsive **Covered Topics** pill banner (`Constitution of India`, `BNS 2023`, `BNSS 2023`, `BSA 2023`, `Central & State Acts`).
  - Custom `FormattedMessage` Markdown renderer for `###` headings, bullet lists, `**bold**`, `*italics*`, and inline `` `source` `` code pills.
  - Dynamic conversation header displaying the LLM-generated title and refreshing sidebar state after the first message.
- **`components/AppSidebar.tsx`**: Conversation history list, search, and `+ New Chat`.
- **`pages/Pipeline.tsx`**: Visual **Knowledge Base Pipeline** page (`/pipeline`, accessible from the sidebar) showing live corpus stats (`downloaded_pdfs`, `processed_documents`, `indexed_chunks`), controls for Download / Preprocess / Index, **Upload & Auto-Index PDF**, progress bar, and live streaming logs.
- **`components/Landing.tsx`, `Login.tsx`, `Register.tsx`, `Profile.tsx` & `pages/Help.tsx`, `Terms.tsx`**: Complete Nyaya Sahayak branded user flow.
- **`hooks/ConversationsContext.tsx` & `useAuth.tsx`**: Auth state, conversation CRUD, and SSE stream reader.

### 4.3 Vector Pipeline (`vector-store/`)
- **`Dockerfile` & `requirements.txt`**: Isolated Python 3.10 + `tesseract-ocr` + `tesseract-ocr-hin` + `poppler-utils` container image (`nyaya-sahayak-vector-builder`).
- **`pdf-downloading/download_acts.py`**: Queries `https://indiacode.gov.in/server/api/discover/search/objects` (DSpace 9.1), resolves `ORIGINAL` bundle bitstreams, and downloads PDFs in parallel with `--scope` and `--limit` options.
- **`pdfs_preprocessing/pdf_processor.py`**: Language detection (PyMuPDF-first with 150 DPI OCR fallback), full text extraction (PyMuPDF with 300 DPI Tesseract OCR fallback), 12-stage text cleaning, and JSON checkpointing (`processing_progress_acts.json`).
- **`vector_store_creation/vector_store_creator.py`**: Language filtering (`EN`, `HI`), `RecursiveCharacterTextSplitter` chunking, metadata enrichment, and batched ChromaDB indexing.

---

## 5. Data & Storage Explained

### 5.1 What Legal Data Is Stored in ChromaDB?
The vector database (`backend/chroma_db`, collection `indian_law_acts`) currently stores **42,687 chunks** across **1,340 unique Indian Legislative Acts** (`40,471` English chunks, `2,216` Hindi chunks), sourced from `indiacode.gov.in`:

- **Constitutional Law**: *The Constitution of India (2026 English edition)* (`englishconstitution.pdf` — 570 chunks).
- **Criminal Law (Current Codes)**:
  - *Bharatiya Nyaya Sanhita (BNS), 2023* (`a2023-45.pdf` — 263 chunks)
  - *Bharatiya Nagarik Suraksha Sanhita (BNSS), 2023* (`A2023-46.pdf` — 505 chunks)
  - *Bharatiya Sakshya Adhiniyam (BSA), 2023* (`a2023-47.pdf` — 112 chunks)
- **Corporate, Commercial, Tax, Banking & Citizen Laws** (examples):
  - *Companies Act, 2013* (`A2013-18.pdf` — 845 chunks)
  - *Central Goods and Services Tax (CGST) Act, 2017* (`A2017-12..pdf` — 304 chunks)
  - *Motor Vehicles Act, 1988* (`A1988-59.pdf` — 300 chunks)
  - *Consumer Protection Act, 2019* (`A2019-35.pdf` — 95 chunks)
  - *Information Technology Act, 2000* (`A2000-21.pdf` — 94 chunks)
  - *Negotiable Instruments Act, 1881* (`a1881-26.pdf` — 67 chunks, including Section 138)
  - Plus 1,330+ additional Central & State Acts (including 2025–2026 enactments).

### 5.2 What Is Stored in MongoDB & Redis?
- **MongoDB (`nyaya_sahayak` database)**:
  - `users`: Username, email, bcrypt-hashed password, timestamps.
  - `conversations`: `userId`, LLM-generated `title`, `createdAt`, `updatedAt`.
  - `messages`: `conversationId`, `sender` (`user` / `assistant`), `text`, `createdAt`.
  - `sources`: `messageId`, `filename`, `content`, and chunk metadata for auditability.
- **Redis (`nyaya-sahayak-redis`)**:
  - `ns:cache:<sha256>`: Cached RAG responses (`TTL = 3600s`).
  - `ns:session:<conversationId>`: Last 10 conversation turns (`TTL = 86400s`).
  - `ns:retries:<conversationId>`: Query rewrite counter per session (`TTL = 86400s`).

---

## 6. Chunking, Embeddings & Vector Storage Process

1. **Text Extraction & 12-Stage Sanitization (`pdf_processor.py`)**:
   - Detects `EN` vs `HI` via `lingua` on the middle 3 pages (PyMuPDF first, 150 DPI OCR fallback).
   - Extracts full text via PyMuPDF (falling back to 300 DPI Tesseract OCR for scanned PDFs).
   - Applies Unicode NFC normalization, strips `(cid:NN)` artifacts, repairs hyphenated line breaks, reconstructs sentences, filters gibberish tokens, injects `[SEC_N]` markers, and deduplicates OCR repetitions.
2. **Chunking (`vector_store_creator.py`)**:
   - Uses `RecursiveCharacterTextSplitter` with `chunk_size = 2000` characters, `chunk_overlap = 500` characters, and separators `["\n\n", "\n", ". ", " ", ""]`.
   - Enriches every chunk with metadata: `filename`, `source`, `act_name`, `language`, `chunk_id` (0-indexed), `total_chunks`, `chunk_size`, `content_length`, and `keywords`.
3. **Embeddings & Storage**:
   - Embeds each chunk into a **384-dimensional normalized vector** using `sentence-transformers/all-MiniLM-L6-v2` (CPU-optimized, cosine similarity).
   - Inserts into ChromaDB (`collection_name="indian_law_acts"`) in batches of `500` chunks and saves `chroma_db/metadata_summary.json`.

### 6.1 Modularity & Live Knowledge Base Pipeline (`/pipeline`)
- **UI-Driven Ingestion & Custom PDF Upload**: From the **Knowledge Base** page (`/pipeline`), users can trigger `download_acts.py`, `pdf_processor.py`, and `vector_store_creator.py` visually with live progress and streaming logs, or click **Upload & Auto-Index PDF** to upload any custom `.pdf`.
- **Single-PDF Fast Path**: `POST /pipeline/upload` extracts text (PyMuPDF or Tesseract OCR fallback), cleans, chunks (`2000/500`), embeds (`all-MiniLM-L6-v2`), appends directly to ChromaDB, and runs `refresh_indexes()` to hot-reload BM25 and flush Redis cache in seconds without restarting the backend.

---

## 7. Retrieval Pipeline & How Accuracy Is Increased

Standard naive RAG (embedding a raw user question and stuffing top-k vector results into an LLM) fails in legal domains due to:
1. **Exact statutory numbers** (`Section 138` vs `Section 139`, `Article 320` vs `Article 321`) being blurred by dense embeddings.
2. **Casual user phrasing** (*"friend stole my bike"*) not matching formal statutory wording (*"theft of movable property"*).
3. **Noisy chunks** diluting LLM attention and causing hallucinations.

**How Nyaya Sahayak solves all three:**
1. **Intent Classification & Legal Query Expansion (`classify_and_rewrite`)**:
   - Filters out greetings, vague queries (asks clarification), and off-topic queries before touching the vector store.
   - Translates casual legal scenarios into formal Indian statutory terminology using conversation history.
2. **Hybrid Search with Reciprocal Rank Fusion (`EnsembleRetriever`)**:
   - **`BM25Retriever` (`weight = 0.4`, `k = 15`)** ensures exact matches on section numbers, article numbers, and Act names.
   - **Dense ChromaDB (`weight = 0.6`, `k = 15`)** captures semantic intent.
   - RRF merges both ranked lists into **top-15** candidate chunks.
3. **Cross-Encoder Reranking (`CrossEncoder`)**:
   - `cross-encoder/ms-marco-MiniLM-L-6-v2` scores every `[query, chunk]` pair jointly in transformer attention layers (far higher precision than bi-encoder cosine similarity).
   - Keeps only the **top-5** chunks with sigmoid score `>= 0.08`.
4. **Automatic Retry Loop**:
   - If zero chunks pass the Cross-Encoder threshold, `rewrite_query` broadens the statutory keywords and retries retrieval once before returning a strict *"not found"* message.
5. **Strict Grounded Generation**:
   - `gpt-5-mini` is instructed to answer **exclusively** from the top-5 reranked chunks, cite `(<Act Name> — <Section/Article>)`, attach `(Source: <filename>, Chunk #<chunk_id>)`, and never fall back on pretraining memory.
