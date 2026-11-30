"""
MODO SOMBRA del LPR: correr el OCR para COMPARAR, sin que nada lo escuche.

Se activa con la variable de entorno LPR_SOMBRA=1. Sirve para probar una versión
o una configuración nueva contra las cámaras reales de un cliente, desde otra PC,
sin riesgo de abrir barreras ni de mezclarse con el OCR de producción.

En modo sombra, y SOLO en modo sombra:
  1. Redis es siempre el de ESTA máquina (127.0.0.1). Si por cualquier motivo el
     destino no fuera local, el programa se niega a arrancar.
  2. Todos los canales y claves llevan el prefijo "sombra:" (por ejemplo
     "sombra:ocr:detections"). Ningún programa del sistema de parking escucha
     esos canales, así que aunque en esta PC hubiera un parking de prueba
     corriendo, tampoco reaccionaría.
  3. El envío por HTTP a la API queda bloqueado.
  4. Solo se abre el video de los equipos listados en LPR_SOMBRA_CAMARAS. Cualquier
     otra dirección (por ejemplo 192.168.1.x, que desde otra PC puede llevar a
     otro cliente) se rechaza.

Sin LPR_SOMBRA el comportamiento es exactamente el de siempre.
"""
import ipaddress
import os
import socket

ACTIVO = os.environ.get('LPR_SOMBRA', '').strip().lower() in ('1', 'true', 'si', 'sí', 'on', 'yes')
PREFIJO = 'sombra:' if ACTIVO else ''
HOST_LOCAL = '127.0.0.1'


def canal(nombre):
    """Nombre real del canal o clave de Redis (con prefijo en modo sombra)."""
    return PREFIJO + nombre


def es_local(host):
    """True solo si TODAS las direcciones a las que resuelve el host son de loopback."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    direcciones = {info[4][0] for info in infos}
    try:
        return bool(direcciones) and all(ipaddress.ip_address(d.split('%')[0]).is_loopback for d in direcciones)
    except ValueError:
        return False


def host_redis(host_pedido):
    """Host de Redis a usar. En modo sombra siempre es el local."""
    if not ACTIVO:
        return host_pedido
    return HOST_LOCAL


def verificar_cliente_redis(redis_client):
    """En modo sombra, corta el programa si el cliente Redis no apunta a esta máquina."""
    if not ACTIVO or redis_client is None:
        return
    destino = redis_client.connection_pool.connection_kwargs.get('host')
    if not es_local(destino):
        raise SystemExit(
            'MODO SOMBRA: el Redis configurado (%r) NO es de esta máquina. '
            'Se cancela el arranque para no publicar en un sistema real.' % (destino,))


def camaras_permitidas():
    """Equipos a los que el OCR en modo sombra puede pedirle video (LPR_SOMBRA_CAMARAS,
    separados por coma). Sin esa lista, en modo sombra no se abre NINGUNA cámara."""
    return {h.strip().lower() for h in os.environ.get('LPR_SOMBRA_CAMARAS', '').split(',') if h.strip()}


def verificar_camara(url):
    """En modo sombra, corta si la cámara no está en la lista permitida.

    Motivo: la misma numeración de red (192.168.1.x) existe en varios clientes y
    desde esta PC puede llevar a OTRO cliente. Solo se permite el equipo que se
    indicó a propósito (por ejemplo el reenvío de puertos de un servidor).
    """
    if not ACTIVO:
        return
    from urllib.parse import urlsplit
    host = (urlsplit(str(url)).hostname or '').lower()
    if not host or host not in camaras_permitidas():
        raise PermissionError(
            'MODO SOMBRA: la cámara apunta a %r, que no está en LPR_SOMBRA_CAMARAS. '
            'No se abre el video.' % (host or str(url)[:40],))


def publicar_clasificacion(redis_client, camara, clasificacion):
    """Solo en modo sombra: publica la APUESTA del clasificador de vehículos y su
    seguridad, llegue o no al umbral. Sirve para calcular después qué categoría
    habría salido con cualquier umbral (0,5 / 0,45 / 0,4...) sin repetir la prueba.
    Canal: "sombra:ocr:clasificacion". Fuera de modo sombra no hace nada."""
    if not ACTIVO or redis_client is None or not clasificacion:
        return
    try:
        import json
        import time
        redis_client.publish(canal('ocr:clasificacion'), json.dumps({
            'camera_name': camara, 't': time.time(), **clasificacion}))
    except Exception:
        pass


def api_bloqueada():
    """True si no se debe mandar nada por HTTP (siempre en modo sombra)."""
    return ACTIVO
