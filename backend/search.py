"""
Semantic search over saved clipboard events
"""
import heapq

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

    # Score all events from id and embedding only, read in chunks, keeping just the best scores
    # so memory stays flat as history grows; then load the best ones in full
    query_vector = np.array(query_embedding)
    best: list = []
    rows = db.session.query(ClipboardEvent.id, ClipboardEvent.embedding).filter(
        ClipboardEvent.embedding.isnot(None)).execution_options(yield_per=1000)
    for event_id, embedding in rows:
        if not embedding:
            continue
        vector = np.array(embedding)
        norms = np.linalg.norm(query_vector) * np.linalg.norm(vector) if vector.shape == query_vector.shape else 0
        if not norms:
            continue
        similarity = float(np.dot(query_vector, vector) / norms)
        if similarity < min_similarity:
            continue
        if len(best) < limit:
            heapq.heappush(best, (similarity, event_id))
        else:
            heapq.heappushpop(best, (similarity, event_id))

    best.sort(reverse=True)
    events = {event.id: event for event in ClipboardEvent.query.filter(
        ClipboardEvent.id.in_([event_id for _, event_id in best]))}
    # An event deleted between the two queries is left out
    return [{'event': events[event_id].to_dict(), 'similarity': similarity}
            for similarity, event_id in best if event_id in events]
