import gzip
import itertools
import json
import logging
import mimetypes
import os
import random
import socket
import threading
from flask import Flask, Response, request, jsonify
from werkzeug.serving import WSGIRequestHandler


# Silenciamos la consola para no saturar
log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)


def get_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Intenta ver qué IP usa la compu para salir a internet (Red de tu casa)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
    except Exception:
        # Si falla porque no hay internet (Hotspot aislado de La Mesita)
        ip = '10.42.0.1'
    finally:
        s.close()
    return ip


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, 'templates')
STATIC_DIR = os.path.join(BASE_DIR, 'static')
PLAYERS_FILE = os.path.join(BASE_DIR, 'jugadores.json')
DIAG_FILE = os.path.join(BASE_DIR, 'diagnostico_club.txt')

# Catálogo base de habituales y apodos del club (se persiste y edita en jugadores.json)
HABITUALES_DEFAULT = {
    "JULIAN1": "El Sueco",
    "JULIAN2": "La Promesa",
    "ADRIAN": "Pañalete",
    "LEO": "Lein",
    "RAFA": "",
    "PABLO": "Pelicorti",
    "EMI": "Mameluco",
    "LUIGGI": "El Presi",
    "GABI": "El Profe",
    "SANTI": "El Bacha",
    "MIGUEL": "Latigus",
    "EDU": "",
    "FEDE": "",
}

app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR)
app.config['TEMPLATES_AUTO_RELOAD'] = False
# Caché de 24 h para fuentes locales, logo, manifest y qrious.min.js
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400

# Lock de hilos para que toques rápidos simultáneos bajo HTTP/1.1 Keep-Alive nunca corrompan el estado
estado_lock = threading.RLock()

# Cachés en RAM para evitar re-serializar JSON, re-comprimir HTML y leer /static/ desde disco
_cache_estado = {"clave": None, "raw": b"", "gzip": b""}
_cache_templates = {}
_cache_static = {}

_EXT_COMPRIMIBLES = ('.js', '.json', '.css', '.svg', '.txt')
_MIME_EXPLICITO = {
    '.woff2': 'font/woff2',
    '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.png': 'image/png',
    '.svg': 'image/svg+xml',
}


def _cargar_static_en_ram(rel_path):
    """Carga un archivo de static/ en RAM (con gzip precomputado si es texto) sin volver a leer disco."""
    rel_norm = rel_path.replace('\\', '/').lstrip('/')
    ruta_abs = os.path.normpath(os.path.join(STATIC_DIR, rel_norm))
    if os.path.commonpath([STATIC_DIR, ruta_abs]) != STATIC_DIR or not os.path.isfile(ruta_abs):
        return None

    entrada = _cache_static.get(rel_norm)
    if entrada is not None:
        return entrada

    with open(ruta_abs, 'rb') as f:
        raw = f.read()

    ext = os.path.splitext(ruta_abs)[1].lower()
    mime = _MIME_EXPLICITO.get(ext) or mimetypes.guess_type(ruta_abs)[0] or 'application/octet-stream'
    gz = gzip.compress(raw, compresslevel=6) if (ext in _EXT_COMPRIMIBLES and len(raw) >= 512) else None
    stat = os.stat(ruta_abs)
    etag = f'"st-{int(stat.st_mtime)}-{len(raw)}"'

    entrada = {'raw': raw, 'gzip': gz, 'mimetype': mime, 'etag': etag}
    _cache_static[rel_norm] = entrada
    return entrada


def precargar_estaticos_en_ram():
    """Precarga en RAM todos los archivos de static/ al iniciar el servidor."""
    if not os.path.isdir(STATIC_DIR):
        return
    for raiz, _, archivos in os.walk(STATIC_DIR):
        for nombre in archivos:
            ruta = os.path.join(raiz, nombre)
            rel = os.path.relpath(ruta, STATIC_DIR).replace('\\', '/')
            _cargar_static_en_ram(rel)


def _servir_static_en_ram(filename):
    entrada = _cargar_static_en_ram(filename)
    if entrada is None:
        return Response(b'Not Found', status=404, mimetype='text/plain')

    if_none_match = (request.headers.get('If-None-Match') or '').strip()
    cache_hdrs = {
        'ETag': entrada['etag'],
        'Cache-Control': 'public, max-age=86400',
    }
    if if_none_match == entrada['etag']:
        return Response(b'', status=304, headers=cache_hdrs)

    return _respuesta_bytes_comprimible(
        entrada['raw'],
        entrada['gzip'],
        mimetype=entrada['mimetype'],
        extra_headers=cache_hdrs,
    )


app.view_functions['static'] = _servir_static_en_ram
precargar_estaticos_en_ram()


class _BoundedStream:
    """Envuelve rfile limitando la lectura al Content-Length exacto del request actual."""

    def __init__(self, stream, limit):
        self._stream = stream
        self.remaining = max(0, int(limit))

    def read(self, size=-1):
        if self.remaining <= 0:
            return b""
        if size is None or size < 0 or size > self.remaining:
            size = self.remaining
        data = self._stream.read(size)
        self.remaining -= len(data)
        return data

    def readline(self, size=-1):
        if self.remaining <= 0:
            return b""
        if size is None or size < 0 or size > self.remaining:
            size = self.remaining
        data = self._stream.readline(size)
        self.remaining -= len(data)
        return data


class KeepAliveRequestHandler(WSGIRequestHandler):
    """HTTP/1.1 Keep-Alive real con TCP_NODELAY y timeout corto para liberar sockets dormidos."""
    protocol_version = "HTTP/1.1"
    timeout = 20
    disable_nagle_algorithm = True

    def log_error(self, format, *args):
        # Evita llenar la consola cuando un socket Keep-Alive ocioso vence por timeout normal
        if "timed out" in str(format):
            return
        super().log_error(format, *args)

    def run_wsgi(self):
        if self.headers.get("Expect", "").lower().strip() == "100-continue":
            self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")

        req_conn = (self.headers.get("Connection") or "").lower()
        req_te = (self.headers.get("Transfer-Encoding") or "").lower()
        raw_cl = self.headers.get("Content-Length")

        content_length = 0
        cl_valido = True
        if raw_cl is not None:
            try:
                content_length = int(raw_cl)
                if content_length < 0:
                    cl_valido = False
            except ValueError:
                cl_valido = False

        puede_keep_alive = (
            self.request_version >= "HTTP/1.1"
            and "close" not in req_conn
            and "chunked" not in req_te
            and cl_valido
        )

        self.environ = environ = self.make_environ()
        bounded = None
        if puede_keep_alive:
            bounded = _BoundedStream(self.rfile, content_length)
            environ["wsgi.input"] = bounded

        status_set = None
        headers_set = None
        status_sent = None
        headers_sent = None
        usar_keep_alive = False

        def write(data):
            nonlocal status_sent, headers_sent, usar_keep_alive
            if status_sent is None:
                status_sent = status_set
                headers_sent = headers_set
                try:
                    code_str, msg = status_sent.split(None, 1)
                except ValueError:
                    code_str, msg = status_sent, ""
                code = int(code_str)
                self.send_response(code, msg)

                header_keys = set()
                for key, value in headers_sent:
                    k_low = key.lower()
                    if k_low in ("connection", "keep-alive"):
                        continue
                    self.send_header(key, value)
                    header_keys.add(k_low)

                sin_cuerpo = (
                    environ["REQUEST_METHOD"] == "HEAD"
                    or (100 <= code < 200)
                    or code in (204, 304)
                )
                largo_definido = ("content-length" in header_keys) or sin_cuerpo

                if puede_keep_alive and largo_definido and (bounded is None or bounded.remaining <= 65536):
                    usar_keep_alive = True
                    self.send_header("Connection", "keep-alive")
                    self.send_header("Keep-Alive", f"timeout={self.timeout}")
                    self.close_connection = False
                else:
                    usar_keep_alive = False
                    self.send_header("Connection", "close")
                    self.close_connection = True

                self.end_headers()

            if data:
                self.wfile.write(data)
            self.wfile.flush()

        def start_response(status, headers, exc_info=None):
            nonlocal status_set, headers_set
            if exc_info:
                try:
                    if headers_sent:
                        raise exc_info[1].with_traceback(exc_info[2])
                finally:
                    exc_info = None
            status_set = status
            headers_set = headers
            return write

        application_iter = None
        try:
            application_iter = self.server.app(environ, start_response)
            for data in application_iter:
                write(data)
            if not headers_sent:
                write(b"")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True
        except Exception:
            self.close_connection = True
            raise
        finally:
            if application_iter is not None and hasattr(application_iter, "close"):
                application_iter.close()
            if usar_keep_alive and bounded is not None and bounded.remaining > 0:
                if bounded.remaining <= 65536:
                    try:
                        while bounded.remaining > 0:
                            chunk = bounded.read(min(bounded.remaining, 8192))
                            if not chunk:
                                self.close_connection = True
                                break
                    except Exception:
                        self.close_connection = True
                else:
                    self.close_connection = True


