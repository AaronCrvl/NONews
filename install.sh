#!/bin/sh
# Instala o NONews só para o seu usuário, em ~/.local (sem root).
#   ./install.sh    app, ícones e atalho no menu
set -eu
cd "$(dirname "$(readlink -f "$0")")"

PASTA=$HOME/.local/share/nonews
ICONES=$HOME/.local/share/icons/hicolor
ATALHO=$HOME/.local/share/applications/io.github.aaroncrvl.NONews.desktop

# dependências: só avisa, quem instala os pacotes é você
python3 - <<'PY' || echo "aviso: faltam pacotes do GTK4/libadwaita (veja o README: python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1)"
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk
PY
python3 -c "import gi; gi.require_version('WebKit2', '4.1')" 2>/dev/null \
    || echo "aviso: sem gir1.2-webkit2-4.1 a página original abre no navegador (o modo leitura funciona normal)"

mkdir -p "$PASTA" "$ICONES/scalable/apps" "$ICONES/symbolic/apps" "$(dirname "$ATALHO")"
install -m 0755 src/nonews.py src/pagina.py "$PASTA/"
install -m 0644 src/nucleo.py "$PASTA/"
install -m 0644 data/icons/hicolor/scalable/apps/*.svg "$ICONES/scalable/apps/"
install -m 0644 data/icons/hicolor/symbolic/apps/*.svg "$ICONES/symbolic/apps/"
install -m 0644 data/icons/hicolor/symbolic/apps/*.svg "$ICONES/scalable/apps/"   # o GTK4 procura o simbólico aqui
sed "s|@PASTA@|$PASTA|g" data/io.github.aaroncrvl.NONews.desktop.in > "$ATALHO"
gtk-update-icon-cache -q -t -f "$ICONES" 2>/dev/null || true
update-desktop-database -q "$(dirname "$ATALHO")" 2>/dev/null || true
echo "NONews instalado em $PASTA (procure por NONews no menu ou rode: python3 $PASTA/nonews.py)"
