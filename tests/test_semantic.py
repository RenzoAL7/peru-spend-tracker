import subprocess
import sys

import numpy as np
import pytest
from tokenizers import Tokenizer, models, pre_tokenizers

from gasto_pipeline import semantic
from gasto_pipeline.semantic import clean_name, unit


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
    monkeypatch.setattr("fastembed.TextEmbedding", lambda *_, **__: "completo")
    monkeypatch.setattr(semantic, "Encoder", lambda folder, _: folder)
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    trimmed = tmp_path / semantic.TRIMMED_MODEL
    if recortado:
        trimmed.mkdir()
    assert semantic.load_model() == (trimmed if recortado else "completo")


def test_el_promedio_ignora_el_relleno(tmp_path, monkeypatch):
    tokenizer = Tokenizer(models.WordLevel({"<unk>": 0, "<pad>": 1, "agua": 2, "via": 4}, "<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    tokenizer.save(str(tmp_path / "tokenizer.json"))

    class Session:
        def __init__(self, *_, **__):
            pass

        def run(self, _, inputs):
            ids = inputs["input_ids"].astype(np.float32)
            return [np.stack([ids, np.ones_like(ids)], axis=2)]

    monkeypatch.setattr("onnxruntime.InferenceSession", Session)
    encoder = semantic.Encoder(tmp_path, 1)
    found = np.stack(list(encoder.embed(["agua via", "agua", "via"], batch_size=2)))
    assert found.tolist() == [[3.0, 1.0], [2.0, 1.0], [4.0, 1.0]]


def test_el_buscador_no_carga_duckdb_ni_fastembed():
    unused = "{'duckdb', 'fastembed'}"
    code = f"import sys, gasto_pipeline.semantic; sys.exit(bool({unused} & set(sys.modules)))"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
