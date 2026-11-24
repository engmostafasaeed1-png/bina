# Arabic font for the notices eval

`build_pdfs.py` renders the Arabic synthetic letter with this font, using HarfBuzz text shaping
(`uharfbuzz`, in the `evals` dependency group).

The font is in git: `IBMPlexSansArabic-Regular.ttf` (IBM Plex Sans Arabic, Regular, TrueType),
from the IBM Plex project (github.com/IBM/plex), licensed under the SIL Open Font License 1.1,
with the licence text next to it as `OFL.txt`. It is the default font, so the Arabic case runs
everywhere, CI included, with no font to install.

Another Arabic TrueType font can be used instead with `--font PATH` or the `BINA_EVAL_FONT`
environment variable. If the chosen font file is missing, the English cases still run, the
Arabic letter case is skipped with a message, and tests that need the Arabic PDF are skipped,
not failed.

Shaping also needs `uharfbuzz`, from the `evals` dependency group (`uv sync --group evals`).