def _cliente_acepta_gzip():
    return 'gzip' in (request.headers.get('Accept-Encoding') or '').lower()


def _respuesta_bytes_comprimible(raw_bytes, gzip_bytes, mimetype, status=200, extra_headers=None):
    usar_gzip = gzip_bytes is not None and _cliente_acepta_gzip()
    body = gzip_bytes if usar_gzip else raw_bytes
    headers = {
        'Vary': 'Accept-Encoding',
        'Content-Length': str(len(body)),
    }
    if usar_gzip:
        headers['Content-Encoding'] = 'gzip'
    if extra_headers:
        headers.update(extra_headers)
    return Response(body, status=status, mimetype=mimetype, headers=headers)


def _servir_html_cacheado(nombre_archivo):
    ruta = os.path.join(TEMPLATES_DIR, nombre_archivo)
    mtime = os.path.getmtime(ruta)
    entrada = _cache_templates.get(nombre_archivo)
    if not entrada or entrada['mtime'] != mtime:
        with open(ruta, 'rb') as f:
            raw = f.read()
        gz = gzip.compress(raw, compresslevel=6)
        entrada = {'mtime': mtime, 'raw': raw, 'gzip': gz}
        _cache_templates[nombre_archivo] = entrada
    return _respuesta_bytes_comprimible(
        entrada['raw'],
        entrada['gzip'],
        mimetype='text/html; charset=utf-8',
        extra_headers={'Cache-Control': 'no-cache'},
    )


