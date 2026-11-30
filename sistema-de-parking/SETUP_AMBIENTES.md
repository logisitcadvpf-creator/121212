# Configuración de Ambientes Dev/Prod

Guía para configurar Django en el mismo servidor con ambientes separados (desarrollo y producción).

---

## 🗂️ Estructura en el Servidor

```
/home/usuario/
├── parking_dev/          ← Ambiente de desarrollo
│   ├── .env             ← Configuración DEV
│   ├── apps/
│   ├── core/
│   ├── manage.py
│   └── db.sqlite3 (opcional para pruebas rápidas)
│
└── parking_prod/         ← Ambiente de producción
    ├── .env             ← Configuración PROD
    ├── apps/
    ├── core/
    └── manage.py
```

---

## 🚀 Setup Inicial

### 1. Crear las Bases de Datos en PostgreSQL

Conéctate a PostgreSQL:

```bash
psql -U postgres
```

Ejecuta:

```sql
-- Base de datos de desarrollo
CREATE DATABASE parking_dev
    WITH
    OWNER = postgres
    ENCODING = 'UTF8';

-- Base de datos de producción
CREATE DATABASE parking_prod
    WITH
    OWNER = postgres
    ENCODING = 'UTF8';

-- Salir
\q
```

### 2. Clonar el Proyecto en Ambos Directorios

#### Ambiente de Desarrollo:

```bash
cd /home/usuario
git clone [URL_DEL_REPO] parking_dev
cd parking_dev

# Copiar el archivo .env de ejemplo
cp .env.development.example .env

# Editar el .env con tus valores
nano .env
```

#### Ambiente de Producción:

```bash
cd /home/usuario
git clone [URL_DEL_REPO] parking_prod
cd parking_prod

# Copiar el archivo .env de ejemplo
cp .env.production.example .env

# Generar SECRET_KEY segura
python generate_secret_key.py

# Editar el .env con tus valores REALES
nano .env
# ⚠️ Pegar la SECRET_KEY generada
# ⚠️ Configurar passwords seguros
# ⚠️ Configurar el dominio real
```

### 3. Crear Entornos Virtuales Separados

#### Desarrollo:

```bash
cd /home/usuario/parking_dev
python -m venv venv
source venv/bin/activate  # En Windows: venv\Scripts\activate
pip install -r requirements.txt
```

#### Producción:

```bash
cd /home/usuario/parking_prod
python -m venv venv
source venv/bin/activate  # En Windows: venv\Scripts\activate
pip install -r requirements.txt
pip install gunicorn  # Para servidor de producción
```

### 4. Aplicar Migraciones

#### Desarrollo:

```bash
cd /home/usuario/parking_dev
source venv/bin/activate
python manage.py makemigrations
python manage.py migrate
python manage.py seed  # Cargar datos de prueba
python manage.py createsuperuser  # O usa el del seed
```

#### Producción:

```bash
cd /home/usuario/parking_prod
source venv/bin/activate
python manage.py migrate
python manage.py createsuperuser  # Crear admin MANUALMENTE
# NO ejecutar seed en producción
```

### 5. Recolectar Archivos Estáticos (Solo Producción)

```bash
cd /home/usuario/parking_prod
source venv/bin/activate
python manage.py collectstatic --noinput
```

---

## 🏃 Ejecutar los Ambientes

### Desarrollo (Puerto 8000)

```bash
cd /home/usuario/parking_dev
source venv/bin/activate

# Terminal 1: Django
python manage.py runserver 0.0.0.0:8000

# Terminal 2: Listener de Redis
python manage.py listen_ocr_redis
```

Accede en: `http://192.168.1.X:8000`

### Producción (Puerto 8001 o con Nginx/Apache)

**Opción A: Desarrollo rápido con runserver (NO recomendado para producción real)**

```bash
cd /home/usuario/parking_prod
source venv/bin/activate

# Terminal 1: Django
python manage.py runserver 0.0.0.0:8001

# Terminal 2: Listener de Redis
python manage.py listen_ocr_redis
```

**Opción B: Con Gunicorn (Recomendado para producción)**

```bash
cd /home/usuario/parking_prod
source venv/bin/activate

# Terminal 1: Gunicorn
gunicorn core.wsgi:application --bind 0.0.0.0:8001 --workers 3

# Terminal 2: Listener de Redis
python manage.py listen_ocr_redis
```

**Opción C: Con Systemd (Mejor para producción - siempre corriendo)**

Crear archivo `/etc/systemd/system/parking_prod.service`:

```ini
[Unit]
Description=Parking System Production
After=network.target

[Service]
User=usuario
Group=www-data
WorkingDirectory=/home/usuario/parking_prod
Environment="PATH=/home/usuario/parking_prod/venv/bin"
ExecStart=/home/usuario/parking_prod/venv/bin/gunicorn core.wsgi:application --bind 0.0.0.0:8001 --workers 3

[Install]
WantedBy=multi-user.target
```

Crear archivo `/etc/systemd/system/parking_redis_listener.service`:

