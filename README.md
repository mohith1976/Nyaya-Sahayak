# 🏛️ Nyaya Sahayak — Production-Grade Legal RAG for Lawyers, Students & Citizens

**Nyaya Sahayak** is a production-grade Retrieval-Augmented Generation (RAG) legal research assistant built on **1,340+ Indian Legislative Acts and the Constitution of India** (`42,687` indexed chunks) from the **India Code (`indiacode.gov.in`)** repository.

> 📖 **Looking for deep technical details?** Read the full architecture, data breakdown, chunking, embeddings, and retrieval documentation in [**PROJECT_DOCUMENTATION.md**](PROJECT_DOCUMENTATION.md).

---

## ✨ Key Features & Architecture

- **LangGraph Adaptive RAG**: Stateful workflow (`check_cache` → `classify_and_rewrite` → `retrieve` → `grade_documents` → `rewrite_query` / `generate` / `not_found` → `save_cache`) that classifies intent (`greeting`, `vague`, `irrelevant`, `legal`), asks clarification for vague queries, strictly declines off-topic queries, and turns casual legal scenarios into statutory search terms.
- **Provision-Aware Hybrid Search**: Takes the top 15 results from each of three retrievers: **BM25** (`rank_bm25`, over chunks that carry their Act title and section heading), **dense ChromaDB** (`all-MiniLM-L6-v2`), and a **section-heading index**. Their full union goes to the reranker, with no fusion cut-off.
- **Cross-Encoder Reranker**: Re-scores every candidate with **`cross-encoder/ms-marco-MiniLM-L-6-v2`** and keeps the **top 5** above a 0.08 threshold.
- **Current-Law Query Rewriting**: Turns everyday language into short statutory search terms. The rewriter is told never to name the repealed IPC, CrPC or Indian Evidence Act, and a first question that already gives a section number is searched as typed.
- **Strict Grounding & Traceable Citations**: Powered by **Azure OpenAI (`gpt-5-mini`)**, answering exclusively from retrieved statutory context with exact Act/Section citations, inline **`filename` + `Chunk #`** tags, and a **Sources Retrieved** summary.
- **Redis Caching & Session Memory**: Caches responses (`1h` TTL), isolates per-conversation history (`24h` TTL), and tracks query rewrite retries.
- **Full-Stack Legal Workspace**: React + TypeScript + Tailwind/Shadcn UI with JWT authentication, Markdown rendering, **Covered Topics** banner, LLM auto-generated conversation titles, and a visual **Knowledge Base Pipeline (`/pipeline`)** page to download Acts, run OCR/chunking/indexing, or **Upload & Auto-Index custom PDFs** with live logs and BM25 hot-reload.

---

## 📚 Covered Legal Data (`42,687` Chunks / `1,340` Acts)
- **Constitution of India (2026)** (`570` chunks)
- **Bharatiya Nyaya Sanhita (BNS), 2023** (`263` chunks) & **BNSS, 2023** (`505` chunks) & **BSA, 2023** (`112` chunks)
- **Core Central & State Acts**: *Companies Act 2013*, *CGST Act 2017*, *Motor Vehicles Act 1988*, *Consumer Protection Act 2019*, *IT Act 2000*, *Negotiable Instruments Act 1881 (Section 138)*, and 1,330+ additional active Acts (English & Hindi).
- **Planned Extension**: Supreme Court of India Judgments dataset (`doc_type: "judgment"`).

---

## 🚀 Clone, Configure & Run in Minutes (Docker)

### Prerequisites
- **Git** & **Docker Desktop** (running)
- **Azure OpenAI** endpoint, API key, and deployment name (e.g., `gpt-5-mini`)

### 1. Clone & Set Up `.env`
```bash
git clone https://github.com/mohith1976/Nyaya-Sahayak.git
cd Nyaya-Sahayak
cp .env.example .env
```

Edit `.env` with your credentials:
```env
# MongoDB Configuration
MONGO_ROOT_USERNAME=admin
MONGO_ROOT_PASSWORD=your-secure-password
MONGO_DB=nyaya_sahayak

# JWT Configuration
JWT_SECRET_KEY=your-super-secret-jwt-key-change-this-in-production

# Azure OpenAI Configuration (Required for RAG)
AZURE_AI_PROJECT_ENDPOINT=https://your-resource.services.ai.azure.com/api/projects/your-project
AZURE_OPENAI_ENDPOINT=https://your-resource.services.ai.azure.com
AZURE_AI_API_KEY=your-azure-ai-api-key-here
AZURE_AI_DEPLOYMENT=gpt-5-mini
AZURE_OPENAI_API_VERSION=2024-10-21

# Redis & App Configuration
REDIS_URL=redis://redis:6379/0
ENVIRONMENT=production
VITE_API_BASE_URL=http://localhost:8000
```

