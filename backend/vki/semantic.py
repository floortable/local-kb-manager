import logging
import os
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from threading import Lock


MODEL_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
EMBEDDING_REVISION = f"multilingual-e5-small:{MODEL_REVISION}:1"
SOURCE_KIND = "kb_body"
SOURCE_REVISION = "1"
MIN_SIMILARITY = 0.78
MODEL_LOCK = Lock()


class Encoder:
    def __init__(self, directory):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        pad_id = self.tokenizer.token_to_id("<pad>")
        if pad_id is None:
            raise ValueError("Embedding model tokenizer has no padding token")
        self.tokenizer.enable_padding(pad_id=pad_id, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(directory / "model.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {value.name for value in self.session.get_inputs()}

    def encode(self, texts, role):
        np = self.np
        tokens = self.tokenizer.encode_batch([f"{role}: {text}" for text in texts])
        mask = np.asarray([token.attention_mask for token in tokens], dtype=np.int64)
        data = {
            "input_ids": np.asarray([token.ids for token in tokens], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.asarray([token.type_ids for token in tokens], dtype=np.int64),
        }
        hidden, = self.session.run(["last_hidden_state"], {name: data[name] for name in self.inputs})
        pooled = (hidden * mask[..., None].astype(np.float32)).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        return (pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).astype("<f4")


@lru_cache(maxsize=1)
def encoder():
    directory = os.environ.get("VKI_EMBEDDING_MODEL_DIR")
    return Encoder(Path(directory)) if directory else None


@lru_cache(maxsize=32)
def query_vector(query):
    # Keep model initialization and inference bounded across web request threads.
    with MODEL_LOCK:
        return encoder().encode([query], "query")[0]


def similarity_function(query):
    if not os.environ.get("VKI_EMBEDDING_MODEL_DIR"):
        return None
    try:
        vector = query_vector(query)
    except Exception:
        # Native inference and tokenizer errors do not share an exception type.
        logging.warning("Local embedding inference unavailable.")
        return None
    np = encoder().np
    return lambda blob: float(np.dot(vector, np.frombuffer(blob, dtype="<f4")))


def body_passages(title, sections):
    for heading, body in sections or [(None, "")]:
        text = " ".join(body.split())
        offset = 0
        while True:
            end = min(offset + 640, len(text))
            if end < len(text):
                boundary = text.rfind(" ", offset + 480, end)
                if boundary > offset:
                    end = boundary
            excerpt = text[offset:end].strip() or title
            context = "\n".join(part for part in (title[:180], (heading or "")[:100], excerpt) if part)
            yield context, excerpt
            if end == len(text):
                break
            offset = end - 100


def index_pending(db, model, limit=16):
    pending = db.execute("""
        SELECT v.id, v.title, v.body_text
        FROM articles a JOIN article_versions v ON v.id=a.current_version_id
        WHERE NOT EXISTS (
            SELECT 1 FROM search_documents d WHERE d.version_id=v.id AND d.source_kind=?
              AND d.source_revision=? AND d.embedding_revision=?
        )
        ORDER BY v.id LIMIT ?
    """, (SOURCE_KIND, SOURCE_REVISION, EMBEDDING_REVISION, limit)).fetchall()
    for version, title, body in pending:
        sections = db.execute("""
            SELECT heading, text FROM article_sections WHERE version_id=? ORDER BY position
        """, (version,)).fetchall()
        passages = list(body_passages(title, sections or [(None, body)]))
        vectors = []
        for start in range(0, len(passages), 8):
            texts = [text for text, _ in passages[start:start + 8]]
            vectors.extend(model.encode(texts, "passage"))
        with db:
            document = db.execute("""
                INSERT INTO search_documents(version_id, source_kind, source_revision, embedding_revision)
                VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING id
            """, (version, SOURCE_KIND, SOURCE_REVISION, EMBEDDING_REVISION)).fetchone()
            if document:
                db.executemany("INSERT INTO search_passages VALUES (?, ?, ?, ?)", (
                    (document[0], position, excerpt, vector.tobytes())
                    for position, ((_, excerpt), vector) in enumerate(zip(passages, vectors))
                ))
    return len(pending)


def watch_index(db):
    model = encoder()
    if model is None:
        raise RuntimeError("VKI_EMBEDDING_MODEL_DIR is required")
    while True:
        try:
            indexed = index_pending(db, model)
            if indexed:
                logging.info("Processed %d KB versions for semantic search.", indexed)
                continue
        except sqlite3.OperationalError:
            logging.warning("Search indexing deferred. Retrying shortly.")
        time.sleep(15)
