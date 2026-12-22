"""Rellena ubicacion y codigo postal de un CSV ya descargado.

- province/city/neighborhood: gratis, del CP y del titulo.
- postal_code: por barrio/ciudad del titulo (geocodifica cada zona una sola vez
  con CartoCiudad -> Photon, cache en data/cp_zonas_cache.json) y, con
  ``--ficha``, para los anuncios que sigan sin CP abre su ficha y geocodifica
  las coordenadas del mapa (lento, ~3-5 s/anuncio).

    uv run python scripts/enriquecer_cp.py out/todos_barcelona_cp.csv --hint Barcelona --ficha
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from idealista_scraper.geocode import enrich_postcodes, enrich_postcodes_zona
from idealista_scraper.parser import CSV_COLUMNS, fill_location


class _Row:
    def __init__(self, row: dict) -> None:
        self.id = row["id"]
        self.title = row["title"]
        self.province = row.get("province") or None
        self.city = row.get("city") or None
        self.neighborhood = row.get("neighborhood") or None
        self.postal_code = row.get("postal_code") or None


def _log(msg: str) -> None:
    print(msg, file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("csv")
    parser.add_argument("--hint", default=None, help="provincia para desambiguar (p.ej. Barcelona)")
    parser.add_argument("--ficha", action="store_true",
                        help="para los que sigan sin CP: abrir su ficha y geocodificar las coordenadas")
    args = parser.parse_args()

    path = Path(args.csv)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    items = [_Row(row) for row in rows]
    stats = enrich_postcodes_zona(items, hint=args.hint, log=_log)
    _log(f"[barrio] {stats['ok']} con CP, {stats['sin_cp']} sin CP")

    if args.ficha and stats["sin_cp"]:
        from idealista_scraper.fetchers import build_fetcher, looks_like_detail

        missing = [item for item in items if not item.postal_code]
        fetcher = build_fetcher("auto")
        try:
            stats2 = enrich_postcodes(
                missing, lambda url: fetcher.fetch(url, expect=looks_like_detail), log=_log, every=5
            )
        finally:
            if hasattr(fetcher, "close"):
                fetcher.close()
        _log(f"[ficha] {stats2['ok']} con CP, {stats2['sin_cp']} sin CP, "
             f"{stats2['sin_coordenadas']} sin coordenadas, {stats2['error']} errores")

    fill_location(items)
    by_id = {
        item.id: {
            "province": item.province or "",
            "city": item.city or "",
            "neighborhood": item.neighborhood or "",
            "postal_code": item.postal_code or "",
        }
        for item in items
    }
    for row in rows:
        row.update(by_id.get(row["id"], {}))
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore", restval="")
        writer.writeheader()
        writer.writerows(rows)
    con_cp = sum(1 for item in items if item.postal_code)
    sin_barrio = sum(1 for item in items if not item.neighborhood)
    print(f"{path}: {len(rows)} filas | {con_cp} con CP | {sin_barrio} sin barrio", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
