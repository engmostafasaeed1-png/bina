import re
from collections.abc import AsyncGenerator

from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ConverseEvent,
    ConverseRequest,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ResearchRecord,
    ResearchRequest,
    ResearchResult,
    TextDelta,
    TurnEnd,
    WebCitation,
)

# The canned web signals every research call gets by default (``example.com`` is reserved).
FAKE_SIGNALS: tuple[tuple[str, str, str], ...] = (
    ("Ready-mix concrete C35", "Fake: SAR 260 per m3", "https://example.com/fake/concrete"),
    ("Rebar 16 mm", "Fake: SAR 2,750 per tonne", "https://example.com/fake/rebar"),
)


# The fixed second opinion of an agent answer (task ``agent_review``) on the fake backend.
FAKE_REVIEW = "VERDICT: agrees\nREASONS: Fake review: the figures match the tool results."

# A candidate's id line in a checking pass prompt (``app.tenders.prompts.CANDIDATE_ID_LINE``).
_CANDIDATE_ID = re.compile(r"^- id: (C\d+) \|", re.MULTILINE)
# The outlier ids line of an outlier explanation prompt (``outlier_ids`` in the same module).
_OUTLIER_IDS = re.compile(r"^The outliers to explain: (.+)$", re.MULTILINE)


class FakeBackend:
    """Deterministic backend for tests and local development; never touches the network."""

    def __init__(
        self,
        script: dict[str, AskResult] | None = None,
        extract_script: dict[str, ExtractResult] | None = None,
        match_script: dict[str, MatchResult] | None = None,
        research_script: dict[str, ResearchResult] | None = None,
        converse_script: list[list[ConverseEvent]] | None = None,
    ) -> None:
        self.script = script or {}
        self.extract_script = extract_script or {}
        self.match_script = match_script or {}
        self.research_script = research_script or {}
        # The events of each converse call, by call index (0 is the first call); a call
        # past the end gets the default answer.
        self.converse_script = converse_script or []
        self.converse_requests: list[ConverseRequest] = []
        self.research_requests: list[ResearchRequest] = []
        self.extract_requests: list[ExtractRequest] = []
        self.match_requests: list[MatchRequest] = []
        self.requests: list[AskRequest] = []  # every request received, for tests to inspect

    async def aclose(self) -> None:
        """Nothing to release; present to satisfy the backend protocol."""

    async def ask(self, req: AskRequest) -> AskResult:
        self.requests.append(req)
        # Scripted by the exact question, else by the task (a question sent with its thread's
        # history is scripted by its task).
        scripted = self.script.get(req.question) or self.script.get(req.task)
        if scripted is not None:
            return scripted
        if req.task == "status_summary":
            # The status summary only accepts a JSON answer; without this, local runs on the
            # fake backend could never write one. Imported here: app.demo imports app.ai.
            from app.demo.scripted import status_summary_answer

            return AskResult(
                status="answered",
                parts=[AnswerPart(text=status_summary_answer(req.question), citations=[])],
                model="fake",
                input_tokens=0,
                output_tokens=0,
            )
        citations: list[Citation] = []
        if req.documents:
            doc = req.documents[0]
            citations.append(
                Citation(
                    document_id=doc.document_id,
                    document_title=doc.title,
                    start_page=1,
                    end_page=1,
                    cited_text="Fake cited text.",
                )
            )
        return AskResult(
            status="answered",
            parts=[AnswerPart(text="Fake answer.", citations=citations)],
            model="fake",
            input_tokens=0,
            output_tokens=0,
        )

    @staticmethod
    def _fake_letter(req: ExtractRequest) -> ExtractResult:
        """A draft notice letter citing page 1 of every excerpt sent (clause and event)."""
        citations = [
            Citation(
                document_id=doc.document_id,
                document_title=doc.title,
                start_page=1,
                end_page=1,
                cited_text="Fake cited text.",
            )
            for doc in req.documents
        ]
        fields = {
            "reference": "",
            "addressee": "The Engineer",
            "subject": "Notice under the contract (fake draft)",
            "body": "This is a fake draft letter.\n\nIt cites the clause and event pages provided.",
        }
        return ExtractResult(
            status="done",
            records=[ExtractedRecord(fields=fields, citations=citations)],
            uncited_count=0,
            model="fake",
            input_tokens=0,
            output_tokens=0,
        )

    @staticmethod
    def _fake_tender(req: ExtractRequest) -> ExtractResult:
        """One finding citing page 1 of the first document: a gap for the tender check, a
        deviation for the bid analysis (task names of ``app.tenders.prompts``)."""
        if not req.documents:
            return ExtractResult("done", [], 0, "fake", 0, 0)
        doc = req.documents[0]
        kind = "gap" if req.task == "tender_check" else "deviation"
        fields = {
            "kind": kind,
            "severity": "medium",
            "title": f"Fake {kind}",
            "detail": "A fake finding for tests.",
        }
        citation = Citation(doc.document_id, doc.title, 1, 1, "Fake cited text.")
        return ExtractResult(
            status="done",
            records=[ExtractedRecord(fields=fields, citations=[citation])],
            uncited_count=0,
            model="fake",
            input_tokens=0,
            output_tokens=0,
        )

    @staticmethod
    def _fake_verify(req: ExtractRequest) -> ExtractResult:
        """The checking pass (``finding_verify``): every candidate listed is supported, citing
        page 1 of the first document sent."""
        if not req.documents:
            return ExtractResult("done", [], 0, "fake", 0, 0)
        doc = req.documents[0]
        citation = Citation(doc.document_id, doc.title, 1, 1, "Fake cited text.")
        records = [
            ExtractedRecord(
                fields={"finding": key, "verdict": "supported", "reason": "Fake: supported."},
                citations=[citation],
            )
            for key in _CANDIDATE_ID.findall(req.instructions)
        ]
        return ExtractResult("done", records, 0, "fake", 0, 0)

    @staticmethod
    def _fake_exposure(req: ExtractRequest) -> ExtractResult:
        """The cross-check (``bid_risk_check``): one exposure citing page 1 of the first
        document (a contract document) and of the last (the bid letter)."""
        if len(req.documents) < 2:
            return ExtractResult("done", [], 0, "fake", 0, 0)
        contract, letter = req.documents[0], req.documents[-1]
        fields = {
            "kind": "exposure",
            "severity": "high",
            "title": "Fake exposure",
            "clause": "Fake clause 17.1",
            "exclusion": "Fake exclusion in the letter",
            "detail": "A fake exposure for tests.",
        }
        citations = [
            Citation(contract.document_id, contract.title, 1, 1, "Fake clause text."),
            Citation(letter.document_id, letter.title, 1, 1, "Fake exclusion text."),
        ]
        return ExtractResult(
            "done", [ExtractedRecord(fields=fields, citations=citations)], 0, "fake", 0, 0
        )

    @staticmethod
    def _fake_explanations(req: ExtractRequest) -> ExtractResult:
        """``outlier_explain``: one explanation per outlier listed, citing page 1 of the first
        document sent."""
        match = _OUTLIER_IDS.search(req.instructions)
        if not req.documents or match is None:
            return ExtractResult("done", [], 0, "fake", 0, 0)
        doc = req.documents[0]
        citation = Citation(doc.document_id, doc.title, 1, 1, "Fake explanation text.")
        records = [
            ExtractedRecord(
                fields={
                    "finding": key.strip(),
                    "explanation": f"Fake explanation of {key.strip()}.",
                },
                citations=[citation],
            )
            for key in match.group(1).split(",")
        ]
        return ExtractResult("done", records, 0, "fake", 0, 0)

    @staticmethod
    def _fake_priced_rows(req: ExtractRequest) -> ExtractResult:
        """Two priced rows read from page 1 of the PDF (``bid_pdf_extract``)."""
        if not req.documents:
            return ExtractResult("done", [], 0, "fake", 0, 0)
        doc = req.documents[0]
        rows = (
            {"ref": "1.1", "description": "Fake item", "unit": "m3", "qty": "10", "rate": "5",
             "amount": "50"},
            {"ref": "", "description": "Total", "unit": "", "qty": "", "rate": "", "amount": "50"},
        )  # fmt: skip
        citation = Citation(doc.document_id, doc.title, 1, 1, "Fake cited text.")
        return ExtractResult(
            status="done",
            records=[ExtractedRecord(fields=dict(r), citations=[citation]) for r in rows],
            uncited_count=0,
            model="fake",
            input_tokens=0,
            output_tokens=0,
        )

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        self.extract_requests.append(req)
        scripted = self.extract_script.get(req.task)
        if scripted is not None:
            return scripted
        if req.task == "notice_letter":
            return self._fake_letter(req)
        if req.task in ("tender_check", "bid_analysis"):
            return self._fake_tender(req)
        if req.task == "bid_pdf_extract":
            return self._fake_priced_rows(req)
        if req.task == "finding_verify":
            return self._fake_verify(req)
        if req.task == "bid_risk_check":
            return self._fake_exposure(req)
        if req.task == "outlier_explain":
            return self._fake_explanations(req)
        citations: list[Citation] = []
        if req.documents:
            doc = req.documents[0]
            citations.append(
                Citation(
                    document_id=doc.document_id,
                    document_title=doc.title,
                    start_page=1,
                    end_page=1,
                    cited_text="Fake cited text.",
                )
            )
        return ExtractResult(
            status="done",
            records=[ExtractedRecord(fields={"note": "fake"}, citations=citations)],
            uncited_count=0,
            model="fake",
            input_tokens=0,
            output_tokens=0,
        )

    async def match(self, req: MatchRequest) -> MatchResult:
        """The scripted result for ``req.task``; by default no pairs."""
        self.match_requests.append(req)
        scripted = self.match_script.get(req.task)
        if scripted is not None:
            return scripted
        return MatchResult(status="done", pairs=[], model="fake", input_tokens=0, output_tokens=0)

    async def research(self, req: ResearchRequest) -> ResearchResult:
        """The scripted result for ``req.task``; by default the canned ``FAKE_SIGNALS``, each
        with one web citation."""
        self.research_requests.append(req)
        scripted = self.research_script.get(req.task)
        if scripted is not None:
            return scripted
        records = [
            ResearchRecord(
                fields={"material": material, "price_text": price},
                citations=[WebCitation(url=url, title="Fake price list", cited_text=price)],
            )
            for material, price, url in FAKE_SIGNALS
        ]
        return ResearchResult("done", records, "fake", 0, 0)

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """The scripted events of this call (by call index); by default the text "Fake answer."
        and an ``end_turn``."""
        index = len(self.converse_requests)
        self.converse_requests.append(req)
        if index < len(self.converse_script):
            for event in self.converse_script[index]:
                yield event
            return
        # a second opinion gets a fixed, readable verdict
        yield TextDelta(FAKE_REVIEW if req.task == "agent_review" else "Fake answer.")
        yield TurnEnd("end_turn", 0, 0, "fake")
