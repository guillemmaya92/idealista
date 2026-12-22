"""Codigo postal derivado de la ubicacion del anuncio.

Idealista NO publica el codigo postal (no esta en la pagina de resultados ni
en la ficha). Hay dos formas de derivarlo:

* **Por barrio/ciudad** (rapido, ``enrich_postcodes_zona``): el titulo del
  anuncio trae barrio y ciudad ("... La Bordeta, Barcelona"); se geocodifica
  una sola vez por zona con Photon (OSM) y, si no da CP, con CartoCiudad (IGN).
  Cero peticiones a Idealista.
* **Por ficha** (exacto pero lento, ``enrich_postcodes``): se abre la ficha
  ``/inmueble/<id>/``, se leen las coordenadas del mapa (centro aproximado de
  la zona, radio ~200 m) y se geocodifican inversamente con CartoCiudad y
  Photon como respaldo. Una peticion a Idealista por anuncio.

Los resultados se cachean en ``data/cp_cache.json`` (coordenadas, rejilla de
~100 m) y ``data/cp_zonas_cache.json`` (por barrio/ciudad).
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from .fetchers import FetchError
from .parser import parse_detail, split_title

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DEFAULT_CACHE = DATA_DIR / "cp_cache.json"
ZONAS_CACHE = DATA_DIR / "cp_zonas_cache.json"
CARTOCIUDAD_URL = "https://www.cartociudad.es/geocoder/api/geocoder/reverseGeocode"
CARTOCIUDAD_CANDIDATES_URL = "https://www.cartociudad.es/geocoder/api/geocoder/candidates"
PHOTON_URL = "https://photon.komoot.io/reverse"
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
DETAIL_URL = "https://www.idealista.com/inmueble/{id}/"
USER_AGENT = "idealista-scraper/0.1"
MIN_INTERVAL = 1.0        # geocodificacion inversa (punto)
ZONE_MIN_INTERVAL = 0.25  # busqueda por nombre de barrio/ciudad
ZONE_TIMEOUT = 8.0        # Photon puede tardar/colgarse: no esperar 25 s

_rate_lock = threading.Lock()
_next_slot = 0.0


def _default_get(url: str, params: dict, min_interval: float = MIN_INTERVAL, timeout: float = 25.0):
    """GET con hueco minimo entre llamadas (compartido entre hilos)."""
    global _next_slot
    with _rate_lock:
        slot = max(time.monotonic(), _next_slot)
        _next_slot = slot + min_interval
    delay = slot - time.monotonic()
    if delay > 0:
        time.sleep(delay)
    try:
        resp = httpx.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    return data if isinstance(data, (dict, list)) else None


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().split())


def _load_cache(path: Path) -> dict[str, str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(path: Path, cache: dict[str, str]) -> None:
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Por coordenadas (ficha del anuncio)
# --------------------------------------------------------------------------- #
def _cache_key(lat: float, lng: float) -> str:
    return f"{lat:.3f},{lng:.3f}"


def reverse_postcode(
    lat: float,
    lng: float,
    *,
    cache_path: str | Path = DEFAULT_CACHE,
    http_get=None,
) -> str | None:
    """Codigo postal del punto (lat, lng), o None si no se puede determinar."""
    get = http_get or _default_get
    path = Path(cache_path)
    cache = _load_cache(path)
    key = _cache_key(lat, lng)
    if key in cache:
        return cache[key] or None
    cp = None
    cc = get(CARTOCIUDAD_URL, {"lon": f"{lng:.6f}", "lat": f"{lat:.6f}"}, MIN_INTERVAL, 15.0)
    if isinstance(cc, dict):
        cp = _first_cp(cc.get("postalCode"))
    if not cp:
        ph = get(PHOTON_URL, {"lat": f"{lat:.6f}", "lon": f"{lng:.6f}"}, MIN_INTERVAL, ZONE_TIMEOUT)
        if isinstance(ph, dict):
            feats = ph.get("features") or []
            props = (feats[0].get("properties") if feats else None) or {}
            cp = _first_cp(props.get("postcode"))
    cache[key] = cp or ""
    _save_cache(path, cache)
    return cp


def enrich_postcodes(
    listings,
    fetch_html,
    *,
    log=print,
    reverse=None,
    cache_path: str | Path = DEFAULT_CACHE,
    every: int = 10,
) -> dict:
    """Rellena ``listing.postal_code``: ficha del anuncio -> coordenadas -> CP.

    ``fetch_html(url)`` debe devolver el HTML de la ficha (en la CLI es
    ``fetcher.fetch(url, expect=looks_like_detail)``). Los errores de un
    anuncio no cortan el proceso: se cuentan y se sigue.
    """
    reverse = reverse or reverse_postcode
    stats = {"total": 0, "ok": 0, "sin_cp": 0, "sin_coordenadas": 0, "error": 0}
    pending = [listing for listing in listings if listing.id and not listing.postal_code]
    stats["total"] = len(pending)
    for i, listing in enumerate(pending, 1):
        try:
            html = fetch_html(DETAIL_URL.format(id=listing.id))
        except FetchError as exc:
            stats["error"] += 1
            log(f"[cp] {listing.id}: no se pudo abrir la ficha ({exc})")
            continue
        detail = parse_detail(html)
        if detail["lat"] is None or detail["lng"] is None:
            stats["sin_coordenadas"] += 1
            continue
        cp = reverse(detail["lat"], detail["lng"], cache_path=cache_path)
        if cp:
            listing.postal_code = cp
            stats["ok"] += 1
        else:
            stats["sin_cp"] += 1
        if every and i % every == 0:
            log(f"[cp] {i}/{len(pending)} ... ({stats['ok']} con CP)")
    return stats


# --------------------------------------------------------------------------- #
# Por barrio/ciudad (titulo del anuncio) — rapido
# --------------------------------------------------------------------------- #
def _zone_query(barrio: str | None, ciudad: str | None, hint: str | None) -> str:
    parts = [p for p in (barrio, ciudad) if p]
    if not parts:
        return ""
    query = ", ".join(parts)
    if hint and _norm(hint) not in _norm(query):
        query = f"{query}, {hint}"
    return query


def _first_cp(value: str | None) -> str | None:
    """Primer codigo postal valido ('08022 08023' -> '08022'). Acepta AD500 (Andorra)."""
    for token in (value or "").replace(",", " ").split():
        token = token.strip().upper()
        if (len(token) == 5 and token.isdigit()) or re.fullmatch(r"[A-Z]{2}\d{3}", token):
            return token
    return None


def _lookup_zone(query: str, ciudad: str | None, get, min_interval: float = ZONE_MIN_INTERVAL,
                 timeout: float = ZONE_TIMEOUT) -> str | None:
    """CP de una zona: primero CartoCiudad (IGN), si no, Photon (OSM).

    Solo se acepta un resultado de la misma ciudad: si no, la busqueda de un
    barrio raro devolvia el CP de una calle homonima de otra provincia.
    """
    city_key = _norm(ciudad) if ciudad else ""
    cc = get(CARTOCIUDAD_CANDIDATES_URL, {"q": query}, min_interval, timeout)
    if isinstance(cc, list):
        for item in cc:
            cp = _first_cp(item.get("postalCode"))
            if cp and (not city_key or _norm(item.get("muni") or "") == city_key):
                return cp
    ph = get(PHOTON_SEARCH_URL, {"q": query, "limit": 4}, min_interval, timeout)
    feats = ph.get("features") if isinstance(ph, dict) else None
    for feat in feats or []:
        props = feat.get("properties") or {}
        cp = _first_cp(props.get("postcode"))
        city = props.get("city")
        if cp and (not city_key or not city or _norm(city) == city_key):
            return cp
    return None


def _resolve_zone(barrio: str | None, ciudad: str | None, hint: str | None, get, min_interval: float = ZONE_MIN_INTERVAL) -> str | None:
    """CP del barrio; si el barrio no se encuentra, se intenta solo con la ciudad."""
    cp = _lookup_zone(_zone_query(barrio, ciudad, hint), ciudad, get, min_interval)
    if cp is None and barrio:
        cp = _lookup_zone(_zone_query(None, ciudad, hint), ciudad, get, min_interval)
    return cp


def geocode_zone(
    barrio: str | None,
    ciudad: str | None,
    *,
    hint: str | None = None,
    cache_path: str | Path = ZONAS_CACHE,
    http_get=None,
) -> str | None:
    """CP de un barrio/ciudad (una peticion, cacheada por zona)."""
    query = _zone_query(barrio, ciudad, hint)
    if not query:
        return None
    path = Path(cache_path)
    cache = _load_cache(path)
    key = "z:" + _norm(query)
    if key in cache:
        return cache[key] or None
    cp = _resolve_zone(barrio, ciudad, hint, http_get or _default_get)
    cache[key] = cp or ""
    _save_cache(path, cache)
    return cp


def enrich_postcodes_zona(
    listings,
    *,
    hint: str | None = None,
    log=print,
    geocode=None,
    cache_path: str | Path = ZONAS_CACHE,
    workers: int = 3,
    every: int = 50,
) -> dict:
    """Rellena ``listing.postal_code`` a partir del barrio/ciudad del titulo.

    No abre fichas: agrupa los anuncios por (barrio, ciudad) y geocodifica
    cada zona una sola vez (en paralelo, con cache en disco).
    """
    stats = {"total": 0, "ok": 0, "sin_cp": 0}
    groups: dict[tuple, list] = {}
    for listing in listings:
        if listing.postal_code:
            continue
        groups.setdefault(split_title(listing.title), []).append(listing)
    stats["total"] = sum(len(v) for v in groups.values())

    path = Path(cache_path)
    cache = _load_cache(path) if geocode is None else {}
    lock = threading.Lock()

    def resolve(item):
        (barrio, ciudad), group = item
        if not ciudad:
            return group, None
        if geocode is not None:
            return group, geocode(barrio, ciudad, hint=hint, cache_path=path)
        query = _zone_query(barrio, ciudad, hint)
        key = "z:" + _norm(query)
        with lock:
            if key in cache:
                return group, cache[key] or None
        cp = _resolve_zone(barrio, ciudad, hint, _default_get)
        with lock:
            cache[key] = cp or ""
        return group, cp

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for i, (group, cp) in enumerate(pool.map(resolve, list(groups.items())), 1):
            if cp:
                for listing in group:
                    listing.postal_code = cp
                stats["ok"] += len(group)
            else:
                stats["sin_cp"] += len(group)
            if geocode is None and i % 20 == 0:
                _save_cache(path, cache)  # incremental: no perder lo hecho si se corta
            if every and i % every == 0:
                log(f"[cp] {i}/{len(groups)} zonas ... ({stats['ok']} anuncios con CP)")
    if geocode is None:
        _save_cache(path, cache)
    return stats
