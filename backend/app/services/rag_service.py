from app.services.retrieval_service import ConversationalRAGSystem
import asyncio
from concurrent.futures import ThreadPoolExecutor
import re
import threading

# Singleton instance
_rag_system = None
_executor = None
_rag_lock = threading.Lock()

def get_rag_system():
    global _rag_system
    if _rag_system is None:
        with _rag_lock:
            if _rag_system is None:
                _rag_system = ConversationalRAGSystem()
    return _rag_system

def reload_rag_system():
    """Hot-reload BM25 + ChromaDB index and flush Redis cache without reloading models."""
    global _rag_system
    with _rag_lock:
        if _rag_system is None:
            _rag_system = ConversationalRAGSystem()
        else:
            if _rag_system.redis_client is not None:
                try:
                    _rag_system.redis_client.flushdb()
                except Exception:
                    pass
            _rag_system.refresh_indexes()
    return _rag_system

def get_executor():
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=4)
    return _executor

async def generate_title_async(first_message: str) -> str:
    """Async wrapper for LLM session title generation."""
    rag = get_rag_system()
    loop = asyncio.get_event_loop()
    executor = get_executor()
    return await loop.run_in_executor(executor, rag.generate_title, first_message)

def ask_sync(question: str, chat_history=None, conversation_id: str = "default"):
    rag = get_rag_system()
    return rag.ask(question, chat_history=chat_history, conversation_id=conversation_id)

async def ask_async(question: str, chat_history=None, conversation_id: str = "default"):
    """Async wrapper for the synchronous ask method"""
    rag = get_rag_system()
    loop = asyncio.get_event_loop()
    executor = get_executor()
    
    # Run the synchronous method in a thread pool
    response = await loop.run_in_executor(executor, rag.ask, question, chat_history, conversation_id)
    return response

async def ask_stream(question: str, chat_history=None, conversation_id: str = "default"):
    """Non-blocking streaming response that runs RAG in background"""
    rag = get_rag_system()
    loop = asyncio.get_event_loop()
    executor = get_executor()
    
    # Start the RAG processing in a background thread
    future = loop.run_in_executor(executor, rag.ask, question, chat_history, conversation_id)
    
    # Poll for completion while yielding control
    while not future.done():
        await asyncio.sleep(0.1)  # Small delay to allow other tasks
    
    # Get the result
    try:
        response = await future
        answer = response["answer"]
        
        # Stream the actual answer preserving newlines and spacing
        tokens = re.findall(r'\S+[ \t]*|\n+', answer)
        for chunk in tokens:
            yield chunk
            await asyncio.sleep(0.015)  # Small delay between tokens
        
        # Send completion signal
        # yield f"data: {{'type': 'complete', 'sources': {len(response.get('source_documents', []))}}}\n\n"
        
    except Exception as e:
        yield f"data: {{'type': 'error', 'content': 'Error: {str(e)}'}}\n\n" 