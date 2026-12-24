import importlib.util
import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

APP_PATH = Path(__file__).resolve().parents[1] / "services" / "search" / "app.py"


def write_index(path, names):
    size = len(names)
    np.savez(
        path,
        keys=np.array([str(i) for i in range(size)]),
        embeddings=np.tile([1.0, 0.0], (size, 1)).astype(np.float32),
        nombre=np.array(names),
        departamento=np.array(["LIMA"] * size),
        entidad_id=np.array(["M1"] * size),
        entidad=np.array(["MUNICIPALIDAD"] * size),
        ano=np.full(size, 2025, dtype=np.int16),
        pim=np.ones(size),
        devengado=np.zeros(size),
        codigo=np.array(["1"] * size),
    )


@pytest.fixture
def search(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("search_app", APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.model_loads = []
    monkeypatch.setattr(module, "INDEX_PATH", str(tmp_path / "index.npz"))
    monkeypatch.setattr(module, "load_model", lambda: module.model_loads.append(1) or "modelo")
    monkeypatch.setattr(module, "embed", lambda *_: np.array([[1.0, 0.0]], dtype=np.float32))
    return module


def test_lee_el_indice_nuevo_sin_recargar_el_modelo(search):
    index = Path(search.INDEX_PATH)
    client = TestClient(search.app)
    write_index(index, ["PUENTE"])
    assert client.get("/readyz").json() == {"obras": 1}

    write_index(index, ["PUENTE", "POSTA"])
    os.utime(index, ns=(1, 1))

    found = client.get("/buscar", params={"q": "posta medica"}).json()["resultados"]
    assert {obra["nombre"] for obra in found} == {"PUENTE", "POSTA"}
    assert len(search.model_loads) == 1


def test_el_orden_en_media_precision_es_el_mismo(search):
    # Mas de un bloque, para cubrir tambien los bordes entre bloques.
    rng = np.random.default_rng(0)
    size = search.BLOCK * 2 + 5
    vectors = rng.normal(size=(size, 16)).astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    query = vectors[search.BLOCK]
    scores = search.similarity(vectors.astype(np.float16), query)
    assert np.allclose(scores, vectors @ query, atol=1e-3)
    everything = np.ones(size, dtype=bool)
    assert search.rank(vectors.astype(np.float16), query, everything, 1)[0] == search.BLOCK


def test_convierte_los_indices_anteriores_y_no_repite_textos(search):
    write_index(Path(search.INDEX_PATH), ["PUENTE", "POSTA"])
    loaded = search.ensure_loaded()
    assert loaded["embeddings"].dtype == np.float16
    assert loaded["entidad"][0] is loaded["entidad"][1]


def test_no_queda_listo_si_el_modelo_falla(search, monkeypatch):
    def broken(*_):
        raise AttributeError("encode_batch")

    write_index(Path(search.INDEX_PATH), ["PUENTE"])
    monkeypatch.setattr(search, "embed", broken)
    client = TestClient(search.app, raise_server_exceptions=False)
    assert client.get("/readyz").status_code == 500
    assert client.get("/readyz").status_code == 500
