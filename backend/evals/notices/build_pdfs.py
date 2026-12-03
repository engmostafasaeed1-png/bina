"""Render the synthetic cases' ``build:`` text to PDF with fpdf2.

English pages use fpdf2's core Helvetica font (Latin-1 text only). Arabic pages use an
Arabic TrueType font with HarfBuzz text shaping, right to left (``uharfbuzz``, in the
``evals`` dependency group: ``uv sync --group evals``). The font comes from ``--font``, else
``BINA_EVAL_FONT``, else ``evals/notices/fonts/IBMPlexSansArabic-Regular.ttf``. Without the
font or uharfbuzz an Arabic document cannot be built and its case is skipped.

Write the built PDFs out to look at them:

    uv run python -m evals.notices.build_pdfs --out evals/notices/out [--font PATH]

Write the demo company's contract PDFs (committed under ``app/demo/data``):

    uv run python -m evals.notices.build_pdfs --demo --out app/demo/data
"""

import argparse
import importlib.util
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from fpdf import FPDF

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
DEFAULT_FONT = FONTS_DIR / "IBMPlexSansArabic-Regular.ttf"
FONT_ENV = "BINA_EVAL_FONT"
# Fixed so a rebuild gives the same bytes.
_CREATED = datetime(2026, 11, 24, tzinfo=UTC)


class ArabicUnavailableError(Exception):
    """An Arabic document cannot be built here; its case is skipped."""


class FontMissingError(ArabicUnavailableError):
    """An Arabic document needs the Arabic font, which is not there."""


class ShapingMissingError(ArabicUnavailableError):
    """Arabic text shaping needs uharfbuzz (the ``evals`` dependency group)."""


def resolve_font(font: Path | None) -> Path:
    """``--font`` if given, else ``BINA_EVAL_FONT``, else the bundled default path."""
    if font is not None:
        return font
    env = os.environ.get(FONT_ENV, "").strip()
    return Path(env) if env else DEFAULT_FONT


def render_pdf(pages: list[str], language: str, font: Path | None) -> bytes:
    """One PDF page per string; paragraphs are separated by blank lines."""
    pdf = FPDF(format="A4")
    pdf.set_creation_date(_CREATED)
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, margin=20)
    align = "L"
    if language == "ar":
        if font is None or not font.is_file():
            raise FontMissingError(
                f"Arabic font not found at {font}; add it, or pass --font or set {FONT_ENV}"
            )
        if importlib.util.find_spec("uharfbuzz") is None:
            raise ShapingMissingError(
                "Arabic text shaping needs uharfbuzz; install it with: uv sync --group evals"
            )
        pdf.add_font("arabic", fname=str(font))
        pdf.set_font("arabic", size=13)
        pdf.set_text_shaping(use_shaping_engine=True, direction="rtl")
        align = "R"
    else:
        pdf.set_font("Helvetica", size=11)
    for page in pages:
        pdf.add_page()
        for paragraph in page.strip().split("\n\n"):
            text = " ".join(line.strip() for line in paragraph.splitlines())
            if language != "ar":
                try:
                    text.encode("latin-1")
                except UnicodeEncodeError as exc:
                    raise ValueError(
                        "English build text must be Latin-1 (core PDF font); "
                        f"found {text[exc.start : exc.end]!r}"
                    ) from exc
            pdf.multi_cell(0, 6, text, align=align, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(3)
    return bytes(pdf.output())


def _renamed(page: str, renames: tuple[tuple[str, str], ...]) -> str:
    """The page with each paragraph on one line and the case's names replaced by the demo's."""
    text = "\n\n".join(" ".join(p.split()) for p in page.strip().split("\n\n"))
    for old, new in renames:
        text = text.replace(old, new)
    return text


def missing_renames(texts: list[str], renames: tuple[tuple[str, str], ...]) -> list[str]:
    """The names in ``renames`` that none of ``texts`` contains (a rename that matched nothing)."""
    return [old for old, _ in renames if not any(old in t for t in texts)]


def demo_contract_pdfs(cases_dir: Path) -> dict[str, bytes]:
    """The demo company's contract PDFs (``app.demo.pack.CONTRACT_DOCUMENTS``) by file name:
    each project's notices eval contract case with the demo's names (English, core font)."""
    from app.demo.pack import CONTRACT_DOCUMENTS, CONTRACT_RENAMES, CONTRACT_SOURCES
    from evals.notices.run import load_cases

    contracts = {c.id: c for c in load_cases(cases_dir).contracts}
    out: dict[str, bytes] = {}
    texts: dict[str, list[str]] = {project: [] for project in CONTRACT_DOCUMENTS}
    for project, documents in CONTRACT_DOCUMENTS.items():
        case = contracts[CONTRACT_SOURCES[project]]
        for demo in documents:
            source = next(d for d in case.documents if d.role == demo.role)
            assert source.pages is not None
            pages = [_renamed(p, CONTRACT_RENAMES[project]) for p in source.pages]
            out[demo.filename] = render_pdf(pages, "en", None)
            texts[project] += [_renamed(p, ()) for p in source.pages]
        missing = missing_renames(texts[project], CONTRACT_RENAMES[project])
        if missing:
            raise ValueError(f"{project} contract renames matched nothing: {missing}")
    return out


def main(argv: list[str] | None = None) -> int:
    from evals.notices.run import DEFAULT_CASES_DIR, CaseError, built_documents

    parser = argparse.ArgumentParser(prog="evals.notices.build_pdfs")
    parser.add_argument("--out", type=Path, required=True, help="folder to write the PDFs to")
    parser.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR)
    parser.add_argument("--font", type=Path, default=None, help=f"Arabic font (or {FONT_ENV})")
    parser.add_argument(
        "--demo", action="store_true", help="write the demo company's contract PDFs instead"
    )
    args = parser.parse_args(argv)
    if args.demo:
        args.out.mkdir(parents=True, exist_ok=True)
        for filename, data in demo_contract_pdfs(args.cases_dir).items():
            (args.out / filename).write_bytes(data)
            print(f"wrote {args.out / filename}")
        return 0
    font = resolve_font(args.font)
    try:
        documents = built_documents(args.cases_dir)
    except CaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    for name, pages, language in documents:
        try:
            data = render_pdf(pages, language, font)
        except ArabicUnavailableError as exc:
            print(f"skipped {name}: {exc}")
            continue
        (args.out / f"{name}.pdf").write_bytes(data)
        print(f"wrote {args.out / name}.pdf")
    return 0


if __name__ == "__main__":
    sys.exit(main())
