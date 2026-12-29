"""
Main Flask Application Factory
"""
import os
from flask import Flask, jsonify, request
from flask_cors import CORS

from extensions import db


def env_list(name: str, default: str) -> list:
    """Comma separated setting, so 'localhost, 127.0.0.1' works too"""
    items = [item.strip() for item in (os.getenv(name) or '').split(',') if item.strip()]
    # An empty list would switch the check off, so fall back to the default
    return items or [item.strip() for item in default.split(',')]


def create_app(config_name='production'):
    """Application factory"""
    app = Flask(__name__)
    
    # Configuration - use Config class
    from config import config as config_map
    cfg = config_map.get(config_name, config_map['default'])
    app.config.from_object(cfg)
    app.json.sort_keys = False  # type: ignore[attr-defined]
    # Refuse other Host names, so a web page cannot reach the API through DNS rebinding
    app.config['TRUSTED_HOSTS'] = env_list('TRUSTED_HOSTS', 'localhost,127.0.0.1')
    
    # Initialize extensions
    db.init_app(app)
    # A browser sends its address without the slash people copy along
    origins = [origin.rstrip('/') for origin in env_list('CORS_ORIGINS', 'http://localhost:3000,http://127.0.0.1:3000')]
    CORS(app, origins=origins)

    @app.before_request
    def refuse_changes_from_other_sites():
        # CORS only hides the answer from another page; a simple POST from it would still run
        origin = request.headers.get('Origin')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin and origin not in origins and '*' not in origins:
            return jsonify({'error': 'This page may not use the API, see CORS_ORIGINS'}), 403
    
    # Setup logging
    setup_logging(app)
    
    # Register blueprints
    from routes import api_bp, health_bp
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(health_bp)
    
    # Register extended routes for activity logging
    from routes_extended import register_extended_routes
    register_extended_routes(app)
    
    # Error handlers
    @app.errorhandler(404)
    def not_found(e):
        return jsonify({'error': 'Not found'}), 404
    
    @app.errorhandler(500)
    def server_error(e):
        app.logger.error(f'Server error: {str(e)}')
        return jsonify({'error': 'Internal server error'}), 500
    
    # Create tables
    with app.app_context():
        from models_extended import upgrade_schema
        db.create_all()
        upgrade_schema()

    return app

def setup_logging(app):
    """Configure logging"""
    if not app.debug:
        import logging.handlers
        os.makedirs('logs', exist_ok=True)
        
        file_handler = logging.handlers.RotatingFileHandler(
            'logs/agentic_logger.log',
            maxBytes=10485760,
            backupCount=10
        )
        file_handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'
        ))
        file_handler.setLevel(logging.INFO)
        app.logger.addHandler(file_handler)
        app.logger.setLevel(logging.INFO)
        app.logger.info('Application startup')

if __name__ == '__main__':
    app = create_app()
    app.run(host='127.0.0.1', port=8000, debug=False)
