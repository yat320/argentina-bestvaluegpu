#!/usr/bin/env python3
"""Saca precios de placas de video USADAS del listado de Mercado Libre Argentina.

Tiene que correr desde una PC con IP de casa: Mercado Libre bloquea las IPs
de servidores y de la nube (GitHub Actions incluido). La API de búsqueda pide
token desde abril de 2025, así que esto lee el HTML del listado
(listado.mercadolibre.com.ar), el mismo que ve el navegador.

Por cada placa de data/gpus.json busca su nombre con el filtro "Usado"
(ITEM*CONDITION_2230581), sigue el link "Siguiente" hasta MAX_PAGINAS y lee
las tarjetas de producto (poly-card): título, precio actual en pesos y link.
Las publicaciones pasan por el mismo matching que HardGamers (placa_de) y
por una lista de descarte propia de usados (rotas, repuestos, lotes).

Escribe un CSV con el formato de precios_desde_csv.py:

    id,condicion,precio,url,tienda,titulo

    python scripts/mercadolibre.py > data/usadas.csv
    python scripts/mercadolibre.py --guardar > data/usadas.csv   # guarda cada página en debug/
    python scripts/mercadolibre.py pagina1.html pagina2.html > data/usadas.csv  # páginas guardadas con Ctrl+S

Si Mercado Libre muestra una pantalla de verificación en vez del listado,
el script lo avisa y corta. En ese caso: abrir el listado en el navegador,
guardar las páginas con Ctrl+S y pasárselas como archivos.
"""
import csv
import html
import random
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardgamers import cargar_gpus, placa_de, texto  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
DEBUG = RAIZ / "debug"
LISTADO = "https://listado.mercadolibre.com.ar/{}_ITEM*CONDITION_2230581_NoIndex_True"
MAX_PAGINAS = 3          # unas 150 publicaciones por placa como mucho
PAUSA = (3.0, 6.0)       # segundos entre pedidos, al azar dentro de este rango
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9",
}

# Usados que no sirven como precio de una placa que anda.
DESCARTE_USADA = re.compile(
    r"\b(REPARAR|REPUESTOS?|PARA PARTES|NO FUNCIONA|SIN FUNCIONAR|NO ANDA|"
    r"FALLA|FALLANDO|DEFECTUOSA|NO ENCIENDE|NO DA VIDEO|SIN VIDEO|ARTEFACTOS?|"
    r"ROTA|QUEMADA|LOTE|PERMUTO|CANJE)\b"
)
# Pantalla de verificación / login en lugar del listado.
BLOQUEO = re.compile(r"account-verification|suspicious|captcha|gz/account|"
                     r"Para continuar, ingres", re.I)


def slug(s):
    s = unicodedata.normalize("NFD", s.lower())
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def sin_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def tarjetas(pagina):
    """(titulo, precio, url) de cada publicación del listado."""
    # Cada resultado es un <li class="ui-search-layout__item">; se corta la
    # página en esos pedazos para no mezclar el precio de una con el título de otra.
    trozos = re.split(r'<li[^>]*class="[^"]*ui-search-layout__item', pagina)[1:]
    if not trozos:  # por si cambia el <li>: cortar por la tarjeta misma
        trozos = re.split(r'<div[^>]*class="[^"]*\bpoly-card\b', pagina)[1:]
    for t in trozos:
        a = re.search(r'<a\b[^>]*class="[^"]*poly-component__title[^"]*"[^>]*>(.*?)</a>', t, re.S)
        if not a:
            continue
        href = re.search(r'href="([^"]+)"', a.group(0))
        titulo = texto(a.group(1))
        # Precio actual: el bloque poly-price__current (el tachado es el "antes").
        bloque = re.search(r'class="[^"]*poly-price__current.*?</div>', t, re.S)
        zona = bloque.group(0) if bloque else re.sub(r"<s\b.*?</s>", "", t, flags=re.S)
        moneda = re.search(r'andes-money-amount__currency-symbol[^>]*>([^<]*)<', zona)
        entero = re.search(r'andes-money-amount__fraction[^>]*>([\d.]+)<', zona)
        if not (href and titulo and entero):
            continue
        if moneda and moneda.group(1).strip() not in ("$", ""):
            continue  # US$ u otra moneda
        precio = int(entero.group(1).replace(".", ""))
        url = html.unescape(href.group(1)).split("#")[0]
        yield titulo, precio, url


