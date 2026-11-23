import base64
import logging
from typing import Any

import anthropic

from app.ai.types import AnswerPart, AskRequest, AskResult, Citation

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
UNAVAILABLE_MESSAGE = "The AI service is unavailable. Try again in a few minutes."
TOO_LARGE_MESSAGE = (
    "This document is too large or complex for the AI to read. Split it into smaller PDFs."
)
CUT_OFF_MESSAGE = "The answer was cut off. Ask a narrower question."
# 400 (invalid request, for example an unreadable or over-limit document) and 413 (request too
# large) will fail again on retry; everything else (429, 5xx, connection) is transient.
_PERMANENT_STATUSES = frozenset({400, 413})


class ClaudeBackend:
    """The only place that talks to the Anthropic API."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    def _error(
        self,
        code: str = "ai_unavailable",
        message: str = UNAVAILABLE_MESSAGE,
        *,
        model: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> AskResult:
        return AskResult(
            status="error",
            parts=[],
            model=model or self._model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error_message=message,
            error_code=code,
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
        except anthropic.APIStatusError as exc:
            logger.exception("Claude request failed with status %s", exc.status_code)
            if exc.status_code in _PERMANENT_STATUSES:
                return self._error("document_too_large", TOO_LARGE_MESSAGE)
            return self._error()
        except anthropic.APIConnectionError:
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
        if message.stop_reason != "end_turn":
            # max_tokens, model_context_window_exceeded, ...: never present a partial answer.
            logger.warning("Claude answer stopped early: %s", message.stop_reason)
            return self._error(
                "answer_cut_off",
                CUT_OFF_MESSAGE,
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
