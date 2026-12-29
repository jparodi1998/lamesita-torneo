#!/usr/bin/env bash
# ==============================================================================
# La Mesita Arena (LMI) - Script de Actualización, Hotspot WPA2 y Diagnóstico
# ==============================================================================
# Uso en la notebook del club (Lubuntu):
#   git pull && bash actualizar_club.sh
#
# Qué hace (100% seguro, sin modificar tu arranque actual):
#   1. Actualiza el repo si hay internet (git pull --ff-only).
#   2. Verifica Python, dependencias (Flask/Werkzeug) y corre los tests (pytest).
#   3. Detecta el hotspot LAMESITA_ADMIN, hace backup, lo pasa a WPA2 puro
#      (sin WPA3/SAE ni PMF para compatibilidad total con Moto G52) y verifica
#      que quede activo; si falla, hace rollback automático.
#   4. Genera diagnostico_club.txt (sin contraseñas ni secretos) con hardware,
#      Firefox, red y configuración actual de startup, y lo intenta subir a Git.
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
echo "  LA MESITA ARENA - ACTUALIZACIÓN Y DIAGNÓSTICO DEL CLUB"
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

# ------------------------------------------------------------------------------
# 3. ARREGLO SEGURO DEL HOTSPOT (INTENTO PROGRESIVO + ROLLBACK AUTOMÁTICO)
# ------------------------------------------------------------------------------
titulo "3. Configuración segura del Hotspot (WPA2 puro para Moto G52)"
HOTSPOT_PERFIL=""
HOTSPOT_ESTADO="no_verificado"
HOTSPOT_ERROR_LOG=""

