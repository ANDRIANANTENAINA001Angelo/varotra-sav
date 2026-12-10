"""Indexation du corpus dans Chroma (base vectorielle embarquée et persistante).

Fonctions principales :
- ingest_file : ajoute un document (dédoublonnage par hash, réindexation s'il a changé) ;
- ingest_corpus : ingère tout le dossier data/corpus ;
- remove_document : supprime un document par doc_id ;
- list_documents : liste les documents indexés.
Les chunks suspects (injection de prompt détectée) ne sont PAS indexés : ils sont
journalisés et signalés dans le rapport renvoyé à l'admin.
"""

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any

import chromadb
from sentence_transformers import SentenceTransformer

from agent.config import CHROMA_COLLECTION, CHROMA_DIR, CHUNK_MAX_TOKENS, CORPUS_DIR, EMBEDDING_MODEL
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
    """Ingère tous les documents supportés du dossier du corpus."""
    files = sorted(path for path in Path(corpus_dir).iterdir() if path.suffix.lower() in SUPPORTED_FORMATS)
    return [ingest_file(path) for path in files]


def remove_document(doc_id: str) -> int:
    """Supprime tous les chunks d'un document ; renvoie le nombre de chunks supprimés."""
    collection = get_collection()
    found = collection.get(where={"doc_id": doc_id}, include=[])
    if found["ids"]:
        collection.delete(ids=found["ids"])
    log_event("suppression_document", doc_id=doc_id, chunks=len(found["ids"]))
    return len(found["ids"])


def list_documents() -> list[dict[str, Any]]:
    """Liste les documents indexés (un élément par doc_id, avec le nombre de chunks)."""
    found = get_collection().get(include=["metadatas"])
    documents: dict[str, dict[str, Any]] = {}
    for metadata in found["metadatas"]:
        entry = documents.setdefault(
            metadata["doc_id"],
            {"doc_id": metadata["doc_id"], "filename": metadata["filename"], "format": metadata["format"], "chunks": 0},
        )
        entry["chunks"] += 1
    return sorted(documents.values(), key=lambda entry: entry["filename"])
