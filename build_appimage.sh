#!/usr/bin/env bash
# Universal x86_64 AppImage builder for DEV UTILITIES
# Bundles glibc-2.28 portable Python 3.12 + PyQt6 + psutil + multi-vendor internal/external GPU engine.
set -euo pipefail
umask 022

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="${1:-1.1.0}"
if [ -d "${SCRIPT_DIR}/releases/20261229-1" ]; then
  DEFAULT_SRC="${SCRIPT_DIR}/releases/20261229-1"
else
  DEFAULT_SRC="${SCRIPT_DIR}"
fi
SRC_DIR="${SRC_DIR:-${DEFAULT_SRC}}"
OUT_DIR="${OUT_DIR:-${SCRIPT_DIR}/dist}"
SHARE_COPY="${SHARE_COPY:-${HOME}/Downloads/DEV-UTILITIES-${VERSION}-x86_64.AppImage}"
OUT_APPIMAGE="${OUT_DIR}/DEV-UTILITIES-${VERSION}-x86_64.AppImage"
CACHE_DIR="${CACHE_DIR:-${SCRIPT_DIR}/.appimage-cache}"
UV_BIN="${HOME}/.local/bin/uv"

if [ ! -x "$UV_BIN" ]; then
  UV_BIN="$(command -v uv)"
fi

mkdir -p "$OUT_DIR" "$CACHE_DIR"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dev-utilities-appimage.XXXXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

APPDIR="${WORK_DIR}/AppDir"
mkdir -p \
  "${APPDIR}/usr/app" \
  "${APPDIR}/usr/python" \
  "${APPDIR}/usr/site-packages" \
  "${APPDIR}/usr/share/applications" \
  "${APPDIR}/usr/share/icons/hicolor/scalable/apps" \
  "${APPDIR}/usr/share/metainfo"

echo "[1/6] Provisioning portable glibc-2.28 Python 3.12 runtime via uv..."
"$UV_BIN" python install 3.12 >/dev/null
PY312_BIN="$("$UV_BIN" python find --managed-python 3.12)"
PY312_ROOT="$(dirname "$(dirname "$(readlink -f "$PY312_BIN")")")"
echo "      Using portable Python root: ${PY312_ROOT}"

cp -a "${PY312_ROOT}/." "${APPDIR}/usr/python/"
# Prune static archives, headers, test suites, tkinter/tcl/idle to keep the AppImage lean
rm -rf \
  "${APPDIR}/usr/python/include" \
  "${APPDIR}/usr/python/share" \
  "${APPDIR}/usr/python/lib/tcl"* \
  "${APPDIR}/usr/python/lib/tk"* \
  "${APPDIR}/usr/python/lib/itcl"* \
  "${APPDIR}/usr/python/lib/thread"* \
  "${APPDIR}/usr/python/lib/"*.a \
  "${APPDIR}/usr/python/lib/python3.12/test" \
  "${APPDIR}/usr/python/lib/python3.12/idlelib" \
  "${APPDIR}/usr/python/lib/python3.12/tkinter" \
  "${APPDIR}/usr/python/lib/python3.12/turtledemo" \
  "${APPDIR}/usr/python/lib/python3.12/ensurepip" \
  "${APPDIR}/usr/python/lib/python3.12/config-"*
find "${APPDIR}/usr/python" -name '__pycache__' -type d -prune -exec rm -rf {} +

echo "[2/6] Installing manylinux_2_28 PyQt6 and psutil wheels..."
"$UV_BIN" pip install \
  --python "${APPDIR}/usr/python/bin/python3" \
  --target "${APPDIR}/usr/site-packages" \
  --only-binary=:all: \
  --quiet \
  PyQt6 psutil

# Prune unused QML/Quick/PDF/translation assets (DEV UTILITIES uses pure QtWidgets + QtSvg + QPainter)
QT6_DIR="${APPDIR}/usr/site-packages/PyQt6/Qt6"
if [ -d "$QT6_DIR" ]; then
  rm -rf \
    "${QT6_DIR}/qml" \
    "${QT6_DIR}/translations" \
    "${QT6_DIR}/lib/libQt6Quick"* \
    "${QT6_DIR}/lib/libQt6Qml"* \
    "${QT6_DIR}/lib/libQt6Pdf"* \
    "${QT6_DIR}/lib/libQt6Designer"* \
    "${QT6_DIR}/lib/libQt6ShaderTools"* \
    "${QT6_DIR}/plugins/qmltooling" \
    "${QT6_DIR}/plugins/designer"
