import pytest
from app import app, generar_fixture_perfecto, estado_global

# ESTO PREPARA UN "CLIENTE FALSO" PARA SIMULAR PETICIONES SIN ABRIR CHROME
@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as client:
        yield client

# TEST 1: Probar la matemática pura (El corazón de tu app)
def test_generar_fixture_basico():
    jugadores = ["JULIAN1", "ADRIAN", "EMI", "LEO", "LUIGGI"]
    # Probamos con 5 jugadores en 2 mesas
    fixture = generar_fixture_perfecto(jugadores, max_mesas=2)
    
    # Verificamos que se haya creado el fixture
    assert len(fixture) > 0
    
    # En la primera ronda, si hay 5 jugadores y 2 mesas, 
    # tiene que haber exactamente 2 partidos (4 jugadores) y 1 descansando
    primera_ronda = fixture[0]
    assert len(primera_ronda['partidos']) == 2
    assert len(primera_ronda['descansan']) == 1

# TEST 2: Probar la API de agregar jugadores
def test_api_agregar_jugador(client):
    # Limpiamos el estado global antes de la prueba
    estado_global['jugadores'] = []
    
    # Simulamos que el admin manda un POST desde el celular
    respuesta = client.post('/api/agregar_jugador', json={'jugador': 'SANTI'})
    
    # Verificamos que el servidor respondió OK (200)
    assert respuesta.status_code == 200
    # Verificamos que SANTI entró a la lista global
    assert "SANTI" in estado_global['jugadores']

# TEST 3: Probar que el torneo no inicie si hay menos de 2 jugadores
def test_api_iniciar_torneo_sin_jugadores(client):
    estado_global['jugadores'] = ["SOLO_UNO"]
    
    respuesta = client.post('/api/iniciar', json={'max_mesas': 4})
    
    # Debería rebotar con un error 400 (Bad Request)
    assert respuesta.status_code == 400
    
    datos = respuesta.get_json()
    assert datos['error'] == "Faltan jugadores"


# TEST 4: Probar que un jugador se borre correctamente
def test_api_quitar_jugador(client):
    estado_global['jugadores'] = ["JULIAN1", "EMI", "LEO"]
    
    # Simulamos que lo borramos desde el admin
    respuesta = client.post('/api/quitar_jugador', json={'jugador': 'EMI'})
    
    assert respuesta.status_code == 200
    assert "EMI" not in estado_global['jugadores']
    assert "JULIAN1" in estado_global['jugadores']
    assert len(estado_global['jugadores']) == 2

# TEST 5: Probar la lógica del Podio Final y el orden de posiciones
from app import calcular_posiciones
def test_calcular_posiciones():
    # Simulamos un mini torneo ya jugado
    fixture_simulado = [
        {
            'partidos': [
                # ADRIAN gana 2-0 (2 victorias, 2 sets) - ¡Líder!
                {'jugador1': 'ADRIAN', 'jugador2': 'GABI', 'ganador': 'ADRIAN', 'res1': 2, 'res2': 0},
                # LUIGGI gana 2-1 (1 victoria, 2 sets) - Segundo
                {'jugador1': 'LUIGGI', 'jugador2': 'MIGUEL', 'ganador': 'LUIGGI', 'res1': 2, 'res2': 1}
            ]
        },
        {
            'partidos': [
                # ADRIAN vuelve a ganar 2-0
                {'jugador1': 'ADRIAN', 'jugador2': 'LUIGGI', 'ganador': 'ADRIAN', 'res1': 2, 'res2': 0}
            ]
        }
    ]
    
    podio = calcular_posiciones(fixture_simulado)
    
    # Verificamos que el sistema detecte a ADRIAN como el campeón absoluto
    assert podio[0]['jugador'] == 'ADRIAN'
    assert podio[0]['stats']['victorias'] == 2
    assert podio[0]['stats']['sets_favor'] == 4
    
    # LUIGGI debería estar segundo con 1 victoria y 2 sets a favor
    assert podio[1]['jugador'] == 'LUIGGI'
    assert podio[1]['stats']['victorias'] == 1
    assert podio[1]['stats']['sets_favor'] == 2

    # TEST 6: Validación de Justicia Deportiva (Todos contra todos, sin repeticiones)
