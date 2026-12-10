#!/usr/bin/env bash
# Instalador de Estudio para Fedora KDE (Plasma). NO requiere sudo.
#   Instalar:                         bash instalar_estudio_fedora.sh
#   Sin acceso directo en escritorio: bash instalar_estudio_fedora.sh --sin-escritorio
#   Desinstalar:                      bash instalar_estudio_fedora.sh --desinstalar
# Todo queda en tu carpeta personal (~/.local). Tus datos se conservan al desinstalar.

set -euo pipefail

APP_ID="org.estudio.Estudio"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
XDG_DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$XDG_DATA/estudio"              # datos (estudio_horario.json) y entorno
CODE_DIR="$APP_DIR/app"                  # código de la app
VENV="$APP_DIR/entorno"                  # Python + PySide6 propios de Estudio
BIN_DIR="$HOME/.local/bin"
UV_BIN="$BIN_DIR/uv"
APPS_DIR="$XDG_DATA/applications"
ICON_DIR="$XDG_DATA/icons/hicolor/scalable/apps"
ICON_FILE="$ICON_DIR/$APP_ID.svg"

msg()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mAviso:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

carpeta_escritorio() {
    local d
    d="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
    if [[ -z "$d" || "$d" == "$HOME" ]]; then
        d="$HOME/Escritorio"
        [[ -d "$HOME/Desktop" && ! -d "$d" ]] && d="$HOME/Desktop"
    fi
    printf '%s' "$d"
}

actualizar_cache() {
    command -v gtk-update-icon-cache >/dev/null 2>&1 \
        && gtk-update-icon-cache -q -t "$XDG_DATA/icons/hicolor" 2>/dev/null || true
    command -v update-desktop-database >/dev/null 2>&1 \
        && update-desktop-database "$APPS_DIR" 2>/dev/null || true
    # KDE: reconstruir el índice de aplicaciones para que aparezca en el menú
    if command -v kbuildsycoca6 >/dev/null 2>&1; then
        kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
    fi
}

quitar_restos_antiguos() {
    # Versiones anteriores (GTK/GJS y Python con tkinter)
    rm -f "$CODE_DIR/logica.py" "$CODE_DIR/nube.py" "$CODE_DIR/estudio.js" "$CODE_DIR/logica.js" \
          "$APPS_DIR/estudio.desktop" \
          "$XDG_DATA/icons/hicolor/scalable/apps/estudio.svg"
    rm -f "$(carpeta_escritorio)/estudio.desktop"
}

desinstalar() {
    msg "Desinstalando Estudio..."
    rm -rf "$CODE_DIR" "$VENV"
    rm -f "$BIN_DIR/estudio" "$APPS_DIR/$APP_ID.desktop" "$ICON_FILE" \
          "$(carpeta_escritorio)/$APP_ID.desktop"
    quitar_restos_antiguos
    actualizar_cache
    msg "Listo. Tus datos siguen en: $APP_DIR/estudio_horario.json (bórralos a mano si quieres)."
    exit 0
}

CREAR_ESCRITORIO=1
for arg in "$@"; do
    case "$arg" in
        --desinstalar) desinstalar ;;
        --sin-escritorio) CREAR_ESCRITORIO=0 ;;
        *) die "Opción desconocida: $arg" ;;
    esac
done

[[ -f "$SRC_DIR/estudio.py" ]] || die "Falta estudio.py junto a este instalador."

if ! grep -q '^ID=fedora' /etc/os-release 2>/dev/null; then
    warn "Este sistema no parece Fedora. Continúo, pero Estudio está pensado para Fedora KDE."
fi

command -v curl >/dev/null 2>&1 || die "Hace falta curl (viene instalado en Fedora)."

# 1) uv: gestor de Python y paquetes que vive en tu carpeta personal (sin sudo)
mkdir -p "$BIN_DIR"
if [[ ! -x "$UV_BIN" ]]; then
    msg "Descargando uv (gestor de Python, en tu carpeta personal)..."
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BIN_DIR" UV_NO_MODIFY_PATH=1 sh \
        || die "No se pudo descargar uv. Comprueba tu conexión a internet."
fi

