"""Backend side of the notices and PMO e2e tests (frontend/e2e/notices.spec.ts, pmo.spec.ts).
Test harness only.

    uv run python ../frontend/e2e/notices_harness.py pdfs     # from backend/
    uv run python ../frontend/e2e/notices_harness.py worker   # from backend/

``pdfs`` renders the synthetic FIDIC 2017 contract (Particular and General Conditions) and one
synthetic letter from ``backend/evals/notices/cases`` into ``frontend/e2e/.notices/`` (git
ignored), with ``script.json``: the strings the scripted reading returns, which the spec
checks never reach a reminder email.

``worker`` runs the product worker (``app.worker.main``) with ``BINA_AI_BACKEND=fake``, but with
the fake backend scripted for that synthetic set, as the notices eval's oracle is:

- every register reading returns the synthetic contract's expected duties, citing page 1 of
  the first document sent, with their triggers, and 20.2.1 leading to 20.2.4;
- reading a letter whose title starts with the scripted letter's reference returns its one
  triggering event (20.2.1, 1 September 2026); any other letter holds no event;
- the PMO link match (``pmo_link_match``) returns the synthetic set's one AI pair, activity
  A010 with cost element EL-EARTH (``pmo_fixtures.AI_PAIR``), whenever both are sent;
- everything else (drafting, Q&A) is the plain fake backend.

Nothing here changes the product: the worker, its handlers and the record mapping are the
product's own.
"""

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from pmo_fixtures import AI_PAIR  # noqa: E402

from app.ai.fake_backend import FakeBackend  # noqa: E402
from app.ai.types import (  # noqa: E402
    Citation,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchedPair,
    MatchRequest,
    MatchResult,
)
from app.notices import letters, register  # noqa: E402
from app.pmo.prompts import LINK_MATCH_TASK  # noqa: E402

if TYPE_CHECKING:
    from evals.notices.run import ContractCase, LetterCase

OUT = Path(__file__).resolve().parent / ".notices"
CASES = BACKEND / "evals" / "notices" / "cases"
CONTRACT_CASE = "synthetic-fidic2017"
LETTER_CASE = "en-instruction-change"
LETTER_REF = "ENG-0412"
# What the scripted reading says happened. Letter text: it must never reach an email.
WHAT = "Engineer's instruction ENG-0412 to replace the Block B pad footings with a raft foundation"
EVENT_DATE = "2026-09-01"
FOLLOW_ON = {"20.2.1": "20.2.4"}


def _case_set() -> "tuple[ContractCase, LetterCase]":
    from evals.notices.run import load_cases

    cases = load_cases(CASES)
    contract = next(c for c in cases.contracts if c.id == CONTRACT_CASE)
    letter = next(c for c in cases.letters if c.id == LETTER_CASE)
    return contract, letter


def _done(records: list[ExtractedRecord]) -> ExtractResult:
    return ExtractResult("done", records, 0, "fake-e2e", 0, 0)


class ScriptedBackend(FakeBackend):
    """The fake backend, scripted for the synthetic contract and letter."""

    def __init__(self) -> None:
        super().__init__()
        self.contract, _ = _case_set()

    def _register(self, req: ExtractRequest) -> ExtractResult:
        first = req.documents[0]
        cite = Citation(first.document_id, first.title, 1, 1, "Synthetic contract, page 1.")
        records = []
        for expected in self.contract.duties:
            d = expected.duty
            fields = {
                "clause_ref": d.clause_ref,
                "title": expected.title,
                "kind": d.kind,
                "trigger": expected.trigger or "",
                "period_value": "" if d.period_value is None else str(d.period_value),
                "period_unit": d.period_unit or "",
                "month_calendar": d.month_calendar or "",
                "follow_on": FOLLOW_ON.get(d.clause_ref, ""),
                "standard_only": "no",
            }
            records.append(ExtractedRecord(fields=fields, citations=[cite]))
        return _done(records)

    @staticmethod
    def _letter(req: ExtractRequest) -> ExtractResult:
        doc = req.documents[0]
        if not doc.title.startswith(LETTER_REF):
            return _done([])
        fields = {
            "kind": "trigger",
            "duty_clause_ref": "20.2.1",
            "what": WHAT,
            "event_date": EVENT_DATE,
            "event_date_text": "",
            "confidence": "high",
        }
        cite = Citation(doc.document_id, doc.title, 1, 1, "Synthetic letter, page 1.")
        return _done([ExtractedRecord(fields=fields, citations=[cite])])

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        if req.task == register.TASK:
            self.extract_requests.append(req)
            return self._register(req)
        if req.task == letters.TASK:
            self.extract_requests.append(req)
            return self._letter(req)
        return await super().extract(req)

    async def match(self, req: MatchRequest) -> MatchResult:
        if req.task != LINK_MATCH_TASK:
            return await super().match(req)
        self.match_requests.append(req)
        activity, element = AI_PAIR
        left = next((i for i in req.left if i.key == activity), None)
        # the model sees a cost element as "code — name" (app.pmo.links.element_text)
        right = next(
            (i for i in req.right if i.text == element or i.text.startswith(f"{element} — ")),
            None,
        )
        pairs = (
            [MatchedPair(left.key, right.key, "medium", "Both are excavation of the earthworks.")]
            if left is not None and right is not None
            else []
        )
        return MatchResult("done", pairs, "fake-e2e", 0, 0)


def build_pdfs() -> None:
    from evals.notices.build_pdfs import render_pdf

    contract, letter = _case_set()
    OUT.mkdir(exist_ok=True)
    names = {"particular_conditions": "pc.pdf", "general_conditions": "gc.pdf"}
    for doc in contract.documents:
        assert doc.pages is not None
        (OUT / names[doc.role]).write_bytes(render_pdf(doc.pages, doc.language, None))
    assert letter.letter.pages is not None
    (OUT / "letter.pdf").write_bytes(render_pdf(letter.letter.pages, "en", None))
    triggers = {e.duty.clause_ref: e.trigger for e in contract.duties if e.trigger}
    script = {
        "letter_title": letter.letter.title,
        "what": WHAT,
        "event_date": EVENT_DATE,
        "trigger_20_2_1": triggers["20.2.1"],
    }
    (OUT / "script.json").write_text(json.dumps(script, indent=2), encoding="utf-8")
    print(f"wrote the notices e2e PDFs and script.json to {OUT}")


def run_worker() -> None:
    import app.worker.main as worker
    from app.config import get_settings

    if get_settings().ai_backend != "fake":
        sys.exit("the notices e2e worker needs BINA_AI_BACKEND=fake")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    setattr(worker, "get_backend", lambda settings: ScriptedBackend())  # noqa: B010
    asyncio.run(worker.main())


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        writer.close()


async def _forward(port: int, host: str, target_port: int) -> None:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection(host, target_port)
        except OSError:
            writer.close()
            return
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))

    server = await asyncio.start_server(handle, "127.0.0.1", port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "pdfs":
        build_pdfs()
    elif command == "worker":
        run_worker()
    elif command == "forward" and len(sys.argv) == 4:
        # Local Docker runs only (backend-in-docker.sh): makes the container's localhost:PORT
        # reach HOST:PORT, so the Keycloak issuer URL is the browser's http://localhost:8080.
        target_host, target_port = sys.argv[3].rsplit(":", 1)
        asyncio.run(_forward(int(sys.argv[2]), target_host, int(target_port)))
    else:
        sys.exit("usage: notices_harness.py pdfs | worker | forward PORT HOST:PORT")
