# Gestor de Partidos - La Mesita Arena (LMI)

Sistema de gestión y transmisión de torneos de tenis de mesa / ping-pong para "La Mesita Arena", diseñado para operar de forma ágil y liviana en hardware con recursos limitados (ej. procesadores Intel Pentium) con interfaces web optimizadas para proyector/pantalla principal y control móvil para organizadores.

---

## Descripción del Proyecto

El sistema automatiza el armado de fixtures round-robin ("todos contra todos") adaptados a una cantidad finita de mesas (1 a 4 mesas), distribuyendo equitativamente los descansos y evitando la repetición de mesas por jugador. Incluye visualización en pantalla gigante con estética arcade/cyberpunk, detección de gestos por cámara para avance de rondas manos libres, transmisión de contenidos multimedia (casting de imágenes y videos), y cálculo en tiempo real de la tabla de posiciones y podio final.

---

## Stack Tecnológico

- **Backend:** Python 3 (3.14+) con Flask y Werkzeug.
- **Frontend:** HTML5, CSS3 moderno (aceleración por GPU con transformaciones CSS), JavaScript Vanilla (sin frameworks pesados ni dependencias de compilación).
- **Librerías y Recursos Frontend:** `QRious` servido localmente desde `static/js/qrious.min.js` y tipografía `Barlow Condensed` (pesos `700`/`800`) en `static/fonts/` para operación 100% offline.
- **Computer Vision:** Web APIs (`navigator.mediaDevices.getUserMedia`) nativas en `pantalla.html`. (OpenCV/NumPy solo requeridos para el script legado `prueba_gestos.py`).
- **Testing:** Pytest con `FlaskClient`.

---

## Estructura del Repositorio

```
C:\Gestor de Partidos\
├── .gitignore              # Ignora cachés, jugadores.json y archivos temporales de uploads
├── app.py                  # Servidor Flask principal, API REST, fixture y posiciones
├── test_app.py             # Suite de pruebas unitarias y de integración (pytest)
├── prueba_gestos.py        # [LEGADO] Sensor óptico basado en OpenCV
├── jugadores.json          # [RUNTIME] Catálogo editable de jugadores habituales y apodos (no versionado)
├── templates/
│   ├── pantalla.html       # Interfaz visual para TV/Proyector (marcador en vivo, podio, zócalo, QR y detección óptica)
│   └── admin.html          # Panel de administración responsive para celulares/tablets
└── static/
    ├── Logo-LMI.png        # Logo oficial del club
    ├── fonts/              # Tipografía local Barlow Condensed (.woff2) 100% offline
    ├── js/
    │   └── qrious.min.js   # Librería local para generación de códigos QR offline
    └── uploads/            # Directorio temporal de archivos proyectados vía Proyector Smart (Cast)
```

---

## Comandos de Ejecución y Desarrollo

### Requisitos Previos

Instalar dependencias necesarias en el entorno Python:
```bash
pip install flask pytest werkzeug requests
# Opcional (solo para script de gestos legado):
# pip install opencv-python numpy
```

### Ejecutar el Servidor Principal
```bash
python app.py
```
- Inicia el servidor Flask en `http://0.0.0.0:5050`.
- **Pantalla Proyector / Arena:** `http://localhost:5050/` o `http://<IP_LOCAL>:5050/`
- **Panel Administrador (Móvil):** `http://<IP_LOCAL>:5050/admin` (se muestra además como código QR en pantalla de inicio).

### Ejecutar Pruebas
```bash
python -m pytest
```
O con mayor detalle:
```bash
python -m pytest -v
```

### Ejecutar Sensor Óptico Externo (Opcional)
```bash
python prueba_gestos.py
```
Detecta cuando se cubre la lente de la cámara web durante 2 segundos consecutivos y envía una solicitud HTTP para avanzar de ronda.

---

## Arquitectura y Lógica de Negocio

### 1. Estado Global Centralizado (`estado_global`) y Catálogo Persistente
El servidor mantiene el estado de la jornada en curso únicamente en memoria RAM dentro de `app.py`, de modo que al cerrar y volver a iniciar `python app.py` siempre arranca limpio en modo `setup` (y limpia temporales de `static/uploads/`). El catálogo editable de habituales y apodos sí se persiste en `jugadores.json` (`cargar_habituales()` / `guardar_habituales()`, inicializado desde `HABITUALES_DEFAULT`):
- `estado`: `"setup"`, `"jugando"`, `"finalizado"`, `"casting"`.
- `jugadores`: Lista de nombres de jugadores activos (truncados a 12 caracteres máx., en mayúsculas).
- `habituales` / `apodos`: Diccionarios de habituales del club y apodos activos enviados a `pantalla.html` en tiempo real.
- `fixture`: Rondas pre-armadas con asignación de mesa (`mesa: 1..N`), descansos (`descansan`), y sets/ganadores opcionales.
- `ronda_actual_idx`, `numero_vuelta`, `hay_resultados`, `max_mesas`: Seguimiento de la ronda activa, vuelta en curso y si se cargaron puntos (modo torneo) o no (modo libre).
- `ticker_msg`: Mensaje de texto para el zócalo rotativo inferior.
- `cast_url` / `cast_type`: Media activo proyectado.

