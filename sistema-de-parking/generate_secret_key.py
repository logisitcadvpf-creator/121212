"""
Script para generar una SECRET_KEY segura para Django
Ejecutar: python generate_secret_key.py
"""
from django.core.management.utils import get_random_secret_key

print("=" * 70)
print("SECRET_KEY generada para Django:")
print("=" * 70)
print()
print(get_random_secret_key())
print()
print("=" * 70)
print("Copia esta clave y pégala en tu archivo .env de producción")
print("=" * 70)
