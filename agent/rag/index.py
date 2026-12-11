"""Indexation du corpus dans Chroma (base vectorielle embarquée et persistante).

Fonctions principales :
- ingest_file : ajoute un document (dédoublonnage par hash, réindexation s'il a changé) ;
- ingest_corpus : ingère tout le dossier data/corpus ;
- remove_document : supprime un document par doc_id (un document du corpus retiré reste exclu
  des ingestions suivantes, sinon il réapparaîtrait au prochain déploiement) ;
- list_documents / get_document / find_document_file : consultation depuis la page admin.
Les chunks suspects (injection de prompt détectée) ne sont PAS indexés : ils sont
journalisés et signalés dans le rapport renvoyé à l'admin.
"""

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import chromadb
from sentence_transformers import SentenceTransformer

from agent.config import (
    CHROMA_COLLECTION,
    CHROMA_DIR,
    CHUNK_MAX_TOKENS,
    CORPUS_DIR,
    EMBEDDING_MODEL,
    EXCLUSIONS_PATH,
    UPLOADS_DIR,
)
from agent.rag.chunker import chunk_paragraphs
from agent.rag.extract import SUPPORTED_FORMATS, extract_document
from agent.security import detect_injection
from agent.tracing import log_event


@lru_cache(maxsize=1)
def get_embedder() -> SentenceTransformer:
    """Charge le modèle d'embeddings une seule fois (CPU)."""
    return SentenceTransformer(EMBEDDING_MODEL, device="cpu")


@lru_cache(maxsize=1)
def get_collection() -> chromadb.Collection:
    """Ouvre (ou crée) la collection Chroma, en distance cosinus."""
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    return client.get_or_create_collection(name=CHROMA_COLLECTION, metadata={"hnsw:space": "cosine"})


def count_tokens(text: str) -> int:
    """Compte les tokens avec le tokenizer du modèle e5 (le même que pour les embeddings)."""
    return len(get_embedder().tokenizer.encode(text, add_special_tokens=False))


def embed_passages(texts: list[str]) -> list[list[float]]:
    """Embeddings des chunks : préfixe « passage: » obligatoire pour e5, vecteurs normalisés."""
    vectors = get_embedder().encode([f"passage: {text}" for text in texts], normalize_embeddings=True)
    return vectors.tolist()


def file_hash(path: Path) -> str:
    """Identifiant stable d'un document : hash SHA-256 (tronqué) de son contenu."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _load_exclusions() -> set[str]:
    """doc_id retirés volontairement par l'admin."""
    if not EXCLUSIONS_PATH.exists():
        return set()
    return set(json.loads(EXCLUSIONS_PATH.read_text(encoding="utf-8")))


def _save_exclusions(doc_ids: set[str]) -> None:
    """Enregistre la liste des doc_id exclus."""
    EXCLUSIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    EXCLUSIONS_PATH.write_text(json.dumps(sorted(doc_ids)), encoding="utf-8")


def _source_files() -> dict[str, Path]:
    """Fichiers sources connus (corpus et ajouts admin), indexés par doc_id."""
    files: dict[str, Path] = {}
    for directory in (CORPUS_DIR, UPLOADS_DIR):
        if directory.is_dir():
            for path in sorted(directory.iterdir()):
                if path.is_file() and path.suffix.lower() in SUPPORTED_FORMATS:
                    files.setdefault(file_hash(path), path)
    return files


def find_document_file(doc_id: str) -> Path | None:
    """Fichier source d'un document (uniquement dans data/corpus ou data/uploads), ou None."""
    return _source_files().get(doc_id)


def _origin(path: Path | None) -> str:
    """« corpus » (fichier versionné), « ajout » (déposé via /admin) ou « inconnu »."""
    if path is None:
        return "inconnu"
    return "corpus" if path.parent == CORPUS_DIR else "ajout"


def _existing_doc_ids(where: dict[str, Any]) -> set[str]:
    """doc_id des chunks qui correspondent au filtre."""
    found = get_collection().get(where=where, include=["metadatas"])
    return {metadata["doc_id"] for metadata in found["metadatas"]}