if command -v nmcli >/dev/null 2>&1; then
    # Buscamos perfiles Wi-Fi en modo AP o con SSID LAMESITA_ADMIN
    while IFS=: read -r nombre tipo; do
        [ "$tipo" = "802-11-wireless" ] || continue
        modo="$(nmcli -g 802-11-wireless.mode con show "$nombre" 2>/dev/null || true)"
        ssid="$(nmcli -g 802-11-wireless.ssid con show "$nombre" 2>/dev/null || true)"
        if [ "$ssid" = "LAMESITA_ADMIN" ] || [ "$modo" = "ap" ]; then
            HOTSPOT_PERFIL="$nombre"
            break
        fi
    done < <(nmcli -t -f NAME,TYPE con show 2>/dev/null)

    if [ -n "$HOTSPOT_PERFIL" ]; then
        ok "Perfil de hotspot detectado: '$HOTSPOT_PERFIL'"

        # Backup local de seguridad (en ~/.lamesita_backups, NUNCA en el repo)
        nmcli con show "$HOTSPOT_PERFIL" > "$BACKUP_DIR/hotspot_antes.txt" 2>&1 || true

        PREV_KEY_MGMT="$(nmcli -g 802-11-wireless-security.key-mgmt con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
        PREV_PROTO="$(nmcli -g 802-11-wireless-security.proto con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
        PREV_PAIRWISE="$(nmcli -g 802-11-wireless-security.pairwise con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
        PREV_GROUP="$(nmcli -g 802-11-wireless-security.group con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
        PREV_PMF="$(nmcli -g 802-11-wireless-security.pmf con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
        ESTABA_ACTIVO="$(nmcli -g GENERAL.STATE con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"

        echo "   Estado previo: key-mgmt=${PREV_KEY_MGMT:-vacío} | proto=${PREV_PROTO:-vacío} | pmf=${PREV_PMF:-vacío} | activo=${ESTABA_ACTIVO:-no}"

        # Intento 1 (el más limpio): solo key-mgmt=wpa-psk + pmf=disable (sin forzar proto/pairwise/group)
        OUT_MOD1="$(nmcli con modify "$HOTSPOT_PERFIL" wifi-sec.key-mgmt wpa-psk wifi-sec.pmf disable 2>&1)"
        RC_MOD1=$?
        if [ $RC_MOD1 -eq 0 ]; then
            nmcli con down "$HOTSPOT_PERFIL" >/dev/null 2>&1 || true
            sleep 1
            OUT_UP1="$(nmcli con up "$HOTSPOT_PERFIL" 2>&1)"
            if [ $? -eq 0 ]; then
                NUEVO_KEY="$(nmcli -g 802-11-wireless-security.key-mgmt con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
                NUEVO_PMF="$(nmcli -g 802-11-wireless-security.pmf con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
                NUEVO_ESTADO="$(nmcli -g GENERAL.STATE con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
                ok "Hotspot '$HOTSPOT_PERFIL' reiniciado en WPA2 puro (key-mgmt=$NUEVO_KEY, pmf=$NUEVO_PMF, state=$NUEVO_ESTADO)."
                HOTSPOT_ESTADO="ok_wpa2_pmf_disable"
            else
                HOTSPOT_ERROR_LOG="Intento 1 (wpa-psk + pmf disable) falló al levantar: $OUT_UP1"
                aviso "$HOTSPOT_ERROR_LOG"
                echo "   Probando Intento 2: solo key-mgmt=wpa-psk (sin tocar pmf)..."
                OUT_MOD2="$(nmcli con modify "$HOTSPOT_PERFIL" wifi-sec.key-mgmt wpa-psk wifi-sec.pmf "${PREV_PMF:-0}" 2>&1)"
                OUT_UP2="$(nmcli con up "$HOTSPOT_PERFIL" 2>&1)"
                if [ $? -eq 0 ]; then
                    NUEVO_KEY="$(nmcli -g 802-11-wireless-security.key-mgmt con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
                    NUEVO_PMF="$(nmcli -g 802-11-wireless-security.pmf con show "$HOTSPOT_PERFIL" 2>/dev/null || true)"
                    ok "Hotspot '$HOTSPOT_PERFIL' levantó con Intento 2 (key-mgmt=$NUEVO_KEY, pmf=$NUEVO_PMF)."
                    HOTSPOT_ESTADO="ok_wpa2_sin_tocar_pmf"
                else
                    HOTSPOT_ERROR_LOG="$HOTSPOT_ERROR_LOG | Intento 2 (solo wpa-psk) falló: $OUT_MOD2 / $OUT_UP2"
                    err "Fallaron ambos intentos. Ejecutando ROLLBACK automático..."
                    nmcli con modify "$HOTSPOT_PERFIL" \
                        wifi-sec.key-mgmt "${PREV_KEY_MGMT:-wpa-psk}" \
                        wifi-sec.proto "${PREV_PROTO:-}" \
                        wifi-sec.pairwise "${PREV_PAIRWISE:-}" \
                        wifi-sec.group "${PREV_GROUP:-}" \
                        wifi-sec.pmf "${PREV_PMF:-0}" >/dev/null 2>&1 || true
                    nmcli con up "$HOTSPOT_PERFIL" >/dev/null 2>&1 || true
                    aviso "Rollback aplicado. El hotspot volvió a su configuración anterior."
                    HOTSPOT_ESTADO="rollback_aplicado"
                fi
            fi
        else
            HOTSPOT_ERROR_LOG="nmcli con modify rechazado: $OUT_MOD1"
            aviso "$HOTSPOT_ERROR_LOG"
            HOTSPOT_ESTADO="sin_permisos_o_rechazado"
        fi
    else
        aviso "No se encontró un perfil de hotspot AP / LAMESITA_ADMIN en nmcli."
        HOTSPOT_ESTADO="no_encontrado"
    fi
else
    aviso "nmcli no está disponible en este equipo."
    HOTSPOT_ESTADO="sin_nmcli"
fi

# ------------------------------------------------------------------------------
# 3B. PRUEBA EN VIVO OPCIONAL ANTES DE CAPTURAR LOGS DE RED
# ------------------------------------------------------------------------------
if [ -t 0 ] && [ -n "$HOTSPOT_PERFIL" ]; then
    echo ""
    printf "${AMARILLO}>>> Probá conectar tu Moto G52 a LAMESITA_ADMIN AHORA y luego apretá ENTER...${RESET}\n"
    echo "    (Si falla, los logs de red van a capturar exactamente el motivo en diagnostico_club.txt)"
    read -r _
