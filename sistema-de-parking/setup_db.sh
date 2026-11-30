#!/bin/bash
# Configuracion de base de datos para el proyecto Parking (Linux/Mac)
# Reinicia la BD (DROP/CREATE) y aplica migraciones sin tocar los archivos de migracion.

set -e  # Salir en caso de error

echo "=================================================="
echo "  Configuracion de Base de Datos - Parking System"
echo "=================================================="
echo ""

# Configuracion de PostgreSQL (usa defaults o variables de entorno)
DB_USER=${DB_USER:-postgres}
DB_PASSWORD=${DB_PASSWORD:-root}
DB_HOST=${DB_HOST:-localhost}
DB_PORT=${DB_PORT:-5432}

echo "Selecciona el ambiente a configurar:"
echo "1) Desarrollo (parking_dev)"
echo "2) Produccion (parking_prod)"
echo "3) Ambos (desarrollo y produccion)"
echo "4) Salir"
echo ""
read -p "Opcion [1-4]: " option

case "$option" in
    1)
        SETUP_ENV="dev"
        ;;
    2)
        SETUP_ENV="prod"
        ;;
    3)
        SETUP_ENV="both"
        ;;
    4)
        echo "Saliendo..."
        exit 0
        ;;
    *)
        echo "ERROR: Opcion invalida"
        exit 1
        ;;
esac

echo ""
echo "[1/6] Verificando PostgreSQL..."
if pg_isready -h "$DB_HOST" -p "$DB_PORT" > /dev/null 2>&1; then
    echo "OK: PostgreSQL esta corriendo en $DB_HOST:$DB_PORT"
else
    echo "ERROR: PostgreSQL no esta corriendo en $DB_HOST:$DB_PORT"
    echo "Por favor, inicia PostgreSQL primero"
    exit 1
fi
echo ""

echo "[2/6] Verificando archivo .env..."
if [ "$SETUP_ENV" = "dev" ]; then
    if [ ! -f ".env" ]; then
        echo "AVISO: No se encontro .env, copiando desde .env.development.example"
        if [ -f ".env.development.example" ]; then
            cp .env.development.example .env
            echo "OK: Archivo .env creado"
        else
            echo "ERROR: No se encontro .env.development.example"
            exit 1
        fi
    else
        echo "OK: Archivo .env encontrado"
    fi
fi

if [ "$SETUP_ENV" = "prod" ]; then
    if [ ! -f ".env" ]; then
        echo "AVISO: No se encontro .env, copiando desde .env.production.example"
        if [ -f ".env.production.example" ]; then
            cp .env.production.example .env
            echo "OK: Archivo .env creado"
            echo "IMPORTANTE: Edita el archivo .env y configura valores de produccion"
        else
            echo "ERROR: No se encontro .env.production.example"
            exit 1
        fi
    else
        echo "OK: Archivo .env encontrado"
    fi
fi

if [ "$SETUP_ENV" = "both" ]; then
    echo "INFO: Para 'ambos' ambientes, usa carpetas separadas y sus propios .env"
fi
echo ""

echo "[3/6] Verificando entorno virtual de Python..."
if [ -d ".venv" ]; then
    VENV_DIR=".venv"
elif [ -d "venv" ]; then
    VENV_DIR="venv"
elif [ -d "env" ]; then
    VENV_DIR="env"
else
    echo "AVISO: No se encontro entorno virtual. Creando .venv..."
    python3 -m venv .venv
    VENV_DIR=".venv"
    echo "OK: Entorno virtual creado"
fi
echo "OK: Entorno virtual encontrado: $VENV_DIR"
echo ""

echo "[4/6] Activando entorno virtual e instalando dependencias..."
source "$VENV_DIR/bin/activate"
if command -v uv &> /dev/null; then
    echo "INFO: Usando uv para instalar dependencias..."
    uv pip install -r requirements.txt > /dev/null 2>&1
else
    echo "INFO: Usando pip para instalar dependencias..."
    pip install -r requirements.txt > /dev/null 2>&1
fi
echo "OK: Dependencias instaladas"
echo ""

echo "[5/6] Reiniciando base(s) de datos (DROP + CREATE)..."
echo "ADVERTENCIA: Esto eliminara todas las bases seleccionadas y sus datos."
read -p "Escriba SI para continuar: " confirm
if [ "$confirm" != "SI" ]; then
    echo "Operacion cancelada."
    exit 0
