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


@dataclass
class ExtractRequest:
    task: str  # names the extraction (for scripting and logs); not sent to the model
    documents: list[SourceDocument]
    instructions: str  # must tell the model to write records in the @@record ... @@end format
    max_records: int = 400
    # Lower-case field names the records may contain; None accepts any identifier-like name.
    keys: frozenset[str] | None = None
    # Once this key starts, every later line of the record belongs to it (a free-text field
    # written last, such as a letter body); None keeps the usual key detection on every line.
    terminal_key: str | None = None


@dataclass
class ExtractedRecord:
    fields: dict[str, str]
    citations: list[Citation]


@dataclass
class ExtractResult:
    status: Literal["done", "refused", "error"]
    records: list[ExtractedRecord]
    uncited_count: int  # records the model wrote without any page citation (not returned)
    model: str
    input_tokens: int
    output_tokens: int
    error_code: str | None = None
