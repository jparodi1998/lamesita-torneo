#!/usr/bin/env bash
# ==============================================================================
# La Mesita Arena (LMI) - Script Integral de Actualización y Optimización
# ==============================================================================
# Uso en la notebook del club (Lubuntu):
#   git pull && bash actualizar_club.sh
#
# Qué hace (100% seguro, con backups automáticos en ~/.lamesita_backups):
#   1. Actualiza el repo si hay internet (git pull --ff-only).
#   2. Verifica Python, dependencias (Flask/Werkzeug) y corre los tests (pytest).
#   3. NO toca el hotspot (se deja intacto tal como funciona).
#   4. Desactiva protector de pantalla (xscreensaver), compositor (picom),
#      servicios de usuario innecesarios e inactividad de LXQt.
#   5. Configura Firefox kiosk: caché 100% en RAM (512 MB), sin disco, sin
#      árbol de accesibilidad/telemetría y sin "Restaurar sesión".
#   6. Actualiza ~/arranque_mesita.sh (espera inteligente con curl, watchdog de
#      app.py, systemd-inhibit contra suspensión y limpieza de xscreensaver).
#   7. (Con sudo) Desactiva USB autosuspend para webcams/dongle Wi-Fi, fija
#      CPU governor en performance (2.13 GHz), vm.swappiness=1, deshabilita
#      servicios de arranque lento offline y bloquea targets de sleep.
#   8. Regenera diagnostico_club.txt sanitizado (boot, temperaturas, GPU,
#      disco, top CPU/RAM, webcam y errores de arranque).
# ==============================================================================

set -u

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR" || exit 1

FECHA="$(date '+%Y%m%d_%H%M%S')"
BACKUP_DIR="$HOME/.lamesita_backups/$FECHA"
DIAG_FILE="$REPO_DIR/diagnostico_club.txt"

VERDE='\033[0;32m'
AMARILLO='\033[1;33m'
ROJO='\033[0;31m'
CIAN='\033[0;36m'
RESET='\033[0m'

ok()    { printf "${VERDE}[OK]${RESET} %s\n" "$1"; }
aviso() { printf "${AMARILLO}[AVISO]${RESET} %s\n" "$1"; }
err()   { printf "${ROJO}[ERROR]${RESET} %s\n" "$1"; }
titulo(){ printf "\n${CIAN}=== %s ===${RESET}\n" "$1"; }

mkdir -p "$BACKUP_DIR"

echo "================================================================"
echo "  LA MESITA ARENA - ACTUALIZACIÓN Y OPTIMIZACIÓN DEL CLUB"
echo "  Carpeta: $REPO_DIR"
echo "  Backup:  $BACKUP_DIR"
echo "================================================================"

# ------------------------------------------------------------------------------
# 1. ACTUALIZACIÓN GIT (solo fast-forward, nunca pisa cambios locales)
# ------------------------------------------------------------------------------
titulo "1. Actualización del código (Git)"
if command -v git >/dev/null 2>&1 && [ -d "$REPO_DIR/.git" ]; then
    if git pull --ff-only; then
        ok "Repositorio actualizado ($(git log -1 --oneline 2>/dev/null || echo 'OK'))."
    else
        aviso "No se pudo ejecutar git pull --ff-only (sin internet o cambios locales). Se continúa con la versión local."
    fi
else
    aviso "No se detectó repositorio git; se omite git pull."
fi

# ------------------------------------------------------------------------------
# 2. DETECCIÓN DE PYTHON Y VERIFICACIÓN COMPLETA (FLASK + PYTEST)
# ------------------------------------------------------------------------------
titulo "2. Verificación del sistema Python y suite de pruebas"
PYTHON_BIN=""
for candidato in "$REPO_DIR/venv/bin/python" "$REPO_DIR/.venv/bin/python" "$(command -v python3 2>/dev/null)" "$(command -v python 2>/dev/null)"; do
    if [ -n "$candidato" ] && [ -x "$candidato" ]; then
        if "$candidato" -c "import flask, werkzeug" >/dev/null 2>&1; then
            PYTHON_BIN="$candidato"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    err "No se encontró un intérprete Python con Flask instalado. No se aplicaron cambios riesgosos."
    exit 1
fi
ok "Python detectado: $PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))"

if "$PYTHON_BIN" -m pytest --version >/dev/null 2>&1; then
    if "$PYTHON_BIN" -m pytest test_app.py -q; then
        ok "Todos los tests de test_app.py pasaron correctamente."
    else
        err "Falló la suite de pruebas (pytest). Se detiene para no afectar el sistema."
        exit 1
    fi