def siguiente(pagina):
    """El link de la página siguiente del listado, o None."""
    for a in re.findall(r"<a\b[^>]*>", pagina):
        if re.search(r'title="Siguiente"|pagination__button--next|pagination__link--next', a):
            h = re.search(r'href="([^"]+)"', a)
            if h:
                return html.unescape(h.group(1))
    m = re.search(r'andes-pagination__button--next[^>]*>\s*<a[^>]*href="([^"]+)"', pagina)
    return html.unescape(m.group(1)) if m else None


def bajar(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


class Bloqueado(Exception):
    pass


def paginas_de(g, guardar):
    url = LISTADO.format(slug(g["busqueda"]))
    for n in range(1, MAX_PAGINAS + 1):
        try:
            pagina = bajar(url)
        except HTTPError as e:
            if e.code in (403, 429):
                raise Bloqueado(f"HTTP {e.code} en {url}")
            print(f"[error] HTTP {e.code} en {url}", file=sys.stderr)
            return
        except URLError as e:
            print(f"[error] sin conexión: {e.reason}", file=sys.stderr)
            return
        if guardar:
            DEBUG.mkdir(exist_ok=True)
            (DEBUG / f"ml-{g['id']}-{n}.html").write_text(pagina, encoding="utf-8")
        if "poly-component__title" not in pagina and BLOQUEO.search(pagina):
            raise Bloqueado(f"pantalla de verificación en {url}")
        yield url, pagina
        url = siguiente(pagina)
        if not url:
            return
        time.sleep(random.uniform(*PAUSA))


def main(args):
    guardar = "--guardar" in args
    archivos = [a for a in args if a != "--guardar"]
    gpus = cargar_gpus()

    if archivos:
        fuentes = ((f, Path(f).read_text(encoding="utf-8", errors="replace")) for f in archivos)
    else:
        def todas():
            for i, (_, g) in enumerate(gpus):
                if i:
                    time.sleep(random.uniform(*PAUSA))
                yield from paginas_de(g, guardar)
        fuentes = todas()

    out = csv.writer(sys.stdout)
    out.writerow(["id", "condicion", "precio", "url", "tienda", "titulo"])
    vistos, total, leidas = set(), 0, 0
    try:
        for fuente, pagina in fuentes:
            n = 0
            for titulo, precio, url in tarjetas(pagina):
                leidas += 1
                if DESCARTE_USADA.search(sin_acentos(titulo).upper()):
                    continue
                g = placa_de(titulo, gpus)
                if not g:
                    print(f"[sin placa] {titulo}", file=sys.stderr)
                    continue
                # Una publicación puede salir en dos búsquedas (ej. "RTX 4070" y "RTX 4070 Super").
                pub = re.search(r"MLA-?\d+", url)
                k = pub.group(0).replace("-", "") if pub else url
                if k in vistos:
                    continue
                vistos.add(k)
                out.writerow([g["id"], "usada", precio, url, "Mercado Libre", titulo])
                n += 1
            total += n
            print(f"[ok] {fuente}: {n} publicaciones", file=sys.stderr)
    except Bloqueado as e:
        print(f"[bloqueado] Mercado Libre no mostró el listado ({e}). "
              "Probá más tarde, o guardá las páginas desde el navegador y pasalas como archivos.",
              file=sys.stderr)
        sys.exit(2)
    if leidas == 0:
        print("[error] No se encontró ninguna tarjeta de producto. Puede que Mercado Libre haya "
              "cambiado su página: correr con --guardar y revisar debug/.", file=sys.stderr)
        sys.exit(3)
    print(f"[total] {total} publicaciones usadas", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