def ingest_file(path: Path) -> dict[str, Any]:
    """Indexe un document et renvoie un rapport (statut, nombre de chunks, chunks suspects)."""
    path = Path(path)
    if path.suffix.lower() not in SUPPORTED_FORMATS:
        return {"filename": path.name, "status": "refuse", "detail": f"format {path.suffix} non supporté"}
    doc_id = file_hash(path)
    collection = get_collection()
    # Ajout explicite d'un document précédemment retiré : il n'est plus exclu
    exclusions = _load_exclusions()
    if doc_id in exclusions:
        _save_exclusions(exclusions - {doc_id})

    # Dédoublonnage : même contenu déjà indexé (quel que soit le nom) → rien à faire
    if _existing_doc_ids({"doc_id": doc_id}):
        return {"filename": path.name, "doc_id": doc_id, "status": "deja_indexe", "chunks": 0, "suspects": []}
    # Même nom mais contenu différent → on supprime l'ancienne version avant de réindexer
    old_ids = _existing_doc_ids({"filename": path.name})
    for old_id in old_ids:
        collection.delete(where={"doc_id": old_id})

    texts: list[str] = []
    metadatas: list[dict[str, Any]] = []
    suspects: list[dict[str, Any]] = []
    chunk_index = 0
    for block in extract_document(path):
        for chunk in chunk_paragraphs(block.paragraphs, count_tokens, CHUNK_MAX_TOKENS):
            metadata = {
                "doc_id": doc_id,
                "filename": path.name,
                "format": path.suffix.lower().lstrip("."),
                "page": block.page,
                "section": block.section,
                "chunk_index": chunk_index,
                "suspect": False,
            }
            chunk_index += 1
            matches = detect_injection(chunk)
            if matches:
                # Chunk suspect : non indexé, signalé dans les logs et dans le rapport
                suspects.append({"chunk_index": metadata["chunk_index"], "motifs": matches, "extrait": chunk[:200]})
                log_event("injection_suspectee", source="ingestion", filename=path.name, motifs=matches)
                continue
            texts.append(chunk)
            metadatas.append(metadata)

    if texts:
        collection.add(
            ids=[f"{doc_id}-{metadata['chunk_index']}" for metadata in metadatas],
            documents=texts,
            embeddings=embed_passages(texts),
            metadatas=metadatas,
        )
    if not texts:
        status = "rejete"  # document vide ou entièrement suspect : rien n'est indexé
    else:
        status = "reindexe" if old_ids else "indexe"
    report = {"filename": path.name, "doc_id": doc_id, "status": status, "chunks": len(texts), "suspects": suspects}
    log_event("ingestion", filename=path.name, doc_id=doc_id, status=status, chunks=len(texts), suspects=len(suspects))
    return report


def ingest_corpus(corpus_dir: Path = CORPUS_DIR) -> list[dict[str, Any]]:
    """Ingère tous les documents supportés du dossier du corpus (sauf ceux retirés via /admin)."""
    files = sorted(path for path in Path(corpus_dir).iterdir() if path.suffix.lower() in SUPPORTED_FORMATS)
    exclusions = _load_exclusions()
    reports = []
    for path in files:
        if file_hash(path) in exclusions:
            reports.append({"filename": path.name, "doc_id": file_hash(path), "status": "exclu", "chunks": 0, "suspects": []})
        else:
            reports.append(ingest_file(path))
    return reports


def remove_document(doc_id: str) -> int:
    """Supprime tous les chunks d'un document ; renvoie le nombre de chunks supprimés."""
    collection = get_collection()
    found = collection.get(where={"doc_id": doc_id}, include=[])
    if found["ids"]:
        collection.delete(ids=found["ids"])
        source = find_document_file(doc_id)
        if _origin(source) == "corpus":  # fichier versionné conservé, mais exclu des prochaines ingestions
            _save_exclusions(_load_exclusions() | {doc_id})
    log_event("suppression_document", doc_id=doc_id, chunks=len(found["ids"]))
    return len(found["ids"])


def list_documents() -> list[dict[str, Any]]:
    """Liste les documents indexés (un élément par doc_id, avec le nombre de chunks et l'origine)."""
    found = get_collection().get(include=["metadatas"])
    files = _source_files()
    documents: dict[str, dict[str, Any]] = {}
    for metadata in found["metadatas"]:
        doc_id = metadata["doc_id"]
        source = files.get(doc_id)
        entry = documents.setdefault(doc_id, {
            "doc_id": doc_id,
            "filename": metadata["filename"],
            "format": metadata["format"],
            "chunks": 0,
            "origin": _origin(source),
            "size_bytes": source.stat().st_size if source else None,
            "file_available": source is not None,
        })
        entry["chunks"] += 1
    return sorted(documents.values(), key=lambda entry: entry["filename"])


def get_document(doc_id: str) -> dict[str, Any] | None:
    """Détail d'un document : ses passages indexés, dans l'ordre, avec section et page."""
    found = get_collection().get(where={"doc_id": doc_id}, include=["documents", "metadatas"])
    if not found["ids"]:
        return None
    passages = sorted(
        (
            {"chunk_index": meta["chunk_index"], "section": meta["section"], "page": meta["page"], "text": text}
            for text, meta in zip(found["documents"], found["metadatas"], strict=True)
        ),
        key=lambda passage: passage["chunk_index"],
    )
    first = found["metadatas"][0]
    source = find_document_file(doc_id)
    return {
        "doc_id": doc_id,
        "filename": first["filename"],
        "format": first["format"],
        "origin": _origin(source),
        "file_available": source is not None,
        "passages": passages,
    }