else
    aviso "pytest no está instalado en este Python; se realiza prueba rápida de arranque (smoke test)."
    if "$PYTHON_BIN" -c "from app import app; c = app.test_client(); assert c.get('/').status_code == 200; assert c.get('/admin').status_code == 200; assert c.get('/api/estado').status_code == 200"; then
        ok "Smoke test de /, /admin y /api/estado aprobado."
    else
        err "Falló el smoke test de app.py. Se detiene para proteger el sistema."
        exit 1
    fi
fi

# Detectamos perfil de hotspot solo en modo lectura (NO se modifica)
HOTSPOT_PERFIL=""
if command -v nmcli >/dev/null 2>&1; then
    while IFS=: read -r nombre tipo; do
        [ "$tipo" = "802-11-wireless" ] || continue
        modo="$(nmcli -g 802-11-wireless.mode con show "$nombre" 2>/dev/null || true)"
        ssid="$(nmcli -g 802-11-wireless.ssid con show "$nombre" 2>/dev/null || true)"
        if [ "$ssid" = "LAMESITA_ADMIN" ] || [ "$modo" = "ap" ]; then
            HOTSPOT_PERFIL="$nombre"
            break
        fi
    done < <(nmcli -t -f NAME,TYPE con show 2>/dev/null)
fi
if [ -n "$HOTSPOT_PERFIL" ]; then
    ok "Hotspot detectado: '$HOTSPOT_PERFIL' (intacto, no se modifica)."
fi

# ------------------------------------------------------------------------------
# 3. DESACTIVAR PROTECTOR DE PANTALLA (XSCREENSAVER) E INACTIVIDAD DE LXQT
# ------------------------------------------------------------------------------
titulo "3. Desactivando protectores de pantalla y bloqueo automático"
ESTADO_ENERGIA="ok"

