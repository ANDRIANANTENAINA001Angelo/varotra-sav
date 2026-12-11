"""Tests de la consultation et de la suppression des documents (index Chroma temporaire, sans réseau)."""

from pathlib import Path

import pytest

from agent.rag import index


@pytest.fixture()
def temp_index(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    """Corpus, ajouts et index Chroma dans un dossier temporaire."""
    corpus, uploads, chroma = tmp_path / "corpus", tmp_path / "uploads", tmp_path / "chroma"
    corpus.mkdir()
    uploads.mkdir()
    monkeypatch.setattr(index, "CORPUS_DIR", corpus)
    monkeypatch.setattr(index, "UPLOADS_DIR", uploads)
    monkeypatch.setattr(index, "CHROMA_DIR", chroma)
    monkeypatch.setattr(index, "EXCLUSIONS_PATH", chroma / "exclusions.json")
    monkeypatch.setattr(index, "CHROMA_COLLECTION", "test_documents")
    monkeypatch.setattr("agent.tracing.LOGS_DIR", tmp_path / "logs")
    index.get_collection.cache_clear()
    (corpus / "retours.md").write_text("# Délai de retour\n\nVous avez 30 jours pour retourner un article.\n", encoding="utf-8")
    (uploads / "garantie.txt").write_text("GARANTIE\nLes mixeurs sont garantis deux ans.\n", encoding="utf-8")
    yield corpus, uploads
    index.get_collection.cache_clear()


def test_document_details_and_origin(temp_index: tuple[Path, Path]) -> None:
    corpus, uploads = temp_index
    index.ingest_corpus(corpus)
    index.ingest_file(uploads / "garantie.txt")
    documents = {doc["filename"]: doc for doc in index.list_documents()}
    assert documents["retours.md"]["origin"] == "corpus"
    assert documents["garantie.txt"]["origin"] == "ajout"
    detail = index.get_document(documents["retours.md"]["doc_id"])
    assert detail is not None and "30 jours" in detail["passages"][0]["text"]
    assert detail["passages"][0]["section"] == "Délai de retour"
    assert index.find_document_file(documents["garantie.txt"]["doc_id"]) == uploads / "garantie.txt"
    assert index.get_document("0" * 16) is None


def test_removed_corpus_document_stays_excluded(temp_index: tuple[Path, Path]) -> None:
    corpus, _ = temp_index
    doc_id = index.ingest_corpus(corpus)[0]["doc_id"]
    assert index.remove_document(doc_id) > 0
    assert (corpus / "retours.md").exists()  # fichier versionné conservé
    assert index.ingest_corpus(corpus)[0]["status"] == "exclu"  # pas de retour au prochain déploiement
    assert index.ingest_file(corpus / "retours.md")["status"] == "indexe"  # ajout explicite : réintégré
    assert index.ingest_corpus(corpus)[0]["status"] == "deja_indexe"
