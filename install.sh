#!/usr/bin/env sh
# Installs the `mdsuite` command (Linux/macOS). Usage: ./install.sh [--uninstall]
set -e
root="$(cd "$(dirname "$0")" && pwd)"
# Pick the first interpreter that is Python >= 3.8 (`python` may be 2.x, or an old 3.x).
py=""; found=""
for c in python3 python; do
  command -v "$c" >/dev/null 2>&1 || continue
  v="$("$c" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)" || continue
  found="$found $c ($v)"
  if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)'; then py="$(command -v "$c")"; break; fi
done
[ -n "$py" ] || { echo "Python 3.8+ nao encontrado.${found:+ Encontrado:$found.}" >&2; exit 1; }
echo "Usando Python $("$py" -c 'import platform; print(platform.python_version())') ($py)"

if [ "$1" = "--uninstall" ]; then
  if command -v pipx >/dev/null 2>&1; then pipx uninstall mdsuite-api; else "$py" -m pip uninstall -y mdsuite-api; fi
  echo "Removido. (A configuracao em ~/.config/mdsuite foi mantida.)"
  exit 0
fi

if command -v pipx >/dev/null 2>&1; then
  pipx install --force "$root"
else
  "$py" -m pip install --user --upgrade --force-reinstall "$root"
  bin="$("$py" -c 'import sysconfig; print(sysconfig.get_path("scripts", "posix_user"))')"
  case ":$PATH:" in *":$bin:"*) ;; *) echo "Adicione ao PATH: export PATH=\"$bin:\$PATH\"" ;; esac
fi

echo
echo "Pronto! Rode 'mdsuite' -- na primeira vez ele pergunta as pastas dos apps."
echo "Reconfigurar: mdsuite config   |   Ajuda: mdsuite --help"
