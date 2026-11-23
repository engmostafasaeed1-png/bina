from dataclasses import dataclass
from typing import Literal
from uuid import UUID


@dataclass
class SourceDocument:
    document_id: UUID
    title: str
    pdf_bytes: bytes


@dataclass
class AskRequest:
    question: str
    documents: list[SourceDocument]
    instructions: str


@dataclass
class Citation:
    document_id: UUID
    document_title: str
    start_page: int
    end_page: int  # last cited page, inclusive
    cited_text: str


@dataclass
class AnswerPart:
    text: str
    citations: list[Citation]


@dataclass
class AskResult:
    status: Literal["answered", "refused", "error"]
    parts: list[AnswerPart]
    model: str
    input_tokens: int
    output_tokens: int
    error_message: str | None = None
    # Machine-readable reason for status "error", so the UI can show it in the user's language.
    error_code: str | None = None
