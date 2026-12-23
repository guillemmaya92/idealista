"""Precios de los anuncios guardados en Supabase (para los graficos).

El grafico D3 pide los anuncios ya filtrados por provincia / municipio / habitaciones
(``anuncios``) y los desplegables de los selectores (``filtros``). El filtrado se hace en
PostgREST: con toda España en la tabla (~60.000 anuncios) traerlos todos al navegador es
demasiado lento.
"""

from __future__ import annotations

import threading
import time
import unicodedata

from .db import Supabase

MAX_PRICE = 3000  # tope de los graficos estaticos del Barcelones
MAX_PRICE_GRAFICO = 10000  # tope de los datos que sirve la web (el grafico D3 abre en MAX_PRICE)
SIN_MUNICIPIO = "(sin municipio)"

CAMPOS = "id,title,price_amount,rooms,size_m2,province,city,neighborhood,postal_code"
CACHE_TTL = 120.0  # segundos que se reutilizan los datos ya descargados de Supabase

# La tabla no guarda la comarca: el Barcelones se define por municipio y, solo si falta,
# por codigo postal (el CP de la tabla no es fiable).
BARCELONES_CITIES = {
    "barcelona",
    "l'hospitalet de llobregat",
    "hospitalet de llobregat",
    "badalona",
    "santa coloma de gramenet",
    "sant adria de besos",
}


def normalize(text: str) -> str:
    """Minusculas y sin acentos."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower().strip()


def es_barcelones(row: dict) -> bool:
    city = row.get("city")
    if city:
        return normalize(city) in BARCELONES_CITIES
    try:
        cp = int(row.get("postal_code") or "")
    except ValueError:
        return False
    return 8001 <= cp <= 8042 or 8901 <= cp <= 8930


# --------------------------------------------------------------------------- #
# Filtros de PostgREST
# --------------------------------------------------------------------------- #
def _precio(max_price: float) -> str:
    return f"lt.{max_price:g}"


def condiciones(
    max_price: float = MAX_PRICE_GRAFICO,
    province: str | None = None,
    city: str | None = None,
    rooms: str | int | None = None,
) -> dict[str, str]:
    """Parametros de PostgREST equivalentes a los filtros del grafico.

    - ``province`` / ``city``: igualdad exacta (``SIN_MUNICIPIO`` -> ``city is null``).
    - ``rooms``: ``1``, ``2`` o ``3`` exactas; ``4`` (o mas) -> ``rooms >= 4``.
    """
    params = {"price_amount": _precio(max_price)}
    province = (province or "").strip()
    city = (city or "").strip()
    rooms = "" if rooms is None else str(rooms).strip()
    if province:
        params["province"] = f"eq.{province}"
    if city:
        params["city"] = "is.null" if city == SIN_MUNICIPIO else f"eq.{city}"
    if rooms in ("1", "2", "3"):
        params["rooms"] = f"eq.{rooms}"
    elif rooms == "4":
        params["rooms"] = "gte.4"
    return params


# --------------------------------------------------------------------------- #
# Anuncios del grafico (con cache en memoria)
# --------------------------------------------------------------------------- #
_cache: dict[tuple, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


def _limpiar_cache(ahora: float) -> None:
    for clave in [clave for clave, (at, _) in _cache.items() if ahora - at > CACHE_TTL]:
        _cache.pop(clave, None)


def anuncios(
    max_price: float = MAX_PRICE_GRAFICO,
    *,
    province: str | None = None,
    city: str | None = None,
    rooms: str | int | None = None,
    client: Supabase | None = None,
) -> list[dict]:
    """Anuncios con precio < ``max_price`` que cumplen los filtros dados.

    Devuelve los datos minimos para el grafico; ``province`` es la columna de la tabla.
    El resultado se guarda ``CACHE_TTL`` segundos para no repetir la descarga.
    """
    params = condiciones(max_price, province, city, rooms)
    clave = tuple(sorted(params.items()))
    if client is None:
        with _cache_lock:
            _limpiar_cache(time.monotonic())
            guardado = _cache.get(clave)
        if guardado is not None:
            return [dict(row) for row in guardado[1]]

    own = client is None
    client = client or Supabase()
    try:
        rows = client.select_all(CAMPOS, params, workers=16)
    finally:
        if own:
            client.close()
    listings = [
        {
            "id": int(row["id"]),
            "title": row.get("title") or "",
            "price": float(row["price_amount"]),
            "rooms": row.get("rooms"),
            "size_m2": row.get("size_m2"),
            "province": row.get("province"),
            "city": row.get("city"),
            "neighborhood": row.get("neighborhood"),
            "postal_code": row.get("postal_code"),
        }
        for row in rows
        if row.get("price_amount") is not None and float(row["price_amount"]) < max_price
    ]
    if own:
        with _cache_lock:
            _cache[clave] = (time.monotonic(), listings)
    return [dict(row) for row in listings]


# --------------------------------------------------------------------------- #
# Selectores: provincias y municipios con anuncios
# --------------------------------------------------------------------------- #
_filtros_cache: dict[float, tuple[float, dict]] = {}
_filtros_lock = threading.Lock()


def filtros(max_price: float = MAX_PRICE_GRAFICO, *, client: Supabase | None = None) -> dict:
    """Provincias y municipios con anuncios (< ``max_price``) y su numero de anuncios.

    Devuelve ``{"total", "provinces": [{"name", "n"}], "cities": [{"name", "province", "n"}]}``,
    ordenado de mas a menos anuncios. Se cachea en memoria (``CACHE_TTL`` segundos).
    """
    if client is None:
        with _filtros_lock:
            guardado = _filtros_cache.get(max_price)
            if guardado is not None and time.monotonic() - guardado[0] <= CACHE_TTL:
                return guardado[1]

    own = client is None
    client = client or Supabase()
    try:
        rows = client.select_all("province,city", {"price_amount": _precio(max_price)}, workers=16)
    finally:
        if own:
            client.close()

    provincias: dict[str, int] = {}
    ciudades: dict[tuple[str, str], int] = {}
    for row in rows:
        province = (row.get("province") or "").strip() or "(sin provincia)"
        city = (row.get("city") or "").strip() or SIN_MUNICIPIO
        provincias[province] = provincias.get(province, 0) + 1
        ciudades[(city, province)] = ciudades.get((city, province), 0) + 1

    resultado = {
        "total": len(rows),
        "provinces": [
            {"name": name, "n": n}
            for name, n in sorted(provincias.items(), key=lambda item: (-item[1], item[0]))
        ],
        "cities": [
            {"name": city, "province": province, "n": n}
            for (city, province), n in sorted(
                ciudades.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
            )
        ],
    }
    if own:
        with _filtros_lock:
            _filtros_cache[max_price] = (time.monotonic(), resultado)
    return resultado


def limpiar_cache() -> None:
    """Vacia las caches en memoria (tests y boton de refrescar)."""
    with _cache_lock:
        _cache.clear()
    with _filtros_lock:
        _filtros_cache.clear()


def precios_barcelones(max_price: float = MAX_PRICE, *, client: Supabase | None = None) -> list[float]:
    """Precios (< ``max_price``) de los anuncios del Barcelones (para los graficos estaticos)."""
    return [a["price"] for a in anuncios(max_price, client=client) if es_barcelones(a)]
