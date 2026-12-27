"""Estadisticas del mapa de precios por m2: comunidad -> provincia -> municipio -> CP.

- CCAA y provincias: tabla fija PROV_CODE (nombre de provincia en Idealista -> codigo INE)
  y PROV_CCAA (provincia -> comunidad autonoma, codigos INE del IGN/INE).
- Municipios: data/mun_ids.json (scripts/construir_geo.py) casa los nombres de Idealista con
  el codigo INE del atlas; lo que no es municipio (urbanizaciones, playas...) solo cuenta en
  provincia/CCAA/CP.
- Codigos postales: columna postal_code de public.listings.
- Precio por m2 de cada anuncio = price_amount / size_m2 (solo anuncios con size_m2 >= 10).
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from pathlib import Path

from .db import Supabase
from .precios import MAX_PRICE_GRAFICO

DATA_DIR = Path(__file__).resolve().parents[2] / "data"  # visualizador/data
GEO_DIR = DATA_DIR / "geo"
MUN_IDS_PATH = DATA_DIR / "mun_ids.json"
CAMPOS = "province,city,postal_code,price_amount,size_m2"
SIZE_MIN = 10.0   # m2 minimos para calcular EUR/m2
CACHE_TTL = 300.0  # segundos
SIN_MUNICIPIO = "(sin municipio)"

# Nombre de provincia en Idealista -> codigo INE.
PROV_CODE = {
    "Álava": "01", "Albacete": "02", "Alicante": "03", "Almería": "04", "Ávila": "05",
    "Badajoz": "06", "Balears (Illes)": "07", "Barcelona": "08", "Burgos": "09", "Cáceres": "10",
    "Cádiz": "11", "Castellón": "12", "Ciudad Real": "13", "Córdoba": "14", "A Coruña": "15",
    "Cuenca": "16", "Girona": "17", "Granada": "18", "Guadalajara": "19", "Guipúzcoa": "20",
    "Huelva": "21", "Huesca": "22", "Jaén": "23", "León": "24", "Lleida": "25", "La Rioja": "26",
    "Lugo": "27", "Madrid": "28", "Málaga": "29", "Murcia": "30", "Navarra": "31", "Ourense": "32",
    "Asturias": "33", "Palencia": "34", "Las Palmas": "35", "Pontevedra": "36", "Salamanca": "37",
    "Santa Cruz de Tenerife": "38", "Cantabria": "39", "Segovia": "40", "Sevilla": "41",
    "Soria": "42", "Tarragona": "43", "Teruel": "44", "Toledo": "45", "València": "46",
    "Valladolid": "47", "Vizcaya": "48", "Zamora": "49", "Zaragoza": "50", "Ceuta": "51",
    "Melilla": "52",
}
PROV_NOMBRE = {codigo: nombre for nombre, codigo in PROV_CODE.items()}

# Provincia (codigo INE) -> comunidad autonoma (codigo INE del atlas). Gibraltar (54/20) fuera.
PROV_CCAA = {
    "01": "16", "02": "08", "03": "10", "04": "01", "05": "07", "06": "11", "07": "04", "08": "09",
    "09": "07", "10": "11", "11": "01", "12": "10", "13": "08", "14": "01", "15": "12", "16": "08",
    "17": "09", "18": "01", "19": "08", "20": "16", "21": "01", "22": "02", "23": "01", "24": "07",
    "25": "09", "26": "17", "27": "12", "28": "13", "29": "01", "30": "14", "31": "15", "32": "12",
    "33": "03", "34": "07", "35": "05", "36": "12", "37": "07", "38": "05", "39": "06", "40": "07",
    "41": "01", "42": "07", "43": "09", "44": "02", "45": "08", "46": "10", "47": "07", "48": "16",
    "49": "07", "50": "02", "51": "18", "52": "19",
}
CCAA_NOMBRE = {
    "01": "Andalucía", "02": "Aragón", "03": "Asturias", "04": "Illes Balears", "05": "Canarias",
    "06": "Cantabria", "07": "Castilla y León", "08": "Castilla-La Mancha", "09": "Cataluña",
    "10": "Comunitat Valenciana", "11": "Extremadura", "12": "Galicia", "13": "Comunidad de Madrid",
    "14": "Región de Murcia", "15": "Navarra", "16": "País Vasco", "17": "La Rioja",
    "18": "Ceuta", "19": "Melilla",
}


def load_mun_ids(path: str | Path = MUN_IDS_PATH) -> dict[str, dict]:
    """{'Provincia|Ciudad': {'id': '28079', 'nombre': 'Madrid'}} ({} si falta el fichero)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _agg() -> dict:
    return {"n": 0, "n_m2": 0, "sum_eur_m2": 0.0, "sum_price": 0.0}


