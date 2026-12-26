import hashlib
import json
import logging
import math
import os
import re
import threading
from typing import Any, Dict, List, Literal, Optional, TypedDict

import redis
from dotenv import load_dotenv
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_openai import AzureChatOpenAI
from langgraph.graph import END, StateGraph
from sentence_transformers import CrossEncoder

from app.services.provision_index import HeadingVectorCache, ProvisionIndex, with_header

load_dotenv()

logger = logging.getLogger(__name__)

RETRIEVER_K = 15  # candidates taken from each retriever
RERANK_TOP_N = 5
RERANK_THRESHOLD = 0.08

# "section 138", "Article 21A", "s. 303", "u/s 420"
SECTION_REFERENCE = re.compile(r"\b(?:sections?|articles?|sec\.?|s\.|u/s)\s*\d+", re.IGNORECASE)


class RAGState(TypedDict):
    """State passed through the Nyaya Sahayak LangGraph Adaptive RAG pipeline."""

    question: str
    conversation_id: str
    chat_history: List[Any]
    intent: Literal["greeting", "legal", "vague", "irrelevant"]
    standalone_query: str
    clarification_question: str
    documents: List[Any]
    graded_documents: List[Any]
    rewrite_count: int
    answer: str
    cache_hit: bool


class ConversationalRAGSystem:
    """Adaptive LangGraph + Redis Conversational RAG System for Indian Law."""

    def __init__(self, chroma_db_path: str = "./chroma_db", api_key: str = None):
        """Initialize embeddings, ChromaDB vector store, Azure OpenAI LLM, Redis, and LangGraph."""
        self.embeddings = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-MiniLM-L6-v2",
            model_kwargs={"device": "cpu"},
            encode_kwargs={"normalize_embeddings": True},
        )

        self.vector_store = Chroma(
            persist_directory=os.path.abspath(chroma_db_path),
            embedding_function=self.embeddings,
            collection_name="indian_law_acts",
        )
        self.heading_cache = HeadingVectorCache(
            os.path.join(os.path.abspath(chroma_db_path), "heading_index.npz"),
            self.embeddings.embed_documents,
        )
        self.provisions = self._init_provision_index()
        self.reranker = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2", max_length=512)

        self.llm = AzureChatOpenAI(
            azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", "https://projectfox.services.ai.azure.com"),
            api_key=api_key or os.getenv("AZURE_AI_API_KEY"),
            azure_deployment=os.getenv("AZURE_AI_DEPLOYMENT", "gpt-5-mini"),
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
        )

        self.redis_client = self._init_redis()
        self.chat_history: List[Any] = []
        self.graph = self._build_graph()

    def _load_all_chunks(self, batch_size: int = 5000) -> List[Document]:
        """Read every chunk in pages. One get() for the full collection exceeds
        SQLite's limit on variables per query once there are more than ~32,000 chunks."""
        docs: List[Document] = []
        while True:
            raw = self.vector_store.get(include=["documents", "metadatas"], limit=batch_size, offset=len(docs))
            texts = raw.get("documents") or []
            metas = raw.get("metadatas") or [{} for _ in texts]
            docs.extend(Document(page_content=t or "", metadata=dict(m or {})) for t, m in zip(texts, metas))
            if len(texts) < batch_size:
                return docs

    def _init_provision_index(self) -> Optional[ProvisionIndex]:
        """Build headed BM25 now; embed section headings in the background."""
        try:
            docs = self._load_all_chunks()
            if not docs:
                logger.warning("ChromaDB empty; using dense retrieval only.")
                return None
            index = ProvisionIndex(docs)
        except Exception as e:
            logger.error("Provision index init failed (%s); using dense retrieval only.", e)
            return None

        logger.info("Provision index: %d chunks, %d section headings.", len(index.docs), len(index.heading_texts))
        # The first run embeds every heading, which takes minutes on a CPU. Until it
        # finishes, search() works with BM25 and dense results only.
        threading.Thread(target=self._attach_headings, args=(index,), daemon=True).start()
        return index

    def _attach_headings(self, index: ProvisionIndex) -> None:
        try:
            self.heading_cache.attach(index)
        except Exception as e:
            logger.warning("Heading index unavailable: %s", e)

    def refresh_indexes(self) -> None:
        """Rebuild the provision index over ChromaDB without reloading heavy models."""
        self.provisions = self._init_provision_index()

    def _init_redis(self) -> Optional[redis.Redis]:
        """Initialize Redis client for response caching, session history, and retry tracking."""
        redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
        try:
            client = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=3)
            client.ping()
            logger.info("Connected to Redis at %s", redis_url)
            return client
        except Exception as e:
            logger.warning("Redis unavailable (%s); continuing without cache.", e)
            return None

    # ------------------------------------------------------------------
    # Redis Session, Cache & Retry Helpers
    # ------------------------------------------------------------------

    def _cache_key(self, question: str, chat_history: List[Any]) -> str:
        recent = "|".join(m.content[:120] for m in chat_history[-4:])
        raw = f"{question.strip().lower()}::{recent}"
        return f"ns:cache:{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"

    def _load_session_history(self, conversation_id: str, fallback_history: Optional[List[tuple]]) -> List[Any]:
        """Load conversation history from Redis, falling back to MongoDB history if cold."""
        if self.redis_client and conversation_id and conversation_id != "default":
            try:
                raw = self.redis_client.get(f"ns:session:{conversation_id}")
                if raw:
                    items = json.loads(raw)
                    return [
                        HumanMessage(content=m["content"]) if m["role"] == "user" else AIMessage(content=m["content"])
                        for m in items[-10:]
                    ]
            except Exception as e:
                logger.warning("Redis session read failed: %s", e)

        if fallback_history:
            msgs: List[Any] = []
            for sender, text in fallback_history[-10:]:
                if sender == "user":
                    msgs.append(HumanMessage(content=text))
                else:
                    msgs.append(AIMessage(content=text))
            return msgs

        return self.chat_history[-10:]

    def _save_session_turn(self, conversation_id: str, question: str, answer: str) -> None:
        if self.redis_client and conversation_id and conversation_id != "default":
            try:
                key = f"ns:session:{conversation_id}"
                raw = self.redis_client.get(key)
                items = json.loads(raw) if raw else []
                items.extend([
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ])
                self.redis_client.setex(key, 86400, json.dumps(items[-20:]))
            except Exception as e:
                logger.warning("Redis session write failed: %s", e)

    def _increment_retry_metric(self, conversation_id: str) -> None:
        if self.redis_client and conversation_id and conversation_id != "default":
            try:
                key = f"ns:retries:{conversation_id}"
                self.redis_client.incr(key)
                self.redis_client.expire(key, 86400)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # LangGraph Nodes
    # ------------------------------------------------------------------

    def _check_cache_node(self, state: RAGState) -> Dict[str, Any]:
        if not self.redis_client:
            return {"cache_hit": False}
        try:
            cached = self.redis_client.get(self._cache_key(state["question"], state["chat_history"]))
            if cached:
                data = json.loads(cached)
                logger.info("Redis cache HIT for query.")
                return {
                    "answer": data["answer"],
                    "intent": data.get("intent", "legal"),
                    "standalone_query": data.get("standalone_query", state["question"]),
                    "cache_hit": True,
                }
        except Exception as e:
            logger.warning("Redis cache read failed: %s", e)
        return {"cache_hit": False}

    def _classify_and_rewrite_node(self, state: RAGState) -> Dict[str, Any]:
        """Classify user intent (greeting / irrelevant / vague / legal) and expand legal search terms."""
        classifier_prompt = ChatPromptTemplate.from_messages([
            (
                "system",
                """You are the intent classifier and legal query rewriter for Nyaya Sahayak (an Indian Law RAG system).
Analyze the conversation history and the latest user message, then return ONLY valid JSON with keys:
- "intent": one of "greeting", "irrelevant", "vague", "legal"
- "standalone_query": string
- "clarification_question": string

Classification rules:
1. "greeting": Simple salutations like "hi", "hello", "good morning", "thanks".
2. "irrelevant": Non-legal topics (programming, reverse engineering, math, general trivia, recipes, etc.) OR unlawful requests (how to commit a crime, evade law).
3. "vague": Legal-sounding but too underspecified to search statutes (e.g., "help me with a case", "what section applies?", "tell me about law", "my friend did something wrong"). Provide a concise, helpful "clarification_question" asking what specific issue, offence, right, or Act they mean.
4. "legal": Any genuine Indian legal question, constitutional question, or real-life legal scenario (even in casual language, e.g., "someone stole my bike, what case can I file?" or "police refused my FIR").
   - For "legal", write "standalone_query" as a short search query of 8 to 25 words that the relevant section itself is likely to contain: the offence, right, duty or remedy in the words a statute would use (e.g., "someone stole my bike" -> "whoever dishonestly takes movable property out of the possession of any person without consent commits theft punishment").
   - Do not write a section or article number unless the user gave it.
   - Never name the Indian Penal Code (IPC), the Code of Criminal Procedure (CrPC) or the Indian Evidence Act. They were repealed on 1 July 2024 and are not in the index.
   - Do not add facts the user did not state. If the user names an Act, keep its name.
   - If the latest message is a follow-up referencing chat history, resolve pronouns/context into a self-contained legal query.""",
            ),
            MessagesPlaceholder("chat_history"),
            ("human", "{question}"),
        ])

        chain = classifier_prompt | self.llm
        raw = chain.invoke({
            "question": state["question"],
            "chat_history": state["chat_history"],
        }).content.strip()

        # Strip optional markdown code fences
        if raw.startswith("```"):
            raw = raw.strip("`").lstrip("json").strip()

        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {
                "intent": "legal",
                "standalone_query": state["question"],
                "clarification_question": "",
            }

        intent = parsed.get("intent", "legal")
        if intent not in ("greeting", "irrelevant", "vague", "legal"):
            intent = "legal"

        standalone_query = parsed.get("standalone_query") or state["question"]
        # A first message that already gives a section number is the best query as it is.
        # In a follow-up the number may depend on earlier turns, so the rewrite is kept.
        if not state["chat_history"] and SECTION_REFERENCE.search(state["question"]):
            standalone_query = state["question"]

        updates: Dict[str, Any] = {
            "intent": intent,
            "standalone_query": standalone_query,
            "clarification_question": parsed.get("clarification_question", ""),
        }

        if intent == "greeting":
            updates["answer"] = (
                "Hello! I am **Nyaya Sahayak**, your Indian Law research assistant. "
                "Ask me about Indian statutes, constitutional rights, or legal scenarios (e.g., Fundamental Rights under the Constitution, offences under the Bharatiya Nyaya Sanhita, or procedures under BNSS), and I will retrieve the relevant statutory provisions for you."
            )
        elif intent == "irrelevant":
            updates["answer"] = (
                "Nyaya Sahayak assists exclusively with lawful Indian legal research grounded in indexed Indian statutes. "
                "Your query appears to be outside the scope of Indian statutory law. Please ask a question related to Indian Acts, constitutional provisions, or legal scenarios."
            )
        elif intent == "vague":
            updates["answer"] = updates["clarification_question"] or (
                "Could you please clarify your legal question? Mention the specific issue, offence, right, or Act (e.g., theft, FIR procedure, Article 21, consumer dispute) so I can retrieve the exact statutory provisions."
            )

        return updates

    def _retrieve_node(self, state: RAGState) -> Dict[str, Any]:
        query = state.get("standalone_query") or state["question"]
        query_vector = self.embeddings.embed_query(query)
        docs = self.vector_store.similarity_search_by_vector(query_vector, k=RETRIEVER_K)
        if self.provisions is not None:
            docs = self.provisions.search(query, docs, query_vector, k=RETRIEVER_K)
        return {"documents": docs}

    def _grade_documents_node(self, state: RAGState) -> Dict[str, Any]:
        """Re-score every candidate with CrossEncoder and keep the top 5 above threshold."""
        docs = state.get("documents", [])
        if not docs:
            return {"graded_documents": []}

        query = state.get("standalone_query") or state["question"]
        pairs = [[query, with_header(doc)] for doc in docs]
        raw_scores = self.reranker.predict(pairs)

        scored = []
        for doc, raw_score in zip(docs, raw_scores):
            prob = 1.0 / (1.0 + math.exp(-float(raw_score)))
            scored.append((doc, prob))

        scored.sort(key=lambda x: x[1], reverse=True)
        top_5 = [doc for doc, score in scored[:RERANK_TOP_N] if score >= RERANK_THRESHOLD]
        logger.info(
            "CrossEncoder reranked %d candidates -> %d kept (top score=%.4f).",
            len(docs),
            len(top_5),
            scored[0][1] if scored else 0.0,
        )
        return {"graded_documents": top_5}

    def _rewrite_query_node(self, state: RAGState) -> Dict[str, Any]:
        """Broaden/rephrase the statutory search query when initial retrieval finds no relevant chunks."""
        self._increment_retry_metric(state["conversation_id"])
        rewrite_prompt = ChatPromptTemplate.from_messages([
            (
                "system",
                """The previous statutory search query did not retrieve relevant Indian law sections.
Rephrase and broaden the search query using formal Indian statutory keywords (e.g., legal terms like theft, cognizable offence, fundamental right, compensation, contract, etc.).
Never name the Indian Penal Code, the Code of Criminal Procedure or the Indian Evidence Act, which are repealed and not in the index. Do not guess section numbers.
Return ONLY the improved search query string.""",
            ),
            (
                "human",
                "Original Question: {question}\nPrevious Search Query: {standalone_query}",
            ),
        ])
        new_query = (rewrite_prompt | self.llm).invoke({
            "question": state["question"],
            "standalone_query": state["standalone_query"],
        }).content.strip()

        return {
            "standalone_query": new_query,
            "rewrite_count": state.get("rewrite_count", 0) + 1,
        }

    def _generate_node(self, state: RAGState) -> Dict[str, Any]:
        """Generate concise, strictly grounded legal response with Document Name + Chunk # citations."""
        docs = state["graded_documents"]
        context_blocks = []
        for d in docs:
            fname = d.metadata.get("filename", d.metadata.get("source", "Indian Statute"))
            chunk_id = d.metadata.get("chunk_id", "N/A")
            total_chunks = d.metadata.get("total_chunks", "?")
            context_blocks.append(f"[Document: {fname} | Chunk #{chunk_id}/{total_chunks}]\n{with_header(d)}")
        context_text = "\n\n---\n\n".join(context_blocks)

        qa_system_prompt = """You are Nyaya Sahayak, a production-grade AI legal research assistant for Indian lawyers, law students, and citizens.

CORE GROUNDING RULES:
1. Strict Context Adherence: Answer EXCLUSIVELY from the Retrieved Context below. Never use outside knowledge, pretraining memory, or assumptions.
2. Concise & Directly Relevant: Keep the answer focused, crisp, and easy to read. Include ONLY the provisions that directly answer the user's question—do NOT dump unrelated sections or procedural details unless asked.
3. Missing Information: If part of the question is missing from the Retrieved Context, state that in one brief sentence.
4. Traceable Citations: Every point MUST cite its exact Act/Section AND its `[Document | Chunk #]` tag so the user can verify the exact source.

REQUIRED RESPONSE FORMAT (clean Markdown):
### Answer
- **<Offence / Provision> (<Act Name, Year — Section/Article>)**: 1–2 concise sentences explaining the rule or punishment from the text. *(Source: `<filename>`, Chunk #<chunk_id>)*
- *(Include only directly relevant bullets, max 3–5 bullets.)*

### Sources Retrieved
- `<filename>` — Chunk #<chunk_id>

*Note: Based solely on retrieved Indian statutory excerpts for legal research; not formal legal advice.*

Retrieved Context:
{context}"""

        qa_prompt = ChatPromptTemplate.from_messages([
            ("system", qa_system_prompt),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])

        answer = (qa_prompt | self.llm).invoke({
            "context": context_text,
            "chat_history": state["chat_history"],
            "input": state["question"],
        }).content

        return {"answer": answer}

    def _not_found_node(self, state: RAGState) -> Dict[str, Any]:
        return {
            "answer": (
                "I could not find relevant provisions in the currently indexed Indian Law documents to answer this question. "
                "Please try rephrasing with a specific Act name, section, or legal topic."
            )
        }

    def _save_cache_node(self, state: RAGState) -> Dict[str, Any]:
        if self.redis_client and state.get("intent") in ("legal", "irrelevant") and state.get("answer"):
            try:
                payload = json.dumps({
                    "answer": state["answer"],
                    "intent": state["intent"],
                    "standalone_query": state.get("standalone_query", ""),
                })
                self.redis_client.setex(
                    self._cache_key(state["question"], state["chat_history"]),
                    3600,
                    payload,
                )
            except Exception as e:
                logger.warning("Redis cache write failed: %s", e)
        return {}

    # ------------------------------------------------------------------
    # Graph Construction & Routing
    # ------------------------------------------------------------------

    def _build_graph(self):
        workflow = StateGraph(RAGState)

        workflow.add_node("check_cache", self._check_cache_node)
        workflow.add_node("classify_and_rewrite", self._classify_and_rewrite_node)
        workflow.add_node("retrieve", self._retrieve_node)
        workflow.add_node("grade_documents", self._grade_documents_node)
        workflow.add_node("rewrite_query", self._rewrite_query_node)
        workflow.add_node("generate", self._generate_node)
        workflow.add_node("not_found", self._not_found_node)
        workflow.add_node("save_cache", self._save_cache_node)

        workflow.set_entry_point("check_cache")

        workflow.add_conditional_edges(
            "check_cache",
            lambda s: "hit" if s.get("cache_hit") else "miss",
            {"hit": END, "miss": "classify_and_rewrite"},
        )

        workflow.add_conditional_edges(
            "classify_and_rewrite",
            lambda s: "retrieve" if s["intent"] == "legal" else ("save_cache" if s["intent"] == "irrelevant" else END),
            {"retrieve": "retrieve", "save_cache": "save_cache", END: END},
        )

        workflow.add_edge("retrieve", "grade_documents")

        workflow.add_conditional_edges(
            "grade_documents",
            lambda s: (
                "generate"
                if s.get("graded_documents")
                else ("rewrite_query" if s.get("rewrite_count", 0) < 1 else "not_found")
            ),
            {"generate": "generate", "rewrite_query": "rewrite_query", "not_found": "not_found"},
        )

        workflow.add_edge("rewrite_query", "retrieve")
        workflow.add_edge("generate", "save_cache")
        workflow.add_edge("not_found", "save_cache")
        workflow.add_edge("save_cache", END)

        return workflow.compile()

    # ------------------------------------------------------------------
    # Public Interface
    # ------------------------------------------------------------------

    def ask(
        self,
        question: str,
        chat_history: Optional[List[tuple]] = None,
        conversation_id: str = "default",
    ) -> Dict[str, Any]:
        """Run the LangGraph Adaptive RAG pipeline for a user query."""
        try:
            history_msgs = self._load_session_history(conversation_id, chat_history)
            result = self.graph.invoke({
                "question": question,
                "conversation_id": conversation_id,
                "chat_history": history_msgs,
                "intent": "legal",
                "standalone_query": question,
                "clarification_question": "",
                "documents": [],
                "graded_documents": [],
                "rewrite_count": 0,
                "answer": "",
                "cache_hit": False,
            })

            answer = result["answer"]
            self._save_session_turn(conversation_id, question, answer)
            if conversation_id == "default":
                self.chat_history.extend([HumanMessage(content=question), AIMessage(content=answer)])

            return {
                "question": question,
                "answer": answer,
                "source_documents": result.get("graded_documents", []),
                "intent": result.get("intent"),
                "cache_hit": result.get("cache_hit", False),
                "rewrite_count": result.get("rewrite_count", 0),
                "chat_history_length": len(history_msgs) + 2,
            }
        except Exception as e:
            logger.exception("Error in Adaptive RAG pipeline")
            return {
                "question": question,
                "answer": f"Error processing question: {str(e)}",
                "source_documents": [],
                "chat_history_length": 0,
            }

    def generate_title(self, first_message: str) -> str:
        """Generate a concise 3-5 word legal session title from the user's first message."""
        try:
            prompt = ChatPromptTemplate.from_messages([
                (
                    "system",
                    "Generate a concise 3 to 5 word title summarizing this Indian legal chat query. "
                    "Return ONLY the plain title with no quotes, no punctuation at the end, and no markdown.",
                ),
                ("human", "{message}"),
            ])
            title = (prompt | self.llm).invoke({"message": first_message[:300]}).content.strip()
            title = title.strip('"\'').strip()
            if title:
                return title[:50]
        except Exception as e:
            logger.warning("Title generation failed: %s", e)
        clean = first_message.strip()
        return (clean[:45] + "...") if len(clean) > 45 else (clean or "Legal Consultation")

    def clear_history(self):
        self.chat_history = []

    def get_conversation_history(self) -> List[Dict[str, str]]:
        history = []
        for i in range(0, len(self.chat_history), 2):
            if i + 1 < len(self.chat_history):
                history.append({
                    "human": self.chat_history[i].content,
                    "ai": self.chat_history[i + 1].content,
                })
        return history