fi
find "${APPDIR}/usr/site-packages" -name '__pycache__' -type d -prune -exec rm -rf {} +

echo "[3/6] Staging DEV UTILITIES modules & running privacy audit..."
APP_FILES=(
  utilities_ui.py
  utilities_pages.py
  utilities_hud.py
  utilities_api.py
  telemetry_core.py
  telemetry_models.py
  ai_engine.py
  utilityctl.py
  dev-utilities.svg
  README.md
)
for f in "${APP_FILES[@]}"; do
  install -m 0644 "${SRC_DIR}/${f}" "${APPDIR}/usr/app/${f}"
done

# Privacy check: ensure zero personal paths or private LAN IPs exist in packaged Python modules
if grep -RInE '(/home/box|/home/devnas|box55|box99|192\.168\.[0-9]+\.[0-9]+|10\.99\.[0-9]+\.[0-9]+)' "${APPDIR}/usr/app/"*.py; then
  echo "ERROR: Private path or IP found in packaged app modules!" >&2
  exit 1
fi

echo "[4/6] Writing AppRun launcher and freedesktop AppImage metadata..."
cat > "${APPDIR}/AppRun" <<'EOF'
#!/bin/sh
set -eu

HERE="$(dirname "$(readlink -f "$0")")"
PY="${HERE}/usr/python/bin/python3"

export DEV_UTILITIES_PORTABLE=1
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export PYTHONHOME="${HERE}/usr/python"
export PYTHONPATH="${HERE}/usr/app:${HERE}/usr/site-packages"
export QT_PLUGIN_PATH="${HERE}/usr/site-packages/PyQt6/Qt6/plugins"

if [ -z "${QT_QPA_PLATFORM:-}" ] && [ -n "${DISPLAY:-}" ]; then
  export QT_QPA_PLATFORM="xcb;wayland"
fi

if [ "$#" -eq 0 ]; then
  exec "$PY" -B "${HERE}/usr/app/utilities_ui.py"
fi

action="$1"
shift
case "$action" in
  --gui)
    exec "$PY" -B "${HERE}/usr/app/utilities_ui.py" "$@"
    ;;
  --status|--restore|--profile|--turbo)
    exec "$PY" -B "${HERE}/usr/app/utilityctl.py" "${action#--}" "$@"
    ;;
  --telemetry|--processes|--diagnostics|--alerts|--ai-context|--ai-status|--ask)
    exec "$PY" -B "${HERE}/usr/app/utilities_api.py" "${action#--}" "$@"
    ;;
  --overlay)
    exec "$PY" -B "${HERE}/usr/app/utilities_hud.py" "$@"
    ;;
  --version|-V)
    printf 'DEV UTILITIES 1.1.0 (Universal x86_64 AppImage)\n'
    exit 0
    ;;
  --help|-h)
    cat <<'USAGE'
DEV UTILITIES — Universal Linux Hardware Monitor, Diagnostics, HUD & Local AI
Supports internal & external GPUs (NVIDIA RTX/GTX, AMD Radeon, Intel Arc/Iris/UHD, Thunderbolt/USB4/OCuLink eGPU).

Usage:
  ./DEV-UTILITIES-x86_64.AppImage                  Launch full 10-tab desktop GUI
  ./DEV-UTILITIES-x86_64.AppImage --overlay        Launch standalone translucent HUD overlay
  ./DEV-UTILITIES-x86_64.AppImage --diagnostics --text
                                                   Run 8-subsystem hardware & SMART diagnostic report
  ./DEV-UTILITIES-x86_64.AppImage --telemetry      Emit full JSON hardware snapshot
  ./DEV-UTILITIES-x86_64.AppImage --processes      Emit top processes JSON
  ./DEV-UTILITIES-x86_64.AppImage --alerts         Emit active threshold alerts JSON
  ./DEV-UTILITIES-x86_64.AppImage --ai-status      Inspect local Ollama engine & VRAM advisor
  ./DEV-UTILITIES-x86_64.AppImage --ask "question" Ask local Ollama grounded in live system telemetry
