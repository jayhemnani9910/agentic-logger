"""
API Routes and Endpoints
"""
from flask import Blueprint, request, jsonify
from extensions import db, utc_iso
from models import Event, AgentSession
from request_args import MAX_HOURS, error_status, few_words, json_object, query_number, text as text_value, texts, whole
from datetime import datetime, timedelta
from sqlalchemy import or_, text

api_bp = Blueprint('api', __name__)
health_bp = Blueprint('health', __name__)

@health_bp.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    try:
        db.session.execute(text('SELECT 1'))
        return jsonify({
            'status': 'healthy',
            'timestamp': datetime.utcnow().isoformat()
        }), 200
    except Exception as e:
        return jsonify({
            'status': 'unhealthy',
            'error': str(e)
        }), 503

# Event Endpoints
@api_bp.route('/events', methods=['POST'])
def create_event():
    """Create a new event"""
    try:
        data = json_object()
        event_type = text_value(data.get('event_type'))
        if not event_type:
            return jsonify({'error': 'event_type is required'}), 400

        event = Event(
            event_type=event_type,
            agent_id=data.get('agent_id'),
            task_id=data.get('task_id'),
            message=data.get('message'),
            data=data.get('data'),
            status=data.get('status', 'pending')
        )
        
        db.session.add(event)
        if event.agent_id:
            AgentSession.query.filter_by(agent_id=event.agent_id, status='active').update(
                {AgentSession.event_count: AgentSession.event_count + 1})
        db.session.commit()

        return jsonify(event.to_dict()), 201
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@api_bp.route('/events', methods=['GET'])
def list_events():
    """List events with filtering"""
    try:
        agent_id = request.args.get('agent_id')
        task_id = request.args.get('task_id')
        limit = query_number('limit', 100)
        offset = query_number('offset', 0)
        
        query = Event.query
        
        if agent_id:
            query = query.filter_by(agent_id=agent_id)
        if task_id:
            query = query.filter_by(task_id=task_id)
        
        total = query.count()
        events = query.order_by(Event.timestamp.desc()).limit(limit).offset(offset).all()
        
        return jsonify({
            'total': total,
            'limit': limit,
            'offset': offset,
            'events': [e.to_dict() for e in events]
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@api_bp.route('/events/<int:event_id>', methods=['GET'])
def get_event(event_id):
    """Get event by ID"""
    try:
        event = db.session.get(Event, event_id)
        if not event:
            return jsonify({'error': 'Event not found'}), 404
        return jsonify(event.to_dict()), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 400

# Agent Session Endpoints
@api_bp.route('/sessions', methods=['POST'])
def create_session():
    """Create agent session"""
    try:
        data = json_object()
        
        agent_id = text_value(data.get('agent_id'))
        if not agent_id:
            return jsonify({'error': 'agent_id is required'}), 400
        session = AgentSession.query.filter_by(agent_id=agent_id).first()
        
        if session:
            session.status = 'active'
            session.started_at = datetime.utcnow()
            session.ended_at = None
            session.event_count = 0
            session.info = data.get('info')
        else:
            session = AgentSession(agent_id=agent_id, info=data.get('info'))
            db.session.add(session)
        
        db.session.commit()
        
        return jsonify(session.to_dict()), 201
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

@api_bp.route('/sessions/<path:agent_id>', methods=['GET'])
def get_session(agent_id):
    """Get agent session"""
    try:
        session = AgentSession.query.filter_by(agent_id=agent_id).first()
        if not session:
            return jsonify({'error': 'Session not found'}), 404
        return jsonify(session.to_dict()), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@api_bp.route('/sessions/<path:agent_id>', methods=['PUT'])
def update_session(agent_id):
    """Update agent session"""
    try:
        data = json_object()
        session = AgentSession.query.filter_by(agent_id=agent_id).first()
        
        if not session:
            return jsonify({'error': 'Session not found'}), 404
        
        if 'status' in data:
            session.status = data['status']
        if 'info' in data:
            session.info = data['info']
        
        if data.get('status') in ('completed', 'failed'):
            session.ended_at = datetime.utcnow()
        elif data.get('status') == 'active':
            session.ended_at = None
        
        db.session.commit()
        return jsonify(session.to_dict()), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400

# Stats Endpoints
@api_bp.route('/stats/summary', methods=['GET'])
def get_stats():
    """Get statistics summary"""
    try:
        hours = query_number('hours', 24, high=MAX_HOURS)
        since = datetime.utcnow() - timedelta(hours=hours)
        
        total_events = Event.query.filter(Event.timestamp >= since).count()
        active_agents = AgentSession.query.filter_by(status='active').count()
        completed_tasks = Event.query.filter(
            Event.event_type == 'task_end',
            Event.status == 'completed',
            Event.timestamp >= since
        ).count()
        
        return jsonify({
            'total_events': total_events,
            'active_agents': active_agents,
            'completed_tasks': completed_tasks,
            'time_range_hours': hours
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 400

# Semantic Search Endpoints
@api_bp.route('/search/semantic', methods=['POST'])
def semantic_search():
    """Perform semantic search across copies, windows and commands"""
    try:
        from search import SEARCHED, EmbeddingUnavailable, semantic_search as search_events

        data = json_object()
        query = text_value(data.get('query'))
        limit = whole(data.get('limit'), 20)
        min_similarity = data.get('min_similarity', 0)
        if not isinstance(min_similarity, (int, float)):
            return jsonify({'error': 'min_similarity must be a number'}), 400

        if not query:
            return jsonify({'error': 'Query parameter required'}), 400

        try:
            results = search_events(query, limit, min_similarity, tuple(SEARCHED) if data.get('types') is None else texts(data['types']),
                                    whole(data.get('hours'), 0, high=MAX_HOURS))
        except EmbeddingUnavailable as e:
            return jsonify({'error': str(e)}), 503
        return jsonify({
            'query': query,
            'results': results,
            'count': len(results)
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), error_status(e)

@api_bp.route('/search/keywords', methods=['POST'])
def keyword_search():
    """Perform keyword-based search"""
    try:
        from models_extended import ClipboardEvent
        
        data = json_object()
        keywords = few_words(texts(data.get('keywords')))
        limit = whole(data.get('limit'), 50)
        
        if not keywords:
            return jsonify({'error': 'Keywords parameter required'}), 400
        
        def escape_like(s):
            return s.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_')

        conditions = [ClipboardEvent.raw_content.ilike(f'%{escape_like(keyword)}%') for keyword in keywords]
        
        results = db.session.query(ClipboardEvent).filter(
            or_(*conditions)
        ).order_by(ClipboardEvent.timestamp.desc()).limit(limit).all()
        
        return jsonify({
            'keywords': keywords,
            'results': [{
                'id': r.id,
                'content': r.raw_content[:200],
                'app': r.source_app,
                'timestamp': utc_iso(r.timestamp)
            } for r in results],
            'count': len(results)
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), error_status(e)