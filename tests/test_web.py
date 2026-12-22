import threading
import time

import pytest

from idealista_scraper import web


def _client(runner):
    app = web.create_app()
    app.config["RUNNER"] = runner
    app.config["TESTING"] = True
    return app.test_client()


def _stub(job):
    job.log("hola desde el stub")
    job.finish("done", {"listings": 0, "pages": 0, "seconds": 0.0})


def test_index_sirve_la_pagina():
    client = _client(_stub)
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Nueva búsqueda" in body and "Ejecutar" in body and "/api/run" in body


def test_lista_de_provincias():
    client = _client(_stub)
    data = client.get("/api/provincias").get_json()
    assert len(data) == 56
    assert {"name": "Barcelona", "slug": "barcelona-provincia"} in data


def test_run_valida_parametros():
    client = _client(_stub)
    assert client.post("/api/run", json={}).status_code == 400
    assert client.post("/api/run", json={"provincia": ""}).status_code == 400
    assert client.post("/api/run", json={"zona": "sitges-barcelona"}).status_code == 200


def test_run_y_stream_de_eventos():
    client = _client(_stub)
    resp = client.post("/api/run", json={"provincia": "Barcelona", "pages": "1"})
    assert resp.status_code == 200
    job_id = resp.get_json()["job_id"]
    body = client.get(f"/api/stream/{job_id}").get_data(as_text=True)
    assert "event: log" in body and "hola desde el stub" in body
    assert "event: done" in body and '"listings": 0' in body


def test_stream_de_trabajo_desconocido():
    client = _client(_stub)
    assert client.get("/api/stream/no-existe").status_code == 404
    assert client.post("/api/stop/no-existe").status_code == 404


def test_no_permite_dos_busquedas_a_la_vez():
    liberar = threading.Event()

    def runner(job):
        job.log("esperando")
        liberar.wait(5)
        job.finish("done", {"listings": 0})

    client = _client(runner)
    assert client.post("/api/run", json={"provincia": "Barcelona"}).status_code == 200
    assert client.post("/api/run", json={"provincia": "Madrid"}).status_code == 409
    liberar.set()


def test_cancelar_corta_la_busqueda():
    def runner(job):
        try:
            for i in range(500):
                job.log(f"paso {i}")
                time.sleep(0.01)
            job.finish("done", {"listings": 0})
        except web.JobCancelled:
            job.finish("cancelled", {"message": "cancelada"})

    client = _client(runner)
    job_id = client.post("/api/run", json={"provincia": "Barcelona"}).get_json()["job_id"]
    time.sleep(0.05)
    assert client.post(f"/api/stop/{job_id}").get_json() == {"ok": True}
    body = client.get(f"/api/stream/{job_id}").get_data(as_text=True)
    assert "event: cancelled" in body


def test_resumen_responde_con_o_sin_base():
    client = _client(_stub)
    resp = client.get("/api/resumen")
    assert resp.status_code in (200, 503)
    if resp.status_code == 200:
        data = resp.get_json()
        assert {"stats", "top_cities", "listings"} <= set(data)
        assert {"total", "con_cp", "con_barrio", "actualizado"} <= set(data["stats"])


@pytest.mark.parametrize(
    "raw, esperado",
    [("1", 1), ("3", 3), ("all", None), ("todas", None), ("0", None), ("", None), (" 5 ", 5)],
)
def test_max_pages(raw, esperado):
    assert web._max_pages(raw) == esperado


def test_csv_path_por_defecto():
    path = web._csv_path(None)
    assert path.parent == web.PROJECT_ROOT / "out"
    assert path.name.startswith("idealista_") and path.suffix == ".csv"
    assert web._csv_path("   ") == path.parent / web._csv_path("   ").name  # vacio -> por defecto


def test_csv_path_relativa_absoluta_y_extension():
    assert web._csv_path("out/mi.csv") == web.PROJECT_ROOT / "out" / "mi.csv"
    assert web._csv_path("out/mi.txt").suffix == ".csv"
    absoluta = web.PROJECT_ROOT / "out" / "abs.csv"
    assert web._csv_path(str(absoluta)) == absoluta


def test_formulario_tiene_casilla_csv():
    client = _client(_stub)
    body = client.get("/").get_data(as_text=True)
    assert 'id="csv"' in body and 'id="csv_path"' in body
    assert "copia en CSV" in body
