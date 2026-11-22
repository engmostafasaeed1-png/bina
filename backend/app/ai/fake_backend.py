from app.ai.types import AnswerPart, AskRequest, AskResult, Citation


class FakeBackend:
    """Deterministic backend for tests and local development; never touches the network."""

    def __init__(self, script: dict[str, AskResult] | None = None) -> None:
        self.script = script or {}
        self.requests: list[AskRequest] = []  # every request received, for tests to inspect

    async def aclose(self) -> None:
        """Nothing to release; present to satisfy the backend protocol."""

    async def ask(self, req: AskRequest) -> AskResult:
        self.requests.append(req)
        scripted = self.script.get(req.question)
        if scripted is not None:
            return scripted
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
