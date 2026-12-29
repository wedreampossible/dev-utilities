#!/usr/bin/env bash
# Debian / Ubuntu .deb package builder for DEV UTILITIES (Double-Click GUI + APT Terminal compatible)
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
PKG_FILENAME="dev-utilities_${VERSION}_amd64.deb"
OUT_DEB="${OUT_DIR}/${PKG_FILENAME}"
SHARE_DEB="${SHARE_DEB:-${HOME}/Downloads/${PKG_FILENAME}}"

mkdir -p "$OUT_DIR"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dev-utilities-deb.XXXXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

PKGROOT="${WORK_DIR}/pkg"
mkdir -p \
  "${PKGROOT}/DEBIAN" \
  "${PKGROOT}/opt/dev-utilities" \
  "${PKGROOT}/usr/bin" \
  "${PKGROOT}/usr/share/applications" \
  "${PKGROOT}/usr/share/icons/hicolor/scalable/apps" \
  "${PKGROOT}/usr/share/doc/dev-utilities" \
  "${PKGROOT}/etc/udev/rules.d" \
  "${PKGROOT}/etc/tmpfiles.d"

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
  install -m 0644 "${SRC_DIR}/${f}" "${PKGROOT}/opt/dev-utilities/${f}"
done

# Privacy audit: zero private home paths or private LAN IPs in packaged code
if grep -RInE '(/home/box|/home/devnas|box55|box99|192\.168\.[0-9]+\.[0-9]+|10\.99\.[0-9]+\.[0-9]+)' "${PKGROOT}/opt/dev-utilities/"*.py; then
  echo "ERROR: Private path or IP found in packaged .deb modules!" >&2
  exit 1
fi

cat > "${PKGROOT}/usr/bin/dev-utilities" <<'EOF'
#!/bin/sh
set -eu

APP_DIR="/opt/dev-utilities"
export DEV_UTILITIES_PORTABLE=1
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1

if [ -z "${QT_QPA_PLATFORM:-}" ] && [ -n "${DISPLAY:-}" ]; then
  export QT_QPA_PLATFORM="xcb;wayland"
fi

if [ "$#" -eq 0 ]; then
  exec /usr/bin/python3 -B "${APP_DIR}/utilities_ui.py"
fi

action="$1"
shift
case "$action" in
  --gui)
    exec /usr/bin/python3 -B "${APP_DIR}/utilities_ui.py" "$@"
    ;;
  --status|--restore|--profile|--turbo)
    exec /usr/bin/python3 -B "${APP_DIR}/utilityctl.py" "${action#--}" "$@"
    ;;
  --telemetry|--processes|--diagnostics|--alerts|--ai-context|--ai-status|--ask)
    exec /usr/bin/python3 -B "${APP_DIR}/utilities_api.py" "${action#--}" "$@"
    ;;
  --overlay)
    exec /usr/bin/python3 -B "${APP_DIR}/utilities_hud.py" "$@"
    ;;
  --version|-V)
    printf 'DEV UTILITIES 1.1.0 (Debian/Ubuntu Package)\n'
    exit 0
    ;;
  --help|-h)
    cat <<'USAGE'
DEV UTILITIES — Universal Linux Hardware Monitor, Diagnostics, HUD & Local AI
Usage:
  dev-utilities                      Launch full 10-tab desktop GUI
  dev-utilities --overlay            Launch standalone translucent HUD overlay
  dev-utilities --diagnostics --text Run 8-subsystem hardware & SMART diagnostic report
  dev-utilities --telemetry          Emit full JSON hardware snapshot
  dev-utilities --processes          Emit top processes JSON
  dev-utilities --alerts             Emit active threshold alerts JSON
  dev-utilities --ai-status          Inspect local Ollama engine & VRAM advisor
  dev-utilities --ask "question"     Ask local Ollama grounded in live system telemetry
USAGE
    exit 0
    ;;
  *)
    printf 'Unknown option: %s\nRun dev-utilities --help for usage.\n' "$action" >&2
    exit 2
    ;;
