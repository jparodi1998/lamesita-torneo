import os
import random
import threading
import webbrowser
import socket
import logging
from flask import Flask, render_template, request, jsonify
from werkzeug.utils import secure_filename
import time
from flask import request, jsonify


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

app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=os.path.join(BASE_DIR, 'static'))
# Creamos la carpeta donde se guardarán los videos/fotos del casting
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

estado_global = {
    "estado": "setup", 
    "estado_anterior": "setup", # <-- Agregamos esto para saber a dónde volver
    "cast_url": "",             # <-- Agregamos esto
    "cast_type": "",
    "jugadores": [],
    "fixture": [],            # Acá guardaremos TODAS las rondas pre-armadas
    "ronda_actual_idx": 0,    # Índice para saber en qué ronda estamos
    "ronda_actual": None,
    "proxima_ronda": None,
    "numero_ronda": 0,
    "ticker_msg": "BIENVENIDOS A LA MESITA ARENA /// MANTENER LA LIMPIEZA DEL SALÓN",
    "ip_local": get_ip()
}

def generar_fixture_perfecto(jugadores, max_mesas=4):
    if len(jugadores) < 2:
        return []

    jugadores_rot = jugadores.copy()
    
    # Agregamos FANTASMA solo para balancear la matemática de los cruces iniciales
    if len(jugadores_rot) % 2 != 0:
        jugadores_rot.append("FANTASMA")
        
    n = len(jugadores_rot)
    partidos_totales = []
    
    # 1. Sacamos TODOS los cruces posibles sin importar las rondas
    for i in range(n - 1):
        for j in range(n // 2):
            p1 = jugadores_rot[j]
            p2 = jugadores_rot[n - 1 - j]
            
            # Solo guardamos partidos reales, el fantasma desaparece acá
            if p1 != "FANTASMA" and p2 != "FANTASMA":
                if random.choice([True, False]):
                    partidos_totales.append((p1, p2))
                else:
                    partidos_totales.append((p2, p1))
                    
        # Rotación matemática estándar
        jugadores_rot.insert(1, jugadores_rot.pop())
        
    # 2. Empaquetamos esos cruces en la capacidad física del club (4 mesas)
    fixture_completo = []
    
    while partidos_totales:
        partidos_ronda = []
        jugadores_ocupados = set()
        partidos_sobrantes = []
        
        for p1, p2 in partidos_totales:
            # Condición de oro: Que queden mesas libres Y ninguno esté jugando ya
            if len(partidos_ronda) < max_mesas and p1 not in jugadores_ocupados and p2 not in jugadores_ocupados:
                # Armamos el partido SIN número de mesa todavía
                partidos_ronda.append({
                    "jugador1": p1,
                    "jugador2": p2
                })
                jugadores_ocupados.add(p1)
                jugadores_ocupados.add(p2)
            else:
                partidos_sobrantes.append((p1, p2))
        
        # --- LA MAGIA DE LA ROTACIÓN ---
        # Mezclamos los partidos elegidos al azar para destruir la monotonía
        random.shuffle(partidos_ronda)
        
        # Recién ahora les asignamos las mesas (1, 2, 3...)
        for i, p in enumerate(partidos_ronda):
            p["mesa"] = i + 1
            
        # Los que no entraron en jugadores_ocupados, descansan esta ronda
        descansan_ronda = [j for j in jugadores if j not in jugadores_ocupados]
        
        fixture_completo.append({
            "numero": len(fixture_completo) + 1,
            "partidos": partidos_ronda,
            "descansan": descansan_ronda
        })
        
        # El remanente pasa a ser la lista a procesar en la próxima ronda
        partidos_totales = partidos_sobrantes
        
    return fixture_completo
        
    

def actualizar_rondas_desde_fixture():
    idx = estado_global['ronda_actual_idx']
    fixture = estado_global['fixture']
    max_rondas = len(fixture)
    
    if max_rondas > 0:
        estado_global['ronda_actual'] = fixture[idx]
        estado_global['numero_ronda'] = fixture[idx]['numero']
        
        # Magia del loop: Si estamos en la última ronda, la próxima vuelve a ser la 1
        prox_idx = (idx + 1) % max_rondas
        estado_global['proxima_ronda'] = fixture[prox_idx]

@app.route('/')
def index():
    return render_template('pantalla.html')

@app.route('/admin')
def admin():
    return render_template('admin.html')

@app.route('/api/estado', methods=['GET'])
def get_estado():
    return jsonify(estado_global)


@app.route('/api/agregar_jugador', methods=['POST'])
def agregar_jugador():
    data = request.get_json(silent=True) or {}
    
    # ACÁ ESTÁ EL CORTE: [:12] agarra solo los primeros 12 caracteres
    jugador = data.get('jugador', '').strip()[:12] 
    
    if jugador and jugador not in estado_global['jugadores']:
        estado_global['jugadores'].append(jugador)
        
    return jsonify({"status": "ok"})

@app.route('/api/quitar_jugador', methods=['POST'])
def quitar_jugador():
    # CANDADO: Solo permitimos borrar si estamos en el lobby (setup)
    if estado_global['estado'] != 'setup':
        return jsonify({"error": "No se puede quitar jugadores en pleno torneo"}), 403

    data = request.get_json(silent=True) or {}
    jugador = data.get('jugador', '').strip()
    
    if jugador in estado_global['jugadores']:
        estado_global['jugadores'].remove(jugador)
            
    return jsonify({"status": "ok"})

@app.route('/api/volver_lobby', methods=['POST'])
def volver_lobby():
    # Volvemos a la pantalla del QR manteniendo la lista de jugadores intacta
    estado_global['estado'] = 'setup'
    return jsonify({"status": "ok"})

@app.route('/api/iniciar', methods=['POST'])
def iniciar():
    if len(estado_global['jugadores']) < 2:
        return jsonify({"error": "Faltan jugadores"}), 400
    
    # 1. Leemos el pedido del celular, si no manda nada, ponemos 4 por defecto
    data = request.get_json(silent=True) or {}
    try:
        mesas_seleccionadas = int(data.get('max_mesas', 4))
        # Por seguridad, forzamos a que esté entre 1 y 4
        if mesas_seleccionadas < 1 or mesas_seleccionadas > 4:
            mesas_seleccionadas = 4
    except ValueError:
        mesas_seleccionadas = 4
        
    # 2. Generamos el fixture pasándole el límite de mesas
    estado_global['fixture'] = generar_fixture_perfecto(estado_global['jugadores'], max_mesas=mesas_seleccionadas)
    
    estado_global['estado'] = 'jugando'
    estado_global['ronda_actual_idx'] = 0
    
    # Acá llamás a la función que tenés para cargar la primera ronda
    # (puede llamarse actualizar_rondas_desde_fixture() o algo similar según tu código)
    if estado_global['fixture']:
        estado_global['ronda_actual'] = estado_global['fixture'][0]
    
    return jsonify({"status": "ok"})


@app.route('/api/avanzar', methods=['POST'])
def avanzar():
    if estado_global['estado'] == 'jugando':
        estado_global['ronda_actual_idx'] += 1
        idx = estado_global['ronda_actual_idx']
        
        # Si todavía hay rondas, avanzamos normal
        if idx < len(estado_global['fixture']):
            estado_global['ronda_actual'] = estado_global['fixture'][idx]
        else:
            # SI NO HAY MÁS RONDAS: Terminó la jornada
            estado_global['estado'] = 'finalizado'
            estado_global['posiciones'] = calcular_posiciones(estado_global['fixture'])
            
    return jsonify({"status": "ok"})

@app.route('/api/guardar_resultado', methods=['POST'])
def guardar_resultado():
    data = request.get_json(silent=True) or {}
    mesa = data.get('mesa')
    res1 = data.get('res1')
    res2 = data.get('res2')

    if estado_global['estado'] == 'jugando' and 'ronda_actual' in estado_global:
        for p in estado_global['ronda_actual']['partidos']:
            if p['mesa'] == mesa:
                p['res1'] = res1
                p['res2'] = res2
                
                # Por las dudas, borramos el ganador previo si se están editando los sets
                p['ganador'] = None
                
                # LA SOLUCIÓN: Solo comparamos si AMBOS son números (int)
                if isinstance(res1, int) and isinstance(res2, int):
                    if res1 > res2:
                        p['ganador'] = p['jugador1']
                    elif res2 > res1:
                        p['ganador'] = p['jugador2']
                break
        
        idx = estado_global.get('ronda_actual_idx', 0)
        estado_global['fixture'][idx] = estado_global['ronda_actual']

    return jsonify({"status": "ok"})

@app.route('/api/ticker', methods=['POST'])
def actualizar_ticker():
    data = request.get_json(silent=True) or {}
    estado_global['ticker_msg'] = data.get('ticker', '')
    return jsonify({"status": "ok"})

def abrir_navegador():
    # ACÁ ESTÁ EL TRUCO: Usamos 127.0.0.1 para que Chrome NO bloquee la cámara.
    webbrowser.open('http://127.0.0.1:5050/')

@app.route('/api/cast', methods=['POST'])
def cast_media():
    if 'file' not in request.files:
        return jsonify({"error": "No hay archivo"}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "Archivo vacío"}), 400
    
    # --- NUEVA LÓGICA: Eliminar el archivo anterior si mandan uno nuevo directo ---
    if estado_global.get('cast_url'):
        old_filename = estado_global['cast_url'].split('/')[-1]
        old_filepath = os.path.join(UPLOAD_FOLDER, old_filename)
        try:
            if os.path.exists(old_filepath):
                os.remove(old_filepath)
        except Exception as e:
            print(f"Error borrando archivo anterior: {e}")
    # -----------------------------------------------------------------------------

    # Guardamos el archivo nuevo
    filename = secure_filename(file.filename)
    filepath = os.path.join(UPLOAD_FOLDER, filename)
    file.save(filepath)
    
    # Detectamos si es imagen o video
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    media_type = 'video' if ext in ['mp4', 'webm', 'mov'] else 'image'
    
    # Guardamos el estado anterior para no perder el torneo
    if estado_global['estado'] != 'casting':
        estado_global['estado_anterior'] = estado_global['estado']
        
    estado_global['estado'] = 'casting'
    estado_global['cast_url'] = f'/static/uploads/{filename}'
    estado_global['cast_type'] = media_type
    
    return jsonify({"status": "ok"})

