# Indian Law Acts RAG Chatbot API

A FastAPI-based backend for a Retrieval-Augmented Generation (RAG) chatbot focused on Indian Law Acts. The API uses ChromaDB, BM25, Azure OpenAI, LangChain and LangGraph to provide context-aware, conversational answers based on legal documents.

---

## Features

- **User Management**: Register, update, and delete users.
- **Authentication**: Secure JWT-based login.
- **Conversations**: Create, list, update, and delete chat conversations.
- **Messages**: Send, retrieve, and delete messages within conversations.
- **Chatbot**: Ask questions and receive contextually relevant answers using RAG.
- **Streaming**: Stream chatbot responses for real-time interaction.
- **Hybrid Search**: BM25, dense ChromaDB search and a section-heading index, reranked by a cross-encoder.
- **LLM Integration**: Azure OpenAI (`gpt-5-mini`) for sorting questions, rewriting queries and writing answers.

---

## Project Structure

```
.
├── app/
│   ├── main.py                # FastAPI entrypoint
│   ├── routes/                # API route definitions
│   ├── controllers/           # Endpoint logic
│   ├── services/              # Business logic (RAG, user, message, etc.)
│   ├── models/                # Data models
│   ├── schemas/               # Pydantic schemas
│   ├── db/                    # Database utilities
│   ├── core/                  # Security, config
│   └── utils/                 # Utility functions
├── tests/                     # Unit tests
├── chroma_db/                 # Chroma vector store (ignored by git)
├── requirements.txt           # Python dependencies
└── .gitignore
```

---

## Installation

1. **Clone the repository**
   ```bash
   git clone <repo-url>
   cd Nyaya-Sahayak/backend
   ```

2. **Create a virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   pip install langchain-chroma langchain-huggingface redis rank-bm25 langgraph
   ```

4. **Set up environment variables**

   Create a `.env` file:
   ```
   AZURE_OPENAI_ENDPOINT=https://your-resource.services.ai.azure.com
   AZURE_AI_API_KEY=your-azure-ai-api-key
   AZURE_AI_DEPLOYMENT=gpt-5-mini
   AZURE_OPENAI_API_VERSION=2024-10-21
   MONGODB_URI=mongodb://localhost:27017
   MONGODB_DB=nyaya_sahayak
   REDIS_URL=redis://localhost:6379/0
   JWT_SECRET_KEY=change-this
   ```

---

## Running the App

```bash
uvicorn app.main:app --reload
```

The API will be available at [http://localhost:8000](http://localhost:8000).

---

## API Overview

### Authentication

- `POST /auth/login` — Obtain JWT token

### Users

- `POST /users/register` — Register a new user
- `GET /users/{user_id}` — Get user details
- `PUT /users/{user_id}` — Update user
- `DELETE /users/{user_id}` — Delete user

### Conversations

- `POST /conversations/` — Create a conversation
- `GET /conversations/` — List user's conversations
- `GET /conversations/{conv_id}` — Get conversation details
- `PUT /conversations/{conv_id}` — Update conversation
- `DELETE /conversations/{conv_id}` — Delete conversation

### Messages

- `POST /messages/` — Send a message
- `GET /messages/by_conversation/{conv_id}` — List messages in a conversation
- `GET /messages/{msg_id}` — Get message details
- `DELETE /messages/{msg_id}` — Delete message

### Chatbot

- `POST /chat/` — Ask a question (returns answer)
- `POST /chat/stream` — Stream answer (real-time)

---

## Security

- Uses OAuth2 with JWT tokens for authentication.
- Most endpoints require a valid JWT token in the `Authorization: Bearer <token>` header.

---

## RAG System

- **Vector Store**: Uses ChromaDB (`chroma_db/` directory) for storing and retrieving document embeddings.
- **Workflow**: LangGraph sorts the question, rewrites it, retrieves, reranks, retries once if nothing passes, and answers.
- **LLM**: Azure OpenAI (via `langchain-openai`).
- **Embeddings**: Sentence Transformers (`all-MiniLM-L6-v2`).
- **Retrieval**: `app/services/provision_index.py` adds the Act title and section heading to each chunk and searches the headings. See [PROJECT_DOCUMENTATION.md](../PROJECT_DOCUMENTATION.md#7-retrieval-pipeline--how-accuracy-is-increased).

---

## Development

- Run the unit tests from `backend/` with `python -m pytest tests`.
- Linting, formatting, and type checking are recommended for contributions.
- The `.gitignore` is set up for Python, FastAPI, and common IDEs.

---

## License

[MIT](LICENSE) (or specify your license) 