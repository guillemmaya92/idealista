"""Genera data/cp_polys.json: contorno de cada codigo postal de Cataluña (simplificado).

Descarga los GeoJSON por provincia de dieghernan/codigospostales (areas estimadas a
partir de direcciones de CartoCiudad; no son limites postales oficiales):
cp-08 (Barcelona), cp-17 (Girona), cp-25 (Lleida), cp-43 (Tarragona). Simplifica
cada anillo exterior con Douglas-Peucker y guarda {cp: [[[lng, lat], ...], ...]}.

    uv run python scripts/generar_cp_polys.py
"""

from __future__ import annotations

import json
import math
import time
import urllib.request
from pathlib import Path

BASE = "https://raw.githubusercontent.com/dieghernan/codigospostales/main/docs/assets/data/cp-{}.geojson"
PREFIXES = ("08", "17", "25", "43")
OUT = Path(__file__).resolve().parents[1] / "data" / "cp_polys.json"
TOL = 0.0005  # grados (~55 m)
MIN_AREA = 2e-5  # grados^2: descarta anillos diminutos (islotes, restos)
DECIMALS = 4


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


def _simplify_ring(ring: list) -> list:
    ring = [(round(x, DECIMALS), round(y, DECIMALS)) for x, y in ring]
    if len(ring) > 4 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3 or _area(ring) < MIN_AREA:
        return []
    out = douglas_peucker(ring, TOL)
    return out if len(out) >= 3 else []


def _descargar(pref: str) -> dict:
    url = BASE.format(pref)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    for intento in range(3):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (OSError, TimeoutError):
            if intento == 2:
                raise
            time.sleep(2)
    raise RuntimeError(url)


def main() -> int:
    polys: dict[str, list] = {}
    for pref in PREFIXES:
        data = _descargar(pref)
        for ft in data.get("features", []):
            cp = str(ft["properties"].get("COD_POSTAL", "")).strip().zfill(5)
            if len(cp) != 5 or not cp.startswith(PREFIXES):
                continue
            geom = ft.get("geometry") or {}
            if geom.get("type") == "Polygon":
                multi = [geom["coordinates"]]
            elif geom.get("type") == "MultiPolygon":
                multi = geom["coordinates"]
            else:
                continue
            rings = [poly[0] for poly in multi if poly]  # anillo exterior de cada poligono
            simp = [s for s in (_simplify_ring(r) for r in rings) if s]
            if simp:
                polys.setdefault(cp, []).extend(simp)
    OUT.write_text(json.dumps(polys, separators=(",", ":")), encoding="utf-8")
    pts = sum(len(r) for rings in polys.values() for r in rings)
    print(
        f"{len(polys)} CP, {sum(len(v) for v in polys.values())} poligonos, {pts} puntos "
        f"-> {OUT} ({OUT.stat().st_size / 1024:.0f} KB)"
    )
    print("ejemplo 08001:", len(polys.get("08001", [])), "anillos;",
          sum(len(r) for r in polys.get("08001", [])), "puntos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
