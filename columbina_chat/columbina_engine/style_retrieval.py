from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

import numpy as np

from columbina_engine.config import PACKAGE_ROOT


DEFAULT_CORPUS_DIR = PACKAGE_ROOT / "data" / "canon" / "qwen25_v2_sft"
DEFAULT_INDEX_DIR = PACKAGE_ROOT / "data" / "canon" / "style_index"
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_MODEL_CACHE = Path(r"C:\Models\fastembed")

NAMED_LORE = re.compile(
    r"\b(?:arlecchino|damselette|dottore|fatui|frostmoon|harbinger|hiisi|kuuhenki|"
    r"kuutar|kuuvahki|lauma|moonchanter|nod-krai|paimon|sandrone|snezhnaya|"
    r"traveler|tsaritsa)\b",
    re.IGNORECASE,
)
SPEAKER_PREFIX = re.compile(r"(?:^|\n)[A-Z][A-Za-z '-]{1,24}:")


class CanonicalStyleStore:
    """Small local semantic retriever over verbatim Columbina dialogue pairs."""

    def __init__(
        self,
        corpus_dir: str | Path = DEFAULT_CORPUS_DIR,
        index_dir: str | Path = DEFAULT_INDEX_DIR,
        *,
        model_name: str = DEFAULT_MODEL,
        model_cache: str | Path = DEFAULT_MODEL_CACHE,
        minimum_score: float = 0.48,
    ):
        self.corpus_dir = Path(corpus_dir)
        self.index_dir = Path(index_dir)
        self.model_name = str(model_name)
        self.model_cache = Path(model_cache)
        self.minimum_score = float(minimum_score)
        self._lock = threading.RLock()
        self._model = None
        self._records: list[dict] = []
        self._embeddings: np.ndarray | None = None
        self.last_seconds = 0.0

    def available(self) -> bool:
        return any((self.corpus_dir / name).is_file() for name in ("train.jsonl", "validation.jsonl"))

    def prepare(self) -> None:
        with self._lock:
            if self._embeddings is not None:
                return
            records = _load_records(self.corpus_dir)
            if not records:
                raise RuntimeError(f"No clean canonical style records were found in {self.corpus_dir}.")
            signature = _corpus_signature(self.corpus_dir, records, self.model_name)
            metadata_path = self.index_dir / "metadata.json"
            embeddings_path = self.index_dir / "embeddings.npy"
            if metadata_path.is_file() and embeddings_path.is_file():
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if metadata.get("signature") == signature:
                    embeddings = np.load(embeddings_path, allow_pickle=False)
                    if embeddings.shape == (len(records), 384):
                        self._records = records
                        self._embeddings = _normalize_rows(embeddings.astype(np.float32, copy=False))
                        return

            model = self._embedding_model()
            embeddings = np.asarray(
                list(model.passage_embed([record["user"] for record in records])),
                dtype=np.float32,
            )
            embeddings = _normalize_rows(embeddings)
            self.index_dir.mkdir(parents=True, exist_ok=True)
            np.save(embeddings_path, embeddings, allow_pickle=False)
            metadata_path.write_text(
                json.dumps(
                    {
                        "signature": signature,
                        "model": self.model_name,
                        "record_count": len(records),
                        "dimensions": int(embeddings.shape[1]),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            self._records = records
            self._embeddings = embeddings

    def search(self, query: str, *, limit: int = 2) -> list[dict]:
        import time

        started = time.perf_counter()
        if not str(query or "").strip() or limit <= 0:
            return []
        self.prepare()
        with self._lock:
            query_vector = np.asarray(
                next(iter(self._embedding_model().query_embed([query]))),
                dtype=np.float32,
            )
            norm = float(np.linalg.norm(query_vector))
            if norm <= 0:
                return []
            scores = self._embeddings @ (query_vector / norm)
            query_has_lore = bool(NAMED_LORE.search(query))
            selected: list[dict] = []
            for index in np.argsort(scores)[::-1]:
                score = float(scores[index])
                if score < self.minimum_score:
                    break
                record = self._records[int(index)]
                if not query_has_lore and record["has_named_lore"]:
                    continue
                if _normalized(record["user"]) == _normalized(query):
                    continue
                selected.append({**record, "score": round(score, 4)})
                if len(selected) >= limit:
                    break
            self.last_seconds = time.perf_counter() - started
            return selected

    def _embedding_model(self):
        if self._model is not None:
            return self._model
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise RuntimeError(
                'Canonical semantic style retrieval requires: pip install -e ".[voice]"'
            ) from exc
        self.model_cache.mkdir(parents=True, exist_ok=True)
        self._model = TextEmbedding(self.model_name, cache_dir=str(self.model_cache), threads=2)
        return self._model


def format_style_examples(examples: list[dict]) -> str:
    if not examples:
        return ""
    lines = [
        "Canonical speech references selected for conversational resemblance. "
        "They demonstrate cadence only, not current facts, setting, or shared events. "
        "Do not quote or continue them.",
    ]
    for example in examples:
        lines.append(f"Reference user: {example['user']}")
        lines.append(f"Reference Columbina: {example['assistant']}")
    return "\n".join(lines)


def _load_records(corpus_dir: Path) -> list[dict]:
    records: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for split in ("train", "validation"):
        path = corpus_dir / f"{split}.jsonl"
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            user = _message(row, "user")
            assistant = _message(row, "assistant")
            if not _eligible_pair(user, assistant):
                continue
            key = (_normalized(user), _normalized(assistant))
            if key in seen:
                continue
            seen.add(key)
            records.append(
                {
                    "id": str(row.get("id") or f"style-{len(records) + 1}"),
                    "user": user,
                    "assistant": assistant,
                    "has_named_lore": bool(NAMED_LORE.search(f"{user} {assistant}")),
                    "source": str(row.get("source_url") or ""),
                }
            )
    return records


def _eligible_pair(user: str, assistant: str) -> bool:
    if not user or not assistant or "\n" in user or "\n" in assistant:
        return False
    if SPEAKER_PREFIX.search(user) or SPEAKER_PREFIX.search(assistant):
        return False
    user_words = len(user.split())
    assistant_words = len(assistant.split())
    return 3 <= user_words <= 36 and 4 <= assistant_words <= 36


def _message(row: dict, role: str) -> str:
    for message in row.get("messages") or []:
        if message.get("role") == role:
            return re.sub(r"\s+", " ", str(message.get("content") or "")).strip()
    return ""


def _corpus_signature(corpus_dir: Path, records: list[dict], model_name: str) -> str:
    digest = hashlib.sha256(model_name.encode("utf-8"))
    for split in ("train.jsonl", "validation.jsonl"):
        path = corpus_dir / split
        if path.is_file():
            stat = path.stat()
            digest.update(f"{split}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8"))
    digest.update(str(len(records)).encode("ascii"))
    return digest.hexdigest()


def _normalize_rows(values: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return values / norms


def _normalized(value: str) -> str:
    return re.sub(r"\W+", " ", str(value or "").casefold()).strip()