def _obtener_estado_serializado():
    """Devuelve (raw_json_bytes, gzip_json_bytes) cacheados por (session_id, version)."""
    with estado_lock:
        clave = (estado_global.get('session_id'), estado_global.get('version'))
        if _cache_estado['clave'] != clave:
            raw = json.dumps(estado_global, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            gz = gzip.compress(raw, compresslevel=6) if len(raw) >= 512 else None
            _cache_estado['clave'] = clave
            _cache_estado['raw'] = raw
            _cache_estado['gzip'] = gz
        return _cache_estado['raw'], _cache_estado['gzip']


def _respuesta_json_comprimible(payload, status=200, extra_headers=None):
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    gz = gzip.compress(raw, compresslevel=6) if (len(raw) >= 512 and _cliente_acepta_gzip()) else None
    return _respuesta_bytes_comprimible(
        raw,
        gz,
        mimetype='application/json; charset=utf-8',
        status=status,
        extra_headers=extra_headers,
    )


def _respuesta_ok_con_estado(**extras):
    """Responde OK adjuntando el estado completo en 1 solo viaje (evita un GET extra desde /admin)."""
    with estado_lock:
        payload = {"status": "ok", **extras, "estado": estado_global}
        return _respuesta_json_comprimible(payload, extra_headers={'Cache-Control': 'no-store'})


def normalizar_nombre(nombre):
    return str(nombre or '').strip().upper()[:12]


def normalizar_apodo(apodo):
    return str(apodo or '').strip()[:24]


def cargar_habituales(ruta=None):
    origen = ruta or PLAYERS_FILE
    if not os.path.exists(origen):
        return dict(HABITUALES_DEFAULT)

    try:
        with open(origen, 'r', encoding='utf-8') as f:
            datos = json.load(f)
        if not isinstance(datos, dict):
            return dict(HABITUALES_DEFAULT)

        limpios = {}
        for k, v in datos.items():
            nombre = normalizar_nombre(k)
            if nombre:
                limpios[nombre] = normalizar_apodo(v)
        return limpios
    except Exception as e:
        print(f"Error cargando habituales: {e}")
        return dict(HABITUALES_DEFAULT)


def guardar_habituales(habituales, ruta=None):
    if ruta is None and app.config.get('TESTING'):
        return

    destino = ruta or PLAYERS_FILE
    tmp_path = f"{destino}.tmp"
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(habituales, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, destino)
    except Exception as e:
        print(f"Error guardando habituales: {e}")


def crear_estado_inicial(habituales=None):
    hab = dict(HABITUALES_DEFAULT) if habituales is None else dict(habituales)
    return {
        "session_id": f"{random.getrandbits(32):08x}",
        "version": 1,
        "estado": "setup",
        "jugadores": [],
        "habituales": hab,
        "apodos": dict(hab),
        "max_mesas": 4,
        "max_sets": 2,
        "mostrar_tabla": False,
        "numero_vuelta": 1,
        "hay_resultados": False,
        "en_desempate": False,
        "desempate_info": None,
        "empate_podio": None,
        "aviso": None,
        "rachas": {},
        "mesa_destacada": None,
        "fixture": [],
        "ronda_actual_idx": 0,
        "ronda_actual": None,
        "proxima_ronda": None,
        "numero_ronda": 0,
        "posiciones": [],
        "ticker_msg": "BIENVENIDOS A LA MESITA /// MANTENER LA LIMPIEZA DEL SALÓN",
        "ip_local": get_ip()
    }


estado_global = crear_estado_inicial(cargar_habituales())
_aviso_seq = 0
_posiciones_base_desempate = []
_ultimo_desempate_info = None


def marcar_cambio():
    with estado_lock:
        estado_global['version'] = estado_global.get('version', 0) + 1
        _cache_estado['clave'] = None


def emitir_aviso(texto, tipo="info"):
    global _aviso_seq
    _aviso_seq += 1
    estado_global['aviso'] = {
        "id": _aviso_seq,
        "texto": str(texto),
        "tipo": tipo,
    }


def ronda_tiene_resultados(ronda):
    if not ronda:
        return False
    for p in ronda.get('partidos', []):
        if p.get('amistoso'):
            continue
        if p.get('res1') not in ("", None) or p.get('res2') not in ("", None) or p.get('ganador'):
            return True
    return False


def hay_resultados_cargados(fixture):
    return any(ronda_tiene_resultados(r) for r in (fixture or []))


def _seleccionar_partidos_ronda(partidos_pendientes, max_mesas, descansos, racha_descanso, partidos_restantes):
    """Elige hasta max_mesas partidos disjuntos maximizando mesas ocupadas,
    evitando descansos consecutivos y equilibrando el total de descansos."""
    if not partidos_pendientes or max_mesas <= 0:
        return []

    urgencia = {}
    for p1, p2 in partidos_pendientes:
        for j in (p1, p2):
            if j not in urgencia:
                urgencia[j] = (
                    racha_descanso.get(j, 0) * 10000.0
                    + descansos.get(j, 0) * 1000.0
                    + partidos_restantes.get(j, 0) * 10.0
                    + random.uniform(0.0, 1.0)
                )

    # Cada partido suma +100000 para priorizar llenar todas las mesas posibles antes que cualquier desempate
    candidatos = [
        (100000.0 + urgencia[p1] + urgencia[p2], idx, p1, p2)
        for idx, (p1, p2) in enumerate(partidos_pendientes)
    ]
    candidatos.sort(key=lambda x: x[0], reverse=True)

    # Acotamos el pool de búsqueda exacta para mantener tiempo < 1ms incluso en hardware Pentium
    pool = candidatos[:28]
    n_pool = len(pool)

    mejor_score = -1.0
    mejor_indices = []
    nodos_visitados = 0
    MAX_NODOS = 600

    # Precalculamos cota superior optimista de pesos por profundidad para poda rápida
    max_peso = pool[0][0] if pool else 0.0

    def buscar(pos, ocupados, elegidos, score_actual):
        nonlocal mejor_score, mejor_indices, nodos_visitados
        nodos_visitados += 1

        if score_actual > mejor_score:
            mejor_score = score_actual
            mejor_indices = list(elegidos)

        restantes_mesas = max_mesas - len(elegidos)
        if restantes_mesas == 0 or pos >= n_pool or nodos_visitados >= MAX_NODOS:
            return

        # Poda por cota superior
        if score_actual + restantes_mesas * max_peso <= mejor_score:
            return

        for i in range(pos, n_pool):
            peso, orig_idx, p1, p2 = pool[i]
            if p1 in ocupados or p2 in ocupados:
                continue

            # Cota ajustada desde la posición actual (pool está ordenado descendente)
            if score_actual + min(restantes_mesas, n_pool - i) * peso <= mejor_score:
                break

            ocupados.add(p1)
            ocupados.add(p2)
            elegidos.append(orig_idx)
            buscar(i + 1, ocupados, elegidos, score_actual + peso)
            elegidos.pop()
            ocupados.remove(p1)
            ocupados.remove(p2)

            if nodos_visitados >= MAX_NODOS:
                break

    buscar(0, set(), [], 0.0)
    return mejor_indices


def _empaquetar_una_vez(
    jugadores,
    partidos_pendientes,
    max_mesas=4,
    numero_inicial=1,
    mesas_usadas_init=None,
    descansos_init=None,
    racha_descanso_init=None,
):
    pendientes = list(partidos_pendientes)
    fixture_rondas = []

    mesas_usadas = {j: dict((mesas_usadas_init or {}).get(j, {})) for j in jugadores}
    descansos = {j: (descansos_init or {}).get(j, 0) for j in jugadores}
    racha_descanso = {j: (racha_descanso_init or {}).get(j, 0) for j in jugadores}

    partidos_restantes = {j: 0 for j in jugadores}
    for p1, p2 in pendientes:
        partidos_restantes[p1] = partidos_restantes.get(p1, 0) + 1
        partidos_restantes[p2] = partidos_restantes.get(p2, 0) + 1

    max_diff_descansos = 0
    rachas_consecutivas = 0

    while pendientes:
        indices_elegidos = _seleccionar_partidos_ronda(
            pendientes, max_mesas, descansos, racha_descanso, partidos_restantes
        )
        if not indices_elegidos:
            break

        elegidos_set = set(indices_elegidos)
        partidos_ronda = []
        jugadores_ocupados = set()
        sobrantes = []

        for idx, (p1, p2) in enumerate(pendientes):
            if idx in elegidos_set:
                partidos_ronda.append({"jugador1": p1, "jugador2": p2})
                jugadores_ocupados.add(p1)
                jugadores_ocupados.add(p2)
                partidos_restantes[p1] -= 1
                partidos_restantes[p2] -= 1
            else:
                sobrantes.append((p1, p2))

        # --- ROTACIÓN EQUITATIVA DE MESAS ---
        mesas_disponibles = list(range(1, len(partidos_ronda) + 1))
        permutaciones = list(itertools.permutations(mesas_disponibles))
        random.shuffle(permutaciones)

        mejor_asignacion = min(
            permutaciones,
            key=lambda asignacion: sum(
                mesas_usadas[p["jugador1"]].get(mesa, 0) + mesas_usadas[p["jugador2"]].get(mesa, 0)
                for p, mesa in zip(partidos_ronda, asignacion)
            )
        )

        for p, mesa in zip(partidos_ronda, mejor_asignacion):
            p["mesa"] = mesa
            mesas_usadas[p["jugador1"]][mesa] = mesas_usadas[p["jugador1"]].get(mesa, 0) + 1
            mesas_usadas[p["jugador2"]][mesa] = mesas_usadas[p["jugador2"]].get(mesa, 0) + 1

        partidos_ronda.sort(key=lambda p: p["mesa"])

        descansan_ronda = [j for j in jugadores if j not in jugadores_ocupados]
        for j in jugadores:
            if j in jugadores_ocupados:
                racha_descanso[j] = 0
            else:
                descansos[j] = descansos.get(j, 0) + 1
                racha_descanso[j] = racha_descanso.get(j, 0) + 1
                if racha_descanso[j] > 1:
                    rachas_consecutivas += (racha_descanso[j] - 1)

        if descansos:
            diff = max(descansos.values()) - min(descansos.values())
            if diff > max_diff_descansos:
                max_diff_descansos = diff

        fixture_rondas.append({
            "numero": numero_inicial + len(fixture_rondas),
            "partidos": partidos_ronda,
            "descansan": descansan_ronda
        })

        pendientes = sobrantes

    puntaje = (len(fixture_rondas), max_diff_descansos, rachas_consecutivas)
    return fixture_rondas, puntaje


def empaquetar_partidos_en_rondas(
    jugadores,
    partidos_pendientes,
    max_mesas=4,
    numero_inicial=1,
    mesas_usadas_init=None,
    descansos_init=None,
    racha_descanso_init=None,
    intentos=8,
):
    """Empaqueta una lista de cruces pendientes en rondas equilibrando descansos y rotación de mesas.
    Evalúa varios intentos livianos y elige el de menos rondas, menor desequilibrio y menos rachas."""
    if len(jugadores) < 2 or not partidos_pendientes:
        return []

    rondas_min_teoricas = (len(partidos_pendientes) + max_mesas - 1) // max_mesas
    mejor_rondas = None
    mejor_puntaje = None

    for _ in range(max(1, intentos)):
        rondas, puntaje = _empaquetar_una_vez(
            jugadores=jugadores,
            partidos_pendientes=partidos_pendientes,
            max_mesas=max_mesas,
            numero_inicial=numero_inicial,
            mesas_usadas_init=mesas_usadas_init,
            descansos_init=descansos_init,
            racha_descanso_init=racha_descanso_init,
        )
        if mejor_puntaje is None or puntaje < mejor_puntaje:
            mejor_rondas = rondas
            mejor_puntaje = puntaje

        # Salida anticipada si logramos el óptimo teórico en el primer intento
        if puntaje[0] <= rondas_min_teoricas and puntaje[1] <= 1 and puntaje[2] == 0:
            break

    return mejor_rondas


def generar_fixture_perfecto(jugadores, max_mesas=4):
    if len(jugadores) < 2:
        return []

    jugadores_rot = jugadores.copy()

    # Agregamos FANTASMA solo para balancear la matemática de los cruces iniciales
    if len(jugadores_rot) % 2 != 0:
        jugadores_rot.append("FANTASMA")

    n = len(jugadores_rot)
    partidos_totales = []

    # 1. Generamos todos los cruces únicos todos contra todos
    for _ in range(n - 1):
        for j in range(n // 2):
            p1 = jugadores_rot[j]
            p2 = jugadores_rot[n - 1 - j]

            if p1 != "FANTASMA" and p2 != "FANTASMA":
                if random.choice([True, False]):
                    partidos_totales.append((p1, p2))
                else:
                    partidos_totales.append((p2, p1))

        jugadores_rot.insert(1, jugadores_rot.pop())

    # 2. Empaquetamos los cruces con descansos equilibrados y rotación óptima de mesas
    return empaquetar_partidos_en_rondas(jugadores, partidos_totales, max_mesas=max_mesas)


def rellenar_mesas_libres_fixture(fixture, jugadores, max_mesas=4, desde_idx=0):
    """En modo libre, completa mesas vacías en rondas incompletas (desde desde_idx) con partidos
    amistosos entre los jugadores en banca, evitando repetir rivales seguidos y rotando mesas."""
    if not fixture or len(jugadores) < 4:
        return fixture

    objetivo = min(max_mesas, len(jugadores) // 2)
    if objetivo < 2:
        return fixture

    cruces_veces = {}
    mesas_usadas = {j: {} for j in jugadores}
    descansos = {j: 0 for j in jugadores}
    racha_descanso = {j: 0 for j in jugadores}
    cruces_ronda_anterior = set()

    for r_idx, ronda in enumerate(fixture):
        # Si estamos en una ronda editable y hay mesas libres con >=2 jugadores descansando, rellenamos
        if r_idx >= desde_idx:
            ocupados = {
                j for p in ronda['partidos'] for j in (p['jugador1'], p['jugador2'])
            }
            descansan_actual = [j for j in ronda.get('descansan', []) if j in jugadores and j not in ocupados]
            mesas_ocupadas = {p.get('mesa') for p in ronda['partidos'] if p.get('mesa')}

            while len(ronda['partidos']) < objetivo and len(descansan_actual) >= 2:
                # Elegimos el mejor par entre quienes iban a descansar
                mejor_par = None
                mejor_score = None
                for i in range(len(descansan_actual)):
                    for k in range(i + 1, len(descansan_actual)):
                        j1, j2 = descansan_actual[i], descansan_actual[k]
                        par_ord = tuple(sorted([j1, j2]))
                        score = (
                            1 if par_ord in cruces_ronda_anterior else 0,
                            cruces_veces.get(par_ord, 0),
                            -(racha_descanso.get(j1, 0) + racha_descanso.get(j2, 0)),
                            -(descansos.get(j1, 0) + descansos.get(j2, 0)),
                            random.random(),
                        )
                        if mejor_score is None or score < mejor_score:
                            mejor_score = score
                            mejor_par = (j1, j2)

                if not mejor_par:
                    break

                j1, j2 = mejor_par
                if random.choice([True, False]):
                    j1, j2 = j2, j1

                mesas_libres = [m for m in range(1, max_mesas + 1) if m not in mesas_ocupadas]
                if not mesas_libres:
                    break
                random.shuffle(mesas_libres)
                mejor_mesa = min(
                    mesas_libres,
                    key=lambda m: mesas_usadas.get(j1, {}).get(m, 0) + mesas_usadas.get(j2, {}).get(m, 0)
                )

                ronda['partidos'].append({
                    "jugador1": j1,
                    "jugador2": j2,
                    "mesa": mejor_mesa,
                    "amistoso": True,
                })
                mesas_ocupadas.add(mejor_mesa)
                descansan_actual = [j for j in descansan_actual if j not in (j1, j2)]

            ronda['partidos'].sort(key=lambda p: p.get('mesa', 0))
            ronda['descansan'] = descansan_actual

        # Actualizamos historial acumulado con todos los partidos de esta ronda
        ocupados_ronda = set()
        cruces_esta_ronda = set()
        for p in ronda['partidos']:
            j1, j2 = p['jugador1'], p['jugador2']
            par_ord = tuple(sorted([j1, j2]))
            cruces_veces[par_ord] = cruces_veces.get(par_ord, 0) + 1
            cruces_esta_ronda.add(par_ord)
            ocupados_ronda.add(j1)
            ocupados_ronda.add(j2)
            mesa = p.get('mesa')
            if mesa:
                if j1 in mesas_usadas:
                    mesas_usadas[j1][mesa] = mesas_usadas[j1].get(mesa, 0) + 1
                if j2 in mesas_usadas:
                    mesas_usadas[j2][mesa] = mesas_usadas[j2].get(mesa, 0) + 1

        descansaron_set = set(ronda.get('descansan') or [])
        for j in jugadores:
            if j in ocupados_ronda:
                racha_descanso[j] = 0
            elif j in descansaron_set:
                descansos[j] = descansos.get(j, 0) + 1
                racha_descanso[j] = racha_descanso.get(j, 0) + 1

        cruces_ronda_anterior = cruces_esta_ronda

    return fixture


def limpiar_amistosos_futuros():
    """Al activarse modo torneo (se cargan sets), retira partidos amistosos de rondas futuras."""
    fixture = estado_global.get('fixture') or []
    idx = estado_global.get('ronda_actual_idx', 0)
    jugadores = list(estado_global.get('jugadores') or [])

    for r_idx in range(idx + 1, len(fixture)):
        ronda = fixture[r_idx]
        oficiales = [p for p in ronda['partidos'] if not p.get('amistoso')]
        if len(oficiales) != len(ronda['partidos']):
            ronda['partidos'] = oficiales
            ocupados = {j for p in oficiales for j in (p['jugador1'], p['jugador2'])}
            ronda['descansan'] = [j for j in jugadores if j not in ocupados]

    actualizar_rondas_desde_fixture()


def reconstruir_desde_indice(indice_inicio):
    """Conserva las rondas anteriores a indice_inicio y re-empaqueta únicamente los cruces
    aún no disputados entre los jugadores activos, garantizando cero repeticiones."""
    fixture = estado_global.get('fixture') or []
    jugadores = list(estado_global.get('jugadores') or [])
    max_mesas = estado_global.get('max_mesas', 4)

    indice_inicio = max(0, min(indice_inicio, len(fixture)))
    rondas_conservadas = fixture[:indice_inicio]
    cruces_realizados = set()
    mesas_usadas = {j: {} for j in jugadores}
    descansos = {j: 0 for j in jugadores}
    racha_descanso = {j: 0 for j in jugadores}

    for ronda in rondas_conservadas:
        ocupados_ronda = set()
        for p in ronda['partidos']:
            j1, j2 = p['jugador1'], p['jugador2']
            if not p.get('amistoso'):
                cruces_realizados.add(tuple(sorted([j1, j2])))
            ocupados_ronda.add(j1)
            ocupados_ronda.add(j2)
            mesa = p.get('mesa')
            if j1 in mesas_usadas and mesa:
                mesas_usadas[j1][mesa] = mesas_usadas[j1].get(mesa, 0) + 1
            if j2 in mesas_usadas and mesa:
                mesas_usadas[j2][mesa] = mesas_usadas[j2].get(mesa, 0) + 1

        descansaron_set = set(ronda.get('descansan') or [])
        for j in jugadores:
            if j in ocupados_ronda:
                racha_descanso[j] = 0
            elif j in descansaron_set:
                descansos[j] += 1
                racha_descanso[j] += 1

    # Todos los cruces posibles entre los jugadores activos que TODAVÍA NO se jugaron
    partidos_pendientes = []
    for i in range(len(jugadores)):
        for k in range(i + 1, len(jugadores)):
            p1, p2 = jugadores[i], jugadores[k]
            if tuple(sorted([p1, p2])) not in cruces_realizados:
                if random.choice([True, False]):
                    partidos_pendientes.append((p1, p2))
                else:
                    partidos_pendientes.append((p2, p1))
    random.shuffle(partidos_pendientes)

    nuevas_futuras = empaquetar_partidos_en_rondas(
        jugadores=jugadores,
        partidos_pendientes=partidos_pendientes,
        max_mesas=max_mesas,
        numero_inicial=len(rondas_conservadas) + 1,
        mesas_usadas_init=mesas_usadas,
        descansos_init=descansos,
        racha_descanso_init=racha_descanso,
    )

    estado_global['fixture'] = rondas_conservadas + nuevas_futuras
    estado_global['hay_resultados'] = hay_resultados_cargados(estado_global['fixture'])
    if not estado_global['hay_resultados'] and not estado_global.get('en_desempate'):
        rellenar_mesas_libres_fixture(
            estado_global['fixture'],
            jugadores,
            max_mesas=max_mesas,
            desde_idx=len(rondas_conservadas),
        )
    if estado_global['fixture'] and estado_global['ronda_actual_idx'] >= len(estado_global['fixture']):
        estado_global['ronda_actual_idx'] = len(estado_global['fixture']) - 1
    actualizar_rondas_desde_fixture()


def reconstruir_rondas_futuras():
    """Recalcula solo las rondas futuras (ronda_actual_idx + 1 en adelante) para reflejar
    altas o bajas en vivo sin repetir ningún cruce ya disputado ni romper la ronda en curso."""
    fixture = estado_global.get('fixture') or []
    idx = estado_global.get('ronda_actual_idx', 0)
    jugadores = list(estado_global.get('jugadores') or [])

    if not fixture or idx >= len(fixture):
        return

    # Sincronizamos la banca de la ronda actual para que refleje los jugadores presentes
    ronda_actual = fixture[idx]
    jugando_ahora = set()
    for p in ronda_actual['partidos']:
        jugando_ahora.add(p['jugador1'])
        jugando_ahora.add(p['jugador2'])
    ronda_actual['descansan'] = [j for j in jugadores if j not in jugando_ahora]

    reconstruir_desde_indice(idx + 1)


def calcular_rachas(fixture, hasta_idx=None):
    """Calcula rachas activas de victorias oficiales consecutivas (>= 3) por jugador."""
    rachas = {}
    rondas = fixture if hasta_idx is None else (fixture or [])[:hasta_idx + 1]
    for ronda in rondas:
        for p in ronda.get('partidos', []):
            if p.get('amistoso'):
                continue
            ganador = p.get('ganador')
            if not ganador:
                continue
            j1, j2 = p.get('jugador1'), p.get('jugador2')
            perdedor = j2 if ganador == j1 else j1
            rachas[ganador] = rachas.get(ganador, 0) + 1
            rachas[perdedor] = 0
    return {j: r for j, r in rachas.items() if r >= 3}


def detectar_mesa_destacada(fixture, ronda_idx, en_desempate=False):
    """Detecta si en la ronda actual se enfrentan el 1º y el 2º de la tabla acumulada previa."""
    if en_desempate or not fixture or ronda_idx <= 0 or ronda_idx >= len(fixture):
        return None
    rondas_previas = fixture[:ronda_idx]
    if not hay_resultados_cargados(rondas_previas):
        return None
    pos_prev = calcular_posiciones(rondas_previas)
    if len(pos_prev) < 2:
        return None
    top1, top2 = pos_prev[0], pos_prev[1]
    if top1['stats']['victorias'] <= 0 or top2['stats']['victorias'] <= 0:
        return None
    par_punteros = {top1['jugador'], top2['jugador']}
    for p in fixture[ronda_idx].get('partidos', []):
        if p.get('amistoso'):
            continue
        if {p.get('jugador1'), p.get('jugador2')} == par_punteros:
            return p.get('mesa')
    return None


def actualizar_extras_epicos():
    fixture = estado_global.get('fixture') or []
    idx = estado_global.get('ronda_actual_idx', 0)
    en_des = bool(estado_global.get('en_desempate'))
    if estado_global.get('estado') == 'finalizado':
        estado_global['rachas'] = {} if en_des else calcular_rachas(fixture)
        estado_global['mesa_destacada'] = None
    elif estado_global.get('estado') == 'jugando':
        estado_global['rachas'] = {} if en_des else calcular_rachas(fixture, hasta_idx=idx)
        estado_global['mesa_destacada'] = detectar_mesa_destacada(fixture, idx, en_desempate=en_des)
    else:
        estado_global['rachas'] = {}
        estado_global['mesa_destacada'] = None


def actualizar_rondas_desde_fixture():
    idx = estado_global['ronda_actual_idx']
    fixture = estado_global['fixture']
    max_rondas = len(fixture)

    if max_rondas > 0 and 0 <= idx < max_rondas:
        estado_global['ronda_actual'] = fixture[idx]
        estado_global['numero_ronda'] = fixture[idx]['numero']
        estado_global['proxima_ronda'] = fixture[idx + 1] if (idx + 1) < max_rondas else None
    else:
        estado_global['ronda_actual'] = None
        estado_global['numero_ronda'] = 0
        estado_global['proxima_ronda'] = None
    actualizar_extras_epicos()


def iniciar_nueva_vuelta_interna(incrementar_vuelta=True):
    global _posiciones_base_desempate, _ultimo_desempate_info
    _posiciones_base_desempate = []
    _ultimo_desempate_info = None
    max_mesas = estado_global.get('max_mesas', 4)
    estado_global['fixture'] = generar_fixture_perfecto(estado_global['jugadores'], max_mesas=max_mesas)
    rellenar_mesas_libres_fixture(estado_global['fixture'], estado_global['jugadores'], max_mesas=max_mesas, desde_idx=0)
    estado_global['estado'] = 'jugando'
    estado_global['ronda_actual_idx'] = 0
    estado_global['posiciones'] = []
    estado_global['hay_resultados'] = False
    estado_global['mostrar_tabla'] = False
    estado_global['en_desempate'] = False
    estado_global['desempate_info'] = None
    estado_global['empate_podio'] = None
    estado_global['aviso'] = None
    if incrementar_vuelta:
        estado_global['numero_vuelta'] = estado_global.get('numero_vuelta', 1) + 1
    else:
        estado_global['numero_vuelta'] = 1
    actualizar_rondas_desde_fixture()


def _clave_empate(pos_item):
    stats = pos_item.get('stats') or {}
    return (
        stats.get('victorias', 0),
        stats.get('sets_favor', 0),
        stats.get('desempate_v', 0),
        stats.get('desempate_s', 0),
    )


def detectar_empate_podio(posiciones, hay_resultados=True):
    """Detecta el primer empate real en puestos de podio (1º, 2º o 3º) cuando hay resultados cargados."""
    if not hay_resultados or not posiciones or len(posiciones) < 2:
        return None

    limite = min(3, len(posiciones))
    idx = 0
    while idx < limite:
        clave = _clave_empate(posiciones[idx])
        fin = idx + 1
        while fin < len(posiciones) and _clave_empate(posiciones[fin]) == clave:
            fin += 1

        if (fin - idx) >= 2 and (clave[0] > 0 or clave[1] > 0):
            empatados = [posiciones[i]['jugador'] for i in range(idx, fin)]
            puesto = idx + 1
            if len(empatados) == 2:
                formato = "1 vs 1"
            elif len(empatados) == 3:
                formato = "Triangular"
            else:
                formato = f"Mini-torneo ({len(empatados)})"
            return {
                "puesto": puesto,
                "jugadores": empatados,
                "formato": formato,
            }
        idx = fin

    return None


def resolver_posiciones_con_desempate(posiciones_base, fixture_desempate, jugadores_desempate):
    """Reordena únicamente el grupo de jugadores que jugó el desempate según sus resultados."""
    desempate_set = set(jugadores_desempate)
    mini_tabla = {j: {'victorias': 0, 'sets_favor': 0} for j in jugadores_desempate}

    for item in calcular_posiciones(fixture_desempate):
        j = item['jugador']
        if j in mini_tabla:
            mini_tabla[j] = item['stats']

    resultado = [
        {"jugador": item["jugador"], "stats": dict(item["stats"])}
        for item in posiciones_base
    ]

    indices_grupo = [i for i, item in enumerate(resultado) if item['jugador'] in desempate_set]
    if not indices_grupo:
        return resultado

    grupo = [resultado[i] for i in indices_grupo]
    for item in grupo:
        extra = mini_tabla.get(item['jugador'], {'victorias': 0, 'sets_favor': 0})
        item['stats']['desempate_v'] = item['stats'].get('desempate_v', 0) + extra['victorias']
        item['stats']['desempate_s'] = item['stats'].get('desempate_s', 0) + extra['sets_favor']

    grupo.sort(key=_clave_empate, reverse=True)
    for pos_idx, item in zip(indices_grupo, grupo):
        resultado[pos_idx] = item

    return resultado


@app.route('/')
def index():
    return _servir_html_cacheado('pantalla.html')


@app.route('/admin')
def admin():
    return _servir_html_cacheado('admin.html')


@app.route('/api/diagnostico', methods=['GET'])
def descargar_diagnostico():
    if not os.path.isfile(DIAG_FILE):
        return jsonify({"error": "No existe diagnostico_club.txt todavía. Corré actualizar_club.sh en la notebook."}), 404
    with open(DIAG_FILE, 'rb') as f:
        raw = f.read()
    gz = gzip.compress(raw, compresslevel=6) if (len(raw) >= 512 and _cliente_acepta_gzip()) else None
    return _respuesta_bytes_comprimible(
        raw,
        gz,
        mimetype='text/plain; charset=utf-8',
        extra_headers={
            'Content-Disposition': 'attachment; filename="diagnostico_club.txt"',
            'Cache-Control': 'no-store',
        },
    )


@app.route('/api/estado', methods=['GET'])
def get_estado():
    with estado_lock:
        session_id = str(estado_global.get('session_id', ''))
        version_actual = str(estado_global.get('version', 1))
        token_actual = f"{session_id}-{version_actual}" if session_id else version_actual
        etag = f'"{token_actual}"'

        version_cliente = request.args.get('v')
        sesion_cliente = request.args.get('s')
        if_none_match = (request.headers.get('If-None-Match') or '').strip()

        coincide_query = (
            version_cliente == token_actual
            or (
                version_cliente == version_actual
                and (sesion_cliente is None or sesion_cliente == session_id)
            )
        )
        coincide_etag = (if_none_match == etag)

        if coincide_query or coincide_etag:
            return Response(b'', status=304, headers={'ETag': etag, 'Cache-Control': 'no-cache'})

        raw, gz = _obtener_estado_serializado()

    return _respuesta_bytes_comprimible(
        raw,
        gz,
        mimetype='application/json; charset=utf-8',
        extra_headers={'ETag': etag, 'Cache-Control': 'no-cache'},
    )


@app.route('/api/habituales/guardar', methods=['POST'])
def guardar_habitual():
    data = request.get_json(silent=True) or {}
    nombre = normalizar_nombre(data.get('jugador', ''))
    apodo = normalizar_apodo(data.get('apodo', ''))

    if not nombre:
        return jsonify({"error": "Nombre inválido"}), 400

    with estado_lock:
        estado_global['habituales'][nombre] = apodo
        estado_global['apodos'][nombre] = apodo
        guardar_habituales(estado_global['habituales'])
        marcar_cambio()
        return _respuesta_ok_con_estado(jugador=nombre, apodo=apodo)


@app.route('/api/habituales/eliminar', methods=['POST'])
def eliminar_habitual():
    data = request.get_json(silent=True) or {}
    nombre = normalizar_nombre(data.get('jugador', ''))

    with estado_lock:
        if nombre in estado_global['habituales']:
            del estado_global['habituales'][nombre]
            guardar_habituales(estado_global['habituales'])
            marcar_cambio()
        return _respuesta_ok_con_estado()


@app.route('/api/agregar_jugador', methods=['POST'])
def agregar_jugador():
    data = request.get_json(silent=True) or {}

    jugador = normalizar_nombre(data.get('jugador', ''))
    apodo_enviado = 'apodo' in data
    apodo = normalizar_apodo(data.get('apodo', '')) if apodo_enviado else None
    guardar_hab = bool(data.get('guardar_habitual', False))

    if not jugador:
        return _respuesta_ok_con_estado()

    with estado_lock:
        cambio = False
        if apodo_enviado and apodo:
            estado_global['apodos'][jugador] = apodo
            cambio = True
        elif jugador in estado_global['habituales'] and jugador not in estado_global['apodos']:
            estado_global['apodos'][jugador] = estado_global['habituales'][jugador]
            cambio = True

        if guardar_hab:
            estado_global['habituales'][jugador] = apodo if apodo_enviado else estado_global['apodos'].get(jugador, '')
            guardar_habituales(estado_global['habituales'])
            cambio = True

        if jugador not in estado_global['jugadores']:
            estado_global['jugadores'].append(jugador)
            # Si ya estamos jugando, sumamos sus cruces pendientes sin tocar las rondas ya jugadas
            if estado_global['estado'] == 'jugando' and not estado_global.get('en_desempate'):
                reconstruir_rondas_futuras()
                emitir_aviso(f"➕ {jugador} SE SUMÓ A LA JORNADA", tipo="success")
            cambio = True

        if cambio:
            marcar_cambio()

        return _respuesta_ok_con_estado()


@app.route('/api/quitar_jugador', methods=['POST'])
def quitar_jugador():
    data = request.get_json(silent=True) or {}
    jugador = normalizar_nombre(data.get('jugador', ''))

    with estado_lock:
        # Candado: solo permitimos borrar con este endpoint si estamos en el lobby (setup)
        if estado_global['estado'] != 'setup':
            return jsonify({"error": "No se puede quitar jugadores en pleno torneo"}), 403

        if jugador in estado_global['jugadores']:
            estado_global['jugadores'].remove(jugador)
            marcar_cambio()

        return _respuesta_ok_con_estado()


@app.route('/api/limpiar_jugadores', methods=['POST'])
def limpiar_jugadores():
    with estado_lock:
        if estado_global['estado'] != 'setup':
            return jsonify({"error": "Solo se puede limpiar la lista en el lobby"}), 403

        if estado_global['jugadores']:
            estado_global['jugadores'] = []
            marcar_cambio()

        return _respuesta_ok_con_estado()


@app.route('/api/retirar_en_juego', methods=['POST'])
def retirar_en_juego():
    data = request.get_json(silent=True) or {}
    jugador = normalizar_nombre(data.get('jugador', ''))

    with estado_lock:
        if estado_global['estado'] != 'jugando' or estado_global.get('en_desempate'):
            return jsonify({"error": "No hay una jornada activa"}), 400

        if jugador not in estado_global['jugadores']:
            return jsonify({"error": "El jugador no está en la jornada"}), 404

        if len(estado_global['jugadores']) <= 2:
            return jsonify({"error": "Deben quedar al menos 2 jugadores activos"}), 400

        estado_global['jugadores'].remove(jugador)

        # Si estaba en la ronda actual en un partido sin resultado cargado, liberamos esa mesa
        ronda_actual = estado_global.get('ronda_actual')
        if ronda_actual:
            ronda_actual['partidos'] = [
                p for p in ronda_actual['partidos']
                if (p['jugador1'] != jugador and p['jugador2'] != jugador)
                or (p.get('res1') not in ("", None) or p.get('res2') not in ("", None))
            ]

        reconstruir_rondas_futuras()
        emitir_aviso(f"🚪 {jugador} SE RETIRÓ DE LA JORNADA", tipo="warn")
        marcar_cambio()
        return _respuesta_ok_con_estado()


@app.route('/api/volver_lobby', methods=['POST'])
def volver_lobby():
    global _posiciones_base_desempate, _ultimo_desempate_info
    with estado_lock:
        _posiciones_base_desempate = []
        _ultimo_desempate_info = None
        estado_global['estado'] = 'setup'
        estado_global['mostrar_tabla'] = False
        estado_global['en_desempate'] = False
        estado_global['desempate_info'] = None
        estado_global['empate_podio'] = None
        estado_global['aviso'] = None
        estado_global['rachas'] = {}
        estado_global['mesa_destacada'] = None
        estado_global['ip_local'] = get_ip()
        marcar_cambio()
        return _respuesta_ok_con_estado()


@app.route('/api/iniciar', methods=['POST'])
def iniciar():
    data = request.get_json(silent=True) or {}
    try:
        mesas_seleccionadas = int(data.get('max_mesas', 4))
        if mesas_seleccionadas < 1 or mesas_seleccionadas > 4:
            mesas_seleccionadas = 4
    except (ValueError, TypeError):
        mesas_seleccionadas = 4

    try:
        sets_seleccionados = int(data.get('max_sets', 2))
        if sets_seleccionados not in (2, 3):
            sets_seleccionados = 2
    except (ValueError, TypeError):
        sets_seleccionados = 2

    with estado_lock:
        if len(estado_global['jugadores']) < 2:
            return jsonify({"error": "Faltan jugadores"}), 400

        estado_global['max_mesas'] = mesas_seleccionadas
        estado_global['max_sets'] = sets_seleccionados
        iniciar_nueva_vuelta_interna(incrementar_vuelta=False)
        marcar_cambio()
        return _respuesta_ok_con_estado()


@app.route('/api/nueva_vuelta', methods=['POST'])
def nueva_vuelta():
    with estado_lock:
        if len(estado_global['jugadores']) < 2:
            return jsonify({"error": "Faltan jugadores"}), 400

        iniciar_nueva_vuelta_interna(incrementar_vuelta=True)
        marcar_cambio()
        return _respuesta_ok_con_estado()


@app.route('/api/remezclar', methods=['POST'])
def remezclar():
    with estado_lock:
        if estado_global['estado'] != 'jugando' or estado_global.get('en_desempate') or len(estado_global['jugadores']) < 2:
            return jsonify({"error": "No hay una jornada activa para remezclar"}), 400

        idx = estado_global.get('ronda_actual_idx', 0)
        fixture = estado_global.get('fixture') or []
        ronda_actual = fixture[idx] if 0 <= idx < len(fixture) else None

        if idx == 0 and not ronda_tiene_resultados(ronda_actual):
            # En Ronda 1 sin sets cargados, remezclamos todo el fixture completo
            estado_global['fixture'] = generar_fixture_perfecto(
                estado_global['jugadores'],
                max_mesas=estado_global.get('max_mesas', 4)
            )
            rellenar_mesas_libres_fixture(
                estado_global['fixture'],
                estado_global['jugadores'],
                max_mesas=estado_global.get('max_mesas', 4),
                desde_idx=0,
            )
            actualizar_rondas_desde_fixture()
        elif not ronda_tiene_resultados(ronda_actual):
            # En Ronda 2+ sin sets en la ronda actual: preservamos pasadas y remezclamos desde la actual
            reconstruir_desde_indice(idx)
        else:
            # Si ya hay resultados en la ronda actual: preservamos la actual y remezclamos solo las futuras
            reconstruir_rondas_futuras()

        estado_global['mostrar_tabla'] = False
        emitir_aviso("🎲 RONDAS PENDIENTES REMEZCLADAS", tipo="info")
        marcar_cambio()
        return _respuesta_ok_con_estado()


@app.route('/api/iniciar_desempate', methods=['POST'])
def iniciar_desempate():
    global _posiciones_base_desempate
    with estado_lock:
        if estado_global['estado'] != 'finalizado':
            return jsonify({"error": "El desempate solo se inicia desde el podio final"}), 400

        empate = estado_global.get('empate_podio') or detectar_empate_podio(
            estado_global.get('posiciones'), estado_global.get('hay_resultados', False)
        )
        if not empate:
            return jsonify({"error": "No hay empate en el podio para desempatar"}), 400

        _posiciones_base_desempate = [
            {"jugador": item["jugador"], "stats": dict(item["stats"])}
            for item in (estado_global.get('posiciones') or [])
        ]

        jugadores_empate = list(empate['jugadores'])
        max_mesas = estado_global.get('max_mesas', 4)
        estado_global['fixture'] = generar_fixture_perfecto(jugadores_empate, max_mesas=max_mesas)
        estado_global['estado'] = 'jugando'
        estado_global['ronda_actual_idx'] = 0
        estado_global['en_desempate'] = True
        estado_global['desempate_info'] = dict(empate)
        estado_global['empate_podio'] = None
        estado_global['mostrar_tabla'] = False
        actualizar_rondas_desde_fixture()
        emitir_aviso(f"⚔️ DESEMPATE {empate['puesto']}º PUESTO ({empate['formato'].upper()})", tipo="gold")
        marcar_cambio()
        return _respuesta_ok_con_estado(desempate=empate)


@app.route('/api/toggle_tabla', methods=['POST'])
def toggle_tabla():
    data = request.get_json(silent=True) or {}
    with estado_lock:
        if estado_global['estado'] != 'jugando':
            estado_global['mostrar_tabla'] = False
            return _respuesta_ok_con_estado(mostrar_tabla=False)

        if 'mostrar' in data:
            estado_global['mostrar_tabla'] = bool(data['mostrar'])
        else:
            estado_global['mostrar_tabla'] = not estado_global.get('mostrar_tabla', False)

        if estado_global['mostrar_tabla']:
            if estado_global.get('en_desempate') and estado_global.get('desempate_info'):
                estado_global['posiciones'] = resolver_posiciones_con_desempate(
                    _posiciones_base_desempate,
                    estado_global['fixture'],
                    estado_global['desempate_info']['jugadores'],
                )
            else:
                estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])

        marcar_cambio()
        return _respuesta_ok_con_estado(mostrar_tabla=estado_global['mostrar_tabla'])


@app.route('/api/avanzar', methods=['POST'])
def avanzar():
    global _posiciones_base_desempate, _ultimo_desempate_info
    with estado_lock:
        if estado_global['estado'] == 'jugando':
            estado_global['mostrar_tabla'] = False
            estado_global['ronda_actual_idx'] += 1
            idx = estado_global['ronda_actual_idx']

            if idx < len(estado_global['fixture']):
                actualizar_rondas_desde_fixture()
            else:
                estado_global['estado'] = 'finalizado'
                if estado_global.get('en_desempate') and estado_global.get('desempate_info'):
                    info = estado_global['desempate_info']
                    _ultimo_desempate_info = dict(info)
                    estado_global['posiciones'] = resolver_posiciones_con_desempate(
                        _posiciones_base_desempate,
                        estado_global['fixture'],
                        info['jugadores'],
                    )
                    estado_global['hay_resultados'] = True
                    estado_global['en_desempate'] = False
                    estado_global['desempate_info'] = None
                    estado_global['empate_podio'] = detectar_empate_podio(estado_global['posiciones'], True)
                    emitir_aviso(f"🏆 DESEMPATE {info['puesto']}º PUESTO FINALIZADO", tipo="gold")
                else:
                    _ultimo_desempate_info = None
                    estado_global['hay_resultados'] = hay_resultados_cargados(estado_global['fixture'])
                    estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])
                    estado_global['empate_podio'] = detectar_empate_podio(
                        estado_global['posiciones'], estado_global['hay_resultados']
                    )
                actualizar_extras_epicos()
            marcar_cambio()
        elif estado_global['estado'] == 'finalizado' and not estado_global.get('hay_resultados'):
            # Modo libre (sin puntos): tapar la cámara o avanzar arranca automáticamente una nueva vuelta
            if len(estado_global['jugadores']) >= 2:
                iniciar_nueva_vuelta_interna(incrementar_vuelta=True)
                marcar_cambio()

        return _respuesta_ok_con_estado()


