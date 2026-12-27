# 🏓 Gestor de Partidos — La Mesita Arena (LMI)

Sistema local, **100% offline** y ultraliviano para gestionar y proyectar jornadas de tenis de mesa en **La Mesita Arena**. Diseñado específicamente para correr con fluidez en hardware modesto (notebook Intel Pentium con Lubuntu + Firefox), mostrando una pantalla principal en **TV vertical de 40" (`1080×1920`)** y operado en tiempo real desde un celular dedicado (`/admin`).

> **Filosofía del sistema:** ante todo es un **organizador dinámico de rotación** para que todos los presentes jueguen contra todos, con descansos parejos y rotando de mesa. Cargar sets y armar torneo con podio es **100% opcional**: se activa automáticamente solo si cargás resultados.

---

## Tabla de Contenidos

1. [Resumen de Funcionalidades](#-resumen-de-funcionalidades)
2. [Arquitectura del Sistema](#-arquitectura-del-sistema)
3. [Estructura del Repositorio](#-estructura-del-repositorio)
4. [Guía de Uso en el Club (Operación)](#-guía-de-uso-en-el-club-operación)
5. [Cómo Funciona por Dentro (Lógica y Algoritmos)](#-cómo-funciona-por-dentro-lógica-y-algoritmos)
   - [Ciclo de Estados](#1-ciclo-de-estados-y-memoria-ram)
   - [Motor de Fixture, Descansos y Mesas](#2-motor-de-fixture-descansos-justos-y-rotación-de-mesas)
   - [Altas, Bajas y Remezcla en Vivo](#3-altas-bajas-y-remezcla-segura-en-vivo)
   - [Puntuación, Podio y Desempate Automático](#4-puntuación-podio-y-desempate-automático)
   - [Detección Óptica Manos Libres](#5-detección-óptica-manos-libres-cámara)
6. [Optimizaciones de Red y Rendimiento](#-optimizaciones-de-red-y-rendimiento)
7. [Referencia Completa de la API REST](#-referencia-completa-de-la-api-rest)
8. [Instalación, Ejecución y Pruebas](#-instalación-ejecución-y-pruebas)
9. [Configuración de Producción en el Club (Lubuntu + Hotspot + Celular)](#-configuración-de-producción-en-el-club-lubuntu--hotspot--celular)
10. [Resolución de Problemas Frecuentes](#-resolución-de-problemas-frecuentes)

---

## ✨ Resumen de Funcionalidades

- **100% Offline:** sin CDNs, sin internet ni servicios externos. Tipografía `Barlow Condensed`, generador de QR (`qrious.min.js`), logo y manifiesto PWA servidos localmente.
- **Modo Libre o Modo Torneo sin cambiar configuraciones:**
  - Si no cargás sets, al terminar la vuelta muestra **¡Vuelta Completada!** y permite lanzar una nueva vuelta remezclada (con un toque o tapando la cámara).
  - Si cargás sets (al mejor de 3 o al mejor de 5), aparecen marcadores en vivo, sello `TERMINADO ✓`, botón **Tabla en TV** y **Podio Final**.
- **Fixture inteligente:** todos contra todos sin repetir partidos, maximizando mesas ocupadas, equilibrando descansos (`máx - mín <= 1`), evitando descansos consecutivos y rotando mesas equitativamente.
- **Dinámico en vivo:** sumá jugadores que llegan tarde, retirá a los que se van antes o remezclá las rondas pendientes en medio de la jornada sin perder ni repetir ningún partido ya jugado.
- **Desempate jugando:** si hay empate exacto en puestos de podio (`1º`, `2º` o `3º`), habilita automáticamente un **1 vs 1**, **Triangular** o **Mini-torneo** y reordena solo el bloque empatado.
- **Pantalla TV vertical (`1080×1920`) estética Mix Arcade + WTT:** nombres con escala dinámica según cantidad de caracteres y mesas, colores fijos por mesa (`M1` cian, `M2` dorado, `M3` verde, `M4` naranja), apodos editables, avisos en vivo de alto contraste, próxima ronda y zócalo editable.
- **Avance manos libres por cámara:** tapar la webcam 1 segundo avanza de ronda (o inicia una nueva vuelta en modo libre).
- **Control móvil ultrarrápido (`/admin`):** instalable como PWA a pantalla completa, sin carteles molestos de confirmación, vista desplegable de próximas rondas y edición en vivo del catálogo de habituales y apodos (`jugadores.json`).

---

## 🏗 Arquitectura del Sistema

El sistema corre en un único proceso Python (`app.py`) sobre Flask + Werkzeug personalizado con `HTTP/1.1` Keep-Alive, sirviendo dos interfaces web livianas sin frameworks frontend:

```mermaid
flowchart LR
    subgraph Laptop["Notebook del Club (Lubuntu / Pentium · 10.42.0.1)"]
        APP["Servidor Flask (app.py:5050)\nHTTP/1.1 Keep-Alive + Gzip RAM Cache"]
        MEM["estado_global (RAM)\nSe reinicia limpio al arrancar"]
        JSON["jugadores.json (Disco)\nHabituales y apodos"]
        TV["Firefox Pantalla Completa\nhttp://localhost:5050/ (TV 40'' Vertical)"]
        CAM["Webcam 160x120 (8 Hz)\nAvance manos libres"]
    end

    subgraph Mobile["Celular Admin (Moto G52 / Móvil PWA)"]
        ADM["Chrome / PWA\nhttp://10.42.0.1:5050/admin"]
    end

    APP <--> MEM
    APP <--> JSON
    TV -- "GET /api/estado?v=&s= (1s)\n304 (0 B) o JSON gzip (~740 B)" --> APP
    CAM -- "POST /api/avanzar (luma < 25 · 1s)" --> APP
    ADM -- "POST acciones (1 viaje -> estado gzip)\nGET /api/estado (3s, pausado en bg)" --> APP
```

---

## 📁 Estructura del Repositorio

```text
Gestor de Partidos/
├── app.py                  # Backend Flask, servidor HTTP/1.1 Keep-Alive, caché gzip, motor de fixture y API REST
├── test_app.py             # Suite automatizada de 35 pruebas (pytest)
├── actualizar_club.sh      # Script seguro para Lubuntu: pull, pytest, hotspot WPA2 con rollback y diagnóstico
├── jugadores.json          # [RUNTIME - no versionado] Catálogo persistente de jugadores habituales y apodos
├── README.md               # Esta documentación completa del sistema
├── GEMINI.md               # Contexto técnico resumido y convenciones de desarrollo
├── .gitattributes          # Fuerza finales de línea LF en scripts *.sh
├── .gitignore              # Excluye jugadores.json, cachés Python, pytest y diagnósticos locales
├── templates/
│   ├── pantalla.html       # Interfaz TV/Proyector (Lobby QR, Mesas en vivo, Tabla parcial, Podio, Cámara y Zócalo)
│   └── admin.html          # Panel móvil PWA para organizadores (1 toque, sin confirmaciones, toques concurrentes)
└── static/
    ├── Logo-LMI.png        # Logo oficial del club
    ├── manifest.json       # Manifiesto PWA offline (abre /admin en modo standalone vertical)
    ├── fonts/              # Tipografía local Barlow Condensed 700 y 800 (.woff2, 100% offline)
    └── js/
        └── qrious.min.js   # Generador local de códigos QR para la pantalla de Lobby
```

---

## 🎮 Guía de Uso en el Club (Operación)

### 1. Inicio de la jornada (Lobby / `setup`)
- Al encender la notebook, la TV abre `/` en modo **Lobby** mostrando el **código QR**, los datos del Wi-Fi (`LAMESITA_ADMIN`) y los nombres anotados a medida que se cargan.
- Desde el celular en `/admin`:
  - Tocá los **chips de habituales** para anotar o sacar jugadores al toque (podés tocar varios rápido seguidos sin esperar).
  - Si vino un invitado, escribilo en **Sumar invitado** (con apodo opcional y tilde si querés guardarlo en habituales).
  - Elegí la **cantidad de mesas (`1` a `4`)** y el **formato de sets (`Al mejor de 3` o `Al mejor de 5`)**.
  - Tocá **INICIAR JORNADA**.

### 2. Durante los partidos (`jugando`)
- **Avanzar / Retroceder ronda:** desde los botones del celular o **tapando la webcam 1 segundo** (aparece una barra de progreso en la TV; tiene 3 s de cooldown para evitar saltos dobles).
- **Cargar resultados (opcional):** si quieren llevar puntaje, elegí los sets de cada mesa en `/admin`. La TV muestra el marcador en vivo, resalta al ganador en verde con `TERMINADO ✓` y habilita el botón **📊 TABLA EN TV** en el celular para proyectar posiciones parciales cuando quieran.
- **Cambios en vivo (`➕/🚪 JUGADORES EN VIVO`):**
  - Si llega alguien tarde, sumalo desde los chips o manualmente: la TV muestra un cartel verde de aviso y el algoritmo incorpora todos sus cruces pendientes desde la próxima ronda sin repetir partidos ya jugados.
  - Si alguien se va antes, tocá **🚪 SE FUE**: libera su mesa si todavía no tenía resultado cargado, muestra un aviso en la TV y reacomoda el resto de la vuelta.
- **Remezclar (`🎲 REMEZCLAR`):** reordena de cero en Ronda 1 (sin resultados) o remezcla únicamente los cruces pendientes desde la ronda actual/siguiente en Ronda 2+, garantizando cero repeticiones.
- **Ver el futuro (`📅 PRÓXIMAS RONDAS`):** desplegable en `/admin` para anticipar qué cruces y descansos vienen en las rondas restantes.
- **Zócalo (`📢 ZÓCALO EN PANTALLA`):** cambiá en vivo el mensaje que corre abajo en la TV.
- **Club y Apodos (`👥 CLUB Y APODOS`):** editá apodos o administrá habituales en cualquier momento; se guardan al instante en `jugadores.json` y se reflejan en la TV.

### 3. Fin de vuelta (`finalizado`)
- **Sin resultados cargados (Modo Libre):** la TV muestra **🎉 ¡VUELTA COMPLETADA!**. Tocando **ARMAR OTRA VUELTA** (o cubriendo la cámara 1 segundo) arranca la Vuelta 2 remezclada con los mismos jugadores y mesas.
- **Con resultados cargados (Modo Torneo):** la TV muestra **🏆 POSICIONES FINALES** (la cámara se desactiva automáticamente aquí para evitar avanzar por accidente).
  - Si hay empate exacto en `1º`, `2º` o `3º` puesto, aparece el botón dorado **⚔️ JUGAR DESEMPATE** en `/admin`. Al completarlo, reordena solo el grupo empatado y vuelve al podio actualizado.

---

## 🧠 Cómo Funciona por Dentro (Lógica y Algoritmos)

### 1. Ciclo de Estados y Memoria RAM

La jornada activa vive exclusivamente en memoria RAM dentro del diccionario `estado_global` en [app.py](file:///c:/Gestor%20de%20Partidos/app.py). Esto garantiza que **cada vez que se cierra y abre el servidor, la jornada arranca limpia en `setup`**, sin arrastrar partidos viejos de otra semana. Lo único persistido en disco es el catálogo de habituales y apodos en `jugadores.json` (escrito de forma atómica con `.tmp` + `os.replace()`).

```mermaid
stateDiagram-v2
    [*] --> setup: Arranque limpio (session_id nuevo)
    setup --> jugando: POST /api/iniciar
    jugando --> jugando: Avanzar / Retroceder / Remezclar / Alta-Baja / Tabla TV
    jugando --> finalizado: Ultima ronda completada
    finalizado --> jugando: Nueva vuelta (o camara en modo libre)
    finalizado --> jugando: POST /api/iniciar_desempate (empate en podio)
    finalizado --> jugando: POST /api/retroceder (volver a ultima ronda)
    jugando --> setup: POST /api/volver_lobby
    finalizado --> setup: POST /api/volver_lobby
```

Campos principales de `estado_global`:
- `session_id` (hex 8 chars) y `version` (entero incremental): identifican unívocamente cada estado y cada arranque del servidor.
- `estado`: `"setup"`, `"jugando"` o `"finalizado"`.
- `jugadores`, `habituales`, `apodos`: nombres normalizados en mayúsculas (máx. 12 caracteres) y apodos (máx. 24 caracteres).
- `fixture`, `ronda_actual_idx`, `ronda_actual`, `proxima_ronda`, `numero_ronda`, `numero_vuelta`.
- `max_mesas` (`1..4`), `max_sets` (`2` o `3`), `hay_resultados`, `mostrar_tabla`.
- `posiciones`, `empate_podio`, `en_desempate`, `desempate_info`, `aviso`, `ticker_msg`, `ip_local`.

---

### 2. Motor de Fixture, Descansos Justos y Rotación de Mesas

Implementado en `generar_fixture_perfecto()`, `empaquetar_partidos_en_rondas()`, `_empaquetar_una_vez()` y `_seleccionar_partidos_ronda()` dentro de [app.py](file:///c:/Gestor%20de%20Partidos/app.py):

1. **Generación de cruces únicos (Round-Robin):** arma exactamente $\binom{N}{2} = \frac{N(N-1)}{2}$ partidos únicos mediante rotación circular (agregando un jugador virtual `"FANTASMA"` si $N$ es impar) y sortea el lado izquierdo/derecho de cada cruce.
2. **Selección de partidos por ronda (`_seleccionar_partidos_ronda`):**
   - Asigna un puntaje de urgencia a cada jugador:
     - `racha_descanso * 10000` (prioridad máxima a quien descansó la ronda anterior para evitar descansos consecutivos).
     - `descansos_totales * 1000` (mantiene a todos parejos en cantidad de descansos).
     - `partidos_restantes * 10` (evita dejar jugadores colgados al final).
     - `+ random(0, 1)` para variar emparejamientos entre vueltas.
   - Cada partido suma `+100000` base para priorizar llenar todas las mesas disponibles.
   - Ejecuta una búsqueda exacta con poda (*branch-and-bound*) acotada a `pool = 28` candidatos y `MAX_NODOS = 600` (`< 1 ms` incluso en Pentium).
3. **Evaluación multi-intento (`empaquetar_partidos_en_rondas`):**
   - Corre hasta `8` intentos livianos eligiendo el mínimo en `(cantidad_rondas, max_diff_descansos, rachas_consecutivas)`.
   - Incluye salida anticipada apenas logra el óptimo teórico `(rondas_min_teoricas, diff <= 1, rachas == 0)`.
4. **Rotación equitativa de mesas:**
   - En cada ronda evalúa todas las permutaciones posibles de mesas disponibles (máximo $4! = 24$), mezcladas previamente para desempatar al azar, y elige la asignación que minimiza la suma histórica de repeticiones de mesa de ambos jugadores.

---

### 3. Altas, Bajas y Remezcla Segura en Vivo

Implementado en `reconstruir_desde_indice()` y `reconstruir_rondas_futuras()`:
- Recorre todas las rondas conservadas (las ya jugadas y, según el caso, la ronda en curso) para reconstruir el historial exacto de:
  - Cruces ya disputados (`set` de pares ordenados).
  - Mesas usadas por jugador.
  - Descansos acumulados y racha actual de descanso.
- Calcula únicamente los pares $(j_1, j_2)$ entre los jugadores activos actuales que **todavía no jugaron entre sí** y los re-empaqueta manteniendo el historial de mesas y descansos.
- En `/api/remezclar`:
  - **Ronda 1 sin resultados:** regenera el fixture completo desde cero.
  - **Ronda 2+ sin resultados en la ronda actual:** conserva las rondas pasadas y remezcla desde la ronda actual inclusive.
  - **Con resultados en la ronda actual:** conserva pasadas + actual y remezcla solo las rondas futuras.

---

### 4. Puntuación, Podio y Desempate Automático

- **Tabla base (`calcular_posiciones`):** ordena por:
  1. Victorias acumuladas (`ganador` definido cuando `res1` y `res2` son enteros distintos).
  2. Sets a favor acumulados (`res1` / `res2`).
- **Detección de empate en podio (`detectar_empate_podio`):**
  - Revisa los primeros 3 puestos cuando `hay_resultados == True`.
  - Si 2 o más jugadores comparten exactamente `(victorias, sets_favor, desempate_v, desempate_s)` con al menos un punto/set, habilita el desempate para el puesto más alto empatado:
    - 2 jugadores → **`1 vs 1`**
    - 3 jugadores → **`Triangular`**
    - 4+ jugadores → **`Mini-torneo (N)`**
- **Resolución (`resolver_posiciones_con_desempate`):** conserva las posiciones del resto de la tabla intactas, suma `desempate_v` y `desempate_s` al grupo empatado y reordena únicamente sus índices. Si queda otro empate en un puesto inferior del podio (por ejemplo, tras definir el `1º`, hay empate en el `3º`), lo detecta automáticamente al volver al podio.

---

### 5. Detección Óptica Manos Libres (Cámara)

Implementada nativamente en [pantalla.html](file:///c:/Gestor%20de%20Partidos/templates/pantalla.html) mediante `navigator.mediaDevices.getUserMedia`:
- Solicita video en baja resolución (`160×120` a `10 fps`) para minimizar CPU.
- Dibuja el frame en un `<canvas>` oculto de `64×48` (`willReadFrequently: true`) cada `125 ms` (**8 Hz**), muestreando 1 de cada 4 píxeles (`i += 16`) y calculando la luminancia:
  $$\text{Luma} = 0.299 R + 0.587 G + 0.114 B$$
- Si el promedio es `< 25` de forma continua durante **1 segundo**, dispara `POST /api/avanzar`, aplica la respuesta de estado en el acto y activa un **cooldown de 3 segundos**.
- **Auto-pausa inteligente:** el video y el timer solo corren durante `jugando` (con tabla cerrada) y en `finalizado` en modo libre (`hay_resultados == false`). En Lobby, Tabla Parcial y Podio Final, la webcam se pausa (`video.pause()`) liberando CPU/GPU y evitando avances accidentales.

---

## ⚡ Optimizaciones de Red y Rendimiento

Pensado para **hardware Pentium + hotspot Wi-Fi local**:

1. **`HTTP/1.1` Keep-Alive real + `TCP_NODELAY` + `timeout = 20s` (`KeepAliveRequestHandler`):**
   - Reemplaza el comportamiento por defecto de Werkzeug (`HTTP/1.0` / `Connection: close` + drenaje de 10 ms por petición).
   - Mantiene un único socket TCP abierto entre el celular y la notebook, sin renegociar conexiones en cada toque ni en cada poll.
   - Usa `_BoundedStream` para leer exactamente `Content-Length` bytes y cierra automáticamente sockets ociosos a los 20 s si el celular se bloquea o pierde señal.
   - Protege todas las mutaciones y lecturas con `estado_lock` (`threading.RLock`) para toques concurrentes seguros.
2. **Compresión `gzip` y Caché en RAM:**
   - Los HTML (`pantalla.html` y `admin.html`) se cachean en RAM junto con su versión `gzip` indexados por fecha de modificación (`mtime`).
   - `/api/estado` serializa JSON compacto (`separators=(',', ':')`) y cachea tanto plano como `gzip` por clave `(session_id, version)`.
   - Reducción medida en un torneo activo (8 jugadores, 3 mesas):
     - `/admin`: `52.9 KB → 11.3 KB` (`-78.6%`)
     - `/`: `55.9 KB → 11.5 KB` (`-79.3%`)
     - `/api/estado`: `2.9 KB → 742 B` (`-74.6%`, entra completo en **1 solo paquete Wi-Fi/TCP**).
   - Los archivos binarios ya comprimidos (`.woff2`, `.png`) no se recomprimen y se sirven con caché de **24 horas** (`SEND_FILE_MAX_AGE_DEFAULT = 86400`).
3. **Respuestas en 1 solo viaje y blindaje de toques rápidos:**
   - Todos los `POST` de acciones devuelven `"estado"` en la misma respuesta: el celular actualiza la pantalla en **1 viaje Wi-Fi en vez de 2** (50% menos latencia). `guardar_resultado` devuelve solo `{status, version, session_id, hay_resultados}` (~70 B) para no redibujar selectores mientras cargás sets.
   - `admin.html` y `pantalla.html` validan `(session_id, version)` para descartar respuestas fuera de orden y refrescar siempre si se reinicia el servidor.
   - `admin.html` usa `jugadoresEnVuelo` por jugador (permite anotar varios jugadores seguidos sin esperar) y candado `navegacionEnCurso` en botones de ronda (evita saltear 2 rondas por doble toque).
   - `GET /api/estado?v=<version>&s=<session_id>` responde **`304 Not Modified` (0 bytes)** cuando no hubo cambios, y el polling móvil se pausa cuando el celular está bloqueado (`document.hidden`).
4. **Renderizado TV GPU-friendly:**
   - Cero `backdrop-filter`, cero `text-shadow`, cero `drop-shadow`, solo animaciones `transform` / `opacity` con `contain: layout style paint`.
   - Tipografía dinámica en `calcularTamanioLetra()` escalada por cantidad de caracteres (`14.2vw` para nombres de ≤3 letras hasta `6.2vw` para 12 letras) con tope por altura (`vh`) y ajuste automático si hay marcador en vivo, maximizando legibilidad en TV vertical `1080×1920`.

---

## 📡 Referencia Completa de la API REST

| Método | Endpoint | Descripción | Payload JSON / Query | Respuesta clave |
|---|---|---|---|---|
| `GET` | `/` | Pantalla principal TV (`pantalla.html`, cacheada + `gzip`) | — | HTML (`Cache-Control: no-cache`) |
| `GET` | `/admin` | Panel administrador móvil (`admin.html`, cacheado + `gzip`) | — | HTML (`Cache-Control: no-cache`) |
| `GET` | `/api/estado` | Estado completo de la jornada cacheado en RAM | `?v=<int>&s=<hex>` o `If-None-Match` | `304` (0 B) o JSON `estado_global` + `ETag` |
| `POST` | `/api/agregar_jugador` | Agrega jugador en `setup` o en vivo durante `jugando` | `{"jugador":"NOMBRE","apodo":"...","guardar_habitual":false}` | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/quitar_jugador` | Quita jugador (solo permitido en `setup`, `403` si está jugando) | `{"jugador":"NOMBRE"}` | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/retirar_en_juego` | Retira jugador en pleno juego (mín. 2 activos) y reacomoda | `{"jugador":"NOMBRE"}` | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/habituales/guardar` | Crea o edita habitual y apodo en `jugadores.json` | `{"jugador":"NOMBRE","apodo":"..."}` | `{"status":"ok","jugador":"...","apodo":"...","estado":{...}}` |
| `POST` | `/api/habituales/eliminar` | Elimina un habitual de `jugadores.json` | `{"jugador":"NOMBRE"}` | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/iniciar` | Inicia jornada y genera el fixture inicial | `{"max_mesas":1..4,"max_sets":2..3}` | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/volver_lobby` | Vuelve a `setup` conservando los jugadores anotados | — | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/avanzar` | Avanza ronda, finaliza vuelta o inicia nueva vuelta (modo libre) | — | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/retroceder` | Vuelve a la ronda anterior (o última ronda desde `finalizado`) | — | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/nueva_vuelta` | Genera nueva vuelta remezclada con mismos jugadores y mesas | — | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/remezclar` | Remezcla fixture completo (R1) o cruces pendientes (R2+) | — | `{"status":"ok","estado":{...}}` |
| `POST` | `/api/guardar_resultado` | Registra sets de una mesa activa y recalcula posiciones | `{"mesa":1,"res1":2,"res2":1}` | `{"status":"ok","version":N,"session_id":"...","hay_resultados":bool}` |
| `POST` | `/api/toggle_tabla` | Muestra u oculta la tabla parcial de posiciones en TV | `{"mostrar":true/false}` *(opcional)* | `{"status":"ok","mostrar_tabla":bool,"estado":{...}}` |
| `POST` | `/api/iniciar_desempate` | Lanza desempate (`1 vs 1`, `Triangular`, etc.) si hay empate en podio | — | `{"status":"ok","desempate":{...},"estado":{...}}` |
| `POST` | `/api/ticker` | Actualiza el texto del zócalo inferior en vivo | `{"ticker":"Texto..."}` | `{"status":"ok","estado":{...}}` |

---

## 🧪 Instalación, Ejecución y Pruebas

### Requisitos previos
- Python 3 (probado en Python 3.10+ / 3.14).
- Dependencias:
  ```bash
  pip install flask pytest werkzeug
  ```

### Ejecutar el servidor
```bash
python app.py
```
- **Pantalla TV / Arena:** `http://localhost:5050/` (o `http://<IP_LOCAL>:5050/`)
- **Panel Admin (Celular):** `http://<IP_LOCAL>:5050/admin` (escaneable vía QR en el Lobby)

> `get_ip()` detecta automáticamente la IP de la red local (en casa) y usa `10.42.0.1` como fallback cuando corre en el hotspot aislado sin internet del club.

### Ejecutar la suite de pruebas (`35 tests`)
```bash
python -m pytest test_app.py -v
```

Qué valida [test_app.py](file:///c:/Gestor%20de%20Partidos/test_app.py):
- **Matemática del fixture:** todos contra todos sin repeticiones, rotación de mesas, descansos equitativos en configuraciones de `5` a `10` jugadores (`2` a `4` mesas), caso 8 jugadores en 3 mesas.
- **Operación en vivo:** altas y bajas sin repetir cruces, remezcla segura en Ronda 1 y Ronda 2+ (con y sin sets cargados), avisos deduplicados por ID, retroceso de rondas y regreso al lobby.
- **Torneo y desempates:** sets al mejor de 3 y de 5, tabla parcial en TV, modo libre con nueva vuelta por cámara, desempates `1 vs 1` (1º y 3º puesto encadenados) y `Triangular` (triple empate).
- **Offline y persistencia:** cero enlaces externos en templates, presencia de fuentes `.woff2` y `manifest.json`, inicio limpio en `setup` y persistencia de `jugadores.json`.
- **Red y rendimiento:** versionado con `session_id` + `304 Not Modified`, compresión `gzip` cacheada en RAM (sin recomprimir binarios), respuestas `POST` en 1 viaje, 6 altas concurrentes por hilos y reutilización real de un único socket `HTTP/1.1` Keep-Alive.

---

## 🏟 Configuración de Producción en el Club (Lubuntu + Hotspot + Celular)

### 1. Actualizar el código, hotspot WPA2 y diagnóstico en 1 comando
En la terminal de la notebook del club (con internet compartido unos minutos):
```bash
git pull && bash actualizar_club.sh
```
*(No requiere instalar dependencias nuevas de Python. Verifica `pytest`, deja el hotspot `LAMESITA_ADMIN` en WPA2 puro con backup y rollback automático, sin modificar el arranque actual, y genera `diagnostico_club.txt` sin contraseñas.)*

### 2. Hotspot `LAMESITA_ADMIN` compatible con todos los celulares (WPA2 puro)
En Lubuntu con adaptadores Wi-Fi USB modernos, NetworkManager puede anunciar **WPA2/WPA3 (`SAE`)** por defecto. Algunos celulares con Android 13 sin offload de WPA3 (como el **Moto G52**, `mIsWpa3SaeUpgradeOffloadEnabled = false`) intentan forzar `SAE` y se cuelgan 30 s en `ScanState`.

Para dejar el hotspot **100% compatible con todos los celulares** (ejecutar una sola vez en la terminal de Lubuntu):
```bash
# 1. Ver el nombre exacto del perfil en NetworkManager (ej. "Hotspot" o "LAMESITA_ADMIN")
nmcli -t -f NAME,TYPE connection show

# 2. Forzar WPA2 puro (sin SAE ni PMF) reemplazando "Hotspot" por tu perfil
nmcli connection modify "Hotspot" wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.pmf disable

# 3. Reiniciar el hotspot y verificar
nmcli connection down "Hotspot" && nmcli connection up "Hotspot"
nmcli -f 802-11-wireless-security connection show "Hotspot"
```
Debe mostrar `key-mgmt: wpa-psk`, `proto: rsn` y `pmf: 1 (disable)`.

### 3. Instalar `/admin` como app (PWA) en el celular
1. Conectá el celular a `LAMESITA_ADMIN` y abrí `http://10.42.0.1:5050/admin` en Chrome.
2. Menú `⋮` → **Agregar a la pantalla principal** / **Instalar aplicación**.
3. Se abre a pantalla completa sin barra de direcciones y con el ícono oficial del club (`Logo-LMI.png`).

### 4. Futura migración a NUC / Mini-PC
1. Instalar Python 3 + `pip install flask pytest werkzeug` y Firefox.
2. Clonar el repo (`git clone https://github.com/jparodi1998/lamesita-torneo.git`) y copiar opcionalmente `jugadores.json` de la notebook anterior.
3. Configurar el hotspot en WPA2 puro (paso 2) y el script de arranque automático (`python3 app.py` + Firefox en pantalla completa a `http://localhost:5050/`).

---

## 🛠 Resolución de Problemas Frecuentes

| Síntoma | Causa probable | Solución |
|---|---|---|
| Un celular moderno (ej. Moto G52) no conecta a `LAMESITA_ADMIN` mientras otros sí | El hotspot de Lubuntu está anunciando WPA3/SAE y el celular intenta auto-upgrade a SAE sin offload | Correr los comandos `nmcli` de la sección anterior para dejar el perfil en `wpa-psk` + `pmf disable` |
| El celular avisa *"Sin internet"* y corta o cambia a datos móviles | Detección de portal cautivo de Android en redes offline | Tocar *"Mantener conexión siempre"* en el cartel de Android (o vía ADB: `settings put global captive_portal_mode 0`) |
| La cámara no avanza de ronda al taparla | Estás en Lobby, Tabla Parcial o Podio Final con resultados (donde el sensor se auto-pausa), o Firefox no tiene permiso de cámara | Verificar que estás en `jugando` (o en vuelta libre finalizada) y permitir la cámara en `localhost:5050` en Firefox |
| No se ven cambios visuales tras un `git pull` | Caché abierto en la pestaña del navegador | Presionar `F5` / recargar en la TV y en el celular (las páginas envían `Cache-Control: no-cache`) |
| Al reiniciar la compu se borró la jornada anterior | Comportamiento intencional del diseño (estado en RAM) | La lista de habituales y apodos sí se conserva en `jugadores.json`; las jornadas siempre arrancan limpias en Lobby |