### 2. Build the Vector Store (`chroma_db`) via Docker
*(All Python/Tesseract/Poppler dependencies are isolated inside `nyaya-sahayak-vector-builder`.)*

```powershell
# 2.1 Build vector pipeline image (one-time)
docker build -t nyaya-sahayak-vector-builder ./vector-store

# 2.2 Download Constitution + Central Acts (or use --limit 200 for a quick starter set)
docker run --rm -v "${PWD}\vector-store:/workspace/vector-store" -w /workspace/vector-store/pdf-downloading nyaya-sahayak-vector-builder python -u download_acts.py --scope d5475e8d-1998-4ac8-8694-82f941074bb7 --query "" --limit 0 --workers 10 --out-dir ../pdfs_preprocessing/acts_pdf
docker run --rm -v "${PWD}\vector-store:/workspace/vector-store" -w /workspace/vector-store/pdf-downloading nyaya-sahayak-vector-builder python -u download_acts.py --scope 69a0c1fb-7b22-4481-b16a-1dc59b5d02e6 --query "" --limit 0 --workers 10 --out-dir ../pdfs_preprocessing/acts_pdf

# 2.3 Extract & clean text (PyMuPDF + Tesseract OCR fallback, with checkpointing)
docker run --rm -v "${PWD}\vector-store:/workspace/vector-store" -w /workspace/vector-store/pdfs_preprocessing nyaya-sahayak-vector-builder python -u pdf_processor.py

# 2.4 Chunk (2000/500) & embed (all-MiniLM-L6-v2) into ChromaDB
Copy-Item .\vector-store\pdfs_preprocessing\processed_documents_acts.json .\vector-store\vector_store_creation\ -Force
docker run --rm -v "${PWD}\vector-store:/workspace/vector-store" -w /workspace/vector-store/vector_store_creation nyaya-sahayak-vector-builder python -u vector_store_creator.py

# 2.5 Copy chroma_db to backend/
Copy-Item .\vector-store\vector_store_creation\chroma_db .\backend\chroma_db -Recurse -Force
```

### 3. Launch the Full Stack
```bash
docker compose up -d --build
```

On the first start, the backend embeds about 32,900 section headings in the background, which takes several minutes on a CPU. The app works meanwhile, using BM25 and dense search. The result is saved in `backend/chroma_db/heading_index.npz` and reused on later starts.

When you upgrade from an older version, clear cached answers with `docker compose exec redis redis-cli FLUSHALL`.

### 4. Access & Verify
- **Frontend UI**: http://localhost:3000
- **Knowledge Base Pipeline UI**: http://localhost:3000/pipeline *(run Download / Preprocess / Index or Upload & Auto-Index custom PDFs visually)*
- **Backend API & Swagger Docs**: http://localhost:8000 | http://localhost:8000/docs
- **MongoDB**: `localhost:27019`
- **Redis**: `localhost:6380`

```bash
docker compose ps
curl http://localhost:8000/
```

---

## 📁 Project Structure
```text
Nyaya-Sahayak/
├── backend/                     # FastAPI + LangGraph + Hybrid BM25/Dense + CrossEncoder + Redis
├── frontend/                    # React + TypeScript + Vite + Tailwind + Shadcn/ui
├── vector-store/                # Dockerized PDF downloader, OCR/cleaner & ChromaDB indexer
├── docker-compose.yml           # mongodb, redis, backend, frontend
├── .env.example                 # Environment variable template
├── PROJECT_DOCUMENTATION.md     # Full technical & architectural documentation
└── README.md                    # Quickstart & overview
```

---

## 📊 Evaluation

| Correct Act and section named (120 everyday questions) | Result |
| :--- | :--- |
| `gpt-5-mini` without retrieval | 32 (26.7%) |
| Baseline pipeline (RRF 0.4/0.6, cut at 15) | 45 (37.5%) |
| Provision-aware pipeline, offline evaluation | 93 (77.5%) |
| Provision-aware pipeline, application code | 90 (75.0%) |

The questions and gold sections have not been reviewed by a lawyer. Details and known limits are in [Section 8 of the project documentation](PROJECT_DOCUMENTATION.md#8-evaluation).

```bash
cd backend && python -m pytest tests   # unit tests for the provision index
```

## 📄 License & Acknowledgments
- **MIT License**
- Originally forked from [`pankil-soni/india-law-ai-rag`](https://github.com/pankil-soni/india-law-ai-rag) and extensively upgraded for **Nyaya Sahayak**.
- Legislative corpus sourced from **India Code (`indiacode.gov.in`)**.