def test_fixture_justicia_deportiva():
    # Usamos 6 jugadores reales para tener matemáticas exactas
    jugadores = ["JULIAN1", "ADRIAN", "EMI", "LEO", "LUIGGI", "SANTI"]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=4)
    
    partidos_jugados = {j: [] for j in jugadores}
    enfrentamientos_unicos = set()
    
    for ronda in fixture:
        for p in ronda['partidos']:
            j1, j2 = p['jugador1'], p['jugador2']
            partidos_jugados[j1].append(j2)
            partidos_jugados[j2].append(j1)
            
            # Guardamos el cruce ordenado alfabéticamente para que A vs B sea igual a B vs A
            cruce = tuple(sorted([j1, j2]))
            enfrentamientos_unicos.add(cruce)
            
    # 1. EQUIDAD: Si hay 6 jugadores, TODOS deben jugar exactamente 5 partidos.
    for j in jugadores:
        assert len(partidos_jugados[j]) == 5, f"Injusticia: {j} jugó {len(partidos_jugados[j])} partidos en vez de 5."
        
    # 2. SIN REPETICIONES: Las combinaciones matemáticas de 6 jugadores son exactamente 15 cruces únicos.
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
            
    # Verificamos que ningún jugador haya quedado "anclado" a la misma mesa todo el torneo
    for j, mesas in mesas_por_jugador.items():
        assert len(mesas) > 1, f"Alerta de monotonía: {j} jugó todos sus partidos en la Mesa {list(mesas)[0]}."


# TEST 8: Supervivencia a falta de datos (Avanzar sin cargar puntajes)
def test_avanzar_torneo_vacio(client):
    # Iniciamos el torneo limpio
    estado_global['jugadores'] = ["JULIAN1", "ADRIAN", "EMI", "LEO"]
    client.post('/api/iniciar', json={'max_mesas': 2})
    
    cantidad_rondas = len(estado_global['fixture'])
    
    # Simulamos al admin apretando "Avanzar Ronda" a lo loco sin cargar un solo set
    for _ in range(cantidad_rondas):
        respuesta = client.post('/api/avanzar')
        assert respuesta.status_code == 200
        
    # El sistema debe haber pasado a "finalizado" sin crashear por valores nulos (None)
    assert estado_global['estado'] == 'finalizado'
    
    # Y el podio debe haberse generado igual (seguramente todos con 0 victorias y 0 sets, pero sin errores)
    assert len(estado_global['posiciones']) == 4
    assert estado_global['posiciones'][0]['stats']['victorias'] == 0


    # TEST 9: Caso complejo de estrés - 8 Jugadores en solo 3 Mesas
def test_fixture_8_jugadores_3_mesas():
    # Usamos 8 jugadores
    jugadores = ["J1", "J2", "J3", "J4", "J5", "J6", "J7", "J8"]
    fixture = generar_fixture_perfecto(jugadores, max_mesas=3)
    
    partidos_jugados = {j: [] for j in jugadores}
    enfrentamientos_unicos = set()
    
    for ronda in fixture:
        # 1. RESTRICCIÓN DE ESPACIO: Nunca, bajo ninguna circunstancia, puede haber más de 3 mesas activas.
        assert len(ronda['partidos']) <= 3, f"Error de capacidad: La ronda {ronda['numero']} tiene {len(ronda['partidos'])} mesas."
        
        # 2. BANCA FORZADA: Si el máximo de mesas es 3 (6 jugadores), SIEMPRE deben descansar mínimo 2.
        assert len(ronda['descansan']) >= 2, f"Error de banca: En la ronda {ronda['numero']} descansan menos de 2 personas."
        
        for p in ronda['partidos']:
            j1, j2 = p['jugador1'], p['jugador2']
            partidos_jugados[j1].append(j2)
            partidos_jugados[j2].append(j1)
            cruce = tuple(sorted([j1, j2]))
            enfrentamientos_unicos.add(cruce)
            
    # 3. JUSTICIA TOTAL: Cada jugador de los 8 debe jugar exactamente contra los otros 7.
    for j in jugadores:
        assert len(partidos_jugados[j]) == 7, f"Injusticia: {j} jugó {len(partidos_jugados[j])} partidos en vez de 7."
        
    # 4. MATEMÁTICA PURA: La combinatoria de 8 personas cruzándose una vez es exactamente 28 partidos únicos.
    assert len(enfrentamientos_unicos) == 28, f"Faltan o sobran partidos: Hay {len(enfrentamientos_unicos)} en lugar de 28."