@app.route('/api/retroceder', methods=['POST'])
def retroceder():
    with estado_lock:
        fixture = estado_global.get('fixture') or []
        if not fixture:
            return _respuesta_ok_con_estado()

        cambio = False
        if estado_global.get('mostrar_tabla'):
            estado_global['mostrar_tabla'] = False
            cambio = True

        if estado_global['estado'] == 'finalizado':
            estado_global['estado'] = 'jugando'
            if _ultimo_desempate_info and _posiciones_base_desempate:
                estado_global['en_desempate'] = True
                estado_global['desempate_info'] = dict(_ultimo_desempate_info)
                estado_global['empate_podio'] = None
            estado_global['ronda_actual_idx'] = len(fixture) - 1
            actualizar_rondas_desde_fixture()
            cambio = True
        elif estado_global['estado'] == 'jugando' and estado_global['ronda_actual_idx'] > 0:
            estado_global['ronda_actual_idx'] -= 1
            actualizar_rondas_desde_fixture()
            cambio = True

        if cambio:
            marcar_cambio()

        return _respuesta_ok_con_estado()


@app.route('/api/guardar_resultado', methods=['POST'])
def guardar_resultado():
    data = request.get_json(silent=True) or {}
    mesa = data.get('mesa')
    res1 = data.get('res1')
    res2 = data.get('res2')

    with estado_lock:
        if estado_global['estado'] == 'jugando' and estado_global.get('ronda_actual'):
            for p in estado_global['ronda_actual']['partidos']:
                if p['mesa'] == mesa:
                    if p.get('amistoso'):
                        return jsonify({"error": "Los partidos amistosos no suman puntaje"}), 400
                    p['res1'] = res1
                    p['res2'] = res2
                    p['ganador'] = None

                    if type(res1) is int and type(res2) is int:
                        if res1 > res2:
                            p['ganador'] = p['jugador1']
                        elif res2 > res1:
                            p['ganador'] = p['jugador2']
                    break

            idx = estado_global.get('ronda_actual_idx', 0)
            if 0 <= idx < len(estado_global['fixture']):
                estado_global['fixture'][idx] = estado_global['ronda_actual']

            if estado_global.get('en_desempate') and estado_global.get('desempate_info'):
                estado_global['hay_resultados'] = True
                estado_global['posiciones'] = resolver_posiciones_con_desempate(
                    _posiciones_base_desempate,
                    estado_global['fixture'],
                    estado_global['desempate_info']['jugadores'],
                )
            else:
                tenia_resultados = estado_global.get('hay_resultados', False)
                estado_global['hay_resultados'] = hay_resultados_cargados(estado_global['fixture'])
                if estado_global['hay_resultados'] and not tenia_resultados:
                    limpiar_amistosos_futuros()
                estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])
            actualizar_extras_epicos()
            marcar_cambio()

        return _respuesta_json_comprimible({
            "status": "ok",
            "version": estado_global.get('version'),
            "session_id": estado_global.get('session_id'),
            "hay_resultados": estado_global.get('hay_resultados', False),
        }, extra_headers={'Cache-Control': 'no-store'})


