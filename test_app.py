import gzip
import http.client
import json
import os
import re
import threading
import pytest
from werkzeug.serving import make_server
from app import (
    app,
    generar_fixture_perfecto,
    calcular_posiciones,
    detectar_empate_podio,
    estado_global,
    crear_estado_inicial,
    guardar_habituales,
    cargar_habituales,
    KeepAliveRequestHandler,
)


# Aislamos cada test reseteando estado_global automáticamente
@pytest.fixture(autouse=True)
def reset_estado_global():
    estado_global.clear()
    estado_global.update(crear_estado_inicial())
    yield


# Cliente de pruebas Flask
@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as client:
        yield client


# TEST 1: Probar la matemática pura (El corazón de la app)
def test_generar_fixture_basico():
    jugadores = ["JULIAN1", "ADRIAN", "EMI", "LEO", "LUIGGI"]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=2)

    assert len(fixture) > 0

    primera_ronda = fixture[0]
    assert len(primera_ronda['partidos']) == 2
    assert len(primera_ronda['descansan']) == 1


# TEST 2: Probar la API de agregar jugadores
def test_api_agregar_jugador(client):
    respuesta = client.post('/api/agregar_jugador', json={'jugador': 'SANTI'})

    assert respuesta.status_code == 200
    assert "SANTI" in estado_global['jugadores']


# TEST 3: Probar que el torneo no inicie si hay menos de 2 jugadores
def test_api_iniciar_torneo_sin_jugadores(client):
    estado_global['jugadores'] = ["SOLO_UNO"]

    respuesta = client.post('/api/iniciar', json={'max_mesas': 4})

    assert respuesta.status_code == 400
    datos = respuesta.get_json()
    assert datos['error'] == "Faltan jugadores"


# TEST 4: Probar que un jugador se borre correctamente
def test_api_quitar_jugador(client):
    estado_global['jugadores'] = ["JULIAN1", "EMI", "LEO"]

    respuesta = client.post('/api/quitar_jugador', json={'jugador': 'EMI'})

    assert respuesta.status_code == 200
    assert "EMI" not in estado_global['jugadores']
    assert "JULIAN1" in estado_global['jugadores']
    assert len(estado_global['jugadores']) == 2


# TEST 5: Probar la lógica del Podio Final y el orden de posiciones
def test_calcular_posiciones():
    fixture_simulado = [
        {
            'partidos': [
                {'jugador1': 'ADRIAN', 'jugador2': 'GABI', 'ganador': 'ADRIAN', 'res1': 2, 'res2': 0},
                {'jugador1': 'LUIGGI', 'jugador2': 'MIGUEL', 'ganador': 'LUIGGI', 'res1': 2, 'res2': 1}
            ]
        },
        {
            'partidos': [
                {'jugador1': 'ADRIAN', 'jugador2': 'LUIGGI', 'ganador': 'ADRIAN', 'res1': 2, 'res2': 0}
            ]
        }
    ]

    podio = calcular_posiciones(fixture_simulado)

    assert podio[0]['jugador'] == 'ADRIAN'
    assert podio[0]['stats']['victorias'] == 2
    assert podio[0]['stats']['sets_favor'] == 4

    assert podio[1]['jugador'] == 'LUIGGI'
    assert podio[1]['stats']['victorias'] == 1
    assert podio[1]['stats']['sets_favor'] == 2


# TEST 6: Validación de Justicia Deportiva (Todos contra todos, sin repeticiones)
def test_fixture_justicia_deportiva():
    jugadores = ["JULIAN1", "ADRIAN", "EMI", "LEO", "LUIGGI", "SANTI"]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=4)

    partidos_jugados = {j: [] for j in jugadores}
    enfrentamientos_unicos = set()

    for ronda in fixture:
        for p in ronda['partidos']:
            j1, j2 = p['jugador1'], p['jugador2']
            partidos_jugados[j1].append(j2)
            partidos_jugados[j2].append(j1)
            enfrentamientos_unicos.add(tuple(sorted([j1, j2])))

    for j in jugadores:
        assert len(partidos_jugados[j]) == 5, f"Injusticia: {j} jugó {len(partidos_jugados[j])} partidos en vez de 5."

    assert len(enfrentamientos_unicos) == 15, "Error: Hay cruces repetidos o jugadores que no se enfrentaron."


# TEST 7: Validación de Rotación de Mesas
def test_fixture_rotacion_mesas():
    jugadores = ["JULIAN1", "ADRIAN", "EMI", "LEO", "LUIGGI", "SANTI"]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=3)

    mesas_por_jugador = {j: set() for j in jugadores}

    for ronda in fixture:
        for p in ronda['partidos']:
            mesas_por_jugador[p['jugador1']].add(p['mesa'])
            mesas_por_jugador[p['jugador2']].add(p['mesa'])

    for j, mesas in mesas_por_jugador.items():
        assert len(mesas) > 1, f"Alerta de monotonía: {j} jugó todos sus partidos en la Mesa {list(mesas)[0]}."


# TEST 8: Supervivencia a falta de datos (Avanzar sin cargar puntajes)
def test_avanzar_torneo_vacio(client):
    estado_global['jugadores'] = ["JULIAN1", "ADRIAN", "EMI", "LEO"]
    client.post('/api/iniciar', json={'max_mesas': 2})

    cantidad_rondas = len(estado_global['fixture'])

    for _ in range(cantidad_rondas):
        respuesta = client.post('/api/avanzar')
        assert respuesta.status_code == 200

    assert estado_global['estado'] == 'finalizado'
    assert estado_global['hay_resultados'] is False
    assert len(estado_global['posiciones']) == 4
    assert estado_global['posiciones'][0]['stats']['victorias'] == 0


