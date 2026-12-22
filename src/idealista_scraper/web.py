"""Interfaz web local para lanzar rastreos sin tocar la linea de comandos.

    uv run idealista-scraper web                 # http://127.0.0.1:8765
    uv run idealista-scraper web --port 9000 --no-open

Los trabajos corren en un hilo y el navegador recibe el log en vivo por
Server-Sent Events. Solo escucha en 127.0.0.1 (uso local).
"""

from __future__ import annotations

import json
import threading
import time
import webbrowser
from pathlib import Path

from flask import Flask, Response, jsonify, request

from .crawl import crawl_all, crawl_query
from .db import db_stats, recent_listings, save_listings, top_cities
from .fetchers import build_fetcher, looks_like_detail
from .geocode import enrich_postcodes, enrich_postcodes_zona
from .parser import fill_location, save_csv
from .provincias import PROVINCIAS, province_from_url, zona_url

INDEX_HTML = (Path(__file__).with_name("web_ui.html")).read_text(encoding="utf-8")
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _csv_path(raw: str | None = None) -> Path:
    """Ruta del CSV: la indicada (relativa a la raiz del proyecto) u out/idealista_<fecha>.csv."""
    text = (raw or "").strip()
    if text:
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        if path.suffix.lower() != ".csv":
            path = path.with_suffix(".csv")
        return path
    return PROJECT_ROOT / "out" / f"idealista_{time.strftime('%Y%m%d_%H%M%S')}.csv"


class JobCancelled(Exception):
    """El usuario pulso Cancelar; se lanza desde el log para cortar el rastreo."""


class Job:
    def __init__(self, params: dict) -> None:
        self.id = str(int(time.time() * 1000))
        self.params = params
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.events: list[tuple[str, dict]] = []

    def log(self, message: str) -> None:
        if self.cancel.is_set():
            raise JobCancelled()
        self.emit("log", {"message": str(message)})

    def emit(self, event: str, payload: dict) -> None:
        self.events.append((event, payload))

    def finish(self, event: str, payload: dict) -> None:
        self.emit(event, payload)
        self.finished.set()


def _max_pages(raw) -> int | None:
    text = str(raw).strip().lower()
    if text in ("all", "todas", "0", ""):
        return None
    return max(1, int(text))


def run_job(job: Job) -> None:  # se sustituye en los tests
    """Ejecuta una busqueda completa: rastreo -> CP -> ubicacion -> base de datos."""
    params = job.params
    fetcher = None
    started = time.monotonic()
    try:
        zona = (params.get("zona") or "").strip()
        if zona.startswith("http://") or zona.startswith("https://"):
            url = zona
        elif zona:
            url = zona_url(zona, params.get("operacion", "alquiler"))
        else:
            url = zona_url(params.get("provincia") or "barcelona", params.get("operacion", "alquiler"))
        delay = max(0.2, float(params.get("delay", 1.0)))
        job.log(f"Busqueda: {url}")

        fetcher = build_fetcher(params.get("fetcher", "auto"))
        if params.get("all"):
            result = crawl_all(fetcher, url, cap=int(params.get("cap", 1800)), delay=delay, log=job.log)
        else:
            result = crawl_query(fetcher, url, delay=delay, max_pages=_max_pages(params.get("pages", 1)), log=job.log)

        listings = result.unique()
        province = province_from_url(url)
        if province:
            for listing in listings:
                if not listing.province:
                    listing.province = province
        cp_mode = params.get("cp") or "ninguno"
        if cp_mode == "ficha":
            job.log("[cp ficha] abriendo la ficha de cada anuncio y geocodificando (lento)...")
            cp_stats = enrich_postcodes(
                listings, lambda target: fetcher.fetch(target, expect=looks_like_detail), log=job.log
            )
            job.log(
                f"[cp] {cp_stats['ok']} con CP, {cp_stats['sin_cp']} sin CP, "
                f"{cp_stats['sin_coordenadas']} sin coordenadas, {cp_stats['error']} errores"
            )
        elif cp_mode == "barrio":
            job.log("[cp barrio] codigo postal por barrio/ciudad del titulo...")
            cp_stats = enrich_postcodes_zona(listings, hint=province, log=job.log)
            job.log(f"[cp] {cp_stats['ok']} con CP, {cp_stats['sin_cp']} sin CP")
        fill_location(listings)

        stats = save_listings(listings)
        job.log(
            f"Guardados {stats['total']} anuncios en la base de datos "
            f"({stats['nuevos']} nuevos, {stats['actualizados']} actualizados)"
        )
        csv_saved = None
        if params.get("csv"):
            path = _csv_path(params.get("csv_path"))
            save_csv(listings, path)
            csv_saved = str(path)
            job.log(f"Copia CSV: {csv_saved}")
        job.emit("done", {
            "listings": len(listings),
            "pages": len(result.pages),
            "url": url,
            "db": stats,
            "csv": csv_saved,
            "seconds": round(time.monotonic() - started, 1),
        })
        job.finished.set()
    except JobCancelled:
        job.finish("cancelled", {"message": "Busqueda cancelada por el usuario"})
    except Exception as exc:  # noqa: BLE001
        job.finish("error", {"message": f"{type(exc).__name__}: {exc}"})
    finally:
        if fetcher is not None and hasattr(fetcher, "close"):
            fetcher.close()


