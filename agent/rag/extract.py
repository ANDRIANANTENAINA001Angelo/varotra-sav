"""Extraction du texte des documents du corpus (.md, .txt, .pdf).

Chaque document est découpé en « blocs » : une suite de paragraphes qui partagent
la même section (titre) et la même page. Le chunker travaille ensuite bloc par bloc,
ce qui garantit qu'un chunk ne mélange jamais deux sections.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

SUPPORTED_FORMATS: tuple[str, ...] = (".md", ".txt", ".pdf")


@dataclass
class Block:
    """Paragraphes consécutifs d'une même section et d'une même page."""

    paragraphs: list[str] = field(default_factory=list)
    section: str = ""
    page: int = 0  # 0 = pas de notion de page (md, txt)


def _is_txt_title(line: str) -> bool:
    """Un titre de fichier .txt est une ligne courte écrite entièrement en majuscules."""
    letters = [char for char in line if char.isalpha()]
    return 3 <= len(line) <= 80 and bool(letters) and all(char.isupper() for char in letters)


def _split_text(text: str, is_markdown: bool) -> list[Block]:
    """Découpe un texte brut en blocs par titre ; les paragraphes sont séparés par des lignes vides."""
    blocks: list[Block] = [Block()]
    paragraph_lines: list[str] = []

    def flush_paragraph() -> None:
        if paragraph_lines:
            blocks[-1].paragraphs.append("\n".join(paragraph_lines))
            paragraph_lines.clear()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        is_title = line.startswith("#") if is_markdown else _is_txt_title(line)
        if is_title:
            flush_paragraph()
            title = line.lstrip("#").strip()
            blocks.append(Block(section=title))
            blocks[-1].paragraphs.append(title)  # le titre reste dans le texte : il donne du contexte
        elif not line:
            flush_paragraph()
        else:
            paragraph_lines.append(line)
    flush_paragraph()
    return [block for block in blocks if block.paragraphs]


def _pdf_page_to_paragraphs(text: str) -> list[str]:
    """Reconstruit des paragraphes à partir du texte d'une page PDF (lignes coupées par la mise en page).

    Heuristique simple : une ligne qui se termine par une ponctuation forte ( . : ; ) termine
    un paragraphe ; une ligne courte sans ponctuation finale, suivie d'une ligne qui commence
    par une majuscule, est un titre ; une ligne qui commence par une puce démarre un nouvel élément.
    """
    lines = [re.sub(r"\s+", " ", raw_line).strip() for raw_line in text.splitlines()]
    lines = [line for line in lines if line]
    paragraphs: list[str] = []
    current: list[str] = []
    for position, line in enumerate(lines):
        next_line = lines[position + 1] if position + 1 < len(lines) else ""
        starts_item = line.startswith(("•", "- "))
        next_starts_new = not next_line or next_line[0].isupper() or next_line.startswith(("•", "- "))
        looks_like_title = (
            len(line) < 70 and not line.endswith((".", ":", ";", ",")) and not current and next_starts_new
        )
        if starts_item and current:
            paragraphs.append(" ".join(current))
            current = []
        current.append(line)
        if line.endswith((".", ":", ";")) or looks_like_title:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def _is_pdf_title(paragraph: str) -> bool:
    """Titre reconstruit : paragraphe court, sans ponctuation finale et qui n'est pas une puce."""
    return len(paragraph) < 70 and not paragraph.endswith((".", ":", ";", ",")) and not paragraph.startswith(("•", "-"))


def extract_document(path: Path) -> list[Block]:
    """Extrait les blocs d'un document selon son format."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_FORMATS:
        raise ValueError(f"Format non supporté : {suffix} (formats acceptés : {', '.join(SUPPORTED_FORMATS)})")
    if suffix == ".pdf":
        reader = PdfReader(path)
        blocks: list[Block] = []
        section = ""
        for page_number, page in enumerate(reader.pages, start=1):
            blocks.append(Block(section=section, page=page_number))
            for paragraph in _pdf_page_to_paragraphs(page.extract_text() or ""):
                if _is_pdf_title(paragraph):
                    # Un titre ouvre un nouveau bloc : un chunk ne mélange pas deux sections
                    section = paragraph
                    blocks.append(Block(section=section, page=page_number))
                blocks[-1].paragraphs.append(paragraph)
        return [block for block in blocks if block.paragraphs]
    text = path.read_text(encoding="utf-8", errors="replace")
    return _split_text(text, is_markdown=(suffix == ".md"))
