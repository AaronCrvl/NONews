#!/bin/sh
# Remove o NONews instalado pelo install.sh.
#   ./uninstall.sh          tira o app, os ícones e o atalho (mantém seus tópicos, salvos e histórico)
#   ./uninstall.sh --tudo   também apaga config, estado (salvos, lidos, histórico) e cache
set -eu
ICONES=$HOME/.local/share/icons/hicolor
rm -rf "$HOME/.local/share/nonews"
rm -f "$HOME/.local/share/applications/io.github.aaroncrvl.NONews.desktop"
rm -f "$ICONES/scalable/apps/io.github.aaroncrvl.NONews.svg" "$ICONES/symbolic/apps/io.github.aaroncrvl.NONews-symbolic.svg" \
      "$ICONES/scalable/apps/io.github.aaroncrvl.NONews-symbolic.svg"
gtk-update-icon-cache -q -t -f "$ICONES" 2>/dev/null || true
if [ "${1:-}" = "--tudo" ]; then
    rm -rf "$HOME/.config/nonews" "$HOME/.local/state/nonews" "$HOME/.cache/nonews"
    echo "NONews removido, com tópicos, salvos e cache."
else
    echo "NONews removido. Seus tópicos e salvos ficaram em ~/.config/nonews e ~/.local/state/nonews (apague com --tudo)."
fi