# TEST 9: Verificar que no haya URLs externas ni referencias de audio en los templates
def test_no_external_links_in_templates():
    template_dir = 'templates'
    url_pattern = re.compile(r'https?://[^\s<>"]+')

    for filename in os.listdir(template_dir):
        if filename.endswith('.html'):
            path = os.path.join(template_dir, filename)
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()
                for match in url_pattern.findall(content):
                    if '${' in match:
                        continue
                    assert False, f"URL externa detectada en {filename}: {match}"
                # Evita sintaxis ES2020 (?? / ?.) que rompe Chrome 55-79 en celulares antiguos (ej. S4 Mini)
                if '<script>' in content:
                    script = content.split('<script>')[-1].split('</script>')[0]
                    assert '??' not in script and '?.' not in script, (
                        f"Sintaxis ES2020 incompatible con Chrome antiguo en {filename}"
                    )
                assert '<audio' not in content.lower(), f"Elemento <audio> encontrado en {filename}"
                assert '/static/sfx/' not in content, f"Referencia a /static/sfx/ encontrada en {filename}"


# TEST 10: Caso complejo de estrés - 8 Jugadores en solo 3 Mesas
def test_fixture_8_jugadores_3_mesas():
    jugadores = ["J1", "J2", "J3", "J4", "J5", "J6", "J7", "J8"]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=3)

    partidos_jugados = {j: [] for j in jugadores}
    enfrentamientos_unicos = set()

    for ronda in fixture:
        assert len(ronda['partidos']) <= 3, f"Error de capacidad: La ronda {ronda['numero']} tiene {len(ronda['partidos'])} mesas."
        assert len(ronda['descansan']) >= 2, f"Error de banca: En la ronda {ronda['numero']} descansan menos de 2 personas."

        for p in ronda['partidos']:
            j1, j2 = p['jugador1'], p['jugador2']
            partidos_jugados[j1].append(j2)
            partidos_jugados[j2].append(j1)
            enfrentamientos_unicos.add(tuple(sorted([j1, j2])))

    for j in jugadores:
        assert len(partidos_jugados[j]) == 7, f"Injusticia: {j} jugó {len(partidos_jugados[j])} partidos en vez de 7."

    assert len(enfrentamientos_unicos) == 28, f"Faltan o sobran partidos: Hay {len(enfrentamientos_unicos)} en lugar de 28."


