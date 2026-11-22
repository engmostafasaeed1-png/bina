import base64
import logging
from typing import Any

import anthropic

from app.ai.types import AnswerPart, AskRequest, AskResult, Citation

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
UNAVAILABLE_MESSAGE = "The AI service is unavailable. Try again in a few minutes."


class ClaudeBackend:
    """The only place that talks to the Anthropic API."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    def _error(self) -> AskResult:
        return AskResult(
            status="error",
            parts=[],
            model=self._model,
            input_tokens=0,
            output_tokens=0,
            error_message=UNAVAILABLE_MESSAGE,
        )

    async def aclose(self) -> None:
        await self._client.close()

    async def ask(self, req: AskRequest) -> AskResult:
        content: list[dict[str, Any]] = [
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.b64encode(doc.pdf_bytes).decode("ascii"),
                },
                "title": doc.title,
                "citations": {"enabled": True},
            }
            for doc in req.documents
        ]
        content.append({"type": "text", "text": req.question})
        messages: list[Any] = [{"role": "user", "content": content}]
        try:
            async with self._client.beta.messages.stream(
                model=self._model,
                max_tokens=64000,
                output_config={"effort": "high"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=req.instructions,
                messages=messages,
            ) as stream:
                message = await stream.get_final_message()
        except (anthropic.APIStatusError, anthropic.APIConnectionError):
            logger.exception("Claude request failed")
            return self._error()

        input_tokens = message.usage.input_tokens
        output_tokens = message.usage.output_tokens
        if message.stop_reason == "refusal":
            return AskResult(
                status="refused",
                parts=[],
                model=message.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )

        parts: list[AnswerPart] = []
        for block in message.content:
            if block.type != "text":
                continue
            citations: list[Citation] = []
            for cit in block.citations or []:
                if cit.type != "page_location":
                    continue
                if not 0 <= cit.document_index < len(req.documents):
                    logger.warning("Citation references unknown document %s", cit.document_index)
                    continue
                doc = req.documents[cit.document_index]
                citations.append(
                    Citation(
                        document_id=doc.document_id,
                        document_title=cit.document_title or doc.title,
                        start_page=cit.start_page_number,
                        # The API's end_page_number is exclusive; ours is the last page.
                        end_page=max(cit.start_page_number, cit.end_page_number - 1),
                        cited_text=cit.cited_text,
                    )
                )
            parts.append(AnswerPart(text=block.text, citations=citations))
        return AskResult(
            status="answered",
            parts=parts,
            model=message.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
