"""Lectura de anuncios desde Supabase (API REST de PostgREST via httpx).

Este modulo es la parte de LECTURA de la plataforma de visualizacion: no escribe nunca.
La tabla ``public.listings`` la rellena el extractor (``extractor/``).

Configuracion por entorno (o fichero ``.env`` en la raiz del repositorio):

- ``SUPABASE_URL``: URL del proyecto, p.ej. ``https://xxxx.supabase.co``.
- ``SUPABASE_ANON_KEY``: clave ``anon`` (solo lectura por RLS). Es la recomendada aqui.
  Si no existe se usa ``SUPABASE_KEY`` (la del extractor), que tambien vale para leer.
- ``SUPABASE_TABLE``: tabla (por defecto ``listings``).
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable

import httpx

TABLE = "listings"
PAGE_SIZE = 1000  # filas por GET paginado (maximo de PostgREST)
APP_ROOT = Path(__file__).resolve().parents[2]  # carpeta visualizador/
REPO_ROOT = APP_ROOT.parent


class DbError(RuntimeError):
    """Fallo de configuracion o de la API de Supabase."""


# --------------------------------------------------------------------------- #
# Configuracion (.env + entorno)
# --------------------------------------------------------------------------- #
_dotenv_loaded = False


def load_dotenv(*paths: str | Path) -> None:
    """Carga variables de un ``.env`` (sin pisar las que ya esten en el entorno).

    Sin argumentos busca, por este orden, en el directorio actual, en ``visualizador/`` y
    en la raiz del repositorio.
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
        or os.environ.get("SUPABASE_ANON_KEY")
        or os.environ.get("SUPABASE_KEY")
        or os.environ.get("SUPABASE_SERVICE_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    )
    table = table or os.environ.get("SUPABASE_TABLE") or TABLE
    if not url or not key:
        raise DbError(
            "faltan SUPABASE_URL y/o SUPABASE_ANON_KEY: crea un .env en la raiz del proyecto "
            "(copia .env.example) con la URL del proyecto y la clave anon"
        )
    return url.rstrip("/"), key.strip(), table.strip()


# --------------------------------------------------------------------------- #
# Cliente REST (solo lectura)
# --------------------------------------------------------------------------- #
class Supabase:
    """Cliente minimo de PostgREST para leer la tabla de anuncios."""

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
    def _request(self, params: dict, headers: dict | None = None) -> httpx.Response:
        try:
            resp = self._client.get(f"/{self.table}", params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise DbError(f"no se pudo conectar con Supabase ({self.url}): {exc}") from exc
        if resp.status_code >= 400:
            detail = resp.text.strip()[:400]
            hint = ""
            if resp.status_code == 404:
                hint = " (¿falta crear la tabla? ejecuta supabase/schema.sql en el editor SQL)"
            raise DbError(f"Supabase respondio {resp.status_code} a GET /{self.table}: {detail}{hint}")
        return resp

    def select(self, select: str, params: dict | None = None, *, page_size: int = PAGE_SIZE) -> list[dict]:
        """GET paginado (limit/offset) de las filas que cumplan ``params``."""
        rows: list[dict] = []
        offset = 0
        base = {"select": select, **(params or {})}
        while True:
            chunk = self._request({**base, "limit": str(page_size), "offset": str(offset)}).json()
            if not isinstance(chunk, list):
                raise DbError(f"respuesta inesperada de Supabase: {str(chunk)[:200]}")
            rows.extend(chunk)
            if len(chunk) < page_size:
                return rows
            offset += page_size

    def select_all(
        self, select: str, params: dict | None = None, *, page_size: int = PAGE_SIZE, workers: int = 8
    ) -> list[dict]:
        """Como ``select`` pero pide las paginas en paralelo (tablas grandes) y ordenadas por id.

        Primero cuenta las filas y luego lanza ``workers`` peticiones a la vez; con decenas de
        miles de filas pasa de ~30 s a unos pocos segundos.
        """
        params = dict(params or {})
        total = self.count(params)
        base = {"select": select, **params, "order": "id", "limit": str(page_size)}

        def pagina(offset: int) -> list[dict]:
            chunk = self._request({**base, "offset": str(offset)}).json()
            if not isinstance(chunk, list):
                raise DbError(f"respuesta inesperada de Supabase: {str(chunk)[:200]}")
            return chunk

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            chunks = list(pool.map(pagina, range(0, max(total, 1), page_size)))
        return [row for chunk in chunks for row in chunk]

    # -- consultas ---------------------------------------------------------- #
    def count(self, filters: dict | None = None) -> int:
        """Numero de filas (que cumplan ``filters``, si se dan)."""
        params = {"select": "id", "limit": "1", **(filters or {})}
        resp = self._request(params, headers={"Prefer": "count=exact", "Range": "0-0", "Range-Unit": "items"})
        total = resp.headers.get("content-range", "*/*").rpartition("/")[2].strip()
        if total.isdigit():
            return int(total)
        return len(self.select("id", filters))

    def stats(self) -> dict:
        total = self.count()
        rows = self._request({"select": "updated_at", "order": "updated_at.desc", "limit": "1"}).json()
        return {
            "total": total,
            "con_cp": self.count({"postal_code": "not.is.null"}),
            "con_barrio": self.count({"neighborhood": "not.is.null"}),
            "actualizado": _iso(rows[0].get("updated_at")) if rows else None,
        }

    def top_cities(self, limit: int = 10) -> list[dict]:
        counts: dict[str, int] = {}
        for row in self.select("city", {"city": "not.is.null"}):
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
            for row in self._request(params).json()
        ]

    def postcode_prices(self, prefixes: Iterable[str] = ("08", "17", "25", "43")) -> list[dict]:
        """Agregado por CP (n, precio medio, euros/m2 medio, ciudad) de los prefijos dados."""
        prefixes = tuple(prefixes)
        rows = self.select("postal_code,price_amount,size_m2,city", {"postal_code": "not.is.null"})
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