esac
EOF
chmod 0755 "${PKGROOT}/usr/bin/dev-utilities"

cat > "${PKGROOT}/usr/share/applications/dev-utilities.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=DEV UTILITIES
GenericName=System Monitor, Diagnostics, HUD & Local AI
Comment=Live CPU, GPU (NVIDIA, AMD Radeon, Intel & external eGPU), SMART/NVMe, network, process, alert, HUD overlay and local Ollama AI
Exec=/usr/bin/dev-utilities
Icon=dev-utilities
Terminal=false
Categories=System;Monitor;Utility;
Keywords=GPU;RTX;Radeon;Intel;eGPU;CPU;RAM;NVMe;SMART;Network;Overlay;Ollama;HuggingFace;Diagnostics;
StartupNotify=true
EOF
chmod 0644 "${PKGROOT}/usr/share/applications/dev-utilities.desktop"
install -m 0644 "${SRC_DIR}/dev-utilities.svg" "${PKGROOT}/usr/share/icons/hicolor/scalable/apps/dev-utilities.svg"
install -m 0644 "${SRC_DIR}/README.md" "${PKGROOT}/usr/share/doc/dev-utilities/README.md"

# Read-only RAPL powercap permissions so non-root desktop users see live CPU wattage automatically
cat > "${PKGROOT}/etc/udev/rules.d/99-dev-utilities-rapl.rules" <<'EOF'
SUBSYSTEM=="powercap", KERNEL=="intel-rapl*", RUN+="/bin/chmod 0444 /sys%p/energy_uj"
EOF
cat > "${PKGROOT}/etc/tmpfiles.d/dev-utilities-rapl.conf" <<'EOF'
z /sys/class/powercap/intel-rapl*/energy_uj 0444 root root - -
z /sys/class/powercap/intel-rapl*/*/energy_uj 0444 root root - -
EOF

INSTALLED_KB="$(du -sk "${PKGROOT}" | awk '{print $1}')"

cat > "${PKGROOT}/DEBIAN/control" <<EOF
Package: dev-utilities
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: amd64
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.10), python3-pyqt6, python3-pyqt6.qtsvg, python3-psutil
Recommends: power-profiles-daemon, smartmontools, pciutils, curl
Maintainer: DEV APPS <wedreampossible@users.noreply.github.com>
Homepage: https://github.com/wedreampossible/dev-utilities
Description: Universal Linux Hardware Telemetry, Diagnostics, HUD & Local AI
 Real-time flicker-free Linux system monitor built in the DEV APPS interface.
 Supports internal and external NVIDIA, AMD Radeon, and Intel GPUs (including
 Thunderbolt, USB4, and OCuLink eGPUs), per-core CPU frequencies and RAPL
 package wattage, NVMe/SMART storage health, network gateway latency, process
 tree inspection, configurable threshold alerts, an always-on-top translucent
 desktop HUD with adaptive low-resource polling, and 100% local loopback
 Ollama + Hugging Face GGUF AI model discovery and troubleshooting.
EOF

cat > "${PKGROOT}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
  if command -v systemd-tmpfiles >/dev/null 2>&1; then
    systemd-tmpfiles --create /etc/tmpfiles.d/dev-utilities-rapl.conf >/dev/null 2>&1 || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
  fi
fi
exit 0
EOF
chmod 0755 "${PKGROOT}/DEBIAN/postinst"

cat > "${PKGROOT}/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "${PKGROOT}/DEBIAN/postrm"

dpkg-deb --build --root-owner-group "$PKGROOT" "$OUT_DEB" >/dev/null
cp -f "$OUT_DEB" "$SHARE_DEB"
(cd "$OUT_DIR" && sha256sum "$PKG_FILENAME" > "${PKG_FILENAME}.sha256")

echo "Built Debian package:"
ls -lh "$OUT_DEB" "$SHARE_DEB"
cat "${OUT_DEB}.sha256"