def create_app() -> Flask:
    app = Flask(__name__)
    jobs: dict[str, Job] = {}
    app.config["JOBS"] = jobs
    app.config["RUNNER"] = run_job

    @app.get("/")
    def index() -> Response:
        return Response(INDEX_HTML, mimetype="text/html")

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    @app.get("/api/provincias")
    def api_provincias():
        return jsonify([{"name": name, "slug": slug} for name, slug in PROVINCIAS])

    @app.post("/api/run")
    def api_run():
        params = request.get_json(silent=True) or {}
        if not ((params.get("zona") or "").strip() or (params.get("provincia") or "").strip()):
            return jsonify({"error": "indica una provincia o una zona/URL"}), 400
        if any(not job.finished.is_set() for job in jobs.values()):
            return jsonify({"error": "ya hay una busqueda en marcha; espera o cancelala"}), 409
        job = Job(params)
        jobs[job.id] = job
        old = [key for key, item in jobs.items() if item.finished.is_set()]
        for key in old[:-5]:
            jobs.pop(key, None)
        threading.Thread(target=app.config["RUNNER"], args=(job,), daemon=True).start()
        return jsonify({"job_id": job.id})

    @app.get("/api/stream/<job_id>")
    def api_stream(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            return jsonify({"error": "trabajo desconocido"}), 404

        def generate():
            sent = 0
            while True:
                while sent < len(job.events):
                    event, payload = job.events[sent]
                    sent += 1
                    yield f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if job.finished.is_set() and sent >= len(job.events):
                    break
                time.sleep(0.15)

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/stop/<job_id>")
    def api_stop(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            return jsonify({"error": "trabajo desconocido"}), 404
        job.cancel.set()
        return jsonify({"ok": True})

    @app.get("/api/mapa")
    def api_mapa():
        try:
            from .mapa import mapa_payload

            return jsonify(mapa_payload())
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": f"sin conexion a la base de datos: {exc}"}), 503

    @app.get("/api/resumen")
    def api_resumen():
        try:
            limit = min(200, max(1, int(request.args.get("limit", 40))))
            return jsonify({
                "stats": db_stats(),
                "top_cities": top_cities(8),
                "listings": recent_listings(limit=limit, q=(request.args.get("q") or "").strip() or None),
            })
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": f"sin conexion a la base de datos: {exc}"}), 503

    return app


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    app = create_app()
    url = f"http://{host}:{port}/"
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"Interfaz web en {url} (Ctrl+C para parar)", flush=True)
    app.run(host=host, port=port, threaded=True, use_reloader=False)
