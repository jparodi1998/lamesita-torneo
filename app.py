import itertools
import json
import logging
import os
import random
import socket
import time
import uuid
from flask import Flask, render_template, request, jsonify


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
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
PLAYERS_FILE = os.path.join(BASE_DIR, 'jugadores.json')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_IMAGE_EXTS = {'jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'}
ALLOWED_VIDEO_EXTS = {'mp4', 'webm', 'mov'}
ALLOWED_CAST_EXTS = ALLOWED_IMAGE_EXTS | ALLOWED_VIDEO_EXTS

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

app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=os.path.join(BASE_DIR, 'static'))
# Límite de 100 MB para evitar saturar disco/RAM en hardware limitado
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024
app.config['TEMPLATES_AUTO_RELOAD'] = True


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
        "estado": "setup",
        "estado_anterior": "setup",
        "cast_url": "",
        "cast_type": "",
        "jugadores": [],
        "habituales": hab,
        "apodos": dict(hab),
        "max_mesas": 4,
        "max_sets": 2,
        "mostrar_tabla": False,
        "numero_vuelta": 1,
        "hay_resultados": False,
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


def ronda_tiene_resultados(ronda):
    if not ronda:
        return False
    for p in ronda.get('partidos', []):
        if p.get('res1') not in ("", None) or p.get('res2') not in ("", None) or p.get('ganador'):
            return True
    return False


def hay_resultados_cargados(fixture):
    return any(ronda_tiene_resultados(r) for r in (fixture or []))


def limpiar_uploads_huerfanos():
    """Limpia archivos temporales de proyecciones anteriores al iniciar el servidor."""
    try:
        for nombre in os.listdir(UPLOAD_FOLDER):
            if nombre == '.gitkeep':
                continue
            ruta = os.path.join(UPLOAD_FOLDER, nombre)
            if os.path.isfile(ruta):
                os.remove(ruta)
    except Exception as e:
        print(f"Error limpiando uploads temporales: {e}")


def eliminar_archivo_cast():
    cast_url = estado_global.get('cast_url')
    if not cast_url:
        return
    old_filename = os.path.basename(cast_url)
    old_filepath = os.path.join(UPLOAD_FOLDER, old_filename)
    try:
        if os.path.exists(old_filepath):
            os.remove(old_filepath)
    except Exception as e:
        print(f"Error borrando archivo de casting: {e}")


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


def iniciar_nueva_vuelta_interna(incrementar_vuelta=True):
    max_mesas = estado_global.get('max_mesas', 4)
    estado_global['fixture'] = generar_fixture_perfecto(estado_global['jugadores'], max_mesas=max_mesas)
    estado_global['estado'] = 'jugando'
    estado_global['ronda_actual_idx'] = 0
    estado_global['posiciones'] = []
    estado_global['hay_resultados'] = False
    estado_global['mostrar_tabla'] = False
    if incrementar_vuelta:
        estado_global['numero_vuelta'] = estado_global.get('numero_vuelta', 1) + 1
    else:
        estado_global['numero_vuelta'] = 1
    actualizar_rondas_desde_fixture()


@app.errorhandler(413)
def archivo_demasiado_grande(_error):
    return jsonify({"error": "El archivo supera el límite máximo permitido (100 MB)"}), 413


@app.route('/')
def index():
    return render_template('pantalla.html')


@app.route('/admin')
def admin():
    return render_template('admin.html')


@app.route('/api/estado', methods=['GET'])
def get_estado():
    return jsonify(estado_global)


@app.route('/api/habituales/guardar', methods=['POST'])
def guardar_habitual():
    data = request.get_json(silent=True) or {}
    nombre = normalizar_nombre(data.get('jugador', ''))
    apodo = normalizar_apodo(data.get('apodo', ''))

    if not nombre:
        return jsonify({"error": "Nombre inválido"}), 400

    estado_global['habituales'][nombre] = apodo
    estado_global['apodos'][nombre] = apodo
    guardar_habituales(estado_global['habituales'])
    return jsonify({"status": "ok", "jugador": nombre, "apodo": apodo})


@app.route('/api/habituales/eliminar', methods=['POST'])
def eliminar_habitual():
    data = request.get_json(silent=True) or {}
    nombre = normalizar_nombre(data.get('jugador', ''))

    if nombre in estado_global['habituales']:
        del estado_global['habituales'][nombre]
        guardar_habituales(estado_global['habituales'])

    return jsonify({"status": "ok"})


