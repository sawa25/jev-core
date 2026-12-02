#!/usr/bin/env bash
# Делает `import jev_core` доступным любому python3 пользователя (аналог editable-установки,
# без сети и pip): кладёт .pth с путём к этому каталогу в user-site. Идемпотентно.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SITE="$(python3 -c 'import site; print(site.getusersitepackages())')"
mkdir -p "$SITE"
echo "$ROOT" > "$SITE/jev_core.pth"
echo "jev_core.pth -> $SITE (путь: $ROOT)"
mkdir -p "$HOME/.config/jev"
if [ ! -f "$HOME/.config/jev/.env" ]; then
  echo "Нет ~/.config/jev/.env — создайте (права 600) с TYPESAFE_API_KEY=... и при необходимости TYPESAFE_PROXY=..."
fi
cd /tmp && python3 -c 'import jev_core; print("import jev_core: ok")'
