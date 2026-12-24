"""Recorta el modelo de busqueda al vocabulario que se escribe en espaniol.

El modelo multilingue trae 250 002 tokens de unos 50 idiomas. El tokenizador completo ocupa mas de
300 MiB de RAM por replica y la tabla de embeddings otros 183. Aqui se conservan solo los tokens
formados por letras del espaniol, digitos y signos. La red y los pesos de esos tokens no cambian:
un texto en espaniol se divide igual y produce el mismo vector, asi que el indice sigue sirviendo.

Los pesos de la red pasan de float16 a float32, que es como los calcula la CPU, y se guardan en
model.data. Asi onnxruntime los lee mapeados del disco y las replicas comparten una sola copia.

Uso (onnx solo hace falta aqui, no en las imagenes):

    uv run --no-project --with onnx python scripts/recortar_modelo.py ORIGEN DESTINO

ORIGEN: carpeta con model_optimized.onnx y tokenizer.json de
Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q
(revision faf4aa4225822f3bc6376869cb1164e8e3feedd0).
DESTINO: carpeta donde se escriben minilm-es-v2/ y model.tar.gz. Al final imprime el SHA-256 que va
en MODEL_SHA256 (deploy/k3s/base/config.yaml).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import string
import sys
import tarfile
from pathlib import Path

NAME = "minilm-es-v2"
EMBEDDINGS = "embeddings.word_embeddings.weight"
# clean_name pasa todo a minusculas: las mayusculas nunca llegan al tokenizador. Las tildes graves y
# dieresis aparecen en erratas del MEF ("vìa", "prövincial"). Los tres ultimos son las tildes
# sueltas en que el normalizador convierte signos como ´ y ¨.
ALLOWED = frozenset(
    string.ascii_lowercase + "áéíóúüñ" + "àèìòùäëïöâêîôû" + string.digits + string.punctuation
    + "\u2581ºª°–—“”‘’´¨·¿¡…•²³½¼±\u2044" + "\u0301\u0303\u0308"
)


def select(tokenizer: dict) -> list[int]:
    """Ids originales que se conservan, en orden."""
    special = {token["content"] for token in tokenizer["added_tokens"]}
    return [
        i for i, (text, _) in enumerate(tokenizer["model"]["vocab"])
        if text in special or ALLOWED.issuperset(text)
    ]


def trim_tokenizer(tokenizer: dict, keep: list[int]) -> dict:
    """Copia del tokenizador con los ids renumerados segun keep."""
    new_id = {old: new for new, old in enumerate(keep)}
    trimmed = json.loads(json.dumps(tokenizer))
    trimmed["model"]["vocab"] = [tokenizer["model"]["vocab"][i] for i in keep]
    trimmed["model"]["unk_id"] = new_id[tokenizer["model"]["unk_id"]]
    for token in trimmed["added_tokens"]:
        token["id"] = new_id[token["id"]]
    for token in trimmed["post_processor"]["special_tokens"].values():
        token["ids"] = [new_id[i] for i in token["ids"]]
    if trimmed.get("padding"):
        trimmed["padding"]["pad_id"] = new_id[trimmed["padding"]["pad_id"]]
    return trimmed


def trim_model(source: Path, target: Path, keep: list[int]) -> None:
    import numpy as np
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    model = onnx.load(source)
    table = next(t for t in model.graph.initializer if t.name == EMBEDDINGS)
    users = [node.op_type for node in model.graph.node if EMBEDDINGS in node.input]
    if users != ["Gather"]:
        raise RuntimeError(f"La tabla de embeddings se usa en {users}: no se puede recortar")
    rows = numpy_helper.to_array(table)[np.array(keep)]
    table.CopyFrom(numpy_helper.from_array(rows, EMBEDDINGS))

    # La tabla sigue en float16: solo se leen las filas de cada texto y se convierten al salir.
    for tensor in model.graph.initializer:
        if tensor.data_type == TensorProto.FLOAT16 and tensor.name != EMBEDDINGS:
            weights = numpy_helper.to_array(tensor).astype(np.float32)
            tensor.CopyFrom(numpy_helper.from_array(weights, tensor.name))
    position, gather = next(
        (i, node) for i, node in enumerate(model.graph.node) if EMBEDDINGS in node.input
    )
    output = gather.output[0]
    gather.output[0] = f"{output}_float16"
    cast = helper.make_node("Cast", [gather.output[0]], [output], to=TensorProto.FLOAT)
    model.graph.node.insert(position + 1, cast)
    for value in [*model.graph.value_info, *model.graph.output]:
        if value.type.tensor_type.elem_type == TensorProto.FLOAT16:
            value.type.tensor_type.elem_type = TensorProto.FLOAT
    onnx.save(
        model, target, save_as_external_data=True, location="model.data", size_threshold=1024
    )


def pack(folder: Path, archive: Path) -> str:
    """Empaqueta con fechas y duenios fijos: el mismo modelo da siempre el mismo SHA-256."""
    def neutral(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        info.mode = 0o755 if info.isdir() else 0o644
        return info

    with (
        archive.open("wb") as raw,
        gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped,
        tarfile.open(fileobj=zipped, mode="w") as tar,
    ):
        tar.add(folder, arcname=folder.name, filter=neutral)
    with archive.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def main(source: Path, target: Path) -> None:
    folder = target / NAME
    folder.mkdir(parents=True, exist_ok=True)
    tokenizer = json.loads((source / "tokenizer.json").read_text(encoding="utf-8"))
    keep = select(tokenizer)
    trimmed = trim_tokenizer(tokenizer, keep)
    (folder / "tokenizer.json").write_text(
        json.dumps(trimmed, ensure_ascii=False), encoding="utf-8"
    )
    trim_model(source / "model_optimized.onnx", folder / "model.onnx", keep)
    archive = target / "model.tar.gz"
    digest = pack(folder, archive)
    print(f"Tokens: {len(tokenizer['model']['vocab'])} -> {len(keep)}")
    print(f"{archive}: {archive.stat().st_size / 2**20:.0f} MiB")
    print(f"SHA-256: {digest}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