### 2. Algoritmo de Fixture (`generar_fixture_perfecto` y `reconstruir_rondas_futuras`)
- Genera todos los cruces únicos round-robin posibles usando el algoritmo de rotación con jugador "FANTASMA" cuando la cantidad es impar.
- Empaqueta los cruces en bloques por ronda (`empaquetar_partidos_en_rondas`) evaluando múltiples intentos livianos para maximizar mesas ocupadas, mantener equilibrados los descansos en cada ronda (`max - min <= 1`) y evitar descansos consecutivos.
- Asigna mesas evaluando las permutaciones disponibles por ronda (máximo `4! = 24`) para minimizar repeticiones de mesa por jugador, con desempate aleatorio.
- Soporta altas y bajas en medio de la jornada (`reconstruir_rondas_futuras`): conserva las rondas ya jugadas y la ronda en curso, y regenera únicamente los cruces pendientes sin repetir partidos ya disputados.

### 3. Sistema de Puntuación, Marcador en Vivo y Fin de Vuelta Inteligente (`calcular_posiciones`)
- La carga de sets es **opcional**:
  - En noches libres (`hay_resultados == False`), las tarjetas en `pantalla.html` se muestran limpias (`J1 VS J2`), y al concluir la última ronda se muestra la pantalla de **Vuelta Completada** permitiendo lanzar una nueva vuelta remezclada con el botón del admin o cubriendo la cámara (`POST /api/avanzar`).
  - Cuando se cargan sets (`hay_resultados == True`), cada tarjeta muestra el marcador en vivo y el sello `TERMINADO ✓` con el ganador resaltado, y al concluir la vuelta se muestra el **Podio Final** (protegido contra avances accidentales de cámara).
- Orden de clasificación del podio:
  1. Cantidad de victorias acumuladas.
  2. Sets a favor como criterio de desempate.
  3. **Desempate jugando (`POST /api/iniciar_desempate`):** si persiste igualdad exacta de puntaje en puestos de podio (`1º`, `2º` o `3º`), el sistema detecta automáticamente el empate y habilita un desempate **1 vs 1** (2 empatados), **Triangular** (3 empatados) o mini round-robin (4+), reordenando únicamente el bloque empatado al finalizar.
- **Avisos en pantalla (`aviso`):** Al sumar o retirar jugadores en vivo, remezclar rondas o iniciar/finalizar un desempate, se muestra un banner temporal de 4 segundos en `pantalla.html`.

### 4. Detección Óptica / Manos Libres
- Implementado de forma nativa en el navegador (`templates/pantalla.html`) solicitando captura de baja resolución (`160×120` a `10 fps`) y muestreando la luminancia promedio sobre un canvas fijo reducido de `64×48` con `willReadFrequently: true` (`promedioLuma < 25` durante 1 segundo).
- Activo durante `jugando` y también en `finalizado` cuando `hay_resultados` es `false` (para arrancar automáticamente una nueva vuelta manos libres). Incluye cooldown de 3 segundos y reseteo automático del indicador.

### 5. Proyector Smart (Media Casting)
- Accesible en cualquier estado desde el panel desplegable superior de `admin.html` (con indicador `EN VIVO` mientras proyecta).
- Carga de imágenes (`jpg`, `jpeg`, `png`, `gif`, `webp`, `bmp`) y videos (`mp4`, `webm`, `mov`) vía `multipart/form-data` a `/api/cast` con barra de progreso en vivo por `XMLHttpRequest` y límite de `100 MB` (`MAX_CONTENT_LENGTH`).
- Genera nombres únicos (`cast_<timestamp>_<uuid>.<ext>`) para evitar colisiones, problemas con acentos/emojis y caché del navegador, y muestra el contenido con `object-fit: contain` para respetar la relación de aspecto.
- Manejo automático de limpieza: al detener la transmisión (`/api/stop_cast`) o al subir un nuevo archivo, se elimina físicamente el archivo anterior de `static/uploads/` y se restaura `estado_anterior`.

---

## Especificación de la API REST