# 3a. Deshabilitar autostart de xscreensaver (overrides seguros en ~/.config/autostart)
mkdir -p "$HOME/.config/autostart"
for sys_desk in /etc/xdg/autostart/*xscreensaver*.desktop; do
    [ -f "$sys_desk" ] || continue
    base_desk="$(basename "$sys_desk")"
    dest_desk="$HOME/.config/autostart/$base_desk"
    [ -f "$dest_desk" ] && cp "$dest_desk" "$BACKUP_DIR/$base_desk.bak" 2>/dev/null || true
    cat > "$dest_desk" <<'EOF'
[Desktop Entry]
Type=Application
Name=XScreenSaver
Hidden=true
EOF
    ok "Autostart bloqueado: ~/.config/autostart/$base_desk"
done

# Aseguramos también el nombre estándar xscreensaver.desktop
if [ -f "$HOME/.config/autostart/xscreensaver.desktop" ] && ! grep -q '^Hidden=true' "$HOME/.config/autostart/xscreensaver.desktop" 2>/dev/null; then
    cp "$HOME/.config/autostart/xscreensaver.desktop" "$BACKUP_DIR/xscreensaver.desktop.bak" 2>/dev/null || true
fi
cat > "$HOME/.config/autostart/xscreensaver.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=XScreenSaver
Hidden=true
EOF
ok "Autostart bloqueado: ~/.config/autostart/xscreensaver.desktop"

# 3b. Configurar ~/.xscreensaver en modo apagado por si algo lo lanza a mano
[ -f "$HOME/.xscreensaver" ] && cp "$HOME/.xscreensaver" "$BACKUP_DIR/xscreensaver.bak" 2>/dev/null || true
cat > "$HOME/.xscreensaver" <<'EOF'
mode:           off
lock:           False
dpmsEnabled:    False
dpmsQuickOff:   False
EOF

# Detener procesos activos de xscreensaver ahora mismo
pkill -x xscreensaver >/dev/null 2>&1 || true
pkill -x xscreensaver-systemd >/dev/null 2>&1 || true
ok "xscreensaver detenido y deshabilitado."

# Deshabilitar compositor de ventanas X11 (picom/compton) para que Firefox dibuje directo a la TV sin doble copia en CPU
for comp_desk in /etc/xdg/autostart/*picom*.desktop /etc/xdg/autostart/*compton*.desktop; do
    [ -f "$comp_desk" ] || continue
    base_comp="$(basename "$comp_desk")"
    dest_comp="$HOME/.config/autostart/$base_comp"
    [ -f "$dest_comp" ] && cp "$dest_comp" "$BACKUP_DIR/$base_comp.bak" 2>/dev/null || true
    cat > "$dest_comp" <<'EOF'
[Desktop Entry]
Type=Application
Name=Compositor Disabled
Hidden=true
EOF
    ok "Compositor deshabilitado en autostart: $base_comp"
done
pkill -x picom >/dev/null 2>&1 || true
pkill -x compton >/dev/null 2>&1 || true

# 3e. Deshabilitar servicios de usuario innecesarios en kiosco offline (sin tocar audio PipeWire)
USER_UNITS_LIMPIADOS=0
if command -v systemctl >/dev/null 2>&1; then
    for uunit in \
        snap.firmware-updater.firmware-notifier.timer \
        spice-vdagent.service \
        obex.service \
        mpris-proxy.service \
        speech-dispatcher.socket \
        launchpadlib-cache-clean.timer; do
        if systemctl --user is-enabled "$uunit" >/dev/null 2>&1; then
            systemctl --user disable --now "$uunit" >/dev/null 2>&1 || true
            USER_UNITS_LIMPIADOS=$((USER_UNITS_LIMPIADOS + 1))
        fi
    done
    if [ "$USER_UNITS_LIMPIADOS" -gt 0 ]; then
        ok "Se deshabilitaron $USER_UNITS_LIMPIADOS servicio(s) innecesarios de usuario."
    else
        ok "Servicios de usuario innecesarios ya estaban deshabilitados."
    fi
fi

# 3c. Ajustar lxqt-powermanagement.conf (sin inactividad, respetando pantalla completa)
LXQT_PM_CONF="$HOME/.config/lxqt/lxqt-powermanagement.conf"
if [ -f "$LXQT_PM_CONF" ]; then
    cp "$LXQT_PM_CONF" "$BACKUP_DIR/lxqt-powermanagement.conf.bak" 2>/dev/null || true
    "$PYTHON_BIN" - "$LXQT_PM_CONF" <<'PYEOF'
import sys

ruta = sys.argv[1]
ajustes = {
    "enableIdlenessWatcher": "false",
    "enableIdlenessBacklightWatcher": "false",
    "disableIdlenessWhenFullscreen": "true",
    "idlenessACAction": "-1",
    "idlenessBatteryAction": "-1",
    "lidClosedAction": "-1",
    "lidClosedAcAction": "-1",
    "lidClosedExtMonAction": "-1",
    "lidClosedExtMonAcAction": "-1",
}

with open(ruta, "r", encoding="utf-8", errors="replace") as f:
    lineas = f.readlines()

vistos = set()
nuevas = []
for linea in lineas:
    if "=" in linea and not linea.lstrip().startswith(("#", ";", "[")):
        clave = linea.split("=", 1)[0].strip()
        if clave in ajustes:
            nuevas.append(f"{clave}={ajustes[clave]}\n")
            vistos.add(clave)
            continue
    nuevas.append(linea)

faltantes = [f"{k}={v}\n" for k, v in ajustes.items() if k not in vistos]
if faltantes:
    if nuevas and not nuevas[-1].endswith("\n"):
        nuevas[-1] += "\n"
    nuevas.extend(faltantes)

with open(ruta, "w", encoding="utf-8") as f:
    f.writelines(nuevas)
PYEOF
    ok "lxqt-powermanagement.conf actualizado (inactividad y suspensión por tapa desactivadas)."
else
    aviso "No se encontró $LXQT_PM_CONF (se omite)."
fi

# 3d. Aplicar xset inmediatamente en la sesión actual si hay DISPLAY
if command -v xset >/dev/null 2>&1 && [ -n "${DISPLAY:-}" ]; then
    xset s off >/dev/null 2>&1 || true
    xset -dpms >/dev/null 2>&1 || true
    xset s noblank >/dev/null 2>&1 || true
    ok "xset aplicado en la sesión actual (s off, -dpms, noblank)."
fi

# ------------------------------------------------------------------------------
# 4. FIREFOX KIOSK LIMPIO (SIN "RESTAURAR SESIÓN" TRAS CORTES DE LUZ)
# ------------------------------------------------------------------------------
titulo "4. Optimizando perfil de Firefox para modo Kiosco"
FF_PERFILES_OK=0
for prefs_file in \
    "$HOME/.mozilla/firefox/"*/prefs.js \
    "$HOME/snap/firefox/common/.mozilla/firefox/"*/prefs.js \
    "$HOME/.var/app/org.mozilla.firefox/.mozilla/firefox/"*/prefs.js; do
    [ -f "$prefs_file" ] || continue
    prof_dir="$(dirname "$prefs_file")"
    user_js="$prof_dir/user.js"
    if [ -f "$user_js" ]; then
        cp "$user_js" "$BACKUP_DIR/firefox_user_$(basename "$prof_dir").js.bak" 2>/dev/null || true
    fi
    "$PYTHON_BIN" - "$user_js" <<'PYEOF'
