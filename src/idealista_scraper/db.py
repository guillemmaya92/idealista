"""Guardado de anuncios en Supabase (API REST de PostgREST via httpx).

Configuracion por entorno (o fichero ``.env`` en la raiz del proyecto):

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
PROJECT_ROOT = Path(__file__).resolve().parents[2]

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
    """Carga variables de un ``.env`` (sin pisar las que ya esten en el entorno)."""
    global _dotenv_loaded
    if not paths:
        paths = (Path.cwd() / ".env", PROJECT_ROOT / ".env")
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
    """Cliente minimo de PostgREST para la tabla de anuncios."""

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

    # -- lectura ------------------------------------------------------------ #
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

    def stats(self) -> dict:
        total = self.count()
        con_cp = self._count_where({"postal_code": "not.is.null"})
        con_barrio = self._count_where({"neighborhood": "not.is.null"})
        resp = self._request("GET", params={"select": "updated_at", "order": "updated_at.desc", "limit": "1"})
        rows = resp.json()
        return {
            "total": total,
            "con_cp": con_cp,
            "con_barrio": con_barrio,
            "actualizado": _iso(rows[0].get("updated_at")) if rows else None,
        }

    def _count_where(self, filters: dict) -> int:
        resp = self._request(
            "GET",
            params={"select": "id", "limit": "1", **filters},
            headers={"Prefer": "count=exact", "Range": "0-0", "Range-Unit": "items"},
        )
        total = resp.headers.get("content-range", "*/*").rpartition("/")[2].strip()
        if total.isdigit():
            return int(total)
        return len(self._select("id", filters))

    def top_cities(self, limit: int = 10) -> list[dict]:
        rows = self._select("city", {"city": "not.is.null"})
        counts: dict[str, int] = {}
        for row in rows:
            city = row.get("city")
            if city:
                counts[city] = counts.get(city, 0) + 1
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        return [{"city": city, "n": n} for city, n in ordered[: int(limit)]]

    def recent(self, limit: int = 50, q: str | None = None) -> list[dict]:
        params = {
            "select": "id,title,price_amount,province,city,neighborhood,postal_code,updated_at",
            "order": "updated_at.desc,id.desc",
            "limit": str(int(limit)),
        }
        term = _clean_term(q)
        if term:
            like = f"*{term}*"
            params["or"] = (
                f"(title.ilike.{like},city.ilike.{like},neighborhood.ilike.{like},postal_code.ilike.{like})"
            )
        rows = self._request("GET", params=params).json()
        return [
            {
                "id": int(row["id"]),
                "title": row.get("title"),
                "price_amount": float(row["price_amount"]) if row.get("price_amount") is not None else None,
                "province": row.get("province"),
                "city": row.get("city"),
                "neighborhood": row.get("neighborhood"),
                "postal_code": row.get("postal_code"),
                "updated_at": _iso(row.get("updated_at")),
            }
            for row in rows
        ]

    def postcode_prices(self, prefixes: Iterable[str] = ("08", "17", "25", "43")) -> list[dict]:
        """Agregado por CP (n, precio medio, euros/m2 medio, ciudad) de los prefijos dados."""
        prefixes = tuple(prefixes)
        rows = self._select("postal_code,price_amount,size_m2,city", {"postal_code": "not.is.null"})
        groups: dict[str, dict] = {}
        for row in rows:
            cp = str(row.get("postal_code") or "")
            if cp[:2] not in prefixes:
                continue
            group = groups.setdefault(cp, {"n": 0, "prices": [], "m2": [], "cities": []})
            group["n"] += 1
            if row.get("price_amount") is not None:
                price = float(row["price_amount"])
                group["prices"].append(price)
                size = row.get("size_m2")
                if size is not None and float(size) > 0:
                    group["m2"].append(price / float(size))
            if row.get("city"):
                group["cities"].append(row["city"])
        result = []
        for cp in sorted(groups):
            group = groups[cp]
            prices, m2, cities = group["prices"], group["m2"], group["cities"]
            result.append(
                {
                    "cp": cp,
                    "n": group["n"],
                    "avg_price": round(sum(prices) / len(prices), 1) if prices else None,
                    "avg_m2": round(sum(m2) / len(m2), 1) if m2 else None,
                    "city": max(cities) if cities else None,
                }
            )
        return result


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value[:16].replace("T", " ")
    return value.isoformat(sep=" ", timespec="minutes")


def _clean_term(q: str | None) -> str | None:
    """Texto de busqueda seguro para el filtro ``or=(...ilike...)`` de PostgREST."""
    if not q:
        return None
    unsafe = set(",()*%:\\\"'")
    cleaned = "".join(ch for ch in str(q) if ch not in unsafe and ch.isprintable()).strip()
    return cleaned or None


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
# API publica (misma que usaba la version SQL Server)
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


def db_stats(*, client: Supabase | None = None, **client_kwargs) -> dict:
    """Resumen de la tabla: total, con CP, con barrio y ultima actualizacion."""
    client, own = _client_or_new(client, **client_kwargs)
    try:
        return client.stats()
    finally:
        if own:
            client.close()


def top_cities(limit: int = 10, *, client: Supabase | None = None, **client_kwargs) -> list[dict]:
    client, own = _client_or_new(client, **client_kwargs)
    try:
        return client.top_cities(limit)
    finally:
        if own:
            client.close()


def recent_listings(
    limit: int = 50, q: str | None = None, *, client: Supabase | None = None, **client_kwargs
) -> list[dict]:
    """Ultimos anuncios actualizados, opcionalmente filtrando por texto."""
    client, own = _client_or_new(client, **client_kwargs)
    try:
        return client.recent(limit, q)
    finally:
        if own:
            client.close()