@app.route('/api/ticker', methods=['POST'])
def actualizar_ticker():
    data = request.get_json(silent=True) or {}
    nuevo_ticker = data.get('ticker', '')
    with estado_lock:
        if estado_global.get('ticker_msg') != nuevo_ticker:
            estado_global['ticker_msg'] = nuevo_ticker
            marcar_cambio()
        return _respuesta_ok_con_estado()


def calcular_posiciones(fixture):
    tabla = {}
    for ronda in fixture:
        for p in ronda['partidos']:
            j1 = p.get('jugador1')
            j2 = p.get('jugador2')

            if j1 not in tabla:
                tabla[j1] = {'victorias': 0, 'derrotas': 0, 'sets_favor': 0, 'sets_contra': 0}
            if j2 not in tabla:
                tabla[j2] = {'victorias': 0, 'derrotas': 0, 'sets_favor': 0, 'sets_contra': 0}

            # Los partidos amistosos de relleno de mesa libre no alteran el puntaje oficial del torneo
            if p.get('amistoso'):
                continue

            try:
                if p.get('res1') not in ["", None]:
                    s1 = int(p['res1'])
                    tabla[j1]['sets_favor'] += s1
                    tabla[j2]['sets_contra'] += s1
                if p.get('res2') not in ["", None]:
                    s2 = int(p['res2'])
                    tabla[j2]['sets_favor'] += s2
                    tabla[j1]['sets_contra'] += s2
            except (ValueError, TypeError):
                pass

            if p.get('ganador') == j1:
                tabla[j1]['victorias'] += 1
                tabla[j2]['derrotas'] += 1
            elif p.get('ganador') == j2:
                tabla[j2]['victorias'] += 1
                tabla[j1]['derrotas'] += 1

    # Ordenamos 1º por victorias, 2º por sets a favor
    ordenada = sorted(tabla.items(), key=lambda x: (x[1]['victorias'], x[1]['sets_favor']), reverse=True)
    return [{"jugador": k, "stats": v} for k, v in ordenada]


if __name__ == '__main__':
    ip_real = estado_global['ip_local']
    print("🚀 INICIANDO SISTEMA LMI...")
    print(f"📱 ADMIN (Celu):  http://{ip_real}:5050/admin")

    app.run(
        host='0.0.0.0',
        port=5050,
        debug=False,
        threaded=True,
        request_handler=KeepAliveRequestHandler,
    )