import os, re, sys

ruta = sys.argv[1]
bloque = """// --- LA MESITA KIOSK START ---
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.sessionstore.max_resumed_crashes", 0);
user_pref("browser.sessionstore.interval", 600000);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.cache.disk.enable", false);
user_pref("browser.cache.offline.enable", false);
user_pref("browser.cache.memory.enable", true);
user_pref("browser.cache.memory.capacity", 524288);
user_pref("accessibility.force_disabled", 1);
user_pref("general.smoothScroll", false);
user_pref("browser.tabs.animate", false);
user_pref("extensions.pocket.enabled", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("browser.newtabpage.activity-stream.feeds.telemetry", false);
// --- LA MESITA KIOSK END ---
"""

contenido = ""
if os.path.exists(ruta):
    with open(ruta, "r", encoding="utf-8", errors="replace") as f:
        contenido = f.read()

patron = re.compile(r"// --- LA MESITA KIOSK START ---.*?// --- LA MESITA KIOSK END ---\n?", re.S)
if patron.search(contenido):
    contenido = patron.sub(bloque, contenido)
else:
    if contenido and not contenido.endswith("\n"):
        contenido += "\n"
    contenido += bloque

with open(ruta, "w", encoding="utf-8") as f:
    f.write(contenido)
PYEOF
    FF_PERFILES_OK=$((FF_PERFILES_OK + 1))
    ok "Firefox user.js optimizado en: $prof_dir"
done
if [ "$FF_PERFILES_OK" -eq 0 ]; then
    aviso "No se detectaron perfiles de Firefox aún (se omite user.js)."
fi

# ------------------------------------------------------------------------------
# 5. MEJORAR ~/arranque_mesita.sh (ESPERA CON CURL + WATCHDOG + INHIBIT)
# ------------------------------------------------------------------------------
titulo "5. Actualizando arranque Kiosco (/home/mesita/arranque_mesita.sh)"
ARRANQUE_SCRIPT="$HOME/arranque_mesita.sh"
if [ -f "$ARRANQUE_SCRIPT" ]; then
    cp "$ARRANQUE_SCRIPT" "$BACKUP_DIR/arranque_mesita.sh.bak" 2>/dev/null || true
    ok "Backup guardado en: $BACKUP_DIR/arranque_mesita.sh.bak"
fi

cat > "$ARRANQUE_SCRIPT" <<EOF
#!/usr/bin/env bash
# Arranque Kiosco Optimizado - La Mesita Arena (LMI)
# Generado automáticamente por actualizar_club.sh (backup del anterior en ~/.lamesita_backups)

REPO_DIR="$REPO_DIR"
PYTHON_BIN="$PYTHON_BIN"
APP_LOG="/tmp/lamesita_app.log"

# 1. Bloquear protector de pantalla, compositor X11 y apagado de monitor
pkill -x xscreensaver >/dev/null 2>&1 || true
pkill -x xscreensaver-systemd >/dev/null 2>&1 || true
pkill -x picom >/dev/null 2>&1 || true
pkill -x compton >/dev/null 2>&1 || true

# 3e. Deshabilitar servicios de usuario innecesarios en kiosco offline (sin tocar audio PipeWire)
USER_UNITS_LIMPIADOS=0
if command -v systemctl >/dev/null 2>&1; then
    for uunit in \
        snap.firmware-updater.firmware-notifier.timer \
        spice-vdagent.service \
        obex.service \
        mpris-proxy.service \
        speech-dispatcher.socket \
        launchpadlib-cache-clean.timer; do
        if systemctl --user is-enabled "$uunit" >/dev/null 2>&1; then
            systemctl --user disable --now "$uunit" >/dev/null 2>&1 || true
            USER_UNITS_LIMPIADOS=$((USER_UNITS_LIMPIADOS + 1))
        fi
    done
    if [ "$USER_UNITS_LIMPIADOS" -gt 0 ]; then
        ok "Se deshabilitaron $USER_UNITS_LIMPIADOS servicio(s) innecesarios de usuario."
    else
        ok "Servicios de usuario innecesarios ya estaban deshabilitados."
    fi
fi
xset s off >/dev/null 2>&1 || true
xset -dpms >/dev/null 2>&1 || true
xset s noblank >/dev/null 2>&1 || true

# 2. Ocultar cursor del mouse sin duplicar procesos
pkill -x unclutter >/dev/null 2>&1 || true
if command -v unclutter >/dev/null 2>&1; then
    unclutter -idle 0.5 -root &
fi

