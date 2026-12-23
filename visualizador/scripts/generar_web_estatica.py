"""Genera la version estatica del grafico para GitHub Pages (carpeta ``docs/``).

    uv run python scripts/generar_web_estatica.py

Escribe en ``docs/`` (raiz del repositorio):

- ``index.html``: copia de ``templates/grafico.html``.
- ``data/filtros.json`` y ``data/anuncios.json``: el mismo JSON que sirven ``/api/filtros`` y
  ``/api/anuncios`` (todos los anuncios de menos de 10.000 EUR). Es un snapshot: la pagina lo
  lee tal cual cuando no hay Supabase directo.
- ``config.js``: SOLO si el entorno (o ``.env``) tiene ``SUPABASE_ANON_KEY``. Hace que la pagina
  lea Supabase en directo con la clave anon (publica, RLS de solo lectura). Si no existe, la
  pagina usa el snapshot de ``data/``.
- ``.nojekyll``: para que GitHub Pages no procese nada con Jekyll.

GitHub Pages: Settings -> Pages -> Deploy from a branch -> main / docs.
URL: https://<usuario>.github.io/<repo>/
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from idealista_viz import precios
from idealista_viz.db import load_dotenv

APP_ROOT = Path(__file__).resolve().parents[1]  # visualizador/
REPO_ROOT = APP_ROOT.parent
DOCS = REPO_ROOT / "docs"
TEMPLATE = APP_ROOT / "src" / "idealista_viz" / "templates" / "grafico.html"
D3_TAG = '<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>'


def _json_compacto(datos) -> str:
    return json.dumps(datos, ensure_ascii=False, separators=(",", ":"))


def _config_supabase() -> dict | None:
    """{url, key} con la clave anon si esta en el entorno; None si no."""
    url = (os.environ.get("SUPABASE_URL") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL") or "").strip()
    anon = (os.environ.get("SUPABASE_ANON_KEY") or "").strip()
    if not url or not anon:
        return None
    return {"url": url.rstrip("/"), "key": anon}


def generar(docs: Path = DOCS) -> dict:
    """Escribe docs/ y devuelve un resumen (modo, tamanos)."""
    load_dotenv()
    datos_filtros = {
        **precios.filtros(),
        "max": precios.MAX_PRICE_GRAFICO,
        "default_max": precios.MAX_PRICE,
    }
    anuncios = precios.anuncios()

    (docs / "data").mkdir(parents=True, exist_ok=True)
    (docs / ".nojekyll").write_text("", encoding="utf-8")
    filtros_json = _json_compacto(datos_filtros)
    anuncios_json = _json_compacto(anuncios)
    (docs / "data" / "filtros.json").write_text(filtros_json, encoding="utf-8")
    (docs / "data" / "anuncios.json").write_text(anuncios_json, encoding="utf-8")

    html = TEMPLATE.read_text(encoding="utf-8")
    config = _config_supabase()
    config_path = docs / "config.js"
    if config:
        config_path.write_text(
            f"// Clave anon de Supabase (publica, solo lectura por RLS). Generado por\n"
            f"// scripts/generar_web_estatica.py; no editar a mano.\n"
            f"window.SUPABASE_ANON = {_json_compacto(config)};\n",
            encoding="utf-8",
        )
        html = html.replace(D3_TAG, '<script src="config.js"></script>\n' + D3_TAG, 1)
    elif config_path.exists():
        config_path.unlink()  # sin clave anon: la pagina usara el snapshot
    (docs / "index.html").write_text(html, encoding="utf-8")

    return {
        "modo": "supabase" if config else "snapshot",
        "provincias": len(datos_filtros["provinces"]),
        "municipios": len(datos_filtros["cities"]),
        "anuncios": len(anuncios),
        "filtros_bytes": len(filtros_json.encode("utf-8")),
        "anuncios_bytes": len(anuncios_json.encode("utf-8")),
    }


def main() -> int:
    resumen = generar()
    print(
        f"docs/ listo: {resumen['provincias']} provincias, {resumen['municipios']} municipios, "
        f"{resumen['anuncios']} anuncios | modo: {resumen['modo']} | "
        f"data/anuncios.json {resumen['anuncios_bytes'] / 1e6:.1f} MB"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
