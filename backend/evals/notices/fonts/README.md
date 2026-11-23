# Arabic font for the notices eval

`build_pdfs.py` renders the Arabic synthetic letter with this font, using HarfBuzz text shaping
(`uharfbuzz`, in the `evals` dependency group).

Expected file: `IBMPlexSansArabic-Regular.ttf` (IBM Plex Sans Arabic, Regular, TrueType).
Source: the IBM Plex project (github.com/IBM/plex), licensed under the SIL Open Font License
1.1. Add the OFL licence text next to it as `OFL.txt` when the file is added.

**The font file is not in git yet; it is to be added.** Until then:

- English cases build with fpdf2's core fonts and run as normal.
- The Arabic letter case is skipped with a message saying the font is missing.
- Tests that need the Arabic PDF are skipped, not failed.

Another Arabic TrueType font can be used instead with `--font PATH` or the `BINA_EVAL_FONT`
environment variable (CI installs Noto Naskh Arabic from `fonts-noto-core` this way).
Shaping also needs `uharfbuzz`, from the `evals` dependency group (`uv sync --group evals`).
