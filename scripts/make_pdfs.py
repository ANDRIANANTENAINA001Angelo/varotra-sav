"""Génère les PDF du corpus à partir de sources Markdown (scripts/pdf_sources/*.md).

Usage : poetry run python -m scripts.make_pdfs
Les PDF générés sont commités : ils font partie du corpus livré.
"""

from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF

from agent.config import CORPUS_DIR

SOURCES_DIR: Path = Path(__file__).parent / "pdf_sources"
# Police Unicode (accents, apostrophes typographiques) si elle est disponible sur la machine
UNICODE_FONT: Path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")


def markdown_to_pdf(source: Path, target: Path) -> None:
    """Convertit un Markdown très simple (titres #, listes -, paragraphes) en PDF."""
    pdf = FPDF()
    # Date fixe : régénérer un PDF identique donne les mêmes octets (même hash → pas de réindexation)
    pdf.set_creation_date(datetime(2026, 1, 1, tzinfo=timezone.utc))
    pdf.set_auto_page_break(auto=True, margin=15)
    if UNICODE_FONT.exists():
        pdf.add_font("corpus", "", str(UNICODE_FONT))
        family = "corpus"
    else:
        family = "helvetica"
    pdf.add_page()
    for line in source.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if family == "helvetica":
            text = text.encode("latin-1", "replace").decode("latin-1")
        if not text:
            pdf.ln(3)
        elif text.startswith("# "):
            pdf.set_font(family, size=16)
            pdf.multi_cell(0, 9, text[2:], align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif text.startswith("## "):
            pdf.set_font(family, size=13)
            pdf.multi_cell(0, 8, text[3:], align="L", new_x="LMARGIN", new_y="NEXT")
        elif text.startswith("- "):
            pdf.set_font(family, size=11)
            pdf.multi_cell(0, 6, "• " + text[2:] if family == "corpus" else "- " + text[2:], align="L", new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font(family, size=11)
            pdf.multi_cell(0, 6, text, align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(target))


def main() -> None:
    """Génère un PDF par fichier source."""
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    for source in sorted(SOURCES_DIR.glob("*.md")):
        target = CORPUS_DIR / f"{source.stem}.pdf"
        markdown_to_pdf(source, target)
        print(f"PDF généré : {target.relative_to(CORPUS_DIR.parent.parent)}")


if __name__ == "__main__":
    main()