# TEST 11: Guardar resultados (ganador, empate y borrado parcial)
def test_api_guardar_resultado(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO", "GABI"]
    client.post('/api/iniciar', json={'max_mesas': 2})

    partido = estado_global['ronda_actual']['partidos'][0]
    mesa = partido['mesa']

    res = client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': 2, 'res2': 1})
    assert res.status_code == 200
    assert partido['ganador'] == partido['jugador1']
    assert estado_global['hay_resultados'] is True

    client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': 1, 'res2': 1})
    assert partido['ganador'] is None

    client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': '', 'res2': ''})
    assert partido['ganador'] is None
    assert estado_global['hay_resultados'] is False


# TEST 12: Retroceder ronda durante el torneo y desde finalizado
def test_api_retroceder_ronda(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO", "GABI"]
    client.post('/api/iniciar', json={'max_mesas': 2})
    total_rondas = len(estado_global['fixture'])

    client.post('/api/retroceder')
    assert estado_global['ronda_actual_idx'] == 0

    client.post('/api/avanzar')
    assert estado_global['ronda_actual_idx'] == 1
    client.post('/api/retroceder')
    assert estado_global['ronda_actual_idx'] == 0
    assert estado_global['ronda_actual'] == estado_global['fixture'][0]

    for _ in range(total_rondas):
        client.post('/api/avanzar')
    assert estado_global['estado'] == 'finalizado'

    client.post('/api/retroceder')
    assert estado_global['estado'] == 'jugando'
    assert estado_global['ronda_actual_idx'] == total_rondas - 1
    assert estado_global['proxima_ronda'] is None


# TEST 13: Volver al lobby conserva la lista de jugadores
def test_api_volver_lobby(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI"]
    client.post('/api/iniciar', json={'max_mesas': 1})
    assert estado_global['estado'] == 'jugando'

    res = client.post('/api/volver_lobby')
    assert res.status_code == 200
    assert estado_global['estado'] == 'setup'
    assert estado_global['jugadores'] == ["ADRIAN", "EMI"]


# TEST 14: Estado inicial siempre arranca limpio en modo setup (sin restaurar jornadas viejas)
def test_inicio_limpio_en_setup():
    estado_nuevo = crear_estado_inicial()
    assert estado_nuevo['estado'] == 'setup'
    assert estado_nuevo['jugadores'] == []
    assert estado_nuevo['fixture'] == []
    assert estado_nuevo['hay_resultados'] is False
    assert estado_nuevo['numero_vuelta'] == 1
    assert len(estado_nuevo['habituales']) > 0


# TEST 16: Descansos equitativos ronda a ronda y sin descansos consecutivos evitables
@pytest.mark.parametrize(
    "num_jugadores,max_mesas,max_rachas_extra",
    [
        (5, 2, 0),
        (6, 2, 0),
        (7, 2, 2),  # 21 partidos en 11 rondas: la ronda final de 1 mesa obliga por palomar >= 1 descanso seguido
        (7, 3, 0),
        (8, 3, 0),
        (9, 3, 0),
        (10, 4, 0),
    ],
)
def test_descansos_equitativos(num_jugadores, max_mesas, max_rachas_extra):
    jugadores = [f"J{i}" for i in range(1, num_jugadores + 1)]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=max_mesas)

    descansos = {j: 0 for j in jugadores}
    racha = {j: 0 for j in jugadores}
    rachas_extra = 0
    cruces = []

    for ronda in fixture:
        for p in ronda['partidos']:
            cruces.append(tuple(sorted([p['jugador1'], p['jugador2']])))

        desc_set = set(ronda['descansan'])
        for j in jugadores:
            if j in desc_set:
                descansos[j] += 1
                racha[j] += 1
                if racha[j] > 1:
                    rachas_extra += (racha[j] - 1)
            else:
                racha[j] = 0

        # En todo momento la diferencia de descansos acumulados entre jugadores es como máximo 1
        assert max(descansos.values()) - min(descansos.values()) <= 1, (
            f"Desequilibrio de descansos en ronda {ronda['numero']}: {descansos}"
        )

    assert rachas_extra <= max_rachas_extra, (
        f"Demasiados descansos consecutivos ({rachas_extra} > {max_rachas_extra}) en {num_jugadores}J/{max_mesas}M"
    )

    # Todos los cruces únicos completos y mismo total de descansos al final de la vuelta
    esperados = num_jugadores * (num_jugadores - 1) // 2
    assert len(cruces) == esperados
    assert len(set(cruces)) == esperados
    assert max(descansos.values()) == min(descansos.values())


# TEST 17: Fin de vuelta libre permite nueva vuelta con /api/avanzar (cámara), pero con podio lo protege
def test_fin_vuelta_libre_y_nueva_vuelta(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO", "GABI"]
    client.post('/api/iniciar', json={'max_mesas': 2})

    # Completamos la vuelta sin cargar resultados
    for _ in range(len(estado_global['fixture'])):
        client.post('/api/avanzar')
    assert estado_global['estado'] == 'finalizado'
    assert estado_global['hay_resultados'] is False
    assert estado_global['numero_vuelta'] == 1

    # Un nuevo /api/avanzar (ej. cámara) arranca automáticamente la vuelta 2
    client.post('/api/avanzar')
    assert estado_global['estado'] == 'jugando'
    assert estado_global['numero_vuelta'] == 2
    assert estado_global['ronda_actual_idx'] == 0

    # Si cargamos al menos un resultado, el podio final NO se borra con /api/avanzar
    mesa = estado_global['ronda_actual']['partidos'][0]['mesa']
    client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': 2, 'res2': 0})
    for _ in range(len(estado_global['fixture'])):
        client.post('/api/avanzar')
    assert estado_global['estado'] == 'finalizado'
    assert estado_global['hay_resultados'] is True

    client.post('/api/avanzar')
    assert estado_global['estado'] == 'finalizado'
    assert estado_global['numero_vuelta'] == 2

    # Pero el botón explícito /api/nueva_vuelta sí arranca la vuelta 3
    res = client.post('/api/nueva_vuelta')
    assert res.status_code == 200
    assert estado_global['estado'] == 'jugando'
    assert estado_global['numero_vuelta'] == 3
    assert estado_global['hay_resultados'] is False


# TEST 18: Sumar un jugador en vivo no rompe el ciclo ni repite cruces ya jugados
def test_sumar_jugador_en_vivo_sin_repetir_cruces(client):
    estado_global['jugadores'] = ["A", "B", "C", "D"]
    client.post('/api/iniciar', json={'max_mesas': 2})

    # Avanzamos a ronda 2 (ronda 1 ya jugada, ronda 2 en curso)
    client.post('/api/avanzar')
    ronda1_antes = [dict(p) for p in estado_global['fixture'][0]['partidos']]
    ronda2_antes = [dict(p) for p in estado_global['fixture'][1]['partidos']]

    # Llega E tarde con apodo
    res = client.post('/api/agregar_jugador', json={'jugador': 'E', 'apodo': 'El Tarde'})
    assert res.status_code == 200
    assert "E" in estado_global['jugadores']
    assert estado_global['apodos']['E'] == 'El Tarde'

    # Las rondas ya jugadas y la actual conservan sus partidos intactos
    assert estado_global['fixture'][0]['partidos'] == ronda1_antes
    assert estado_global['fixture'][1]['partidos'] == ronda2_antes
    assert "E" in estado_global['ronda_actual']['descansan']

    # El recién llegado debe entrar a jugar inmediatamente en la ronda siguiente
    prox_jugadores = {
        j for p in estado_global['fixture'][2]['partidos'] for j in (p['jugador1'], p['jugador2'])
    }
    assert "E" in prox_jugadores

    # En todo el fixture completo: cero repeticiones en partidos oficiales y los 10 cruces únicos completos
    cruces_oficiales = [
        tuple(sorted([p['jugador1'], p['jugador2']]))
        for ronda in estado_global['fixture']
        for p in ronda['partidos']
        if not p.get('amistoso')
    ]
    assert len(cruces_oficiales) == len(set(cruces_oficiales)), "Se repitió un cruce oficial tras sumar jugador en vivo"
    assert len(cruces_oficiales) == 10, f"Debían quedar 10 cruces oficiales para 5 jugadores, quedaron {len(cruces_oficiales)}"

    # En modo libre, todas las rondas futuras ocupan las 2 mesas (con 5 jugadores solo descansa 1)
    for ronda in estado_global['fixture'][2:]:
        assert len(ronda['partidos']) == 2
        assert len(ronda['descansan']) == 1


# TEST 19: Retirar un jugador en vivo limpia rondas futuras sin romper las pasadas
def test_retirar_jugador_en_vivo(client):
    estado_global['jugadores'] = ["A", "B", "C", "D", "E"]
    client.post('/api/iniciar', json={'max_mesas': 2})
    client.post('/api/avanzar')

    res = client.post('/api/retirar_en_juego', json={'jugador': 'E'})
    assert res.status_code == 200
    assert "E" not in estado_global['jugadores']

    # E no aparece en ninguna ronda futura
    for ronda in estado_global['fixture'][estado_global['ronda_actual_idx'] + 1:]:
        assert "E" not in ronda['descansan']
        for p in ronda['partidos']:
            assert "E" not in (p['jugador1'], p['jugador2'])
        # Con 4 jugadores y 2 mesas en modo libre, nadie queda mirando
        assert len(ronda['partidos']) == 2
        assert len(ronda['descansan']) == 0

    # Ningún cruce oficial se repite y los 4 restantes completan sus 6 cruces entre sí
    cruces_oficiales = [
        tuple(sorted([p['jugador1'], p['jugador2']]))
        for ronda in estado_global['fixture']
        for p in ronda['partidos']
        if not p.get('amistoso')
    ]
    assert len(cruces_oficiales) == len(set(cruces_oficiales))
    cruces_restantes = {c for c in cruces_oficiales if 'E' not in c}
    assert len(cruces_restantes) == 6

    # No permite bajar de 2 jugadores activos
    client.post('/api/retirar_en_juego', json={'jugador': 'D'})
    client.post('/api/retirar_en_juego', json={'jugador': 'C'})
    bad = client.post('/api/retirar_en_juego', json={'jugador': 'B'})
    assert bad.status_code == 400


# TEST 20: Catálogo editable de habituales y apodos + persistencia en jugadores.json
def test_habituales_y_apodos(client, tmp_path):
    res = client.post('/api/habituales/guardar', json={'jugador': 'marcos', 'apodo': 'El Zurdo'})
    assert res.status_code == 200
    assert estado_global['habituales']['MARCOS'] == 'El Zurdo'
    assert estado_global['apodos']['MARCOS'] == 'El Zurdo'

    # Persistencia en disco
    ruta = str(tmp_path / "jugadores_test.json")
    guardar_habituales(estado_global['habituales'], ruta=ruta)
    cargados = cargar_habituales(ruta=ruta)
    assert cargados['MARCOS'] == 'El Zurdo'

    # Eliminación de habitual
    res_del = client.post('/api/habituales/eliminar', json={'jugador': 'MARCOS'})
    assert res_del.status_code == 200
    assert 'MARCOS' not in estado_global['habituales']


# TEST 21: Formato de sets configurable (al mejor de 3 / al mejor de 5) y tabla parcial en TV
def test_formato_sets_y_tabla_parcial(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO", "GABI"]
    res = client.post('/api/iniciar', json={'max_mesas': 2, 'max_sets': 3})
    assert res.status_code == 200
    assert estado_global['max_sets'] == 3
    assert estado_global['mostrar_tabla'] is False

    # Guardamos un resultado al mejor de 5 (3 - 2)
    partido = estado_global['ronda_actual']['partidos'][0]
    client.post('/api/guardar_resultado', json={'mesa': partido['mesa'], 'res1': 3, 'res2': 2})
    assert partido['ganador'] == partido['jugador1']

    # Activamos la tabla parcial en TV
    r_on = client.post('/api/toggle_tabla')
    assert r_on.status_code == 200
    assert estado_global['mostrar_tabla'] is True
    assert estado_global['posiciones'][0]['jugador'] == partido['jugador1']
    assert estado_global['posiciones'][0]['stats']['sets_favor'] == 3

    # Al avanzar de ronda, la tabla se oculta automáticamente para mostrar la nueva ronda
    client.post('/api/avanzar')
    assert estado_global['mostrar_tabla'] is False


# TEST 22: Remezclar seguro en Ronda 1 y en Ronda 2+ (sin repetir jamás partidos ya jugados)
def test_remezclar_seguro_en_cualquier_ronda(client):
    estado_global['jugadores'] = ["A", "B", "C", "D", "E", "F"]
    client.post('/api/iniciar', json={'max_mesas': 3})

    # Remezcla en Ronda 1 (sin resultados): mantiene los 15 cruces únicos
    r1 = client.post('/api/remezclar')
    assert r1.status_code == 200
    cruces_r1 = [
        tuple(sorted([p['jugador1'], p['jugador2']]))
        for r in estado_global['fixture']
        for p in r['partidos']
    ]
    assert len(cruces_r1) == 15 and len(set(cruces_r1)) == 15

    # Avanzamos a Ronda 3 (Rondas 1 y 2 ya jugadas) y remezclamos
    client.post('/api/avanzar')
    client.post('/api/avanzar')
    rondas_pasadas_antes = [
        [dict(p) for p in estado_global['fixture'][0]['partidos']],
        [dict(p) for p in estado_global['fixture'][1]['partidos']],
    ]

    r3 = client.post('/api/remezclar')
    assert r3.status_code == 200
    assert estado_global['fixture'][0]['partidos'] == rondas_pasadas_antes[0]
    assert estado_global['fixture'][1]['partidos'] == rondas_pasadas_antes[1]

    # En todo el fixture completo: cero repeticiones y los 15 cruces completos
    cruces_despues = [
        tuple(sorted([p['jugador1'], p['jugador2']]))
        for r in estado_global['fixture']
        for p in r['partidos']
    ]
    assert len(cruces_despues) == 15
    assert len(set(cruces_despues)) == 15

    # Si ya se cargó un resultado en la ronda actual, la ronda actual también queda intacta
    mesa = estado_global['ronda_actual']['partidos'][0]['mesa']
    client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': 2, 'res2': 0})
    ronda_actual_antes = [dict(p) for p in estado_global['ronda_actual']['partidos']]

    client.post('/api/remezclar')
    assert estado_global['ronda_actual']['partidos'] == ronda_actual_antes
    cruces_finales = [
        tuple(sorted([p['jugador1'], p['jugador2']]))
        for r in estado_global['fixture']
        for p in r['partidos']
    ]
    assert len(cruces_finales) == 15 and len(set(cruces_finales)) == 15


# TEST 23: Verificar que la fuente local Barlow Condensed y el manifest PWA existan offline
def test_fuente_local_offline_presente():
    for fname in (
        'BarlowCondensed-700-latin.woff2',
        'BarlowCondensed-800-latin.woff2',
    ):
        ruta = os.path.join('static', 'fonts', fname)
        assert os.path.exists(ruta), f"Falta fuente offline: {ruta}"
        assert os.path.getsize(ruta) > 5000

    with app.test_client() as c:
        r_manifest = c.get('/static/manifest.json')
        assert r_manifest.status_code == 200
        manifest = r_manifest.get_json()
        assert manifest['start_url'] == '/admin'
        assert manifest['display'] == 'standalone'


# TEST 24: Versionado de estado con session_id, 304 Not Modified y caché de recursos estáticos
def test_api_estado_version_y_304(client):
    r1 = client.get('/api/estado')
    assert r1.status_code == 200
    datos1 = r1.get_json()
    v1 = datos1['version']
    s1 = datos1['session_id']
    assert s1
    assert r1.headers.get('ETag') == f'"{s1}-{v1}"'

    # Si el cliente consulta con la misma versión y sesión, responde 304 sin payload
    r_304_query = client.get(f'/api/estado?v={v1}&s={s1}')
    assert r_304_query.status_code == 304
    assert r_304_query.data == b''

    # Compatibilidad con query ?v=<version> sin parámetro s
    r_304_compat = client.get(f'/api/estado?v={v1}')
    assert r_304_compat.status_code == 304

    r_304_etag = client.get('/api/estado', headers={'If-None-Match': f'"{s1}-{v1}"'})
    assert r_304_etag.status_code == 304

    # Si el cliente trae otra session_id (ej. tras reinicio del servidor), nunca devuelve 304 falso
    r_otra_sesion = client.get(f'/api/estado?v={v1}&s=sesion_vieja')
    assert r_otra_sesion.status_code == 200
    assert r_otra_sesion.get_json()['session_id'] == s1

    # Cualquier cambio en el estado incrementa version y vuelve a responder 200 OK
    client.post('/api/agregar_jugador', json={'jugador': 'ADRIAN'})
    r2 = client.get(f'/api/estado?v={v1}&s={s1}')
    assert r2.status_code == 200
    v2 = r2.get_json()['version']
    assert v2 > v1

    # Recursos estáticos se sirven con caché larga (24 h)
    r_font = client.get('/static/fonts/BarlowCondensed-800-latin.woff2')
    assert r_font.status_code == 200
    assert 'max-age=86400' in (r_font.headers.get('Cache-Control') or '')


# TEST 25: Avisos en pantalla al sumar/retirar jugadores en vivo y remezclar
def test_avisos_en_vivo(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO"]
    client.post('/api/iniciar', json={'max_mesas': 1})
    assert estado_global['aviso'] is None

    # Sumar jugador en vivo emite aviso success
    client.post('/api/agregar_jugador', json={'jugador': 'MARCOS'})
    aviso1 = estado_global['aviso']
    assert aviso1 is not None
    assert aviso1['tipo'] == 'success'
    assert 'MARCOS' in aviso1['texto']

    # Retirar jugador emite aviso warn con ID mayor
    client.post('/api/retirar_en_juego', json={'jugador': 'MARCOS'})
    aviso2 = estado_global['aviso']
    assert aviso2['id'] > aviso1['id']
    assert aviso2['tipo'] == 'warn'
    assert 'MARCOS' in aviso2['texto']

    # Remezclar emite aviso info con ID mayor
    client.post('/api/remezclar')
    aviso3 = estado_global['aviso']
    assert aviso3['id'] > aviso2['id']
    assert aviso3['tipo'] == 'info'


# TEST 26: Desempate jugando (1 vs 1 en 1º puesto y en 3º puesto) y sin falsos positivos
def test_desempate_1_vs_1_y_sin_empate(client):
    # Sin empate en Top 3: no debe ofrecer desempate
    pos_claras = [
        {"jugador": "A", "stats": {"victorias": 3, "sets_favor": 6}},
        {"jugador": "B", "stats": {"victorias": 2, "sets_favor": 4}},
        {"jugador": "C", "stats": {"victorias": 1, "sets_favor": 2}},
    ]
    assert detectar_empate_podio(pos_claras, hay_resultados=True) is None

    # Empate en 1º puesto (A y B) y también en 3º puesto (C y D)
    estado_global['estado'] = 'finalizado'
    estado_global['hay_resultados'] = True
    estado_global['jugadores'] = ["A", "B", "C", "D"]
    estado_global['posiciones'] = [
        {"jugador": "A", "stats": {"victorias": 2, "sets_favor": 4}},
        {"jugador": "B", "stats": {"victorias": 2, "sets_favor": 4}},
        {"jugador": "C", "stats": {"victorias": 1, "sets_favor": 2}},
        {"jugador": "D", "stats": {"victorias": 1, "sets_favor": 2}},
    ]
    estado_global['empate_podio'] = detectar_empate_podio(estado_global['posiciones'], True)
    assert estado_global['empate_podio'] == {"puesto": 1, "jugadores": ["A", "B"], "formato": "1 vs 1"}

    # Iniciamos desempate del 1º puesto
    res = client.post('/api/iniciar_desempate')
    assert res.status_code == 200
    assert estado_global['estado'] == 'jugando'
    assert estado_global['en_desempate'] is True
    assert len(estado_global['fixture']) == 1

    # Gana B el 1 vs 1
    p = estado_global['ronda_actual']['partidos'][0]
    r1, r2 = (2, 0) if p['jugador1'] == 'B' else (0, 2)
    client.post('/api/guardar_resultado', json={'mesa': p['mesa'], 'res1': r1, 'res2': r2})
    client.post('/api/avanzar')

    assert estado_global['estado'] == 'finalizado'
    assert estado_global['en_desempate'] is False
    assert estado_global['posiciones'][0]['jugador'] == 'B'
    assert estado_global['posiciones'][1]['jugador'] == 'A'

    # Ahora automáticamente detecta el empate pendiente en el 3º puesto (C y D)
    assert estado_global['empate_podio'] == {"puesto": 3, "jugadores": ["C", "D"], "formato": "1 vs 1"}

    # Jugamos el desempate por el 3º puesto y gana D
    client.post('/api/iniciar_desempate')
    p3 = estado_global['ronda_actual']['partidos'][0]
    r1, r2 = (2, 1) if p3['jugador1'] == 'D' else (1, 2)
    client.post('/api/guardar_resultado', json={'mesa': p3['mesa'], 'res1': r1, 'res2': r2})
    client.post('/api/avanzar')

    assert [x['jugador'] for x in estado_global['posiciones']] == ['B', 'A', 'D', 'C']
    assert estado_global['empate_podio'] is None

    # Si ya no hay empate, /api/iniciar_desempate responde 400
    assert client.post('/api/iniciar_desempate').status_code == 400


# TEST 27: Triple empate en el 1º puesto genera Triangular automático
def test_desempate_triangular_triple_empate(client):
    estado_global['estado'] = 'finalizado'
    estado_global['hay_resultados'] = True
    estado_global['max_mesas'] = 2
    estado_global['jugadores'] = ["A", "B", "C", "D"]
    estado_global['posiciones'] = [
        {"jugador": "A", "stats": {"victorias": 2, "sets_favor": 4}},
        {"jugador": "B", "stats": {"victorias": 2, "sets_favor": 4}},
        {"jugador": "C", "stats": {"victorias": 2, "sets_favor": 4}},
        {"jugador": "D", "stats": {"victorias": 0, "sets_favor": 0}},
    ]
    estado_global['empate_podio'] = detectar_empate_podio(estado_global['posiciones'], True)
    assert estado_global['empate_podio'] == {"puesto": 1, "jugadores": ["A", "B", "C"], "formato": "Triangular"}

    res = client.post('/api/iniciar_desempate')
    assert res.status_code == 200
    assert len(estado_global['fixture']) == 3

    # Simulamos que C gana todos (2-0), A le gana a B (2-1)
    orden_fuerza = {'C': 3, 'A': 2, 'B': 1}
    for _ in range(3):
        p = estado_global['ronda_actual']['partidos'][0]
        if orden_fuerza[p['jugador1']] > orden_fuerza[p['jugador2']]:
            client.post('/api/guardar_resultado', json={'mesa': p['mesa'], 'res1': 2, 'res2': 0})
        else:
            client.post('/api/guardar_resultado', json={'mesa': p['mesa'], 'res1': 0, 'res2': 2})
        client.post('/api/avanzar')

    assert estado_global['estado'] == 'finalizado'
    assert [x['jugador'] for x in estado_global['posiciones']] == ['C', 'A', 'B', 'D']
    assert estado_global['empate_podio'] is None


# TEST 28: Compresión gzip cacheada en RAM para HTML y JSON (y sin recomprimir binarios estáticos)
def test_gzip_y_cache_en_ram(client):
    # HTML /admin comprimido vs plano
    r_raw = client.get('/admin')
    r_gz = client.get('/admin', headers={'Accept-Encoding': 'gzip, deflate'})
    assert r_raw.status_code == 200 and r_gz.status_code == 200
    assert r_gz.headers.get('Content-Encoding') == 'gzip'
    assert len(r_gz.data) < len(r_raw.data) * 0.4
    assert gzip.decompress(r_gz.data) == r_raw.data

    # HTML / comprimido
    r_tv = client.get('/', headers={'Accept-Encoding': 'gzip'})
    assert r_tv.status_code == 200
    assert r_tv.headers.get('Content-Encoding') == 'gzip'
    assert b'LA MESITA' in gzip.decompress(r_tv.data)

    # /api/estado comprimido en RAM
    estado_raw = client.get('/api/estado')
    estado_gz = client.get('/api/estado', headers={'Accept-Encoding': 'gzip'})
    assert estado_gz.headers.get('Content-Encoding') == 'gzip'
    assert len(estado_gz.data) < len(estado_raw.data)
    assert json.loads(gzip.decompress(estado_gz.data).decode('utf-8')) == estado_raw.get_json()

    # Archivos ya comprimidos (.woff2, .png) NO deben llevar Content-Encoding: gzip
    r_font = client.get('/static/fonts/BarlowCondensed-800-latin.woff2', headers={'Accept-Encoding': 'gzip'})
    assert r_font.status_code == 200
    assert r_font.headers.get('Content-Encoding') is None


# TEST 29: Respuestas en 1 solo viaje (POST devuelve estado) y concurrencia segura en toques rápidos
def test_post_un_viaje_y_concurrencia_rapida(client):
    r_add = client.post('/api/agregar_jugador', json={'jugador': 'ADRIAN'})
    assert r_add.status_code == 200
    data = r_add.get_json()
    assert data['status'] == 'ok'
    assert 'estado' in data
    assert 'ADRIAN' in data['estado']['jugadores']

    # Concurrencia real de 6 altas simultáneas
    errores = []
    def agregar(nombre):
        try:
            with app.test_client() as c:
                resp = c.post('/api/agregar_jugador', json={'jugador': nombre})
                assert resp.status_code == 200
        except Exception as exc:
            errores.append(exc)

    hilos = [threading.Thread(target=agregar, args=(f'JUG{i}',)) for i in range(1, 7)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()

    assert not errores
    for i in range(1, 7):
        assert f'JUG{i}' in estado_global['jugadores']

    # guardar_resultado devuelve respuesta compacta con version, session_id y hay_resultados
    client.post('/api/iniciar', json={'max_mesas': 2})
    mesa = estado_global['ronda_actual']['partidos'][0]['mesa']
    r_res = client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': 2, 'res2': 0})
    d_res = r_res.get_json()
    assert d_res['status'] == 'ok'
    assert 'estado' not in d_res
    assert d_res['hay_resultados'] is True
    assert d_res['version'] == estado_global['version']
    assert d_res['session_id'] == estado_global['session_id']


# TEST 30: HTTP/1.1 Keep-Alive real con reutilización de socket, 304, POST gzip y timeout configurado
def test_http11_keepalive_real():
    assert KeepAliveRequestHandler.protocol_version == "HTTP/1.1"
    assert KeepAliveRequestHandler.timeout == 20
    assert KeepAliveRequestHandler.disable_nagle_algorithm is True

    server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=KeepAliveRequestHandler)
    puerto = server.server_port
    hilo = threading.Thread(target=server.serve_forever, daemon=True)
    hilo.start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', puerto, timeout=5)

        # 1) GET /api/estado con gzip
        conn.request('GET', '/api/estado', headers={'Accept-Encoding': 'gzip'})
        r1 = conn.getresponse()
        body1 = gzip.decompress(r1.read())
        assert r1.status == 200
        sock_fileno = conn.sock.fileno()
        d1 = json.loads(body1.decode('utf-8'))

        # 2) GET /api/estado?v=...&s=... -> 304 reutilizando el MISMO socket Keep-Alive
        conn.request('GET', f"/api/estado?v={d1['version']}&s={d1['session_id']}", headers={'Accept-Encoding': 'gzip'})
        r2 = conn.getresponse()
        body2 = r2.read()
        assert r2.status == 304
        assert body2 == b''
        assert conn.sock.fileno() == sock_fileno

        # 3) POST /api/agregar_jugador con gzip reutilizando el MISMO socket
        payload = json.dumps({'jugador': 'LUIGGI'}).encode('utf-8')
        conn.request(
            'POST',
            '/api/agregar_jugador',
            body=payload,
            headers={'Content-Type': 'application/json', 'Accept-Encoding': 'gzip'},
        )
        r3 = conn.getresponse()
        raw3 = r3.read()
        if r3.getheader('Content-Encoding') == 'gzip':
            raw3 = gzip.decompress(raw3)
        d3 = json.loads(raw3.decode('utf-8'))
        assert r3.status == 200
        assert 'LUIGGI' in d3['estado']['jugadores']
        assert conn.sock.fileno() == sock_fileno

        # 4) GET /admin comprimido reutilizando el MISMO socket
        conn.request('GET', '/admin', headers={'Accept-Encoding': 'gzip'})
        r4 = conn.getresponse()
        body4 = gzip.decompress(r4.read())
        assert r4.status == 200
        assert b'La Mesita Admin' in body4
        assert conn.sock.fileno() == sock_fileno

        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        hilo.join(timeout=2)


# TEST 31: Relleno inteligente de mesas libres en modo libre y protección en modo torneo
def test_relleno_mesas_libres_y_proteccion_torneo(client):
    # 8 jugadores en 3 mesas = 28 partidos (9 rondas de 3 + 1 ronda final incompleta que en modo libre se rellena)
    estado_global['jugadores'] = ["J1", "J2", "J3", "J4", "J5", "J6", "J7", "J8"]
    client.post('/api/iniciar', json={'max_mesas': 3})

    # En modo libre, TODAS las rondas ocupan las 3 mesas (nunca quedan mesas vacías)
    for ronda in estado_global['fixture']:
        assert len(ronda['partidos']) == 3
        assert len(ronda['descansan']) == 2

    # Existen exactamente 28 partidos oficiales únicos + 2 amistosos de relleno en la última ronda
    oficiales = [p for r in estado_global['fixture'] for p in r['partidos'] if not p.get('amistoso')]
    amistosos = [p for r in estado_global['fixture'] for p in r['partidos'] if p.get('amistoso')]
    assert len(oficiales) == 28
    assert len(amistosos) == 2

    # Si alguien carga un set (se activa modo torneo), los amistosos futuros se limpian automáticamente
    mesa = estado_global['ronda_actual']['partidos'][0]['mesa']
    client.post('/api/guardar_resultado', json={'mesa': mesa, 'res1': 2, 'res2': 0})
    assert estado_global['hay_resultados'] is True
    amistosos_futuros = [
        p for r in estado_global['fixture'][1:] for p in r['partidos'] if p.get('amistoso')
    ]
    assert len(amistosos_futuros) == 0

    # Y calcular_posiciones ignora cualquier partido marcado como amistoso
    fixture_mixto = [{
        "numero": 1,
        "partidos": [
            {"mesa": 1, "jugador1": "A", "jugador2": "B", "res1": 2, "res2": 0, "ganador": "A"},
            {"mesa": 2, "jugador1": "C", "jugador2": "D", "res1": 2, "res2": 0, "ganador": "C", "amistoso": True},
        ],
        "descansan": [],
    }]
    pos = {x['jugador']: x['stats'] for x in calcular_posiciones(fixture_mixto)}
    assert pos['A']['victorias'] == 1 and pos['A']['sets_favor'] == 2
    assert pos['C']['victorias'] == 0 and pos['C']['sets_favor'] == 0


# TEST 32: Endpoint /api/diagnostico para descargar diagnostico_club.txt desde /admin sin GitHub
def test_api_diagnostico_descarga(client, tmp_path, monkeypatch):
    import app as app_mod

    ruta_fake = str(tmp_path / "diagnostico_club.txt")
    monkeypatch.setattr(app_mod, 'DIAG_FILE', ruta_fake)

    # Si todavía no se generó el archivo, responde 404 claro
    r_missing = client.get('/api/diagnostico')
    assert r_missing.status_code == 404

    # Si existe, lo devuelve descargable (plano y comprimido con gzip)
    with open(ruta_fake, 'w', encoding='utf-8') as f:
        f.write("DIAGNOSTICO DE PRUEBA " * 40)

    r_ok = client.get('/api/diagnostico')
    assert r_ok.status_code == 200
    assert 'diagnostico_club.txt' in (r_ok.headers.get('Content-Disposition') or '')
    assert b'DIAGNOSTICO DE PRUEBA' in r_ok.data

    r_gz = client.get('/api/diagnostico', headers={'Accept-Encoding': 'gzip'})
    assert r_gz.status_code == 200
    assert r_gz.headers.get('Content-Encoding') == 'gzip'
    assert b'DIAGNOSTICO DE PRUEBA' in gzip.decompress(r_gz.data)


# TEST 33: Guardar resultado en partido amistoso se rechaza limpiamente sin activar modo torneo
def test_guardar_resultado_rechaza_amistoso(client):
    estado_global['jugadores'] = ["J1", "J2", "J3", "J4", "J5", "J6", "J7", "J8"]
    client.post('/api/iniciar', json={'max_mesas': 3})

    # Avanzamos hasta la última ronda donde hay amistosos de relleno
    while estado_global['ronda_actual_idx'] < len(estado_global['fixture']) - 1:
        client.post('/api/avanzar')

    amistoso = next((p for p in estado_global['ronda_actual']['partidos'] if p.get('amistoso')), None)
    assert amistoso is not None

    r_bad = client.post('/api/guardar_resultado', json={'mesa': amistoso['mesa'], 'res1': 2, 'res2': 0})
    assert r_bad.status_code == 400
    assert estado_global['hay_resultados'] is False
    assert amistoso.get('ganador') is None
    assert amistoso.get('res1') is None


# TEST 34: Verificación de mejoras de prolijidad en templates (sin cronómetro, con cámara/doble toque/pills)
def test_mejoras_prolijidad_templates():
    with open('templates/pantalla.html', 'r', encoding='utf-8') as f:
        tv = f.read()
    assert 'cam-status' in tv
    assert 'actualizarTickerContinuo' in tv
    assert 'actualizarCardPuntajeEnSitio' in tv
    assert 'liberarCamaraYProgramarReconexion' in tv
    assert 'proxima-grid' in tv

    with open('templates/admin.html', 'r', encoding='utf-8') as f:
        adm = f.read()
    assert 'confirmarDobleToque' in adm
    assert 'pills-mesas' in adm
    assert 'pills-sets' in adm
    assert 'procesarColaMesa' in adm
    assert 'podio-admin-row' in adm
    # En admin.html no usamos flex gap en CSS (compatibilidad Samsung S4 Mini Chrome 55-79)
    css_adm = adm.split('<style>')[1].split('</style>')[0]
    assert re.search(r'(^|[;\s{])gap\s*:', css_adm) is None
    assert 'qr-wifi' in tv
    assert 'ejecutarAccionTeclado' in tv
    assert 'sin-senal' in tv
    assert 'usarPresetTicker' in adm
    assert 'limpiarListaSetup' in adm


# TEST 35: /api/limpiar_jugadores funciona en lobby, se bloquea jugando y calcular_posiciones incluye G-P
def test_limpiar_jugadores_y_record_gp(client):
    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO"]
    r_ok = client.post('/api/limpiar_jugadores')
    assert r_ok.status_code == 200
    assert estado_global['jugadores'] == []

    estado_global['jugadores'] = ["ADRIAN", "EMI", "LEO", "GABI"]
    client.post('/api/iniciar', json={'max_mesas': 2})
    r_forb = client.post('/api/limpiar_jugadores')
    assert r_forb.status_code == 403
    assert len(estado_global['jugadores']) == 4

    p = estado_global['ronda_actual']['partidos'][0]
    client.post('/api/guardar_resultado', json={'mesa': p['mesa'], 'res1': 2, 'res2': 1})
    pos = {x['jugador']: x['stats'] for x in estado_global['posiciones']}
    assert pos[p['jugador1']]['victorias'] == 1
    assert pos[p['jugador1']]['derrotas'] == 0
    assert pos[p['jugador1']]['sets_favor'] == 2
    assert pos[p['jugador1']]['sets_contra'] == 1
    assert pos[p['jugador2']]['victorias'] == 0
    assert pos[p['jugador2']]['derrotas'] == 1
    assert pos[p['jugador2']]['sets_favor'] == 1
    assert pos[p['jugador2']]['sets_contra'] == 2


# TEST 36: Caché completa de /static/ en RAM (gzip para JS/JSON, sin recomprimir binarios, ETag 304 y path seguro)
def test_static_precargado_en_ram(client):
    import app as app_mod

    for esperado in ('Logo-LMI.png', 'manifest.json', 'js/qrious.min.js', 'fonts/BarlowCondensed-800-latin.woff2'):
        assert esperado in app_mod._cache_static, f"Falta precargar en RAM: {esperado}"

    # JS se sirve comprimido con gzip + ETag + Cache-Control 24h
    r_js_raw = client.get('/static/js/qrious.min.js')
    r_js_gz = client.get('/static/js/qrious.min.js', headers={'Accept-Encoding': 'gzip'})
    assert r_js_raw.status_code == 200 and r_js_gz.status_code == 200
    assert r_js_gz.headers.get('Content-Encoding') == 'gzip'
    assert gzip.decompress(r_js_gz.data) == r_js_raw.data
    assert 'max-age=86400' in (r_js_gz.headers.get('Cache-Control') or '')

    etag = r_js_gz.headers.get('ETag')
    assert etag
    r_304 = client.get('/static/js/qrious.min.js', headers={'If-None-Match': etag})
    assert r_304.status_code == 304

    # PNG y WOFF2 se sirven desde RAM sin recomprimir
    r_png = client.get('/static/Logo-LMI.png', headers={'Accept-Encoding': 'gzip'})
    assert r_png.status_code == 200
    assert r_png.headers.get('Content-Encoding') is None

    # Bloqueo de path traversal fuera de static/
    r_bad = client.get('/static/../app.py')
    assert r_bad.status_code == 404


# TEST 37: Rachas activas (>= 3 victorias seguidas), Duelo de Punteros (#1 vs #2) y hooks del pack épico
def test_rachas_duelo_punteros_y_pack_epico(client):
    import app as app_mod

    fixture_sim = [
        {"numero": 1, "partidos": [
            {"mesa": 1, "jugador1": "A", "jugador2": "C", "res1": 2, "res2": 0, "ganador": "A"},
            {"mesa": 2, "jugador1": "B", "jugador2": "D", "res1": 2, "res2": 0, "ganador": "B"},
        ], "descansan": []},
        {"numero": 2, "partidos": [
            {"mesa": 1, "jugador1": "A", "jugador2": "D", "res1": 2, "res2": 0, "ganador": "A"},
            {"mesa": 2, "jugador1": "B", "jugador2": "C", "res1": 2, "res2": 1, "ganador": "B"},
        ], "descansan": []},
        {"numero": 3, "partidos": [
            {"mesa": 1, "jugador1": "A", "jugador2": "B"},
            {"mesa": 2, "jugador1": "C", "jugador2": "D"},
        ], "descansan": []},
    ]

    # En Ronda 3 se enfrentan #1 (A: 2V 4S) vs #2 (B: 2V 4S) en Mesa 1 -> Duelo de Punteros!
    assert app_mod.detectar_mesa_destacada(fixture_sim, 2, en_desempate=False) == 1
    assert app_mod.detectar_mesa_destacada(fixture_sim, 0, en_desempate=False) is None
    assert app_mod.detectar_mesa_destacada(fixture_sim, 2, en_desempate=True) is None

    # A gana su 3er partido al hilo -> entra en racha x3; B se queda en 0 al perder
    fixture_sim[2]['partidos'][0].update({'res1': 2, 'res2': 0, 'ganador': 'A'})
    rachas = app_mod.calcular_rachas(fixture_sim)
    assert rachas == {'A': 3}

    # Verificamos presencia de las 6 animaciones épicas en pantalla.html (y 0 sintaxis ES2020)
    with open('templates/pantalla.html', 'r', encoding='utf-8') as f:
        tv = f.read()
    for token in ('anim-pesado', 'choqueRealIzq', 'victoria-destello', 'destacado-badge', 'racha-pill', 'modo-desempate', 'lanzarConfetiLiviano'):
        assert token in tv, f"Falta {token} en pantalla.html"
