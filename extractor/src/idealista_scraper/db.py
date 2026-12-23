"""Guardado de anuncios en Supabase (API REST de PostgREST via httpx).

Este modulo es la parte de ESCRITURA de la plataforma de extraccion; la lectura y la
visualizacion viven en ``visualizador/``.

Configuracion por entorno (o fichero ``.env`` en la raiz del repositorio):

- ``SUPABASE_URL``: URL del proyecto, p.ej. ``https://xxxx.supabase.co``.
- ``SUPABASE_KEY``: clave del proyecto. Usa la ``service_role`` (o ``secret``): es
  la unica que puede escribir (con la ``anon`` el RLS bloquea el INSERT/UPDATE).
- ``SUPABASE_TABLE``: tabla destino (por defecto ``listings``).

La tabla se crea una sola vez con el SQL de ``supabase/schema.sql`` (editor SQL del
panel de Supabase). El guardado es un UPSERT (``on_conflict=id`` +
``Prefer: resolution=merge-duplicates``): relanzar un rastreo actualiza lo existente
y anade lo nuevo.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import httpx

from .parser import Listing

TABLE = "listings"
BATCH_SIZE = 500  # filas por POST (Supabase admite hasta 1000 por peticion)
PAGE_SIZE = 1000  # filas por GET paginado
APP_ROOT = Path(__file__).resolve().parents[2]  # carpeta extractor/
REPO_ROOT = APP_ROOT.parent

# Columnas de la tabla, en el orden del CSV.
COLUMNS = (
    "id", "title", "price_amount", "price_previous", "rooms", "size_m2", "tenants",
    "floor", "published", "description", "tags", "province", "city", "neighborhood",
    "postal_code",
)


class DbError(RuntimeError):
    """Fallo de configuracion o de la API de Supabase."""


# --------------------------------------------------------------------------- #
# Configuracion (.env + entorno)
# --------------------------------------------------------------------------- #
_dotenv_loaded = False


def load_dotenv(*paths: str | Path) -> None:
    """Carga variables de un ``.env`` (sin pisar las que ya esten en el entorno).

    Sin argumentos busca, por este orden, en el directorio actual, en ``extractor/`` y en
    la raiz del repositorio.
    """
    global _dotenv_loaded
    if not paths:
        paths = (Path.cwd() / ".env", APP_ROOT / ".env", REPO_ROOT / ".env")
    for path in paths:
        file = Path(path)
        if not file.is_file():
            continue
        for raw in file.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            name = name.strip()
            if name.lower().startswith("export "):
                name = name[7:].strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if name:
                os.environ.setdefault(name, value)
    _dotenv_loaded = True


def settings(url: str | None = None, key: str | None = None, table: str | None = None) -> tuple[str, str, str]:
    """(url, clave, tabla) de Supabase; DbError si falta la URL o la clave."""
    if not _dotenv_loaded:
        load_dotenv()
    url = url or os.environ.get("SUPABASE_URL") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
    key = (
        key
        or os.environ.get("SUPABASE_KEY")
        or os.environ.get("SUPABASE_SERVICE_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_ANON_KEY")
    )
    table = table or os.environ.get("SUPABASE_TABLE") or TABLE
    if not url or not key:
        raise DbError(
            "faltan SUPABASE_URL y/o SUPABASE_KEY: crea un .env en la raiz del proyecto "
            "(copia .env.example) con la URL del proyecto y la clave service_role"
        )
    return url.rstrip("/"), key.strip(), table.strip()


# --------------------------------------------------------------------------- #
# Cliente REST
# --------------------------------------------------------------------------- #
class Supabase:
    """Cliente minimo de PostgREST para escribir en la tabla de anuncios."""

    def __init__(
        self,
        url: str | None = None,
        key: str | None = None,
        table: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url, self.key, self.table = settings(url, key, table)
        self._client = httpx.Client(
            base_url=f"{self.url}/rest/v1",
            timeout=timeout,
            transport=transport,
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    # -- ciclo de vida ------------------------------------------------------ #
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Supabase":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- peticiones --------------------------------------------------------- #
    def _request(self, method: str, *, params=None, json=None, headers=None) -> httpx.Response:
        try:
            resp = self._client.request(method, f"/{self.table}", params=params, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise DbError(f"no se pudo conectar con Supabase ({self.url}): {exc}") from exc
        if resp.status_code >= 400:
            detail = resp.text.strip()[:400]
            hint = ""
            if resp.status_code in (401, 403) and "row-level security" in detail.lower():
                hint = " (usa la clave service_role, no la anon)"
            elif resp.status_code == 404:
                hint = " (¿falta crear la tabla? ejecuta supabase/schema.sql en el editor SQL)"
            raise DbError(f"Supabase respondio {resp.status_code} a {method} /{self.table}: {detail}{hint}")
        return resp

    def _select(self, select: str, params: dict | None = None, *, page_size: int = PAGE_SIZE) -> list[dict]:
        """GET paginado (limit/offset) de las filas que cumplan ``params``."""
        rows: list[dict] = []
        offset = 0
        base = {"select": select, **(params or {})}
        while True:
            resp = self._request(
                "GET",
                params={**base, "limit": str(page_size), "offset": str(offset)},
            )
            chunk = resp.json()
            if not isinstance(chunk, list):
                raise DbError(f"respuesta inesperada de Supabase: {str(chunk)[:200]}")
            rows.extend(chunk)
            if len(chunk) < page_size:
                return rows
            offset += page_size

    # -- escritura ---------------------------------------------------------- #
    def upsert(self, rows: list[dict], *, batch_size: int = BATCH_SIZE) -> int:
        """INSERT ... ON CONFLICT (id) DO UPDATE. Devuelve filas enviadas."""
        sent = 0
        for i in range(0, len(rows), batch_size):
            chunk = rows[i : i + batch_size]
            self._request(
                "POST",
                params={"on_conflict": "id"},
                json=chunk,
                headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
            )
            sent += len(chunk)
        return sent

    def delete(self, ids: Iterable[int]) -> None:
        ids = [int(i) for i in ids]
        for i in range(0, len(ids), BATCH_SIZE):
            chunk = ids[i : i + BATCH_SIZE]
            self._request(
                "DELETE",
                params={"id": f"in.({','.join(str(n) for n in chunk)})"},
                headers={"Prefer": "return=minimal"},
            )

    def existing_ids(self, ids: list[int]) -> set[int]:
        found: set[int] = set()
        for i in range(0, len(ids), 200):
            chunk = ids[i : i + 200]
            resp = self._request("GET", params={"select": "id", "id": f"in.({','.join(str(n) for n in chunk)})"})
            found.update(int(row["id"]) for row in resp.json())
        return found

    def count(self) -> int:
        resp = self._request(
            "GET",
            params={"select": "id", "limit": "1"},
            headers={"Prefer": "count=exact", "Range": "0-0", "Range-Unit": "items"},
        )
        total = resp.headers.get("content-range", "*/*").rpartition("/")[2].strip()
        if total.isdigit():
            return int(total)
        return len(self._select("id"))


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def listing_row(listing: Listing, *, updated_at: str | None = None) -> dict | None:
    """Diccionario columna->valor para la fila de Supabase, o None si el id no es numerico."""
    item_id = str(listing.id or "").strip()
    if not item_id.isdigit():
        return None
    tags = " | ".join(listing.tags) if listing.tags else None
    return {
        "id": int(item_id),
        "title": listing.title or "",
        "price_amount": listing.price_amount,
        "price_previous": listing.price_previous or None,
        "rooms": listing.rooms,
        "size_m2": listing.size_m2,
        "tenants": listing.tenants,
        "floor": listing.floor or None,
        "published": listing.published or None,
        "description": listing.description or None,
        "tags": tags,
        "province": listing.province or None,
        "city": listing.city or None,
        "neighborhood": listing.neighborhood or None,
        "postal_code": listing.postal_code or None,
        "updated_at": updated_at or _now_iso(),
    }


def _client_or_new(client: Supabase | None, **client_kwargs) -> tuple[Supabase, bool]:
    if client is not None:
        return client, False
    return Supabase(**client_kwargs), True


# --------------------------------------------------------------------------- #
# API publica
# --------------------------------------------------------------------------- #
def save_listings(
    listings: Iterable[Listing], *, client: Supabase | None = None, **client_kwargs
) -> dict:
    """UPSERT de los anuncios en Supabase. Devuelve total/nuevos/actualizados/descartados."""
    now = _now_iso()
    rows: list[dict] = []
    descartados = 0
    for listing in listings:
        row = listing_row(listing, updated_at=now)
        if row is None:
            descartados += 1
        else:
            rows.append(row)

    client, own = _client_or_new(client, **client_kwargs)
    try:
        existing = client.existing_ids([row["id"] for row in rows]) if rows else set()
        if rows:
            client.upsert(rows)
    finally:
        if own:
            client.close()
    nuevos = sum(1 for row in rows if row["id"] not in existing)
    return {
        "total": len(rows),
        "nuevos": nuevos,
        "actualizados": len(rows) - nuevos,
        "descartados": descartados,
    }


def count_listings(*, client: Supabase | None = None, **client_kwargs) -> int:
    client, own = _client_or_new(client, **client_kwargs)
    try:
        return client.count()
    finally:
        if own:
            client.close()