| Método | Endpoint | Descripción | Payload / Parámetros |
|---|---|---|---|
| `GET` | `/` | Renderiza la pantalla principal (`pantalla.html`) | - |
| `GET` | `/admin` | Renderiza la interfaz de administración (`admin.html`) | - |
| `GET` | `/api/estado` | Retorna el objeto JSON `estado_global` completo | - |
| `POST` | `/api/agregar_jugador` | Agrega un jugador (en `setup` o en vivo durante `jugando` reconstruyendo rondas futuras) | `{"jugador": "NOMBRE", "apodo": "...", "guardar_habitual": false}` |
| `POST` | `/api/quitar_jugador` | Elimina un jugador (solo permitido en estado `setup`) | `{"jugador": "NOMBRE"}` |
| `POST` | `/api/retirar_en_juego` | Retira un jugador que se va temprano durante `jugando` y reacomoda rondas futuras | `{"jugador": "NOMBRE"}` |
| `POST` | `/api/habituales/guardar` | Crea o actualiza un jugador habitual y su apodo en `jugadores.json` | `{"jugador": "NOMBRE", "apodo": "..."}` |
| `POST` | `/api/habituales/eliminar` | Quita un jugador del catálogo de habituales (`jugadores.json`) | `{"jugador": "NOMBRE"}` |
| `POST` | `/api/volver_lobby` | Retorna al estado `setup` preservando la lista de jugadores | - |
| `POST` | `/api/iniciar` | Inicia el torneo y genera el fixture | `{"max_mesas": 1..4, "max_sets": 2..3}` |
| `POST` | `/api/nueva_vuelta` | Genera una nueva vuelta remezclada con los mismos jugadores y mesas | - |
| `POST` | `/api/remezclar` | Remezcla el fixture completo (en Ronda 1) o solo cruces pendientes (en Ronda 2+) sin repetir partidos ya jugados | - |
| `POST` | `/api/toggle_tabla` | Muestra u oculta la tabla de posiciones parcial en vivo en `pantalla.html` | `{"mostrar": true/false}` (opcional) |
| `POST` | `/api/iniciar_desempate` | Inicia un desempate jugando (`1 vs 1`, `Triangular` o mini-torneo) cuando hay empate exacto en el podio | - |
| `POST` | `/api/avanzar` | Avanza de ronda, finaliza la vuelta, o inicia nueva vuelta si estaba finalizado sin puntos | - |
| `POST` | `/api/retroceder` | Retrocede a la ronda anterior (o vuelve a la última ronda desde `finalizado`) | - |
| `POST` | `/api/guardar_resultado` | Registra sets de una mesa de la ronda activa | `{"mesa": 1, "res1": 2, "res2": 1}` |
| `POST` | `/api/ticker` | Actualiza el mensaje del zócalo de noticias | `{"ticker": "Texto..."}` |
| `POST` | `/api/cast` | Sube archivo multimedia para proyectar | Form-data con campo `file` |
| `POST` | `/api/stop_cast` | Detiene la proyección y restaura el estado previo | - |

---

## Convenciones de Desarrollo y Código

- **Optimización de Rendimiento:** La aplicación debe correr fluidamente en hardware antiguo (Pentium / PCs de salón). Evitar librerías pesadas en el cliente, procesamiento excesivo en el hilo principal del DOM y animaciones basadas en propiedades de layout (usar solo `transform` y `opacity`).
- **Nombres de Jugadores:** Mantener longitud máxima de 12 caracteres para prevenir desbordes tipográficos en pantalla completa.
- **Catálogo de Habituales y Apodos:** Los jugadores frecuentes y sus apodos se administran dinámicamente desde `/admin` (panel `👥 CLUB Y APODOS`) y se guardan en `jugadores.json`, con valores iniciales en `HABITUALES_DEFAULT` dentro de `app.py`. Respetar claves en mayúsculas (máx. 12 caracteres) y apodos hasta 24 caracteres.
- **Estilo de Código en Python:** Código claro y directo con nombres de variables descriptivos en español cuando refieran al dominio del torneo (ej. `fixture`, `jugadores`, `mesas`).
- **Entorno Offline y Red Local:** El sistema corre en producción sobre Lubuntu con Mozilla Firefox en una red local o hotspot aislado ("La Mesita", IP `10.42.0.1`). Toda funcionalidad nueva debe operar **100% offline**, sin depender de CDNs ni APIs externas.
- **Sin Efectos de Sonido (SFX):** Los sonidos de interfaz están deshabilitados/eliminados por decisión del proyecto; no incluir elementos `<audio>` ni dependencias de `static/sfx/`.
- **Detección de Gestos Legada:** El script `prueba_gestos.py` se considera **legado/experimental** y ha sido reemplazado por la detección óptica nativa en `pantalla.html`. Se debe evitar requerir `opencv-python` o `numpy` para el funcionamiento base del sistema en producción.
- **Pruebas:** Cada modificación al algoritmo de fixture o endpoints debe validarse corriendo `python -m pytest test_app.py`.