# 3. Limpiar instancias previas y levantar app.py con auto-reinicio (watchdog)
pkill -f "\$REPO_DIR/app\.py" >/dev/null 2>&1 || true
pkill -f "python.*app\.py" >/dev/null 2>&1 || true
sleep 0.5

cd "\$REPO_DIR" || exit 1
(
    while true; do
        "\$PYTHON_BIN" "\$REPO_DIR/app.py" >> "\$APP_LOG" 2>&1
        sleep 2
    done
) &
WATCHDOG_PID=\$!

# 4. Espera inteligente hasta que Flask responda 200 OK (máx. 30 s, sin sleep ciego)
LISTO=0
for _ in \$(seq 1 60); do
    if command -v curl >/dev/null 2>&1; then
        if curl -fsS --max-time 1 http://127.0.0.1:5050/api/estado >/dev/null 2>&1; then
            LISTO=1
            break
        fi
    else
        sleep 3
        LISTO=1
        break
    fi
    sleep 0.5
done

# 5. Abrir Firefox en modo Kiosco inhibiendo suspensión/idle del sistema
if command -v systemd-inhibit >/dev/null 2>&1; then
    systemd-inhibit --what=idle:sleep:handle-lid-switch \
        --who="La Mesita Arena" \
        --why="Jornada de tenis de mesa en curso" \
        firefox --kiosk http://127.0.0.1:5050
else
    firefox --kiosk http://127.0.0.1:5050
fi

# Si se cierra Firefox manualmente, detenemos el watchdog limpiamente
kill "\$WATCHDOG_PID" >/dev/null 2>&1 || true
EOF
chmod +x "$ARRANQUE_SCRIPT"
if bash -n "$ARRANQUE_SCRIPT"; then
    ok "Nuevo $ARRANQUE_SCRIPT instalado y validado con bash -n."
else
    err "Error de sintaxis en $ARRANQUE_SCRIPT; restaurando backup..."
    [ -f "$BACKUP_DIR/arranque_mesita.sh.bak" ] && cp "$BACKUP_DIR/arranque_mesita.sh.bak" "$ARRANQUE_SCRIPT"
    exit 1
fi

# ------------------------------------------------------------------------------
# 6. BLINDAJE DE SISTEMA CON SUDO: USB, SLEEP, RAM (SWAPPINESS) Y CPU PERFORMANCE
# ------------------------------------------------------------------------------
titulo "6. Blindaje de sistema (USB webcam, sleep, prioridad RAM y CPU performance)"
UDEV_RULE_FILE="/etc/udev/rules.d/99-lamesita-usb-no-suspend.rules"
UDEV_RULE_CONTENT='# La Mesita Arena: evita desconexiones de webcams USB y del dongle Wi-Fi TP-Link
ACTION=="add|bind", SUBSYSTEM=="usb", ATTR{bDeviceClass}=="0e", ATTR{power/control}="on", ATTR{power/autosuspend}="-1"
ACTION=="add|bind", SUBSYSTEM=="usb", ENV{ID_USB_INTERFACES}=="*:0e01*:*", ATTR{power/control}="on", ATTR{power/autosuspend}="-1"
ACTION=="add|bind", SUBSYSTEM=="usb", ATTR{idVendor}=="2357", ATTR{idProduct}=="0109", ATTR{power/control}="on", ATTR{power/autosuspend}="-1"'

SYSCTL_RAM_FILE="/etc/sysctl.d/99-lamesita-ram.conf"
SYSCTL_RAM_CONTENT='# La Mesita Arena: priorizar la RAM física (8 GB) y reducir accesos al HDD mecánico
vm.swappiness=1
vm.vfs_cache_pressure=50'

JOURNALD_RAM_FILE="/etc/systemd/journald.conf.d/99-lamesita-volatile.conf"
JOURNALD_RAM_CONTENT='# La Mesita Arena: logs del sistema en RAM (máx. 64M) para evitar escrituras al HDD
[Journal]
Storage=volatile
RuntimeMaxUse=64M'

CPU_PERF_SERVICE="/etc/systemd/system/lamesita-cpu-performance.service"
CPU_PERF_CONTENT='[Unit]
Description=La Mesita Arena - CPU Governor Performance (sin lag al animar)
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/bin/sh -c '\''for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do [ -w "$g" ] && grep -qw performance "$(dirname "$g")/scaling_available_governors" 2>/dev/null && echo performance > "$g"; done; true'\''
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target'

ESTADO_USB_SLEEP="sin_cambios"
NECESITA_SUDO=0

if [ ! -f "$UDEV_RULE_FILE" ] || [ "$(cat "$UDEV_RULE_FILE" 2>/dev/null)" != "$UDEV_RULE_CONTENT" ]; then
    NECESITA_SUDO=1
