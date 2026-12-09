"""
Semantic search over saved clipboard events
"""
import numpy as np

from agents.llm_processor import LLMProcessor
from models_extended import ClipboardEvent

# Holds the embedding model once it is loaded on the first search
embedder = LLMProcessor()


def semantic_search(query: str, limit: int = 20):
    """Rank saved clipboard events by cosine similarity to the query"""
    query_embedding = embedder.generate_embedding(query)
    if not query_embedding:
        return []

    events = ClipboardEvent.query.filter(
        ClipboardEvent.embedding.isnot(None)
    ).order_by(ClipboardEvent.timestamp.desc()).limit(1000).all()

    query_vector = np.array(query_embedding)
    results = []
    for event in events:
        vector = np.array(event.embedding)
        if vector.shape != query_vector.shape:
            continue
        similarity = np.dot(query_vector, vector) / (np.linalg.norm(query_vector) * np.linalg.norm(vector))
        results.append({'event': event.to_dict(), 'similarity': float(similarity)})

    results.sort(key=lambda result: result['similarity'], reverse=True)
    return results[:limit]