def _sumar(a: dict, precio: float, eur_m2: float | None) -> None:
    a["n"] += 1
    a["sum_price"] += precio
    if eur_m2 is not None:
        a["n_m2"] += 1
        a["sum_eur_m2"] += eur_m2


def _cerrar(a: dict) -> dict:
    return {
        "n": a["n"],
        "n_m2": a["n_m2"],
        "eur_m2": round(a["sum_eur_m2"] / a["n_m2"], 2) if a["n_m2"] else None,
        "precio": round(a["sum_price"] / a["n"], 0) if a["n"] else None,
    }


def agregar(filas: list[dict], mun_ids: dict[str, dict]) -> dict:
    """Agrega los anuncios por CCAA, provincia, municipio y codigo postal."""
    ccaa: dict[str, dict] = defaultdict(_agg)
    prov: dict[str, dict] = defaultdict(_agg)
    mun: dict[str, dict] = defaultdict(_agg)
    cp: dict[str, dict] = defaultdict(_agg)
    mun_info: dict[str, tuple[str, str]] = {}   # id -> (nombre, provincia)
    cp_info: dict[str, tuple[str | None, str]] = {}  # cp -> (municipio, provincia)

    for row in filas:
        try:
            precio = float(row["price_amount"])
        except (TypeError, ValueError, KeyError):
            continue
        if precio <= 0:
            continue
        size = row.get("size_m2")
        try:
            m2 = float(size) if size is not None else None
        except (TypeError, ValueError):
            m2 = None
        eur_m2 = precio / m2 if m2 and m2 >= SIZE_MIN else None

        prov_ideal = (row.get("province") or "").strip()
        pcode = PROV_CODE.get(prov_ideal)
        if not pcode:
            continue
        ccaa_code = PROV_CCAA[pcode]
        city = (row.get("city") or "").strip() or SIN_MUNICIPIO
        info = mun_ids.get(f"{prov_ideal}|{city}")

        _sumar(ccaa[ccaa_code], precio, eur_m2)
        _sumar(prov[pcode], precio, eur_m2)
        if info:
            _sumar(mun[info["id"]], precio, eur_m2)
            mun_info.setdefault(info["id"], (info.get("nombre") or city, pcode))

        cp_code = str(row.get("postal_code") or "").strip()
        if len(cp_code) == 5 and cp_code.isdigit():
            _sumar(cp[cp_code], precio, eur_m2)
            if cp_code not in cp_info:
                cp_info[cp_code] = (info["id"] if info else None, pcode)

    return {
        "ccaa": [
            {"id": c, "nombre": CCAA_NOMBRE.get(c, c), **_cerrar(a)}
            for c, a in sorted(ccaa.items(), key=lambda kv: CCAA_NOMBRE.get(kv[0], kv[0]))
        ],
        "provincias": [
            {"id": p, "ccaa": PROV_CCAA[p], "nombre": PROV_NOMBRE.get(p, p), **_cerrar(a)}
            for p, a in sorted(prov.items(), key=lambda kv: PROV_NOMBRE.get(kv[0], kv[0]))
        ],
        "municipios": sorted(
            (
                {"id": mid, "provincia": mun_info[mid][1], "ccaa": PROV_CCAA[mun_info[mid][1]],
                 "nombre": mun_info[mid][0], **_cerrar(a)}
                for mid, a in mun.items()
            ),
            key=lambda x: x["nombre"],
        ),
        "cp": sorted(
            (
                {"id": code, "provincia": cp_info[code][1], "municipio": cp_info[code][0],
                 **_cerrar(a)}
                for code, a in cp.items()
            ),
            key=lambda x: x["id"],
        ),
    }


_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def limpiar_cache() -> None:
    with _cache_lock:
        _cache.clear()


def estadisticas(*, client: Supabase | None = None, refrescar: bool = False) -> dict:
    """Estadisticas por nivel (con cache CACHE_TTL s cuando no se inyecta cliente)."""
    if client is None and not refrescar:
        with _cache_lock:
            guardado = _cache.get("mapa")
            if guardado is not None and time.monotonic() - guardado[0] <= CACHE_TTL:
                return guardado[1]

    own = client is None
    client = client or Supabase()
    try:
        filas = client.select_all(CAMPOS, {"price_amount": f"lt.{MAX_PRICE_GRAFICO:g}"}, workers=16)
    finally:
        if own:
            client.close()
    datos = agregar(filas, load_mun_ids())
    if own:
        with _cache_lock:
            _cache["mapa"] = (time.monotonic(), datos)
    return datos