# 2) Entorno propio con Python 3.12 y PySide6 (Qt 6, la base gráfica de KDE)
msg "Preparando Python 3.12 y PySide6 (puede tardar unos minutos la primera vez)..."
"$UV_BIN" python install 3.12 || die "No se pudo descargar Python 3.12."
rm -rf "$VENV"
"$UV_BIN" venv --python 3.12 "$VENV" || die "No se pudo crear el entorno de Python."
"$UV_BIN" pip install --python "$VENV/bin/python" PySide6-Essentials \
    || die "No se pudo instalar PySide6. Comprueba tu conexión a internet."

# Comprobar que Qt arranca en este sistema
if ! SALIDA="$("$VENV/bin/python" -c 'from PySide6.QtWidgets import QApplication; from PySide6.QtCore import qVersion; print("OK", qVersion())' 2>&1)"; then
    die "Qt no arranca en este sistema. Revisa el error y pásamelo: $SALIDA"
fi
msg "Qt listo: ${SALIDA#OK }"

# 3) Copiar la app
msg "Instalando la app en $CODE_DIR ..."
mkdir -p "$CODE_DIR" "$APPS_DIR" "$ICON_DIR"
rm -rf "$CODE_DIR"/*
cp "$SRC_DIR/estudio.py" "$CODE_DIR/"

# 4) Icono (cuadrado oscuro redondeado con sobre de cristal)
cat > "$ICON_FILE" <<'SVGEOF'
<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">
  <defs>
    <linearGradient id="fondo" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#2c2c2c"/>
      <stop offset="1" stop-color="#0c0c0c"/>
    </linearGradient>
    <linearGradient id="sobre" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#ffffff" stop-opacity="0.42"/>
      <stop offset="1" stop-color="#ffffff" stop-opacity="0.18"/>
    </linearGradient>
  </defs>
  <rect x="20" y="20" width="216" height="216" rx="50" fill="url(#fondo)" stroke="#444444" stroke-width="2"/>
  <rect x="56" y="84" width="144" height="94" rx="12" fill="url(#sobre)" stroke="#ffffff" stroke-opacity="0.55" stroke-width="2"/>
  <path d="M58 92 L128 146 L198 92" fill="none" stroke="#ffffff" stroke-opacity="0.75" stroke-width="3" stroke-linejoin="round"/>
  <path d="M60 172 L108 128 M196 172 L148 128" fill="none" stroke="#ffffff" stroke-opacity="0.3" stroke-width="2"/>
</svg>
SVGEOF

# 5) Lanzador en la terminal
cat > "$BIN_DIR/estudio" <<EOF
#!/usr/bin/env bash
exec "$VENV/bin/python" "$CODE_DIR/estudio.py" "\$@"
EOF
chmod +x "$BIN_DIR/estudio"

# 6) Entrada del menú de KDE
ENTRADA="[Desktop Entry]
Type=Application
Name=Estudio
Comment=Calendario de clases y agenda
Exec=$BIN_DIR/estudio
Icon=$APP_ID
Terminal=false
Categories=Education;
StartupWMClass=Estudio"
printf '%s\n' "$ENTRADA" > "$APPS_DIR/$APP_ID.desktop"

# 7) Acceso directo en el escritorio (opcional)
ESCRITORIO="$(carpeta_escritorio)"
if (( CREAR_ESCRITORIO )) && [[ -t 0 ]]; then
    read -r -p "¿Crear acceso directo en el escritorio ($ESCRITORIO)? [S/n] " resp || resp=""
    [[ "$resp" =~ ^[nN]$ ]] && CREAR_ESCRITORIO=0
fi
if (( CREAR_ESCRITORIO )); then
    mkdir -p "$ESCRITORIO"
    printf '%s\n' "$ENTRADA" > "$ESCRITORIO/$APP_ID.desktop"
    chmod +x "$ESCRITORIO/$APP_ID.desktop"
fi

quitar_restos_antiguos
actualizar_cache

msg "Instalación completada."
echo "  · Menú de aplicaciones de KDE: busca «Estudio»."
echo "  · Terminal: estudio"
if (( CREAR_ESCRITORIO )); then
    echo "  · Escritorio: acceso directo en $ESCRITORIO"
    echo "    Si KDE pregunta si confías en el lanzador, marca «Permitir ejecutar»."
fi
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) warn "$BIN_DIR no está en tu PATH. Añade esta línea a ~/.bashrc y abre una terminal nueva:
      export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
