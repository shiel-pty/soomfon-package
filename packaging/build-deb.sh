#!/bin/bash
# Build soomfon_*.deb
# Run from the repo root: bash packaging/build-deb.sh

set -e
cd "$(dirname "$0")/.."

VERSION=$(grep '^version' pyproject.toml | head -1 | sed 's/.*"\(.*\)".*/\1/')
PKG="soomfon_${VERSION}"
STAGE="packaging/debian/soomfon"

echo "Building soomfon $VERSION ..."

# ── Copy Python package ──────────────────────────────────────────────────────
PYLIB="$STAGE/usr/lib/python3/dist-packages"
rm -rf "$PYLIB/soomfon"
mkdir -p "$PYLIB/soomfon"
cp __init__.py __main__.py config.py daemon.py device.py executor.py gui.py "$PYLIB/soomfon/"

# Assets → /usr/share/soomfon/assets/
rm -rf "$STAGE/usr/share/soomfon/assets"
mkdir -p "$STAGE/usr/share/soomfon/assets"
cp -r assets/media "$STAGE/usr/share/soomfon/assets/"

# ── Launcher script ──────────────────────────────────────────────────────────
cat > "$STAGE/usr/bin/soomfon" <<'EOF'
#!/usr/bin/env python3
import sys
# Allow running without being installed as a package
sys.path.insert(0, '/usr/lib/python3/dist-packages')
from soomfon.__main__ import *  # noqa: F401,F403
EOF
chmod 755 "$STAGE/usr/bin/soomfon"

# We need __main__ to export a callable for the script above.
# Patch it inline if needed — the module already handles --daemon.
cat > "$STAGE/usr/bin/soomfon" <<'EOF'
#!/usr/bin/env python3
import sys
import runpy
sys.path.insert(0, '/usr/lib/python3/dist-packages')
runpy.run_module('soomfon', run_name='__main__', alter_sys=True)
EOF
chmod 755 "$STAGE/usr/bin/soomfon"

# ── udev rule ────────────────────────────────────────────────────────────────
mkdir -p "$STAGE/etc/udev/rules.d"
cp packaging/99-soomfon.rules "$STAGE/etc/udev/rules.d/"

# ── systemd user service ─────────────────────────────────────────────────────
mkdir -p "$STAGE/usr/lib/systemd/user"
cp packaging/soomfon.service "$STAGE/usr/lib/systemd/user/"

# ── Desktop entry ─────────────────────────────────────────────────────────────
mkdir -p "$STAGE/usr/share/applications"
cp packaging/soomfon.desktop "$STAGE/usr/share/applications/"

# ── Docs ─────────────────────────────────────────────────────────────────────
mkdir -p "$STAGE/usr/share/doc/soomfon"
cp README.md LICENSE "$STAGE/usr/share/doc/soomfon/"
gzip -9 -c /dev/null > "$STAGE/usr/share/doc/soomfon/changelog.gz" 2>/dev/null || true

# ── Update control version ───────────────────────────────────────────────────
sed -i "s/^Version:.*/Version: $VERSION/" "$STAGE/DEBIAN/control"

# ── Fix permissions ───────────────────────────────────────────────────────────
find "$STAGE" -type d -exec chmod 755 {} \;
find "$STAGE" -type f ! -name "postinst" -exec chmod 644 {} \;
chmod 755 "$STAGE/usr/bin/soomfon"
chmod 755 "$STAGE/DEBIAN/postinst"

# ── Build .deb ────────────────────────────────────────────────────────────────
mkdir -p dist
dpkg-deb --build --root-owner-group "$STAGE" "dist/${PKG}.deb"

echo ""
echo "Built: dist/${PKG}.deb"
echo "Install with: sudo dpkg -i dist/${PKG}.deb"
