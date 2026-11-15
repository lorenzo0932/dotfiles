#!/bin/bash
# Applica il launcher Jellyfin Desktop con il workaround --no-a11y-bus.
#
# Perché serve: con il client Flatpak 2.0.0 la navigazione (indietro, cambio
# dropdown/filtri) va in SIGSEGV dentro QAccessible::registerAccessibleInterface,
# chiamato dal QtWebEngine bundled, anche senza tecnologie assistive attive.
# Issue upstream: jellyfin/jellyfin-desktop#1271 e #1262.
# `--no-a11y-bus` disabilita il proxy del bus di accessibilità per l'app e
# aggira il crash (workaround confermato da più utenti upstream).
#
# Uso: ripristino dotfiles o dopo un update del client che rigenera il .desktop.
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 1. Assicura client installato (user installation)
if ! flatpak --user info org.jellyfin.JellyfinDesktop >/dev/null 2>&1; then
    flatpak --user install -y flathub org.jellyfin.JellyfinDesktop
fi

# 2. Override del launcher: stesso desktop ID in ~/.local/share/applications
#    (ha precedenza su quello esportato dal Flatpak)
mkdir -p "$HOME/.local/share/applications"
cp -a "$SCRIPT_DIR/org.jellyfin.JellyfinDesktop.desktop" \
      "$HOME/.local/share/applications/org.jellyfin.JellyfinDesktop.desktop"
update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true

echo "OK: launcher aggiornato con --no-a11y-bus."
echo "Nota: se 'flatpak update' dice 'Nothing to do' pur con commit remoto diverso,"
echo "forzare con: flatpak --user install -y --reinstall flathub org.jellyfin.JellyfinDesktop"