fi
echo ""

export PGPASSWORD="$DB_PASSWORD"

reset_db() {
    local DBNAME=$1
    echo "Reiniciando base de datos '$DBNAME'..."

    if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -c "DROP DATABASE IF EXISTS $DBNAME;" > /dev/null 2>&1; then
        echo "ERROR: No se pudo eliminar la base $DBNAME"
        return 1
    fi

    if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -c "CREATE DATABASE $DBNAME;" > /dev/null 2>&1; then
        echo "ERROR: No se pudo crear la base $DBNAME"
        return 1
    fi

    echo "OK: Base de datos '$DBNAME' recreada"
    return 0
}

if [ "$SETUP_ENV" = "dev" ]; then
    reset_db parking_dev
fi

if [ "$SETUP_ENV" = "prod" ]; then
    reset_db parking_prod
fi

if [ "$SETUP_ENV" = "both" ]; then
    reset_db parking_dev
    reset_db parking_prod
fi
echo ""

echo "[6/8] Ejecutando migraciones (sin tocar archivos existentes)..."
if ! python manage.py migrate --noinput; then
    echo "ERROR: Error al ejecutar migraciones"
    exit 1
fi
echo "OK: Migraciones aplicadas"
echo ""

echo "[7/8] Configurando grupos y permisos del sistema..."
if ! python manage.py setup_permissions_and_groups; then
    echo "ERROR: Error al configurar permisos"
    exit 1
fi
echo "OK: Grupos y permisos configurados"
echo ""

echo "[8/8] Deseas cargar datos iniciales (seed)?"
echo "Esto creara usuarios de prueba, grupos, permisos y dispositivos OCR."
echo ""
read -p "Ejecutar seed? (SI/NO) [NO]: " run_seed
if [ "$run_seed" = "SI" ]; then
    echo ""
    echo "Ejecutando seed..."
    if ! python manage.py seed; then
        echo "ERROR: Error al ejecutar seed"
        exit 1
    fi
    echo "OK: Seed ejecutado exitosamente"
else
    echo "Seed omitido. Puedes ejecutarlo manualmente con: python manage.py seed"
fi
echo ""

echo "=================================================="
echo "  OK: Configuracion completada exitosamente"
echo "=================================================="
echo ""

if [ "$SETUP_ENV" = "dev" ]; then
    echo "Proximos pasos (Desarrollo):"
    echo "1. Iniciar listener de Redis: python manage.py listen_ocr_redis"
    echo "2. Iniciar servidor: python manage.py runserver"
    echo ""
    echo "Comandos adicionales:"
    echo "- Crear mas usuarios: python manage.py createsuperuser"
    echo "- Recargar seed: python manage.py seed"
    echo "- Ver seeders disponibles: python manage.py seed --list"
fi

if [ "$SETUP_ENV" = "prod" ]; then
    echo "Proximos pasos (Produccion):"
    echo "1. Editar .env con valores de produccion"
    echo "2. Generar SECRET_KEY: python generate_secret_key.py"
    echo "3. Crear superusuario: python manage.py createsuperuser"
    echo "4. Recolectar estaticos: python manage.py collectstatic"
    echo "5. Configurar Gunicorn para ejecutar en produccion"
fi

if [ "$SETUP_ENV" = "both" ]; then
    echo "Proximos pasos (Ambos ambientes):"
    echo "1. Crea dos carpetas separadas: parking_dev y parking_prod"
    echo "2. Copia el proyecto en cada carpeta"
    echo "3. Configura .env en cada carpeta"
    echo "4. Ejecuta este script en cada carpeta por separado"
fi

echo ""
echo "Bases de datos creadas:"
if [ "$SETUP_ENV" = "dev" ]; then
    echo "  - parking_dev (Desarrollo)"
fi
if [ "$SETUP_ENV" = "prod" ]; then
    echo "  - parking_prod (Produccion)"
fi
if [ "$SETUP_ENV" = "both" ]; then
    echo "  - parking_dev (Desarrollo)"
    echo "  - parking_prod (Produccion)"
fi

echo ""
echo "Presiona Enter para continuar..."
read