@app.route('/api/agregar_jugador', methods=['POST'])
def agregar_jugador():
    data = request.get_json(silent=True) or {}

    jugador = normalizar_nombre(data.get('jugador', ''))
    apodo_enviado = 'apodo' in data
    apodo = normalizar_apodo(data.get('apodo', '')) if apodo_enviado else None
    guardar_hab = bool(data.get('guardar_habitual', False))

    if not jugador:
        return jsonify({"status": "ok"})

    if apodo_enviado and apodo:
        estado_global['apodos'][jugador] = apodo
    elif jugador in estado_global['habituales'] and jugador not in estado_global['apodos']:
        estado_global['apodos'][jugador] = estado_global['habituales'][jugador]

    if guardar_hab:
        estado_global['habituales'][jugador] = apodo if apodo_enviado else estado_global['apodos'].get(jugador, '')
        guardar_habituales(estado_global['habituales'])

    if jugador not in estado_global['jugadores']:
        estado_global['jugadores'].append(jugador)
        # Si ya estamos jugando, sumamos sus cruces pendientes sin tocar las rondas ya jugadas
        if estado_global['estado'] == 'jugando':
            reconstruir_rondas_futuras()

    return jsonify({"status": "ok"})


@app.route('/api/quitar_jugador', methods=['POST'])
def quitar_jugador():
    # Candado: solo permitimos borrar con este endpoint si estamos en el lobby (setup)
    if estado_global['estado'] != 'setup':
        return jsonify({"error": "No se puede quitar jugadores en pleno torneo"}), 403

    data = request.get_json(silent=True) or {}
    jugador = normalizar_nombre(data.get('jugador', ''))

    if jugador in estado_global['jugadores']:
        estado_global['jugadores'].remove(jugador)

    return jsonify({"status": "ok"})


@app.route('/api/retirar_en_juego', methods=['POST'])
def retirar_en_juego():
    if estado_global['estado'] != 'jugando':
        return jsonify({"error": "No hay una jornada activa"}), 400

    data = request.get_json(silent=True) or {}
    jugador = normalizar_nombre(data.get('jugador', ''))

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
    return jsonify({"status": "ok"})


@app.route('/api/volver_lobby', methods=['POST'])
def volver_lobby():
    if estado_global['estado'] == 'casting':
        eliminar_archivo_cast()
        estado_global['cast_url'] = ""
        estado_global['cast_type'] = ""

    estado_global['estado'] = 'setup'
    estado_global['mostrar_tabla'] = False
    return jsonify({"status": "ok"})


@app.route('/api/iniciar', methods=['POST'])
def iniciar():
    if len(estado_global['jugadores']) < 2:
        return jsonify({"error": "Faltan jugadores"}), 400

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

    estado_global['max_mesas'] = mesas_seleccionadas
    estado_global['max_sets'] = sets_seleccionados
    iniciar_nueva_vuelta_interna(incrementar_vuelta=False)

    return jsonify({"status": "ok"})


@app.route('/api/nueva_vuelta', methods=['POST'])
def nueva_vuelta():
    if len(estado_global['jugadores']) < 2:
        return jsonify({"error": "Faltan jugadores"}), 400

    iniciar_nueva_vuelta_interna(incrementar_vuelta=True)
    return jsonify({"status": "ok"})


@app.route('/api/remezclar', methods=['POST'])
def remezclar():
    if estado_global['estado'] != 'jugando' or len(estado_global['jugadores']) < 2:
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
        actualizar_rondas_desde_fixture()
    elif not ronda_tiene_resultados(ronda_actual):
        # En Ronda 2+ sin sets en la ronda actual: preservamos pasadas y remezclamos desde la actual
        reconstruir_desde_indice(idx)
    else:
        # Si ya hay resultados en la ronda actual: preservamos la actual y remezclamos solo las futuras
        reconstruir_rondas_futuras()

    estado_global['mostrar_tabla'] = False
    return jsonify({"status": "ok"})


@app.route('/api/toggle_tabla', methods=['POST'])
def toggle_tabla():
    if estado_global['estado'] != 'jugando':
        estado_global['mostrar_tabla'] = False
        return jsonify({"status": "ok", "mostrar_tabla": False})

    data = request.get_json(silent=True) or {}
    if 'mostrar' in data:
        estado_global['mostrar_tabla'] = bool(data['mostrar'])
    else:
        estado_global['mostrar_tabla'] = not estado_global.get('mostrar_tabla', False)

    if estado_global['mostrar_tabla']:
        estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])

    return jsonify({"status": "ok", "mostrar_tabla": estado_global['mostrar_tabla']})


@app.route('/api/avanzar', methods=['POST'])
def avanzar():
    if estado_global['estado'] == 'jugando':
        estado_global['mostrar_tabla'] = False
        estado_global['ronda_actual_idx'] += 1
        idx = estado_global['ronda_actual_idx']

        if idx < len(estado_global['fixture']):
            actualizar_rondas_desde_fixture()
        else:
            estado_global['estado'] = 'finalizado'
            estado_global['hay_resultados'] = hay_resultados_cargados(estado_global['fixture'])
            estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])
    elif estado_global['estado'] == 'finalizado' and not hay_resultados_cargados(estado_global.get('fixture')):
        # Modo libre (sin puntos): tapar la cámara o avanzar arranca automáticamente una nueva vuelta
        if len(estado_global['jugadores']) >= 2:
            iniciar_nueva_vuelta_interna(incrementar_vuelta=True)

    return jsonify({"status": "ok"})


