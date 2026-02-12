"""
Celery configuration for the marketing project.

Usage:
    celery -A config worker --loglevel=info
    celery -A config worker --loglevel=info --concurrency=4
"""
import os

from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('marketing')

# Load config from Django settings, namespace='CELERY'
app.config_from_object('django.conf:settings', namespace='CELERY')

# Auto-discover tasks in all installed apps
app.autodiscover_tasks()
