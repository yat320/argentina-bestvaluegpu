#!/usr/bin/env python3
"""Saca precios de placas de video de páginas de HardGamers (hardgamers.com.ar).

HardGamers junta productos nuevos de tiendas argentinas. Cada producto viene
con microdatos de schema.org (nombre, precio en ARS, condición), así que no
depende del diseño de la página.

Lee páginas guardadas desde el navegador (Ctrl+S), las baja de una URL o
recorre la categoría entera de placas de video (--categoria, página por
página, respetando el Crawl-delay de 5 s de su robots.txt), y escribe un CSV
con el formato de precios_desde_csv.py:

    id,condicion,precio,url,tienda,titulo

Solo quedan las publicaciones cuyo título coincide con una placa de
data/gpus.json: misma línea (RTX, GTX, RX, Arc), mismo número, misma variante
(Ti, Super, XT…) y, si el título dice la memoria, la misma VRAM.

    python scripts/hardgamers.py --categoria > data/precios.csv
    python scripts/hardgamers.py pagina1.html "https://www.hardgamers.com.ar/..." > data/precios.csv
"""
import csv
import html
import json
import re
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

DATA = Path(__file__).resolve().parent.parent / "data"
BASE = "https://www.hardgamers.com.ar"
CATEGORIA = BASE + "/search?category=placas-de-video&page={}"
PAUSA = 5  # Crawl-delay de su robots.txt

# Línea, número y variante: "RTX 4060 TI", "RX7600 XT", "ARC B580".
CHIP = re.compile(r"\b(RTX|GTX|RX|ARC)\s*-?\s*([A-Z]?\d{3,4})(?:\s*(TI|SUPER|XTX|XT|GRE))?\b")
MEMORIA = re.compile(r"\b(\d{1,2})\s*GB?\b")  # "8GB", "8 GB" y "8G"
# Títulos que nombran la placa pero no son una placa suelta.
# La caja sola: "Caja vacía RTX 3080", "Solo caja", o un título que empieza
# con "Caja". "Con caja" / "Caja original" al final es una placa con su caja.
NO_ES_PLACA = re.compile(
    r"^\s*CAJA\b|"
    r"\b(NOTEBOOK|LAPTOP|PC\s+(GAMER|ARMADA)|COMBO|KIT|COOLER|FAN|VENTILADOR|"
    r"SOPORTE|BACKPLATE|WATERBLOCK|RISER|CABLE|FUENTE|GABINETE|CAJA\s+VAC[IÍ]A|SOLO\s+CAJA)\b"
)
# "Single Fan", "Dual Fan", "3 Fan", "Triple Cooler" describen la placa, no son
# un repuesto: se sacan del título antes de buscar NO_ES_PLACA.
VENTILADORES_DE_PLACA = re.compile(
    r"\b(SINGLE|DUAL|DOBLE|TRIPLE|TWIN|DOS|TRES|[1-3]\s*X?)[\s-]*(FANS?|VENTILADOR(ES)?|COOLERS?)\b"
)


def clave(texto):
    """('RTX', '4060', 'TI') a partir de un título o nombre, o None."""
    m = CHIP.search(texto.upper())
    return (m.group(1), m.group(2), m.group(3) or "") if m else None


def cargar_gpus():
    gpus = json.loads((DATA / "gpus.json").read_text(encoding="utf-8"))
    return [(clave(g["busqueda"]), g) for g in gpus if clave(g["busqueda"])]


def placa_de(titulo, gpus):
    """La placa de gpus.json que corresponde al título, o None."""
    t = titulo.upper()
    if NO_ES_PLACA.search(VENTILADORES_DE_PLACA.sub(" ", t)):
        return None
    k = clave(t)
    if not k:
        return None
    memorias = {int(x) for x in MEMORIA.findall(t)}
    candidatas = [g for kg, g in gpus if kg == k]
    if memorias:
        candidatas = [g for g in candidatas if g["vram"] in memorias]
    # Sin memoria en el título, "RTX 5060 Ti" puede ser la de 8 o la de 16 GB.
    return candidatas[0] if len(candidatas) == 1 else None


def texto(fragmento):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragmento))).strip()


def productos(pagina):
    """(titulo, precio, url, tienda) de cada producto de la página."""
    # Tarjetas de producto (búsqueda y "similares" de una página de producto).
    for art in re.findall(r"<article\b.*?</article>", pagina, re.S):
        # El primer itemprop="name" suele ser la marca (un <meta> vacío).
        nombre = re.search(r'class="product-name"[^>]*>(.*?)<', art, re.S)
        precio = re.search(r'itemprop="price"\s+content="(\d+(?:\.\d+)?)"', art)
        url = re.search(r'<a\s+href="((?:https://www\.hardgamers\.com\.ar)?/product/[^"]+)"', art)
        tienda = re.search(r'class="store"[^>]*>(.*?)<', art, re.S)
        cond = re.search(r'itemprop="itemCondition"\s+href="[^"]*/(\w+)"', art)
        if not (nombre and precio and url):
            continue
        if cond and cond.group(1) != "NewCondition":
            continue
        link = url.group(1) if url.group(1).startswith("http") else BASE + url.group(1)
        yield (texto(nombre.group(1)), float(precio.group(1)), link,
               texto(tienda.group(1)) if tienda else "")
    # El producto principal de una página de producto.
    canonico = re.search(r'<link rel="canonical" href="([^"]+/product/[^"]+)"', pagina)
    h1 = re.search(r'<h1[^>]*itemprop="name"[^>]*>(.*?)</h1>', pagina, re.S)
    oferta = re.search(r'class="Price-And-Store-Link".*?itemprop="price"\s+content="(\d+(?:\.\d+)?)"', pagina, re.S)
    tienda = re.search(r'title="Visitar sitio de ([^"]+)"', pagina)
    if canonico and h1 and oferta:
        yield (texto(h1.group(1)), float(oferta.group(1)), canonico.group(1),
               html.unescape(tienda.group(1)) if tienda else "")


def leer(fuente):
    if fuente.startswith("http"):
        req = Request(fuente, headers={"User-Agent": "Mozilla/5.0 (BestValueGPU Argentina)"})
        with urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8", errors="replace")
    return Path(fuente).read_text(encoding="utf-8", errors="replace")


def paginas_categoria():
    """Las páginas de la categoría, hasta una sin productos o repetida."""
    anterior = None
    for n in range(1, 200):
        if n > 1:
            time.sleep(PAUSA)
        url = CATEGORIA.format(n)
        pagina = leer(url)
        ids = re.findall(r'<a\s+href="[^"]*/product/([^"]+)"', pagina)
        if not ids or ids == anterior:
            return
        anterior = ids
        yield url, pagina


def main(fuentes):
    gpus = cargar_gpus()
    if fuentes == ["--categoria"]:
        paginas = paginas_categoria()
    else:
        def paginas_sueltas():
            for i, f in enumerate(fuentes):
                if i and f.startswith("http"):
                    time.sleep(PAUSA)
                yield f, leer(f)
        paginas = paginas_sueltas()
    out = csv.writer(sys.stdout)
    out.writerow(["id", "condicion", "precio", "url", "tienda", "titulo"])
    vistos = set()
    for fuente, pagina in paginas:
        n = 0
        for titulo, precio, url, tienda in productos(pagina):
            g = placa_de(titulo, gpus)
            if not g or url in vistos:
                if not g:
                    print(f"[sin placa] {titulo}", file=sys.stderr)
                continue
            vistos.add(url)
            out.writerow([g["id"], "nueva", round(precio), url, tienda, titulo])
            n += 1
        print(f"[ok] {fuente}: {n} publicaciones", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
