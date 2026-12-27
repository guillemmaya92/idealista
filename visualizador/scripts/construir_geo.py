"""Genera las geometrias del mapa de precios por m2 (``data/geo/``) y el mapeo de municipios.

Fuentes (datos abiertos):
- ``es-atlas`` 0.6.0 (npm, Martin Gonzalez; topojson del IGN): comunidades autonomas,
  provincias y municipios con su codigo INE. Se convierten a GeoJSON:
    data/geo/ccaa.json              -> FeatureCollection (id INE 2 digitos)
    data/geo/provincias.json        -> FeatureCollection (id INE 2 digitos + ccaa)
    data/geo/mun-<prov>.json        -> FeatureCollection por provincia (id INE 5 digitos)
- ``dieghernan/codigospostales`` (CartoCiudad; areas estimadas, no limites oficiales):
  un GeoJSON por provincia ``cp-XX.geojson``; se simplifican los anillos exteriores a
    data/geo/cp-<prov>.json         -> {"28001": [[[lng, lat], ...], ...], ...}

Ademas escribe ``data/mun_ids.json``: los municipios de los anuncios (province|city de
Idealista) casados con el codigo INE del atlas (normalizacion de nombres + alias + fuzzy).
Las urbanizaciones y playas que no son municipio se quedan fuera (sin entrada).

    uv run python scripts/construir_geo.py            # descarga lo que falte
    uv run python scripts/construir_geo.py --forzar   # regenera todo
    uv run python scripts/construir_geo.py --solo-mun # redescarga solo es-atlas/conversion
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import math
import re
import tarfile
import time
import unicodedata
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]  # visualizador/
DATA = APP_ROOT / "data"
GEO = DATA / "geo"

ATLAS_TGZ = "https://registry.npmjs.org/es-atlas/-/es-atlas-0.6.0.tgz"
CP_URL = "https://raw.githubusercontent.com/dieghernan/codigospostales/main/docs/assets/data/cp-{}.geojson"

from idealista_viz.mapa_precios import PROV_CCAA, PROV_CODE  # noqa: E402  (tablas compartidas con el backend)


# (provincia idealista, municipio idealista) -> nombre en el atlas (para los casos que la
# normalizacion no resuelve: nombres en castellano, oficiales bilingues o historicos).
ALIAS = {
    ("Balears (Illes)", "Palma de Mallorca"): "Palma",
    ("Balears (Illes)", "Santa Eulalia del Río"): "Santa Eulària des Riu",
    ("Balears (Illes)", "Ses Salines (Mallorca)"): "Ses Salines",
    ("Alicante", "Alfaz del Pi"): "l'Alfàs del Pi",
    ("Alicante", "San Juan de Alicante"): "Sant Joan d'Alacant",
    ("Alicante", "Moraira"): "Teulada",
    ("Girona", "Calonge"): "Calonge i Sant Antoni",
    ("València", "Puerto de Sagunto"): "Sagunt/Sagunto",
    ("Asturias", "Luarca - Valdés"): "Valdés",
    ("Asturias", "Mieres del Camino"): "Mieres",
    ("Málaga", "Algarrobo-Costa"): "Algarrobo",
    ("Cádiz", "Zahara de los Atunes"): "Barbate",
}

TOL = 0.0005  # simplificacion de CPs: grados (~55 m), igual que el mapa de Cataluña
MIN_AREA = 2e-5
DECIMALS = 4

_ARTICULOS = {"a", "l", "el", "la", "els", "les", "o", "os", "as", "lo", "los", "las",
              "es", "sa", "s", "en", "na", "d", "de", "del", "dels", "des"}


def descargar(url: str, intentos: int = 4, timeout: float = 180) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"})
    for intento in range(intentos):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception:  # noqa: BLE001 - reintentar por red
            if intento == intentos - 1:
                raise
            time.sleep(2 + intento * 2)
    raise RuntimeError(url)


# --------------------------------------------------------------------------- #
# TopoJSON (es-atlas) -> GeoJSON
# --------------------------------------------------------------------------- #
def topo_features(topo: dict, objeto: str) -> list[dict]:
    """GeoJSON Features del objeto ``objeto`` del TopoJSON (arcos cuantizados)."""
    arcs_topo = topo["arcs"]
    tf = topo.get("transform")
    sx, sy = (tf["scale"] if tf else (1, 1))
    tx, ty = (tf["translate"] if tf else (0, 0))

    def decodificar(arco: list) -> list[tuple[float, float]]:
        x = y = 0
        pts = []
        for i, par in enumerate(arco):
            if tf:
                if i == 0:
                    x, y = par
                else:
                    x += par[0]
                    y += par[1]
                pts.append((round(x * sx + tx, DECIMALS), round(y * sy + ty, DECIMALS)))
            else:
                pts.append((round(par[0], DECIMALS), round(par[1], DECIMALS)))
        return pts

    cache: dict[int, list[tuple[float, float]]] = {}

    def arco(i: int) -> list[tuple[float, float]]:
        if i not in cache:
            cache[i] = decodificar(arcs_topo[i] if i >= 0 else arcs_topo[~i])
        return cache[i]

    def anillo(indices: list[int]) -> list[list[float]]:
        pts: list[tuple[float, float]] = []
        for i in indices:
            seg = arco(i) if i >= 0 else list(reversed(arco(~i)))
            pts.extend(seg if not pts else seg[1:])
        return [[p[0], p[1]] for p in pts]

    def poligono(arcs: list[list[int]]) -> list[list[list[float]]]:
        return [anillo(r) for r in arcs]

    features = []
    for g in topo["objects"][objeto]["geometries"]:
        tipo = g.get("type")
        if tipo == "Polygon":
            geom = {"type": "Polygon", "coordinates": poligono(g["arcs"])}
        elif tipo == "MultiPolygon":
            geom = {"type": "MultiPolygon", "coordinates": [poligono(p) for p in g["arcs"]]}
        else:
            continue
        features.append({
            "type": "Feature",
            "id": g.get("id"),
            "properties": dict(g.get("properties") or {}),
            "geometry": geom,
        })
    return features


def _feature_collection(features: list[dict]) -> dict:
    return {"type": "FeatureCollection", "features": features}


def _escribir_json(ruta: Path, datos) -> int:
    ruta.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return ruta.stat().st_size


def generar_admin(forzar: bool = False) -> dict[str, str]:
    """ccaa.json, provincias.json y mun-<prov>.json a partir de es-atlas."""
    GEO.mkdir(parents=True, exist_ok=True)
    rutas = {"ccaa": GEO / "ccaa.json", "provincias": GEO / "provincias.json"}
    ya = rutas["ccaa"].exists() and rutas["provincias"].exists() and len(list(GEO.glob("mun-*.json"))) >= 50
    if ya and not forzar:
        print("es-atlas: ya generado (usa --forzar para regenerar)")
        return {k: str(v) for k, v in rutas.items()}

    print("descargando es-atlas 0.6.0 ...", flush=True)
    blob = descargar(ATLAS_TGZ, timeout=300)
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tgz:
        def leer(nombre: str) -> dict:
            return json.loads(tgz.extractfile(f"package/es/{nombre}.json").read().decode("utf-8"))

        topo_ccaa = leer("autonomous_regions")
        topo_prov = leer("provinces")
        topo_mun = leer("municipalities")

    ccaa = [f for f in topo_features(topo_ccaa, "autonomous_regions") if f["id"] != "20"]
    provincias = []
    for f in topo_features(topo_prov, "provinces"):
        if f["id"] not in PROV_CCAA:
            continue
        f["properties"]["ccaa"] = PROV_CCAA[f["id"]]
        provincias.append(f)

    n_ccaa = _escribir_json(rutas["ccaa"], _feature_collection(ccaa))
    n_prov = _escribir_json(rutas["provincias"], _feature_collection(provincias))

    por_provincia: dict[str, list[dict]] = defaultdict(list)
    for f in topo_features(topo_mun, "municipalities"):
        fid = str(f.get("id") or "")
        if len(fid) == 5 and fid[:2] in PROV_CCAA:
            por_provincia[fid[:2]].append(f)
    total_mun = 0
    bytes_mun = 0
    for prov in sorted(PROV_CCAA):
        feats = por_provincia.get(prov, [])
        total_mun += len(feats)
        bytes_mun += _escribir_json(GEO / f"mun-{prov}.json", _feature_collection(feats))
    print(f"es-atlas: {len(ccaa)} CCAA ({n_ccaa / 1024:.0f} KB), {len(provincias)} provincias "
          f"({n_prov / 1024:.0f} KB), {total_mun} municipios en {len(por_provincia)} ficheros "
          f"({bytes_mun / 1e6:.1f} MB)")
    return {k: str(v) for k, v in rutas.items()}


# --------------------------------------------------------------------------- #
# Codigos postales (dieghernan/codigospostales) simplificados por provincia
# --------------------------------------------------------------------------- #
def _perp(p: tuple, a: tuple, b: tuple) -> float:
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def douglas_peucker(pts: list, tol: float) -> list:
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        dmax, idx = 0.0, -1
        for k in range(i + 1, j):
            d = _perp(pts[k], pts[i], pts[j])
            if d > dmax:
                dmax, idx = d, k
        if dmax > tol and idx > 0:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [p for p, k in zip(pts, keep) if k]


def _area(ring: list) -> float:
    total = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def _simplificar_anillo(ring: list) -> list:
    ring = [(round(x, DECIMALS), round(y, DECIMALS)) for x, y in ring]
    if len(ring) > 4 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3 or _area(ring) < MIN_AREA:
        return []
    out = douglas_peucker(ring, TOL)
    return [[x, y] for x, y in out] if len(out) >= 3 else []


def _generar_cp_provincia(prov: str, forzar: bool) -> tuple[str, int, int]:
    """Escribe geo/cp-<prov>.json; devuelve (prov, n_cp, bytes)."""
    destino = GEO / f"cp-{prov}.json"
    if destino.exists() and not forzar:
        return prov, len(json.loads(destino.read_text(encoding="utf-8"))), destino.stat().st_size
    data = json.loads(descargar(CP_URL.format(prov), timeout=300).decode("utf-8"))
    polys: dict[str, list] = {}
    for ft in data.get("features", []):
        cp = str(ft["properties"].get("COD_POSTAL", "")).strip().zfill(5)
        geo = ft.get("geometry") or {}
        if len(cp) != 5 or not cp.isdigit():
            continue
        if geo.get("type") == "Polygon":
            multi = [geo["coordinates"]]
        elif geo.get("type") == "MultiPolygon":
            multi = geo["coordinates"]
        else:
            continue
        for poly in multi:
            if not poly:
                continue
            anillo = _simplificar_anillo(poly[0])
            if anillo:
                polys.setdefault(cp, []).append(anillo)
    _escribir_json(destino, polys)
    return prov, len(polys), destino.stat().st_size


def generar_cp(forzar: bool = False) -> None:
    GEO.mkdir(parents=True, exist_ok=True)
    provincias = sorted(PROV_CCAA)
    t0 = time.time()
    total_cp = total_bytes = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        for prov, n_cp, n_bytes in pool.map(lambda p: _generar_cp_provincia(p, forzar), provincias):
            total_cp += n_cp
            total_bytes += n_bytes
            print(f"  cp-{prov}: {n_cp} CP, {n_bytes / 1024:.0f} KB", flush=True)
    print(f"codigos postales: {total_cp} CP en {len(provincias)} provincias "
          f"({total_bytes / 1e6:.1f} MB, {time.time() - t0:.0f} s)")


# --------------------------------------------------------------------------- #
# Casado de municipios de Idealista con el codigo INE del atlas
# --------------------------------------------------------------------------- #
def normalizar(nombre: str) -> set[str]:
    """Claves normalizadas de un nombre (minusculas, sin acentos ni articulos sueltos)."""
    nfd = unicodedata.normalize("NFKD", nombre)
    texto = "".join(c for c in nfd if not unicodedata.combining(c)).lower()
    texto = texto.replace("’", "'").replace("´", "'")
    claves: set[str] = set()
    for parte in texto.split("/"):
        parte = re.sub(r"[^\w\s]", " ", parte)
        parte = re.sub(r"\s+", " ", parte).strip()
        if not parte:
            continue
        claves.add(parte)
        palabras = parte.split()
        claves.add(" ".join(w for w in palabras if w not in _ARTICULOS))
        if palabras and palabras[0] in _ARTICULOS:
            claves.add(" ".join(palabras[1:]))
        if palabras and palabras[-1] in _ARTICULOS:
            claves.add(" ".join(palabras[:-1]))
    return {c for c in claves if c}


def cargar_municipios_atlas() -> dict[str, list[tuple[str, str]]]:
    """{provincia: [(id_ine, nombre), ...]} leido de geo/mun-<prov>.json."""
    atlas: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ruta in sorted(GEO.glob("mun-*.json")):
        prov = ruta.stem.split("-", 1)[1]
        for f in json.loads(ruta.read_text(encoding="utf-8"))["features"]:
            atlas[prov].append((str(f["id"]), f["properties"]["name"]))
    return atlas


def casar_municipios(ciudades: list[tuple[str, str]]) -> dict[str, dict]:
    """[(provincia_idealista, ciudad), ...] -> {"provincia|ciudad": {id, nombre}}."""
    atlas = cargar_municipios_atlas()
    indices: dict[str, dict[str, tuple[str, str]]] = {}
    for prov, lista in atlas.items():
        idx: dict[str, tuple[str, str]] = {}
        for ine, nombre in lista:
            for clave in normalizar(nombre):
                idx.setdefault(clave, (ine, nombre))
        indices[prov] = idx

    resultado: dict[str, dict] = {}
    for prov_ideal, ciudad in ciudades:
        prov = PROV_CODE.get(prov_ideal)
        if not prov or prov not in indices:
            continue
        idx = indices[prov]
        hit = None
        alias = ALIAS.get((prov_ideal, ciudad))
        if alias:
            for clave in normalizar(alias):
                if clave in idx:
                    hit = idx[clave]
                    break
        if hit is None:
            for clave in sorted(normalizar(ciudad), key=len, reverse=True):
                if clave in idx:
                    hit = idx[clave]
                    break
        if hit is None:
            etiquetas = {" ".join(sorted(normalizar(n))): (i, n) for i, n in atlas[prov]}
            candidatas = difflib.get_close_matches(
                " ".join(sorted(normalizar(ciudad)))[:40],
                list(etiquetas), n=1, cutoff=0.88,
            )
            if candidatas:
                hit = etiquetas[candidatas[0]]
        if hit:
            resultado[f"{prov_ideal}|{ciudad}"] = {"id": hit[0], "nombre": hit[1]}
    return resultado


def generar_mun_ids() -> dict:
    """data/mun_ids.json con los municipios presentes en los anuncios de Supabase."""
    from idealista_viz.db import Supabase, load_dotenv

    load_dotenv()
    with Supabase() as client:
        filas = client.select_all("province,city", {"price_amount": "not.is.null"}, workers=16)
    pares = sorted({((r.get("province") or "").strip(), (r.get("city") or "").strip())
                    for r in filas if (r.get("province") or "").strip()})
    print(f"casando {len(pares)} municipios de Idealista con el atlas ...", flush=True)
    mapa = casar_municipios(pares)
    _escribir_json(DATA / "mun_ids.json", mapa)
    con_datos = sum(1 for prov, ciudad in pares if f"{prov}|{ciudad}" in mapa)
    print(f"municipios casados: {con_datos}/{len(pares)} ({100 * con_datos / max(1, len(pares)):.1f}%)")
    return mapa


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera data/geo/ y data/mun_ids.json")
    parser.add_argument("--forzar", action="store_true", help="regenera aunque existan")
    parser.add_argument("--solo-admin", action="store_true", help="solo es-atlas/ccaa/provincias/municipios")
    parser.add_argument("--solo-mun", action="store_true", help="solo el casado de municipios")
    args = parser.parse_args()

    if not args.solo_mun:
        generar_admin(args.forzar)
        if not args.solo_admin:
            generar_cp(args.forzar)
    if not args.solo_admin:
        generar_mun_ids()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