fi
if [ ! -f "$SYSCTL_RAM_FILE" ] || [ "$(cat "$SYSCTL_RAM_FILE" 2>/dev/null)" != "$SYSCTL_RAM_CONTENT" ]; then
    NECESITA_SUDO=1
fi
if [ ! -f "$JOURNALD_RAM_FILE" ] || [ "$(cat "$JOURNALD_RAM_FILE" 2>/dev/null)" != "$JOURNALD_RAM_CONTENT" ]; then
    NECESITA_SUDO=1
fi
if [ ! -f "$CPU_PERF_SERVICE" ] || [ "$(cat "$CPU_PERF_SERVICE" 2>/dev/null)" != "$CPU_PERF_CONTENT" ]; then
    NECESITA_SUDO=1
fi
if [ "$(systemctl is-enabled suspend.target 2>/dev/null || true)" != "masked" ]; then
    NECESITA_SUDO=1
fi
for boot_slow in NetworkManager-wait-online.service cloud-init-network.service; do
    if [ "$(systemctl is-enabled "$boot_slow" 2>/dev/null || true)" = "enabled" ]; then
        NECESITA_SUDO=1
    fi
done

if [ "$NECESITA_SUDO" -eq 0 ]; then
    ok "Regla udev USB, vm.swappiness=1, CPU performance, boot rápido y bloqueo de sleep ya estaban aplicados."
    ESTADO_USB_SLEEP="ya_aplicado"