@app.route('/api/stop_cast', methods=['POST'])
def stop_cast():
    if estado_global['estado'] == 'casting':
        # 1. Eliminar el archivo físico
        if estado_global.get('cast_url'):
            filename = estado_global['cast_url'].split('/')[-1]
            filepath = os.path.join(UPLOAD_FOLDER, filename)
            try:
                if os.path.exists(filepath):
                    os.remove(filepath)
            except Exception as e:
                print(f"Error borrando archivo: {e}")
        
        # 2. Volver al estado anterior
        estado_global['estado'] = estado_global.get('estado_anterior', 'setup')
        estado_global['cast_url'] = ""
        
    return jsonify({"status": "ok"})


def calcular_posiciones(fixture):
    tabla = {}
    for ronda in fixture:
        for p in ronda['partidos']:
            j1 = p.get('jugador1')
            j2 = p.get('jugador2')
            
            if j1 not in tabla: tabla[j1] = {'victorias': 0, 'sets_favor': 0}
            if j2 not in tabla: tabla[j2] = {'victorias': 0, 'sets_favor': 0}
            
            # Sumamos los sets (si existen y son números)
            try:
                if p.get('res1') not in ["", None]: tabla[j1]['sets_favor'] += int(p['res1'])
                if p.get('res2') not in ["", None]: tabla[j2]['sets_favor'] += int(p['res2'])
            except:
                pass
            
            # Sumamos las victorias
            if p.get('ganador') == j1: tabla[j1]['victorias'] += 1
            elif p.get('ganador') == j2: tabla[j2]['victorias'] += 1

    # Ordenamos 1º por victorias, 2º por diferencia de sets a favor
    ordenada = sorted(tabla.items(), key=lambda x: (x[1]['victorias'], x[1]['sets_favor']), reverse=True)
    return [{"jugador": k, "stats": v} for k, v in ordenada]

if __name__ == '__main__':
    ip_real = estado_global['ip_local']
    print(f"🚀 INICIANDO SISTEMA LMI...")
    print(f"📱 ADMIN (Celu):  http://{ip_real}:5050/admin")
    
    app.run(host='0.0.0.0', port=5050, debug=False)