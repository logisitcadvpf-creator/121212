"""
Configuración de Celery para el proyecto de parking.

Este módulo configura Celery para ejecutar tareas asíncronas y programadas
usando Redis como broker y backend de resultados.
"""

import os
from celery import Celery
from celery.schedules import crontab

# Configurar el módulo de settings de Django para Celery
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

# Crear instancia de Celery
app = Celery('parking')

# Cargar configuración desde Django settings con namespace 'CELERY'
app.config_from_object('django.conf:settings', namespace='CELERY')

# Autodescubrir tareas en todas las apps instaladas (busca tasks.py)
app.autodiscover_tasks()


@app.task(bind=True, ignore_result=True)
def debug_task(self):
    """Tarea de debug para verificar que Celery funciona correctamente."""
    print(f'Request: {self.request!r}')
