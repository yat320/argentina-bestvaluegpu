#!/usr/bin/env bash
# Actualiza los precios de placas USADAS desde Mercado Libre y los sube.
# Correr desde la PC (IP de casa), dentro de la carpeta del repo:  ./scripts/usadas.sh
set -euo pipefail
cd "$(dirname "$0")/.."

MINIMO=30  # con menos publicaciones, algo anda mal: no se actualiza nada

echo "== Bajando lo último del repo"
git pull --rebase --autostash

echo "== Buscando usadas en Mercado Libre (tarda unos minutos)"
python3 scripts/mercadolibre.py > data/usadas.csv 2> data/usadas.log || {
  tail -n 5 data/usadas.log; echo "No se actualizó nada."; exit 1; }
tail -n 1 data/usadas.log

n=$(($(wc -l < data/usadas.csv) - 1))
if [ "$n" -lt "$MINIMO" ]; then
  echo "Solo $n publicaciones (mínimo $MINIMO). No se actualiza. Ver data/usadas.log"
  exit 1
fi

python3 scripts/precios_desde_csv.py data/usadas.csv --fuente mercadolibre

git add data/precios.json
if git diff --cached --quiet; then echo "Sin cambios."; exit 0; fi
git commit -q -m "Precios de usadas de Mercado Libre del $(date +%d/%m/%Y)"
git push
echo "== Listo: $n publicaciones usadas subidas."