else
    if [ "$(id -u)" -eq 0 ] || command -v sudo >/dev/null 2>&1; then
        echo "   Se va a pedir tu contraseña de Ubuntu (sudo) una sola vez para:"
        echo "   - Evitar que Linux suspenda webcams USB y el dongle Wi-Fi (regla udev)."
        echo "   - Fijar vm.swappiness=1, vfs_cache_pressure=50 y logs journald en RAM (protege el HDD)."
        echo "   - Activar CPU governor 'performance' (2.13 GHz sin lag al animar)."
        echo "   - Acelerar el arranque offline (sin NetworkManager-wait-online / cloud-init)."
        echo "   - Deshabilitar sleep/suspend/hibernate del sistema."
        if sudo -v 2>/dev/null; then
            printf '%s\n' "$UDEV_RULE_CONTENT" | sudo tee "$UDEV_RULE_FILE" >/dev/null
            sudo udevadm control --reload-rules >/dev/null 2>&1 || true
            sudo udevadm trigger --subsystem-match=usb >/dev/null 2>&1 || true
            # Aplicamos inmediatamente sobre los dispositivos USB ya enchufados
            for ctrl in /sys/bus/usb/devices/*/power/control; do
                [ -f "$ctrl" ] || continue
                echo on | sudo tee "$ctrl" >/dev/null 2>&1 || true
            done
            printf '%s\n' "$SYSCTL_RAM_CONTENT" | sudo tee "$SYSCTL_RAM_FILE" >/dev/null
            sudo sysctl -p "$SYSCTL_RAM_FILE" >/dev/null 2>&1 || true
            sudo mkdir -p /etc/systemd/journald.conf.d >/dev/null 2>&1 || true
            printf '%s\n' "$JOURNALD_RAM_CONTENT" | sudo tee "$JOURNALD_RAM_FILE" >/dev/null
            sudo systemctl restart systemd-journald >/dev/null 2>&1 || true
            printf '%s\n' "$CPU_PERF_CONTENT" | sudo tee "$CPU_PERF_SERVICE" >/dev/null
            sudo systemctl daemon-reload >/dev/null 2>&1 || true
            sudo systemctl enable --now lamesita-cpu-performance.service >/dev/null 2>&1 || true
            for boot_slow in NetworkManager-wait-online.service cloud-init-network.service; do
                if [ "$(systemctl is-enabled "$boot_slow" 2>/dev/null || true)" = "enabled" ]; then
                    sudo systemctl disable "$boot_slow" >/dev/null 2>&1 || true
                fi
            done
            sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1 || true
            ok "Regla udev USB, vm.swappiness=1, CPU performance, boot rápido y bloqueo de sleep aplicados."
            ESTADO_USB_SLEEP="aplicado_ok"
        else
            aviso "No se otorgó sudo; se omitió el bloque de sistema (el resto quedó aplicado)."
            ESTADO_USB_SLEEP="omitido_sin_sudo"
        fi
    else
        aviso "sudo no disponible; se omitió el paso de sistema."
        ESTADO_USB_SLEEP="sin_sudo"
    fi
fi

# ------------------------------------------------------------------------------
# 7. GENERACIÓN DE DIAGNÓSTICO SANITIZADO (SOLO LECTURA, SIN SECRETOS)
# ------------------------------------------------------------------------------
titulo "7. Actualizando diagnóstico sanitizado en diagnostico_club.txt"

sanitizar() {
    grep -viE '(802-11-wireless-security\.psk|(^|[[:space:]])psk[[:space:]]*[=:]|passphrase|password|passwd|secret|token|authorization|cookie|private[_ -]?key|wep-key|leap-password)' || true
}

{
    echo "================================================================"
    echo "DIAGNÓSTICO DE LA NOTEBOOK DEL CLUB - LA MESITA ARENA"
    echo "Fecha: $(date '+%Y-%m-%d %H:%M:%S %z')"
    echo "Ruta repo: $REPO_DIR"
    echo "Commit actual: $(git log -1 --oneline 2>/dev/null || echo 'N/A')"
    echo "Python usado: $PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))"
    echo "Hotspot: ${HOTSPOT_PERFIL:-N/A} (intacto)"
    echo "Energía/xscreensaver: $ESTADO_ENERGIA | USB/Sleep: $ESTADO_USB_SLEEP | Firefox user.js: $FF_PERFILES_OK"
    echo "================================================================"

    echo ""
    echo "--- SISTEMA OPERATIVO Y KERNEL ---"
    uname -a 2>&1 || true
    [ -f /etc/os-release ] && cat /etc/os-release || true
    echo "Desktop: XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-N/A} | DESKTOP_SESSION=${DESKTOP_SESSION:-N/A}"

    echo ""
    echo "--- HARDWARE (CPU / RAM / DISCO / PANTALLA) ---"
    lscpu 2>/dev/null | grep -E 'Model name|Architecture|CPU\(s\)|MHz|Thread|Core' || true
    free -h 2>/dev/null || true
    df -h / "$HOME" 2>/dev/null || true
    if command -v xrandr >/dev/null 2>&1; then
        DISPLAY="${DISPLAY:-:0}" xrandr --query 2>/dev/null | head -n 40 || true
    fi

    echo ""
    echo "--- SOFTWARE INSTALADO (FIREFOX / PYTHON / UTILIDADES) ---"
    firefox --version 2>&1 || echo "firefox: no encontrado"
    for herramienta in unclutter xset curl nmcli systemctl systemd-inhibit; do
        printf "  %-16s: %s\n" "$herramienta" "$(command -v "$herramienta" 2>/dev/null || echo 'NO')"
    done

    echo ""
    echo "--- DISPOSITIVOS USB Y RED (SOLO LECTURA) ---"
    lsusb 2>/dev/null || true
    echo ""
    ip -brief addr 2>/dev/null || ip addr 2>/dev/null | head -n 40 || true
    if command -v nmcli >/dev/null 2>&1; then
        echo ""
        nmcli device status 2>/dev/null || true
    fi

    echo ""
    echo "--- STARTUP / ARRANQUE ACTUAL ---"
    for f in "$HOME/.config/autostart/"*.desktop; do
        [ -f "$f" ] || continue
        echo ">>> $f"
        cat "$f" | sanitizar
    done
    if [ -f "$ARRANQUE_SCRIPT" ]; then
        echo ">>> $ARRANQUE_SCRIPT"
        cat "$ARRANQUE_SCRIPT" | sanitizar
    fi

    echo ""
    echo "--- ENERGÍA, SLEEP, PROTECTORES DE PANTALLA Y WEBCAM USB ---"
    if command -v xset >/dev/null 2>&1; then
        DISPLAY="${DISPLAY:-:0}" xset q 2>/dev/null | grep -A 4 -E 'Screen Saver:|DPMS' || true
    fi
    echo "[Procesos energía/screensaver]"
    ps aux 2>/dev/null | grep -iE 'xscreensaver|lxqt-power|upowerd' | grep -v grep | sanitizar || echo "(ninguno)"
    echo "[systemd sleep/suspend targets]"
    systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target 2>/dev/null || true
    echo "[Regla udev USB, vm.swappiness y CPU governor]"
    [ -f "$UDEV_RULE_FILE" ] && cat "$UDEV_RULE_FILE" || echo "(no instalada)"
    echo "vm.swappiness=$(cat /proc/sys/vm/swappiness 2>/dev/null || echo 'N/A') | vfs_cache_pressure=$(cat /proc/sys/vm/vfs_cache_pressure 2>/dev/null || echo 'N/A')"
    [ -f "$JOURNALD_RAM_FILE" ] && echo "journald_volatile=ok" || echo "journald_volatile=no"
    for cpud in /sys/devices/system/cpu/cpu[0-9]*/cpufreq; do
        [ -d "$cpud" ] || continue
        cname="$(basename "$(dirname "$cpud")")"
        echo "  $cname: gov=$(cat "$cpud/scaling_governor" 2>/dev/null || echo '?') | cur_kHz=$(cat "$cpud/scaling_cur_freq" 2>/dev/null || echo '?') | avail=$(cat "$cpud/scaling_available_governors" 2>/dev/null || echo '?')"
    done

    echo ""
    echo "--- DIAGNÓSTICO PROFUNDO PARA FUTURAS OPTIMIZACIONES ---"
    echo "[Tiempos de arranque (systemd-analyze)]"
    if command -v systemd-analyze >/dev/null 2>&1; then
        systemd-analyze 2>&1 || true
        systemd-analyze blame 2>/dev/null | head -n 18 || true
    fi

    echo ""
    echo "[Tipo y modelo de disco (ROTA=1 HDD mecánico, ROTA=0 SSD)]"
    lsblk -d -o NAME,MODEL,SIZE,ROTA,TRAN 2>/dev/null || true

    echo ""
    echo "[Temperaturas del CPU / sistema]"
    if command -v sensors >/dev/null 2>&1; then
        sensors 2>/dev/null || true
    else
        for tz in /sys/class/thermal/thermal_zone*; do
            [ -f "$tz/temp" ] || continue
            ttype="$(cat "$tz/type" 2>/dev/null || basename "$tz")"
            tval="$(cat "$tz/temp" 2>/dev/null || echo '0')"
            echo "  $ttype: ${tval} mC"
        done
    fi

    echo ""
    echo "[GPU, driver de video y OpenGL]"
    if command -v lspci >/dev/null 2>&1; then
        lspci -k 2>/dev/null | grep -A 3 -iE 'vga|3d|display' || true
    fi
    if command -v glxinfo >/dev/null 2>&1; then
        DISPLAY="${DISPLAY:-:0}" glxinfo -B 2>/dev/null || true
    else
        echo "(glxinfo no instalado)"
    fi

    echo ""
    echo "[Top 15 procesos por CPU y RAM]"
    ps -eo pid,pcpu,pmem,rss,comm --sort=-pcpu 2>/dev/null | head -n 16 | sanitizar || true

    echo ""
    echo "[Detalle de webcam (formatos/FPS nativos si está enchufada)]"
    ls -la /dev/video* 2>/dev/null || echo "(sin /dev/video*)"
    if command -v v4l2-ctl >/dev/null 2>&1 && ls /dev/video* >/dev/null 2>&1; then
        v4l2-ctl --list-devices 2>/dev/null || true
        v4l2-ctl --list-formats-ext 2>/dev/null | head -n 45 || true
    fi
    for udev in /sys/bus/usb/devices/*/power/control; do
        [ -f "$udev" ] || continue
        udir="$(dirname "$(dirname "$udev")")"
        prod="$(cat "$udir/product" 2>/dev/null || true)"
        [ -n "$prod" ] || continue
        printf "  USB %-38s | power/control=%s | autosuspend=%s\n" \
            "$prod" "$(cat "$udev" 2>/dev/null || echo '?')" "$(cat "$udir/power/autosuspend_delay_ms" 2>/dev/null || echo '?')"
    done

    echo ""
    echo "[Errores del último arranque (journalctl -p err -b)]"
    if command -v journalctl >/dev/null 2>&1; then
        journalctl -p err -b -n 30 --no-pager 2>/dev/null | sanitizar || true
    fi

    echo ""
    echo "[Últimas 30 líneas de /tmp/lamesita_app.log]"
    [ -f /tmp/lamesita_app.log ] && tail -n 30 /tmp/lamesita_app.log | sanitizar || echo "(sin log aún)"
} > "$DIAG_FILE"

ok "Diagnóstico actualizado en: $DIAG_FILE ($(wc -l < "$DIAG_FILE") líneas)."

echo ""
echo "================================================================"
echo "  RESUMEN FINAL"
echo "  - Código y tests:        OK"
echo "  - Hotspot:               INTACTO (sin modificar)"
echo "  - Protector / Inactiv.:  DESACTIVADOS"
echo "  - Firefox Kiosco:        OPTIMIZADO ($FF_PERFILES_OK perfil/es)"
echo "  - Arranque Kiosco:       ACTUALIZADO ($ARRANQUE_SCRIPT)"
echo "  - USB / Sleep sistema:   $ESTADO_USB_SLEEP"
echo "  - Backups guardados en:  $BACKUP_DIR"
echo "================================================================"
echo "Listo. Reiniciá la notebook para probar el arranque nuevo completo."