@app.route('/api/retroceder', methods=['POST'])
def retroceder():
    fixture = estado_global.get('fixture') or []
    if not fixture:
        return jsonify({"status": "ok"})

    estado_global['mostrar_tabla'] = False
    if estado_global['estado'] == 'finalizado':
        estado_global['estado'] = 'jugando'
        estado_global['ronda_actual_idx'] = len(fixture) - 1
        actualizar_rondas_desde_fixture()
    elif estado_global['estado'] == 'jugando' and estado_global['ronda_actual_idx'] > 0:
        estado_global['ronda_actual_idx'] -= 1
        actualizar_rondas_desde_fixture()

    return jsonify({"status": "ok"})


@app.route('/api/guardar_resultado', methods=['POST'])
def guardar_resultado():
    data = request.get_json(silent=True) or {}
    mesa = data.get('mesa')
    res1 = data.get('res1')
    res2 = data.get('res2')

    if estado_global['estado'] == 'jugando' and estado_global.get('ronda_actual'):
        for p in estado_global['ronda_actual']['partidos']:
            if p['mesa'] == mesa:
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
        estado_global['hay_resultados'] = hay_resultados_cargados(estado_global['fixture'])
        estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])

    return jsonify({"status": "ok"})


@app.route('/api/ticker', methods=['POST'])
def actualizar_ticker():
    data = request.get_json(silent=True) or {}
    estado_global['ticker_msg'] = data.get('ticker', '')
    return jsonify({"status": "ok"})


@app.route('/api/cast', methods=['POST'])
def cast_media():
    if 'file' not in request.files:
        return jsonify({"error": "No hay archivo"}), 400

    file = request.files['file']
    if not file.filename:
        return jsonify({"error": "Archivo vacío"}), 400

    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ALLOWED_CAST_EXTS:
        return jsonify({"error": f"Formato no soportado (.{ext or 'sin extensión'})"}), 400

    eliminar_archivo_cast()

    filename = f"cast_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.{ext}"
    filepath = os.path.join(UPLOAD_FOLDER, filename)
    file.save(filepath)

    media_type = 'video' if ext in ALLOWED_VIDEO_EXTS else 'image'

    if estado_global['estado'] != 'casting':
        estado_global['estado_anterior'] = estado_global['estado']

    estado_global['estado'] = 'casting'
    estado_global['cast_url'] = f'/static/uploads/{filename}'
    estado_global['cast_type'] = media_type

    return jsonify({"status": "ok", "cast_url": estado_global['cast_url']})


@app.route('/api/stop_cast', methods=['POST'])
def stop_cast():
    if estado_global['estado'] == 'casting':
        eliminar_archivo_cast()
        estado_global['estado'] = estado_global.get('estado_anterior', 'setup')
        estado_global['cast_url'] = ""
        estado_global['cast_type'] = ""

    return jsonify({"status": "ok"})


def calcular_posiciones(fixture):
    tabla = {}
    for ronda in fixture:
        for p in ronda['partidos']:
            j1 = p.get('jugador1')
            j2 = p.get('jugador2')

            if j1 not in tabla:
                tabla[j1] = {'victorias': 0, 'sets_favor': 0}
            if j2 not in tabla:
                tabla[j2] = {'victorias': 0, 'sets_favor': 0}

            try:
                if p.get('res1') not in ["", None]:
                    tabla[j1]['sets_favor'] += int(p['res1'])
                if p.get('res2') not in ["", None]:
                    tabla[j2]['sets_favor'] += int(p['res2'])
            except (ValueError, TypeError):
                pass

            if p.get('ganador') == j1:
                tabla[j1]['victorias'] += 1
            elif p.get('ganador') == j2:
                tabla[j2]['victorias'] += 1

    # Ordenamos 1º por victorias, 2º por sets a favor
    ordenada = sorted(tabla.items(), key=lambda x: (x[1]['victorias'], x[1]['sets_favor']), reverse=True)
    return [{"jugador": k, "stats": v} for k, v in ordenada]


if __name__ == '__main__':
    limpiar_uploads_huerfanos()
    ip_real = estado_global['ip_local']
    print("🚀 INICIANDO SISTEMA LMI...")
    print(f"📱 ADMIN (Celu):  http://{ip_real}:5050/admin")

    app.run(host='0.0.0.0', port=5050, debug=False)
