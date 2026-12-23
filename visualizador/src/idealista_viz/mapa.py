"""Datos del mapa coropletico de Cataluña por codigo postal.

- Poligonos: visualizador/data/cp_polys.json (scripts/generar_cp_polys.py): 1.130 CP de
  Cataluña simplificados a partir de dieghernan/codigospostales (CartoCiudad).
- Centroides y municipio: visualizador/data/cp_geo.json (scripts/generar_cp_geo.py, GeoNames).
- Precio medio por CP: AVG(price_amount) sobre public.listings (Supabase).
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from .db import Supabase

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
CP_GEO_PATH = DATA_DIR / "cp_geo.json"
CP_POLYS_PATH = DATA_DIR / "cp_polys.json"
CATALONIA_PREFIXES = ("08", "17", "25", "43")
VIEW_W = 1000.0
PAD = 6.0


def load_cp_geo(path: str | Path = CP_GEO_PATH) -> dict[str, dict]:
    """{cp: {lat, lng, place, town, province}} de Cataluña ({} si falta el fichero)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_cp_polys(path: str | Path = CP_POLYS_PATH) -> dict[str, list]:
    """{cp: [[[lng, lat], ...], ...]} con los anillos exteriores de cada CP."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _num(valor: float) -> str:
    texto = f"{valor:.1f}"
    return texto[:-2] if texto.endswith(".0") else texto


@lru_cache(maxsize=1)
def polygon_layer() -> dict:
    """Poligonos proyectados (equirectangular) a un viewBox de 1000 de ancho.

    Devuelve {"paths": {cp: "M..L..Z.."}, "viewbox": [ancho, alto],
    "boxes": {prefijo: [x, y, ancho, alto]}} por provincia.
    """
    polys = load_cp_polys()
    if not polys:
        return {"paths": {}, "viewbox": [1, 1], "boxes": {}}
    lngs = [pt[0] for rings in polys.values() for ring in rings for pt in ring]
    lats = [pt[1] for rings in polys.values() for ring in rings for pt in ring]
    lng_min, lng_max = min(lngs), max(lngs)
    lat_min, lat_max = min(lats), max(lats)
    kx = math.cos(math.radians((lat_min + lat_max) / 2))
    scale = (VIEW_W - 2 * PAD) / ((lng_max - lng_min) * kx)
    alto = (lat_max - lat_min) * scale + 2 * PAD

    paths: dict[str, str] = {}
    bounds: dict[str, tuple] = {}
    for cp, rings in polys.items():
        partes = []
        x0 = y0 = float("inf")
        x1 = y1 = float("-inf")
        for ring in rings:
            pts = [(PAD + (lng - lng_min) * kx * scale, PAD + (lat_max - lat) * scale) for lng, lat in ring]
            for x, y in pts:
                x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            partes.append("M" + "L".join(f"{_num(x)} {_num(y)}" for x, y in pts) + "Z")
        paths[cp] = "".join(partes)
        bounds[cp] = (x0, y0, x1, y1)

    margin = 4.0
    boxes: dict[str, list] = {}
    for pref in CATALONIA_PREFIXES:
        elegidos = [bounds[cp] for cp in bounds if cp.startswith(pref)]
        if not elegidos:
            continue
        bx0 = min(b[0] for b in elegidos)
        by0 = min(b[1] for b in elegidos)
        bx1 = max(b[2] for b in elegidos)
        by1 = max(b[3] for b in elegidos)
        boxes[pref] = [
            round(bx0 - margin, 1),
            round(by0 - margin, 1),
            round(bx1 - bx0 + 2 * margin, 1),
            round(by1 - by0 + 2 * margin, 1),
        ]
    return {"paths": paths, "viewbox": [VIEW_W, round(alto, 1)], "boxes": boxes}


def price_by_postcode(*, client=None, **client_kwargs) -> list[dict]:
    """Por CP de Cataluña: n anuncios, precio medio y €/m² medio."""
    own = client is None
    if own:
        client = Supabase(**client_kwargs)
    try:
        return client.postcode_prices(CATALONIA_PREFIXES)
    finally:
        if own:
            client.close()


def mapa_payload(*, client=None, **client_kwargs) -> dict:
    """Poligonos de todos los CP de Cataluña + CP con anuncios y su precio medio."""
    geo = load_cp_geo()
    layer = polygon_layer()
    points = []
    sin_geometria = 0
    for row in price_by_postcode(client=client, **client_kwargs):
        if row["cp"] not in layer["paths"]:
            sin_geometria += 1
            continue
        extra = geo.get(row["cp"], {})
        points.append({
            **row,
            "lat": extra.get("lat"),
            "lng": extra.get("lng"),
            "place": extra.get("place"),
            "town": extra.get("town"),
        })
    return {
        "paths": layer["paths"],
        "viewbox": layer["viewbox"],
        "boxes": layer["boxes"],
        "points": points,
        "meta": {
            "cp_cataluna": len(layer["paths"]),
            "cp_con_datos": len(points),
            "anuncios": sum(p["n"] for p in points),
            "cp_sin_poligono": sin_geometria,
        },
    }
