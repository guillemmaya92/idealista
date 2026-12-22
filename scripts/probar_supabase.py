"""Prueba de humo de Supabase: conexion, upsert, lectura y borrado de una fila de prueba.

    uv run python scripts/probar_supabase.py

Usa la configuracion de .env / entorno (SUPABASE_URL, SUPABASE_KEY). No toca datos
reales: inserta el anuncio 999999999, comprueba que se lee y lo borra.
"""

from __future__ import annotations

import sys

from idealista_scraper.db import DbError, Supabase, save_listings
from idealista_scraper.parser import Listing

TEST_ID = 999999999


def main() -> int:
    try:
        client = Supabase()
    except DbError as exc:
        print(f"ERROR de configuracion: {exc}", file=sys.stderr)
        return 2

    print(f"Conectando a {client.url} (tabla {client.table}) ...")
    try:
        antes = client.count()
        print(f"OK conexion: {antes} anuncios en la tabla")

        listing = Listing(
            id=str(TEST_ID),
            title="PRUEBA script de humo (se borra)",
            price_amount=123.45,
            rooms=2,
            size_m2=80.0,
            province="Barcelona",
            city="Barcelona",
            neighborhood="Eixample",
            postal_code="08011",
            tags=["Prueba"],
        )
        stats = save_listings([listing], client=client)
        print(f"Upsert: {stats}")

        row = client._request(
            "GET", params={"select": "id,title,price_amount,postal_code,updated_at", "id": f"eq.{TEST_ID}"}
        ).json()
        if not row:
            print("ERROR: el anuncio de prueba no aparece tras el upsert", file=sys.stderr)
            return 1
        print(f"Leido: {row[0]}")
        if client.count() != antes + 1:
            print("ERROR: el total no ha subido en 1", file=sys.stderr)
            return 1

        # upsert repetido: debe actualizar, no duplicar
        save_listings([listing], client=client)
        if client.count() != antes + 1:
            print("ERROR: el segundo upsert ha duplicado la fila", file=sys.stderr)
            return 1
        print("Segundo upsert OK: actualiza sin duplicar")

        print(f"Resumen de la tabla: {client.stats()}")
    except DbError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            client.delete([TEST_ID])
            print(f"Limpieza: fila {TEST_ID} borrada | total ahora: {client.count()}")
        except DbError as exc:
            print(f"AVISO: no se pudo borrar la fila de prueba {TEST_ID}: {exc}", file=sys.stderr)
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
