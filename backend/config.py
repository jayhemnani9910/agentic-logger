"""
Configuration management
"""
import os
from urllib.parse import quote
from dotenv import load_dotenv

load_dotenv()

def database_url() -> str:
    """POSTGRES_URL, else the project's own database with POSTGRES_PASSWORD, which may hold characters like @"""
    password = quote(os.getenv('POSTGRES_PASSWORD') or 'postgres', safe='')
    host = os.getenv('POSTGRES_HOST', 'localhost')
    return os.getenv('POSTGRES_URL') or f'postgresql://postgres:{password}@{host}:5432/agentic_logger'


class Config:
    """Base configuration"""
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key')
    SQLALCHEMY_DATABASE_URI = database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'hide_parameters': True,  # An error message would quote the history
        'pool_pre_ping': True,  # Else the first request after a restart of the database fails
    }
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    WORKERS = int(os.getenv('WORKERS', 4))
    TIMEOUT = int(os.getenv('TIMEOUT', 120))

class DevelopmentConfig(Config):
    """Development configuration"""
    DEBUG = True
    TESTING = False

class ProductionConfig(Config):
    """Production configuration"""
    DEBUG = False
    TESTING = False

class TestingConfig(Config):
    """Testing configuration"""
    DEBUG = True
    TESTING = True
    # Tests add and delete rows, so never point this at a database you use
    SQLALCHEMY_DATABASE_URI = os.getenv('TEST_DATABASE_URL', 'sqlite:///:memory:')

config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'default': DevelopmentConfig
}
