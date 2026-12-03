from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol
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
    task: str = "ask"  # names the call in usage records and logs; not sent to the model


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
    # How the citations were checked: by the provider's own document citations ("native") or by
    # finding each quoted passage in the page text ("quotes"). Set on answered results.
    verification: Literal["native", "quotes"] | None = None
    # A transient failure (connection, timeout, rate limit, server error) that another provider
    # may be tried for. Read by the router; never shown.
    retryable: bool = False
    # The display name of the provider that answered, set by the router; None when no provider
    # was called (or outside the router). Nothing else about the provider reaches a result.
    provider: str | None = None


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
    verification: Literal["native", "quotes"] | None = None  # as on AskResult; set when done
    retryable: bool = False  # as on AskResult
    provider: str | None = None  # as on AskResult


@dataclass
class MatchItem:
    key: str  # the caller's id for the item; never sent to the model (it sees an alias)
    text: str


@dataclass
class MatchRequest:
    task: str  # names the matching (for scripting and logs); not sent to the model
    left: list[MatchItem]
    right: list[MatchItem]
    instructions: str  # what a match means; the backend adds the item lists and output format
    max_pairs: int = 200


@dataclass
class MatchedPair:
    left_key: str
    right_key: str
    confidence: Literal["low", "medium", "high"]
    reason: str


@dataclass
class MatchResult:
    status: Literal["done", "refused", "error"]
    pairs: list[MatchedPair]
    model: str
    input_tokens: int
    output_tokens: int
    error_code: str | None = None
    retryable: bool = False  # as on AskResult
    provider: str | None = None  # as on AskResult


@dataclass
class ResearchRequest:
    task: str  # names the research (for scripting and logs); not sent to the model
    question: str
    instructions: str  # must tell the model to write records in the @@record ... @@end format
    max_searches: int = 8  # web searches the model may run in one call


@dataclass
class WebCitation:
    url: str
    title: str  # the page title the search returned; empty when it had none
    cited_text: str


@dataclass
class ResearchRecord:
    fields: dict[str, str]
    citations: list[WebCitation]  # never empty: a record without a web citation is dropped


@dataclass
class ResearchResult:
    status: Literal["done", "refused", "error"]
    records: list[ResearchRecord]
    model: str
    input_tokens: int
    output_tokens: int
    # ``not_supported`` when the provider cannot search the web; otherwise as on AskResult.
    error_code: str | None = None
    retryable: bool = False  # as on AskResult
    provider: str | None = None  # as on AskResult
    uncited_count: int = 0  # records the model wrote without a web citation (not returned)
    # Web searches the provider ran (billed per search on top of tokens; see app.ai.pricing).
    searches: int = 0


@dataclass
class ToolSpec:
    """A tool the model may call in a conversation; ``input_schema`` is a JSON Schema object."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolCall:
    """A tool call the model made: the provider's call id, the tool name and its whole input."""

    id: str
    name: str
    input: dict[str, Any]


@dataclass
class ToolResult:
    """The answer to one tool call, sent back to the model on the next turn."""

    call_id: str  # the ``ToolCall.id`` it answers
    content: str
    is_error: bool = False


@dataclass
class ConverseMessage:
    """One provider-neutral message of a conversation. ``user`` messages carry text;
    ``assistant`` messages text and the tool calls the model made; ``tool`` messages the results
    of those calls. Thinking is never stored, so it is never replayed from storage."""

    role: Literal["user", "assistant", "tool"]
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    # In memory only, never persisted or serialised: an assistant message's ``TurnEnd.
    # provider_state`` (the provider's own content, thinking included). The backend that made it
    # sends that content back unchanged; any other backend or model uses the neutral fields. The
    # agent loop keeps it only within the current agent turn, and clears it when the model
    # changes or the history is summarised.
    provider_state: object | None = field(default=None, compare=False, repr=False)


@dataclass
class ConverseRequest:
    """One model turn of a conversation. The tool loop lives in the caller: it runs the tool
    calls the turn returns, appends their results and calls ``converse`` again."""

    task: str  # names the call in usage records and logs; not sent to the model
    system: str
    messages: list[ConverseMessage]
    tools: list[ToolSpec]
    # PDFs sent with the first user message (Claude only; other providers read page text).
    documents: list[SourceDocument] = field(default_factory=list)
    max_tokens: int = 16000
    # The display name of the provider that must answer (no fallback), set by the agent on the
    # later steps of a turn so one turn never switches provider; honoured by the router.
    pin_provider: str | None = None


# Why a turn ended: an answer (``end_turn``), tool calls to run (``tool_use``) or the output limit
# (``max_tokens``; no tool calls are reported then, as their input may be cut off).
StopReason = Literal["end_turn", "tool_use", "max_tokens"]


@dataclass
class TextDelta:
    """A piece of the answer text, in order, as the model writes it."""

    text: str


@dataclass
class ToolCallEvent:
    """A complete tool call (its input parsed whole), reported before the turn ends."""

    call: ToolCall


@dataclass
class TurnEnd:
    """The last event of a turn that finished, with its token use."""

    stop_reason: StopReason
    input_tokens: int
    output_tokens: int
    model: str
    # The display name of the provider that answered, set by the router or the usage recorder.
    provider: str | None = None
    # In memory only: the provider's own content of this turn, for ``ConverseMessage.
    # provider_state`` (see there). None when the provider keeps none.
    provider_state: object | None = field(default=None, compare=False, repr=False)
    # In memory only: the prices (USD per million tokens) the call was recorded with, set by the
    # recorder (the router or the usage recorder) beside ``provider``, so a turn's own cost uses
    # the same prices as its ``ai_usage`` row. None when nothing recorded it.
    price_in_usd: Decimal | None = field(default=None, compare=False, repr=False)
    price_out_usd: Decimal | None = field(default=None, compare=False, repr=False)


@dataclass
class ConverseError:
    """The last event of a turn that failed (codes as on ``AskResult.error_code``, plus
    ``refused``), with the tokens already spent."""

    code: str
    retryable: bool = False  # as on AskResult
    input_tokens: int = 0
    output_tokens: int = 0
    # The model that was called, when one answered before the failure; for usage records.
    model: str | None = None
    provider: str | None = None  # as on TurnEnd
    price_in_usd: Decimal | None = field(default=None, compare=False, repr=False)  # as on TurnEnd
    price_out_usd: Decimal | None = field(default=None, compare=False, repr=False)


ConverseEvent = TextDelta | ToolCallEvent | TurnEnd | ConverseError


class ModelBackend(Protocol):
    async def ask(self, req: AskRequest) -> AskResult: ...

    async def extract(self, req: ExtractRequest) -> ExtractResult: ...

    async def match(self, req: MatchRequest) -> MatchResult: ...

    async def research(self, req: ResearchRequest) -> ResearchResult: ...

    def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """One model turn as a stream of events (an async generator). It ends with exactly one
        ``TurnEnd`` or ``ConverseError``; ``ToolCallEvent``s come before a ``TurnEnd``."""
        ...