USAGE
    exit 0
    ;;
  *)
    printf 'Unknown option: %s\nRun with --help for usage.\n' "$action" >&2
    exit 2
    ;;
esac
EOF
chmod 0755 "${APPDIR}/AppRun"

cat > "${APPDIR}/dev-utilities.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=DEV UTILITIES
GenericName=System Monitor, Diagnostics, HUD & Local AI
Comment=Live CPU, GPU (NVIDIA, AMD Radeon, Intel & external eGPU), SMART/NVMe, network, process, alert, HUD overlay and local Ollama AI
Exec=AppRun
Icon=dev-utilities
Terminal=false
Categories=System;Monitor;Utility;
Keywords=GPU;RTX;Radeon;Intel;eGPU;CPU;RAM;NVMe;SMART;Network;Overlay;Ollama;Diagnostics;
StartupNotify=true
X-AppImage-Version=1.1.0
EOF
chmod 0644 "${APPDIR}/dev-utilities.desktop"
cp "${APPDIR}/dev-utilities.desktop" "${APPDIR}/usr/share/applications/dev-utilities.desktop"
cp "${SRC_DIR}/dev-utilities.svg" "${APPDIR}/dev-utilities.svg"
cp "${SRC_DIR}/dev-utilities.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/dev-utilities.svg"
ln -sf dev-utilities.svg "${APPDIR}/.DirIcon"

cat > "${APPDIR}/usr/share/metainfo/org.devutilities.app.appdata.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>org.devutilities.app</id>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>MIT</project_license>
  <name>DEV UTILITIES</name>
  <summary>Universal Linux hardware telemetry, diagnostics, HUD overlay, and local Ollama AI</summary>
  <description>
    <p>Real-time Linux hardware monitor supporting internal and external NVIDIA, AMD Radeon, and Intel GPUs, NVMe/SMART storage health, network latency, process tree inspection, configurable alerts, translucent HUD overlay, and 100% local loopback Ollama AI.</p>
  </description>
</component>
EOF

# Ensure entire AppDir is world-readable so any user account on any Linux machine can run it
chmod -R a+rX "${APPDIR}"

echo "[5/6] Acquiring static Type-2 AppImage runtime (x86_64)..."
RUNTIME_BIN="${CACHE_DIR}/runtime-x86_64"
if [ ! -s "$RUNTIME_BIN" ]; then
  curl -fsSL -o "${RUNTIME_BIN}.tmp" \
    "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
  chmod 0755 "${RUNTIME_BIN}.tmp"
  mv "${RUNTIME_BIN}.tmp" "$RUNTIME_BIN"
fi
# Verify ELF + Type-2 AppImage magic ('AI\x02' at byte offset 8)
python3 - "$RUNTIME_BIN" <<'PY'
import sys
data = open(sys.argv[1], "rb").read(16)
assert data[:4] == b"\x7fELF", "Invalid ELF header in runtime-x86_64"
assert data[8:11] == b"AI\x02", f"Missing Type-2 AppImage magic in runtime: {data[8:12]!r}"
PY

echo "[6/6] Compressing SquashFS payload (zstd) and assembling AppImage..."
PAYLOAD_SQFS="${WORK_DIR}/payload.squashfs"
mksquashfs "$APPDIR" "$PAYLOAD_SQFS" \
  -root-owned \
  -noappend \
  -comp zstd \
  -Xcompression-level 15 \
  -b 262144 \
  -quiet

cat "$RUNTIME_BIN" "$PAYLOAD_SQFS" > "${OUT_APPIMAGE}.tmp"
chmod 0755 "${OUT_APPIMAGE}.tmp"
mv "${OUT_APPIMAGE}.tmp" "$OUT_APPIMAGE"
cp -f "$OUT_APPIMAGE" "$SHARE_COPY"
chmod 0755 "$SHARE_COPY"

(cd "$OUT_DIR" && sha256sum "$(basename "$OUT_APPIMAGE")" > "$(basename "$OUT_APPIMAGE").sha256")

echo "Built AppImage:"
ls -lh "$OUT_APPIMAGE" "$SHARE_COPY"
cat "${OUT_APPIMAGE}.sha256"
