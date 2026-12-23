"""Carga un CSV de anuncios en Supabase (upsert por id).

    uv run python scripts/cargar_bd.py out/todos_barcelona_cp.csv

Necesita SUPABASE_URL y SUPABASE_KEY en el entorno o en un .env en la raiz
(copia .env.example) y la tabla creada con supabase/schema.sql.
"""

from __future__ import annotations

import argparse
import csv
import sys

from idealista_scraper.db import DbError, count_listings, save_listings
from idealista_scraper.parser import Listing


def _num(value: str | None, kind):
    text = (value or "").strip()
    if not text:
        return None
    try:
        return kind(float(text)) if kind is int else kind(text)
    except ValueError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Carga un CSV de anuncios en Supabase (upsert por id).")
    parser.add_argument("csv")
    args = parser.parse_args()

    with open(args.csv, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    listings = [
        Listing(
            id=(row.get("id") or "").strip(),
            title=row.get("title") or "",
            price_amount=_num(row.get("price_amount"), float),
            price_previous=row.get("price_previous") or None,
            rooms=_num(row.get("rooms"), int),
            size_m2=_num(row.get("size_m2"), float),
            tenants=_num(row.get("tenants"), int),
            floor=row.get("floor") or None,
            published=row.get("published") or None,
            description=row.get("description") or None,
            tags=[t.strip() for t in (row.get("tags") or "").split("|") if t.strip()],
            province=row.get("province") or None,
            city=row.get("city") or None,
            neighborhood=row.get("neighborhood") or None,
            postal_code=row.get("postal_code") or None,
        )
        for row in rows
    ]
    try:
        stats = save_listings(listings)
        total = count_listings()
    except DbError as exc:
        print(f"ERROR: no se pudo cargar en Supabase: {exc}", file=sys.stderr)
        return 3
    print(
        f"{args.csv}: {stats['total']} anuncios -> {stats['nuevos']} nuevos, "
        f"{stats['actualizados']} actualizados, {stats['descartados']} descartados | "
        f"total en la base: {total}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
