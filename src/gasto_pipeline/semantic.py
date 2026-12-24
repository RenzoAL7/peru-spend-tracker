"""Indice de busqueda semantica de obras con un modelo preentrenado multilingue."""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from .config import Settings

log = logging.getLogger(__name__)
MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
# Mismo modelo con el vocabulario recortado al espaniol (scripts/recortar_modelo.py).
TRIMMED_MODEL = "minilm-es-v2"
_LOCATION = re.compile(
    r"(,?\s*(EN\s+)?(EL|LA|LOS|LAS|DEL)?\s*(LOCALIDAD|DISTRITO|PROVINCIA|DEPARTAMENTO|REGION"
    r"|CENTRO POBLADO|COMUNIDAD|ANEXO|CASERIO|SECTOR|AA\.?HH\.?|URBANIZACION)\b.*)$"
)


def clean_name(name: str) -> str:
    """Quita la ubicacion y pasa a minusculas para mejorar la relevancia."""
    cleaned = _LOCATION.sub("", name.upper()).strip(" ,-")
    return (cleaned or name).lower()


def unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9, None)


class Encoder:
    """Modelo recortado, leido del disco en vez de copiado a la RAM.

    onnxruntime mapea model.data en memoria: las replicas del mismo nodo comparten una sola copia de
    los pesos. Para eso hay que desactivar el preempaquetado, que haria una copia por proceso y que
    fastembed no permite configurar.
    """

    def __init__(self, folder: Path, threads: int) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.disable_prepacking", "1")
        # El truncado a 128 tokens y el relleno vienen definidos en tokenizer.json.
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.session = ort.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def embed(self, texts: list[str], batch_size: int = 64) -> Iterator[np.ndarray]:
        for start in range(0, len(texts), batch_size):
            encoded = self.tokenizer.encode_batch(texts[start:start + batch_size])
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            hidden = self.session.run(None, {
                "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids),
            })[0]
            weights = mask[:, :, None].astype(np.float32)
            yield from (hidden * weights).sum(axis=1) / weights.sum(axis=1)


def load_model():
    cache = os.getenv("FASTEMBED_CACHE_PATH")
    threads = int(os.getenv("DUCKDB_THREADS", "2"))
    trimmed = Path(cache or ".") / TRIMMED_MODEL
    if trimmed.is_dir():
        return Encoder(trimmed, threads)
    # Sin la version recortada (por ejemplo, en desarrollo) se usa la multilingue completa.
    from fastembed import TextEmbedding

    return TextEmbedding(
        MODEL_NAME,
        cache_dir=cache,
        threads=threads,
        local_files_only=os.getenv("MODEL_OFFLINE", "0") == "1",
    )


def embed(model, texts: list[str]) -> np.ndarray:
    return unit(np.stack(list(model.embed(texts, batch_size=64)))).astype(np.float32)


def index_path(settings: Settings) -> Path:
    return settings.data_dir / "gold" / "search" / "index.npz"


def build_index(settings: Settings) -> Path:
    """Reutiliza embeddings previos y calcula solo los textos nuevos."""
    # Aqui y no arriba: el buscador importa este modulo y no usa DuckDB (unos 30 MiB por replica).
    import duckdb

    target = index_path(settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(settings.data_dir / "warehouse.duckdb"), read_only=True)
    rows = con.execute(
        """
        SELECT arg_max(p.nombre, p.year), arg_max(p.departamento, p.year), p.entidad_id,
               any_value(e.nombre), max(p.year), arg_max(p.pim, p.year)::DOUBLE,
               arg_max(p.devengado, p.year)::DOUBLE, p.codigo
        FROM mart_proyecto p JOIN mart_entidad e USING (entidad_id)
        WHERE p.nombre IS NOT NULL
        GROUP BY p.entidad_id, p.codigo
        """
    ).fetchall()
    con.close()

    docs = [clean_name(r[0]) for r in rows]
    keys = np.array([hashlib.sha256(d.encode()).hexdigest()[:20] for d in docs])
    cache: dict[str, np.ndarray] = {}
    if target.exists():
        old = np.load(target, allow_pickle=False)
        cache = dict(zip(old["keys"].tolist(), old["embeddings"], strict=True))
    missing = sorted({d for d, k in zip(docs, keys.tolist(), strict=True) if k not in cache})
    log.info("%s obras, %s textos nuevos", len(rows), len(missing))
    if missing:
        model = load_model()
        for start in range(0, len(missing), 4096):
            batch = missing[start:start + 4096]
            for doc, vector in zip(batch, embed(model, batch), strict=True):
                cache[hashlib.sha256(doc.encode()).hexdigest()[:20]] = vector
            log.info("Embeddings: %s de %s", start + len(batch), len(missing))

    columns = list(zip(*rows, strict=True))
    temp = target.with_name("index.tmp.npz")
    np.savez_compressed(
        temp,
        keys=keys,
        # Media precision: ocupa la mitad y el orden de los resultados no cambia.
        embeddings=np.stack([cache[k] for k in keys.tolist()]).astype(np.float16),
        nombre=np.array(columns[0], dtype=str),
        departamento=np.array([v or "" for v in columns[1]], dtype=str),
        entidad_id=np.array(columns[2], dtype=str),
        entidad=np.array([v or "" for v in columns[3]], dtype=str),
        ano=np.array(columns[4], dtype=np.int16),
        pim=np.array(columns[5], dtype=np.float64),
        devengado=np.array(columns[6], dtype=np.float64),
        codigo=np.array(columns[7], dtype=str),
    )
    temp.replace(target)
    return target
