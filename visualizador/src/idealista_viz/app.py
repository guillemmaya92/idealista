"""Aplicacion web de visualizacion (Flask, solo lectura).

    uv run idealista-viz                 # http://127.0.0.1:8766
    uv run idealista-viz --port 9000 --no-open

Paginas:
- ``/``               panel: mapa de Cataluña por codigo postal + tabla de la base de datos.
- ``/grafico``        grafico interactivo (D3) de los anuncios de toda España con filtros.
- ``/mapa-precios``   mapa coropletico (D3) de €/m² por CCAA -> provincia -> municipio -> CP.

Solo escucha en 127.0.0.1 (uso local).
"""

from __future__ import annotations

import re
import threading
import webbrowser
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory

from . import mapa_precios as mapa_p
from .db import Supabase
from .mapa import mapa_payload
from .precios import MAX_PRICE, MAX_PRICE_GRAFICO, anuncios, filtros

TEMPLATES = Path(__file__).with_name("templates")
INDEX_HTML = (TEMPLATES / "index.html").read_text(encoding="utf-8")
GRAFICO_HTML = (TEMPLATES / "grafico.html").read_text(encoding="utf-8")
MAPA_HTML = (TEMPLATES / "mapa.html").read_text(encoding="utf-8")

DB_ERROR = "sin conexion a la base de datos: {}"
GEO_NOMBRE = re.compile(r"^(ccaa|provincias|mun-\d{2}|cp-\d{2})\.json$")


def create_app() -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index() -> Response:
        return Response(INDEX_HTML, mimetype="text/html")

    @app.get("/grafico")
    def grafico() -> Response:
        return Response(GRAFICO_HTML, mimetype="text/html")

    @app.get("/mapa-precios")
    def mapa_precios() -> Response:
        return Response(MAPA_HTML, mimetype="text/html")

    @app.get("/geo/<nombre>")
    def geo(nombre: str):
        if not GEO_NOMBRE.match(nombre):
            return ("no encontrado", 404)
        return send_from_directory(mapa_p.GEO_DIR, nombre, mimetype="application/json", max_age=3600)

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    @app.get("/api/mapa")
    def api_mapa():
        try:
            return jsonify(mapa_payload())
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": DB_ERROR.format(exc)}), 503

    @app.get("/api/resumen")
    def api_resumen():
        try:
            limit = min(200, max(1, int(request.args.get("limit", 40))))
            q = (request.args.get("q") or "").strip() or None
            with Supabase() as client:
                return jsonify({
                    "stats": client.stats(),
                    "top_cities": client.top_cities(8),
                    "listings": client.recent(limit=limit, q=q),
                })
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": DB_ERROR.format(exc)}), 503

    @app.get("/api/filtros")
    def api_filtros():
        try:
            data = filtros()
            return jsonify({
                **data,
                "max": MAX_PRICE_GRAFICO,
                "default_max": MAX_PRICE,
            })
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": DB_ERROR.format(exc)}), 503

    @app.get("/api/mapa_precios")
    def api_mapa_precios():
        try:
            return jsonify(mapa_p.estadisticas())
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": DB_ERROR.format(exc)}), 503

    @app.get("/api/anuncios")
    def api_anuncios():
        try:
            listings = anuncios(
                province=request.args.get("province"),
                city=request.args.get("city"),
                rooms=request.args.get("rooms"),
            )
            return jsonify({
                "max": MAX_PRICE_GRAFICO,
                "default_max": MAX_PRICE,
                "total": len(listings),
                "listings": listings,
            })
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": DB_ERROR.format(exc)}), 503

    return app


def serve(host: str = "127.0.0.1", port: int = 8766, open_browser: bool = True) -> None:
    app = create_app()
    url = f"http://{host}:{port}/"
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"Visualizador en {url} (Ctrl+C para parar)", flush=True)
    app.run(host=host, port=port, threaded=True, use_reloader=False)
