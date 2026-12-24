import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "recortar_modelo.py"
spec = importlib.util.spec_from_file_location("recortar_modelo", SCRIPT)
recortar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recortar)

TOKENIZER = {
    "added_tokens": [
        {"id": 0, "content": "<s>"}, {"id": 1, "content": "<unk>"}, {"id": 5, "content": "<mask>"},
    ],
    "post_processor": {"special_tokens": {"<s>": {"ids": [0]}, "<mask>": {"ids": [5]}}},
    "padding": {"pad_id": 0},
    "model": {
        "unk_id": 1,
        "vocab": [
            ["<s>", 0.0], ["<unk>", 0.0], ["\u2581médica", -1.0], ["\u2581医院", -2.0],
            ["\u2581año", -3.0], ["<mask>", 0.0],
        ],
    },
}


def test_conserva_el_espaniol_y_renumera_los_ids():
    keep = recortar.select(TOKENIZER)
    assert keep == [0, 1, 2, 4, 5]
    trimmed = recortar.trim_tokenizer(TOKENIZER, keep)
    assert [text for text, _ in trimmed["model"]["vocab"]][2:4] == ["\u2581médica", "\u2581año"]
    assert trimmed["added_tokens"][-1] == {"id": 4, "content": "<mask>"}
    assert trimmed["post_processor"]["special_tokens"]["<mask>"]["ids"] == [4]
    assert TOKENIZER["added_tokens"][-1]["id"] == 5


def test_el_paquete_es_reproducible(tmp_path):
    folder = tmp_path / "minilm-es"
    folder.mkdir()
    (folder / "config.json").write_text("{}")
    first = recortar.pack(folder, tmp_path / "a.tar.gz")
    (folder / "config.json").touch()
    assert recortar.pack(folder, tmp_path / "b.tar.gz") == first