```ini
[Unit]
Description=Parking Redis Listener
After=network.target

[Service]
User=usuario
WorkingDirectory=/home/usuario/parking_prod
Environment="PATH=/home/usuario/parking_prod/venv/bin"
ExecStart=/home/usuario/parking_prod/venv/bin/python manage.py listen_ocr_redis

[Install]
WantedBy=multi-user.target
```

Habilitar e iniciar:

```bash
sudo systemctl daemon-reload
sudo systemctl enable parking_prod
sudo systemctl enable parking_redis_listener
sudo systemctl start parking_prod
sudo systemctl start parking_redis_listener

# Ver logs
sudo systemctl status parking_prod
sudo journalctl -u parking_prod -f
```

---

## 🔄 Workflow de Desarrollo

### 1. Desarrollar en Dev

```bash
cd /home/usuario/parking_dev
source venv/bin/activate

# Hacer cambios
# Crear migraciones
python manage.py makemigrations

# Probar en dev
python manage.py migrate
python manage.py runserver
```

### 2. Probar Cambios

```bash
# Acceder a http://localhost:8000
# Verificar que todo funciona
```

### 3. Commit y Push

```bash
git add .
git commit -m "Descripción de cambios"
git push origin develop
```

### 4. Actualizar Producción

```bash
cd /home/usuario/parking_prod
source venv/bin/activate

# Pull de los cambios
git pull origin master

# Aplicar migraciones
python manage.py migrate

# Recolectar estáticos
python manage.py collectstatic --noinput

# Reiniciar servicios
sudo systemctl restart parking_prod
sudo systemctl restart parking_redis_listener
```

---

## 📊 Verificación de Ambientes

### Ver qué ambiente estás usando:

```bash
python manage.py shell
```

```python
from django.conf import settings

print(f"Environment: {settings.ENVIRONMENT}")
print(f"Debug: {settings.DEBUG}")
print(f"Database: {settings.DATABASES['default']['NAME']}")
print(f"Redis Channel: {settings.HARDWARE_REDIS_CHANNEL}")
```

Deberías ver:

**En Dev:**
```
Environment: development
Debug: True
Database: parking_dev
```

**En Prod:**
```
Environment: production
Debug: False
Database: parking_prod
```

---

## 🔐 Seguridad en Producción

### Checklist:

- [ ] `DEBUG=False` en producción
- [ ] `SECRET_KEY` única y segura (generada con `generate_secret_key.py`)
- [ ] `ALLOWED_HOSTS` configurado con el dominio real
- [ ] Passwords de BD fuertes y diferentes a desarrollo
- [ ] Redis con password si es accesible externamente
- [ ] No usar `python manage.py seed` en producción
- [ ] Usar HTTPS con certificado SSL
- [ ] Backups automáticos de `parking_prod`
- [ ] `.env` NO debe estar en Git (verificar `.gitignore`)

---

## 🗄️ Backups

### Desarrollo (opcional):

```bash
pg_dump -U postgres parking_dev > backup_dev_$(date +%Y%m%d).sql
```

### Producción (IMPORTANTE):

```bash
# Backup manual
pg_dump -U postgres parking_prod > backup_prod_$(date +%Y%m%d).sql

# Backup automático diario (crontab)
0 2 * * * pg_dump -U postgres parking_prod > /home/usuario/backups/parking_prod_$(date +\%Y\%m\%d).sql
```

---

## ❓ Troubleshooting

### Error: "ALLOWED_HOSTS"

**Causa:** Intentas acceder desde una IP no permitida.

**Solución:** Agrega la IP a `ALLOWED_HOSTS` en `.env`:
```
ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.100,tu-dominio.com
```

### Error: "Database does not exist"

**Causa:** La BD no fue creada en PostgreSQL.

**Solución:** Crear la BD:
```sql
CREATE DATABASE parking_dev;  -- o parking_prod
```

### Producción no actualiza cambios

**Causa:** No recolectaste archivos estáticos o no reiniciaste el servidor.

**Solución:**
```bash
python manage.py collectstatic --noinput
sudo systemctl restart parking_prod
```

### Listener no recibe mensajes

**Causa:** Redis DB diferente entre ambientes.

**Solución:** Verifica que ambos usen el mismo Redis DB para comunicación o separa los canales:
- Dev: `REDIS_DB=0`
- Prod: `REDIS_DB=1`

---

## 📝 Resumen

| Aspecto | Desarrollo | Producción |
|---------|-----------|-----------|
| **Directorio** | `/home/usuario/parking_dev` | `/home/usuario/parking_prod` |
| **DB** | `parking_dev` | `parking_prod` |
| **Debug** | `True` | `False` |
| **Puerto** | `8000` | `8001` (Gunicorn) |
| **Redis DB** | `0` | `1` |
| **Seed Data** | ✅ Sí | ❌ No |
| **Servidor** | `runserver` | `gunicorn` + systemd |
| **SSL** | No necesario | ✅ Sí (HTTPS) |

---

**Última actualización:** 2025-11-09
