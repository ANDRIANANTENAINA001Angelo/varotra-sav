"""Tests unitaires du chunker et de l'extraction (sans modèle : on compte les mots)."""

from pathlib import Path

from agent.rag.chunker import chunk_paragraphs, split_sentences
from agent.rag.extract import _pdf_page_to_paragraphs, extract_document


def count_words(text: str) -> int:
    """Compteur de « tokens » simplifié pour les tests."""
    return len(text.split())


def test_split_sentences() -> None:
    assert split_sentences("Première phrase. Deuxième phrase ! Troisième ?") == [
        "Première phrase.",
        "Deuxième phrase !",
        "Troisième ?",
    ]


def test_small_paragraphs_are_grouped() -> None:
    chunks = chunk_paragraphs(["un deux trois.", "quatre cinq."], count_words, max_tokens=10)
    assert chunks == ["un deux trois.\n\nquatre cinq."]


def test_limit_is_respected_and_new_chunk_opened() -> None:
    paragraphs = ["A " * 6 + "fin.", "B " * 6 + "fin.", "C " * 6 + "fin."]
    chunks = chunk_paragraphs(paragraphs, count_words, max_tokens=10)
    assert len(chunks) == 3
    assert all(count_words(chunk) <= 10 for chunk in chunks)


def test_long_paragraph_is_split_by_sentences_without_cutting() -> None:
    sentences = [f"Phrase numéro {index} avec quelques mots." for index in range(10)]
    chunks = chunk_paragraphs([" ".join(sentences)], count_words, max_tokens=20)
    assert len(chunks) > 1
    for chunk in chunks:
        assert count_words(chunk) <= 20
        # Chaque chunk ne contient que des phrases complètes
        for sentence in split_sentences(chunk.replace("\n\n", " ")):
            assert sentence in sentences


def test_overlap_of_one_sentence() -> None:
    sentences = [f"Phrase {index} ici." for index in range(8)]
    chunks = chunk_paragraphs([" ".join(sentences)], count_words, max_tokens=9)
    # La dernière phrase d'un chunk est reprise au début du suivant
    last_of_first = split_sentences(chunks[0])[-1]
    assert chunks[1].startswith(last_of_first)


def test_too_long_single_sentence_is_kept_whole() -> None:
    sentence = "mot " * 30 + "fin."
    assert chunk_paragraphs([sentence], count_words, max_tokens=10) == [sentence]


def test_markdown_sections(tmp_path: Path) -> None:
    document = tmp_path / "doc.md"
    document.write_text("# Titre\n\nIntro.\n\n## Délais\n\nTrente jours.\n", encoding="utf-8")
    blocks = extract_document(document)
    assert [block.section for block in blocks] == ["Titre", "Délais"]
    assert blocks[1].paragraphs == ["Délais", "Trente jours."]


def test_pdf_lines_are_rebuilt_into_paragraphs() -> None:
    text = "Barème\nLe pourcentage dépend du motif et\ndu délai.\n• Premier cas.\n• Second cas."
    assert _pdf_page_to_paragraphs(text) == [
        "Barème",
        "Le pourcentage dépend du motif et du délai.",
        "• Premier cas.",
        "• Second cas.",
    ]


def test_pdf_is_split_by_section() -> None:
    corpus_pdf = Path(__file__).parent.parent / "data" / "corpus" / "livraison_internationale.pdf"
    sections = [block.section for block in extract_document(corpus_pdf)]
    assert "Procédure en cas de colis perdu" in sections
    assert "Statuts de suivi" in sections
