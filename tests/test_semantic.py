import subprocess
import sys

import numpy as np
import pytest

from gasto_pipeline.semantic import TRIMMED_MODEL, clean_name, load_model, unit


@pytest.mark.parametrize(
    ("nombre", "esperado"),
    [
        (
            "CREACION DEL MERCADO DE ABASTOS DEL DISTRITO DE MAJES - CAYLLOMA",
            "creacion del mercado de abastos",
        ),
        ("MEJORAMIENTO DE PUENTES", "mejoramiento de puentes"),
        ("posta medica", "posta medica"),
    ],
)
def test_clean_name(nombre, esperado):
    assert clean_name(nombre) == esperado


def test_unit_normaliza():
    assert np.linalg.norm(unit(np.array([[3.0, 4.0]]))[0]) == pytest.approx(1.0)


@pytest.mark.parametrize("recortado", [True, False])
def test_usa_el_modelo_recortado_si_esta_en_el_volumen(tmp_path, monkeypatch, recortado):
    used = {}
    monkeypatch.setattr("fastembed.TextEmbedding", lambda _, **options: used.update(options))
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    if recortado:
        (tmp_path / TRIMMED_MODEL).mkdir()
    load_model()
    expected = str(tmp_path / TRIMMED_MODEL) if recortado else None
    assert used["specific_model_path"] == expected


def test_el_buscador_no_carga_duckdb():
    code = "import sys, gasto_pipeline.semantic; sys.exit('duckdb' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