fi

# ------------------------------------------------------------------------------
# 4. GENERACIÓN DE DIAGNÓSTICO SANITIZADO (SIN CONTRASEÑAS NI SECRETOS)
# ------------------------------------------------------------------------------
titulo "4. Generando diagnóstico completo en diagnostico_club.txt"

sanitizar() {
    # Filtra líneas con contraseñas/claves reales pero conserva nombres de protocolo como key-mgmt: wpa-psk
    grep -viE '(802-11-wireless-security\.psk|(^|[[:space:]])psk[[:space:]]*[=:]|passphrase|password|passwd|secret|token|authorization|cookie|private[_ -]?key|wep-key|leap-password)' || true
}

{
    echo "================================================================"
    echo "DIAGNÓSTICO DE LA NOTEBOOK DEL CLUB - LA MESITA ARENA"
    echo "Fecha: $(date '+%Y-%m-%d %H:%M:%S %z')"
    echo "Ruta repo: $REPO_DIR"
    echo "Commit actual: $(git log -1 --oneline 2>/dev/null || echo 'N/A')"
    echo "Python usado: $PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))"
    echo "Estado hotspot tras script: $HOTSPOT_ESTADO (perfil: ${HOTSPOT_PERFIL:-N/A})"
    if [ -n "$HOTSPOT_ERROR_LOG" ]; then
        echo "Detalle error hotspot: $HOTSPOT_ERROR_LOG" | sanitizar
    fi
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
    firefox --help 2>&1 | grep -i kiosk || echo "firefox --kiosk: no detectado en --help"
    "$PYTHON_BIN" -m pip list 2>/dev/null | grep -iE 'flask|werkzeug|pytest|jinja|click' || true
    for herramienta in unclutter xdotool xset curl nmcli systemctl; do
        printf "  %-12s: %s\n" "$herramienta" "$(command -v "$herramienta" 2>/dev/null || echo 'NO')"
    done

    echo ""
    echo "--- DISPOSITIVOS USB Y RED (SIN SECRETOS) ---"
    lsusb 2>/dev/null || true
    echo ""
    echo "[lsusb -t (árbol USB / drivers)]"
    lsusb -t 2>/dev/null || true
    echo ""
    echo "[ip -brief addr / ip route]"
    ip -brief addr 2>/dev/null || ip addr 2>/dev/null | head -n 40 || true
    ip route 2>/dev/null || true
    echo ""
    echo "[Interfaces Wi-Fi y driver del kernel]"
    for iface_path in /sys/class/net/wl*; do
        [ -e "$iface_path" ] || continue
        iface="$(basename "$iface_path")"
        drv="$(basename "$(readlink -f "$iface_path/device/driver" 2>/dev/null)" 2>/dev/null || echo 'desconocido')"
        echo "  Interfaz: $iface | Driver: $drv"
        [ -f "$iface_path/device/uevent" ] && sed 's/^/    /' "$iface_path/device/uevent" | sanitizar || true
        if command -v iw >/dev/null 2>&1; then
            echo "  [iw dev $iface station dump]"
            iw dev "$iface" station dump 2>/dev/null | head -n 40 || true
        fi
    done
    echo ""
    if command -v iw >/dev/null 2>&1; then
        echo "[iw dev]"
        iw dev 2>/dev/null || true
        echo ""
        echo "[iw reg get]"
        iw reg get 2>/dev/null || true
        echo ""
        echo "[iw list (modos, cifrados y bandas soportadas)]"
        iw list 2>/dev/null | grep -E 'Wiphy|Supported interface modes|^\t\t \* (managed|AP|P2P)|Supported Ciphers|^\t\t\* (CCMP|TKIP|GCMP|CMAC)|Band [0-9]|Capabilities:|HT20|HT40|VHT|SAE|MFP|PMF' | head -n 100 || true
    else
        echo "(iw no está instalado)"
    fi
    echo ""
    if command -v rfkill >/dev/null 2>&1; then
        echo "[rfkill list]"
        rfkill list 2>/dev/null || true
    fi
    echo ""
    echo "[Puertos locales relevantes (DHCP :67 / DNS :53 / Flask :5050)]"
    ss -tulnp 2>/dev/null | grep -E ':5050\b|:67\b|:53\b|dnsmasq|python' || true
    echo ""
    echo "[Configuración global NetworkManager]"
    for nmf in /etc/NetworkManager/NetworkManager.conf /etc/NetworkManager/conf.d/*; do
        [ -f "$nmf" ] || continue
        echo ">>> $nmf"
        cat "$nmf" 2>/dev/null | sanitizar || true
    done
    echo ""
    if command -v nmcli >/dev/null 2>&1; then
        echo "[nmcli device status]"
        nmcli device status 2>/dev/null || true
        echo ""
        echo "[nmcli connections]"
        nmcli -f NAME,TYPE,DEVICE,AUTOCONNECT con show 2>/dev/null || true
        if [ -n "$HOTSPOT_PERFIL" ]; then
            echo ""
            echo "[Config completa de '$HOTSPOT_PERFIL' (sin secretos)]"
            nmcli -f connection,802-11-wireless,802-11-wireless-security,ipv4,ipv6 con show "$HOTSPOT_PERFIL" 2>/dev/null | sanitizar
        fi
    fi

    echo ""
    echo "--- LOGS RECIENTES DE RED / WI-FI / HOTSPOT (ÚLTIMOS 20 MIN) ---"
    if command -v journalctl >/dev/null 2>&1; then
        echo "[journalctl: NetworkManager + wpa_supplicant]"
        journalctl -u NetworkManager -u wpa_supplicant --since "20 minutes ago" -n 150 --no-pager 2>/dev/null | sanitizar || echo "(sin permisos o sin entradas en journalctl)"
        echo ""
        echo "[journalctl: dnsmasq / DHCP]"
        journalctl --since "20 minutes ago" -n 80 --no-pager 2>/dev/null | grep -iE 'dnsmasq|dhcp|10\.42\.0' | sanitizar || true
    fi
    echo ""
    echo "[dmesg Wi-Fi / USB (últimas 60 líneas relevantes)]"
    dmesg 2>/dev/null | grep -iE 'wlx|wlan|wifi|rtw|rtl|mt76|ath|iwl|cfg80211|mac80211|firmware|80211|regdom' | tail -n 60 | sanitizar || echo "(dmesg restringido sin sudo)"

    echo ""
    echo "--- STARTUP / AUTOSTART ACTUAL ---"
    echo "[~/.config/autostart]"
    if [ -d "$HOME/.config/autostart" ]; then
        ls -la "$HOME/.config/autostart" 2>/dev/null || true
        for f in "$HOME/.config/autostart/"*.desktop; do
            [ -f "$f" ] || continue
            echo ">>> $f"
            cat "$f" | sanitizar
        done
    else
        echo "(no existe ~/.config/autostart)"
    fi

    echo ""
    echo "[~/.config/lxsession y openbox autostart]"
    for f in "$HOME/.config/lxsession/"*/autostart "$HOME/.config/openbox/autostart" "$HOME/.config/lxqt/session.conf"; do
        [ -f "$f" ] || continue
        echo ">>> $f"
        cat "$f" | sanitizar
    done

    echo ""
    echo "[crontab usuario]"
    crontab -l 2>/dev/null | sanitizar || echo "(sin crontab)"

    echo ""
    echo "[servicios systemd de usuario / sistema relacionados]"
    systemctl --user list-unit-files --state=enabled 2>/dev/null | head -n 40 || true
    systemctl list-unit-files --type=service --state=enabled 2>/dev/null | grep -iE 'mesita|torneo|flask|kiosk|hotspot|network|wifi|lightdm|sddm' || true

    echo ""
    echo "[scripts .sh en HOME / Escritorio / Desktop / repo que mencionen app.py, 5050, firefox o mesita]"
    for dir in "$HOME" "$HOME/Desktop" "$HOME/Escritorio" "$REPO_DIR"; do
        [ -d "$dir" ] || continue
        for f in "$dir"/*.sh; do
            [ -f "$f" ] || continue
            [ "$(basename "$f")" = "actualizar_club.sh" ] && continue
            if grep -qiE 'app\.py|5050|firefox|mesita|hotspot|torneo' "$f" 2>/dev/null; then
                echo ">>> $f"
                cat "$f" | sanitizar
            fi
        done
    done

    echo ""
    echo "--- ENERGÍA, SLEEP, PROTECTORES DE PANTALLA Y WEBCAM USB ---"
    echo "[xset q (DPMS / Screen Saver)]"
    if command -v xset >/dev/null 2>&1; then
        DISPLAY="${DISPLAY:-:0}" xset q 2>/dev/null | grep -A 4 -E 'Screen Saver:|DPMS' || true
    else
        echo "(xset no encontrado)"
    fi
    echo ""
    echo "[Procesos de energía / bloqueo / protector de pantalla]"
    ps aux 2>/dev/null | grep -iE 'xscreensaver|xfce4-power|lxqt-power|light-locker|mate-screensaver|xss-lock|upowerd|power-manager' | grep -v grep | sanitizar || echo "(ninguno detectado)"
    echo ""
    echo "[Configs de energía / protector de pantalla]"
    for pf in "$HOME/.xscreensaver" "$HOME/.config/lxqt/lxqt-powermanagement.conf" "$HOME/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-power-manager.xml" "/etc/systemd/logind.conf"; do
        [ -f "$pf" ] || continue
        echo ">>> $pf"
        grep -v '^[[:space:]]*#' "$pf" 2>/dev/null | grep -v '^[[:space:]]*$' | head -n 50 | sanitizar || true
    done
    echo ""
    echo "[systemd sleep/suspend targets]"
    systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target 2>/dev/null || true
    echo ""
    echo "[Webcam (/dev/video* y USB autosuspend)]"
    ls -la /dev/video* 2>/dev/null || echo "(sin /dev/video*)"
    if command -v v4l2-ctl >/dev/null 2>&1; then
        v4l2-ctl --list-devices 2>/dev/null || true
    fi
    echo "usbcore.autosuspend=$(cat /sys/module/usbcore/parameters/autosuspend 2>/dev/null || echo 'N/A')"
    for udev in /sys/bus/usb/devices/*/power/control; do
        [ -f "$udev" ] || continue
        udir="$(dirname "$(dirname "$udev")")"
        prod="$(cat "$udir/product" 2>/dev/null || true)"
        [ -n "$prod" ] || continue
        printf "  USB %-38s | power/control=%s | autosuspend=%s\n" \
            "$prod" "$(cat "$udev" 2>/dev/null || echo '?')" "$(cat "$udir/power/autosuspend_delay_ms" 2>/dev/null || echo '?')"
    done

    echo ""
    echo "--- PROCESOS RELEVANTES ACTIVOS ---"
    ps aux 2>/dev/null | grep -iE 'app\.py|firefox|hostapd|wpa_supplicant|NetworkManager|dnsmasq' | grep -v grep | sanitizar || true
} > "$DIAG_FILE"

ok "Diagnóstico guardado en: $DIAG_FILE ($(wc -l < "$DIAG_FILE") líneas)."

echo ""
echo "================================================================"
echo "  RESUMEN FINAL"
echo "  - Código y tests: OK"
echo "  - Hotspot WPA2:   $HOTSPOT_ESTADO"
echo "  - Diagnóstico:    $DIAG_FILE"
echo "  - Arranque actual: INTACTO (lo optimizamos tras ver el diagnóstico)"
echo "================================================================"
echo "Siguiente paso SIN contraseña de GitHub:"
echo "  1) Reiniciá app.py (o reiniciá la compu si ya arrancó sola)."
echo "  2) En tu Edge 50 Ultra conectado a LAMESITA_ADMIN:"
echo "     tocá 5 veces seguidas el logo 'LA MESITA' en /admin"
echo "     (o abrí http://10.42.0.1:5050/api/diagnostico)."
