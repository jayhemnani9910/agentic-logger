"""
Semantic search over saved copies, windows and commands
"""
import heapq
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import Float, func, literal_column, select, text, true

from agents.llm_processor import LLMProcessor
from extensions import db
from models_extended import ActivityEvent, ClipboardEvent, CommandEvent

# Holds the embedding model once it is loaded on the first search
embedder = LLMProcessor()

# Per kind of event: what a result is called, as in /api/search, and the text that is compared
SEARCHED = {
    'clipboard': ('clipboard', ClipboardEvent.raw_content),
    'activity': ('activity', ActivityEvent.window_title),
    'commands': ('command', CommandEvent.command),
}


class EmbeddingUnavailable(Exception):
    """The embedding model could not be loaded, so there is nothing to compare with"""


def _has_vector_columns() -> bool:
    return db.engine.dialect.name == 'postgresql' and db.session.execute(text(
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
        "AND column_name = 'embedding_vector'")).scalar() == len(SEARCHED)


def _best_in_database(model, wanted, query_embedding: list, limit: int) -> list:
    """The closest of the wanted events as (similarity, id), compared by pgvector"""
    query_vector = text('CAST(:query_vector AS vector)').bindparams(query_vector=str(query_embedding))
    distance = literal_column('embedding_vector').op('<=>', return_type=Float)(query_vector)
    rows = db.session.query(1 - distance, model.id).filter(
        literal_column('embedding_vector').isnot(None), wanted).order_by(distance).limit(limit)
    return [(similarity, event_id) for similarity, event_id in rows if not np.isnan(similarity)]


def _best_in_python(model, wanted, query_embedding: list, limit: int) -> list:
    """The closest of the wanted events as (similarity, id), read in chunks so memory stays flat as history grows"""
    query_vector = np.array(query_embedding)
    best: list = []
    rows = db.session.query(model.id, model.embedding).filter(
        model.embedding.isnot(None), wanted).execution_options(yield_per=1000)
    for event_id, embedding in rows:
        if not embedding:
            continue
        vector = np.array(embedding)
        norms = np.linalg.norm(query_vector) * np.linalg.norm(vector) if vector.shape == query_vector.shape else 0
        if not norms:
            continue
        similarity = float(np.dot(query_vector, vector) / norms)
        if len(best) < limit:
            heapq.heappush(best, (similarity, event_id))
        else:
            heapq.heappushpop(best, (similarity, event_id))
    return best


def semantic_search(query: str, limit: int = 20, min_similarity: float = 0.0, kinds=tuple(SEARCHED),
                    hours: int = 0):
    """Rank every saved event with an embedding by cosine similarity to the query, of the last hours if given"""
    query_embedding = embedder.generate_embedding(query)
    if not query_embedding:
        raise EmbeddingUnavailable('The search model is not available. It is downloaded on the first search, '
                                   'so check the internet connection and try again.')
    if limit < 1:
        return []

    find_best = _best_in_database if len(query_embedding) == 384 and _has_vector_columns() else _best_in_python
    since = datetime.utcnow() - timedelta(hours=hours)
    results = []
    for kind, (result_type, column) in SEARCHED.items():
        if kind not in kinds:
            continue
        model = column.class_
        wanted = true()
        if hours:
            wanted = model.timestamp >= since
            if kind != 'clipboard':
                # The embedding may sit on an older event with the same text
                wanted = column.in_(select(column).where(wanted))
        best = {event_id: similarity for similarity, event_id in find_best(model, wanted, query_embedding, limit)
                if similarity >= min_similarity}
        # An event deleted since is left out
        events = model.query.filter(model.id.in_(best)).all()
        similarities = {getattr(event, column.key): best[event.id] for event in events}
        if kind != 'clipboard':
            # One of the events with the same text has the embedding; show the latest of them
            # By time, not id: a shell may save its old commands to the history when it closes
            newest_first = func.row_number().over(
                partition_by=column, order_by=(model.timestamp.desc().nullslast(), model.id.desc())).label('place')
            ranked = db.session.query(model.id, newest_first).filter(column.in_(similarities)).subquery()
            events = model.query.join(ranked, ranked.c.id == model.id).filter(ranked.c.place == 1).all()
        results += [{'type': result_type, 'event': event.to_dict(), 'similarity': similarities[getattr(event, column.key)]}
                    for event in events]
        if kind == 'clipboard':
            # As long as in /api/search, so the MCP server can filter it before it shortens it
            for result, event in zip(results[-len(events):], events):
                result['event']['text'] = (event.raw_content or '')[:1000]
    results.sort(key=lambda result: result['similarity'], reverse=True)
    return results[:limit]
