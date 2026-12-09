"""
Semantic search over saved clipboard events
"""
import numpy as np

from agents.llm_processor import LLMProcessor
from extensions import db
from models_extended import ClipboardEvent

# Holds the embedding model once it is loaded on the first search
embedder = LLMProcessor()


def semantic_search(query: str, limit: int = 20, min_similarity: float = 0.0):
    """Rank every saved clipboard event with an embedding by cosine similarity to the query"""
    query_embedding = embedder.generate_embedding(query)
    if not query_embedding:
        return []

    # Score all events, loading only id and embedding, then load the best ones in full
    query_vector = np.array(query_embedding)
    scores = []
    for event_id, embedding in db.session.query(ClipboardEvent.id, ClipboardEvent.embedding).filter(
            ClipboardEvent.embedding.isnot(None)):
        vector = np.array(embedding)
        norms = np.linalg.norm(query_vector) * np.linalg.norm(vector) if vector.shape == query_vector.shape else 0
        if not norms:
            continue
        similarity = float(np.dot(query_vector, vector) / norms)
        if similarity >= min_similarity:
            scores.append((similarity, event_id))

    best = sorted(scores, reverse=True)[:limit]
    events = {event.id: event for event in ClipboardEvent.query.filter(
        ClipboardEvent.id.in_([event_id for _, event_id in best]))}
    # An event deleted between the two queries is left out
    return [{'event': events[event_id].to_dict(), 'similarity': similarity}
            for similarity, event_id in best if event_id in events]
