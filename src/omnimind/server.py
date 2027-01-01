"""Local-first HTTP service. Data routes share the same principal as the core."""

from __future__ import annotations

import json
import mimetypes
import os
import re
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import replace
from html import escape
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .activity import Trace, Usage, observed
from .answer import reader_mode
from .config import Access, existing_home
from .config import home as data_home
from .evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
from .moment_quotes import MomentQuoteRequest, locate_quotes
from .policy import PolicyRequest, resolve_policy
from .regions import RegionRequest, locate_regions
from .storage import RevisionChanged
from .ticket import TicketRequest, resolve_ticket
from .types import Principal

if TYPE_CHECKING:
    from .core import KnowledgeBase


_STATIC = Path(__file__).with_name("static")
_PUBLIC = {"/api/docs", "/api/docs.css", "/api/openapi.json"}
_UPLOADS = {"/api/documents", "/api/search/media", "/api/perceive/media"}
_TEXT_LIMIT = 64 * 1024
_CSP = (
    "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' blob:; media-src 'self' blob:"
)
_DOCS_CSS = """
body { margin:0; background:#f6f8f8; color:#192d36; font:16px/1.55 system-ui,sans-serif }
main { max-width:980px; margin:auto; padding:4vw 5vw 10vw }
h1 { font-size:clamp(26px,4vw,42px); letter-spacing:-.045em; margin-bottom:0 }
summary, pre { padding:14px 20px }
summary { cursor:pointer; font-weight:550 }
summary:hover { color:#007467 }
summary code { display:inline-block; font-size:.88rem; min-width:min(420px,100%); color:#007467 }
details { margin:10px 0; background:white; border:1px solid #dde6e5; border-radius:12px }
pre { max-height:65vh; overflow:auto; color:#d2efec; background:#192d36; font-size:14px }
a { color:#00685e; text-underline-offset:4px }
code { overflow-wrap:anywhere }
"""


def _error(status: int, detail: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def _loopback(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class _Boundary:
    """Check authority before parsing multipart, including streamed requests."""

    def __init__(
        self, app: ASGIApp, access: Access, max_bytes: int, usage: Usage, read_only: bool = False
    ):
        self.read_only = read_only
        self.usage = usage
        self.app = app
        self.access = access
        self.max_bytes = max_bytes

    async def _check(self, request: Request, path: str, budget: int) -> Response | None:
        if self.access.local:
            peer = request.client and request.client.host
            host = request.url.hostname
            if not (
                (_loopback(peer) and _loopback(host))
                or (peer == "testclient" and host == "testserver")
            ):
                return _error(403, "Local mode requires a loopback client and host")
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
            return _error(403, "Same-origin requests only")
        if path.startswith("/api/") and path not in _PUBLIC:
            auth = request.headers.getlist("authorization")
            try:
                token = None
                if auth:
                    if len(auth) != 1 or not re.fullmatch(r"(?i)Bearer [^\s,]+", auth[0]):
                        raise PermissionError
                    token = auth[0][7:]
                who = await run_in_threadpool(self.access.authorize, token)
            except PermissionError:
                return _error(401, "Missing or invalid bearer token")
            if self.read_only:
                who = replace(who, write=False)
            if not who.write and (
                request.method == "DELETE"
                or (request.method == "POST" and path == "/api/documents")
            ):
                return _error(403, "Write access required")
            request.state.principal = who
        length = request.headers.get("content-length", "0")
        if not length.isascii() or not length.isdigit() or len(length) > 20:
            return _error(400, "Invalid request length")
        if int(length) > budget:
            return _error(413, "Request exceeds the configured size limit")
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        path = scope["path"].rstrip("/")
        is_upload = path in _UPLOADS and request.method == "POST"
        budget = _TEXT_LIMIT + (self.max_bytes if is_upload else 0)
        if path == "/api/mcp/tools" and request.method == "POST":
            budget = 6 * 1024**2

        async def bounded() -> Message:
            nonlocal budget
            message = await receive()
            budget -= len(message.get("body", b""))
            if budget < 0:
                raise HTTPException(413, "Request exceeds the configured size limit")
            return message

        status = 500

        async def headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                outgoing = MutableHeaders(scope=message)
                if trace is not None:
                    outgoing["X-OmniMind-Request-Id"] = trace.id
                outgoing["Cache-Control"] = "private, no-store"
                outgoing["X-Content-Type-Options"] = "nosniff"
                outgoing["Content-Security-Policy"] = _CSP
                outgoing["Cross-Origin-Resource-Policy"] = "same-origin"
                outgoing["Referrer-Policy"] = "no-referrer"
            await send(message)

        tracked = (
            path.startswith("/api/") and path not in _PUBLIC and path != "/api/usage"
        ) or path.startswith("/integrations/lampos/")
        with Trace(self.usage) if tracked else nullcontext() as trace:
            try:
                denial = await self._check(request, path, budget)
                if denial is not None:
                    return await denial(scope, receive, headers)
                if trace is not None and path.startswith("/api/"):
                    try:
                        trace.admit(request.state.principal)
                    except HTTPException as exc:
                        await JSONResponse(
                            {"detail": exc.detail}, exc.status_code, headers=exc.headers
                        )(scope, receive, headers)
                        return
                await self.app(scope, bounded, headers)
            finally:
                if trace is not None:
                    trace.finish(scope, status)


def _principal(request: Request) -> Principal:
    return request.state.principal


Who = Annotated[Principal, Depends(_principal)]
Mode = Literal["hybrid", "lexical", "dense"]
Modality = Literal["text", "image", "audio", "video", "pdf"]
Collection = Annotated[str, Field(min_length=1, max_length=80)]
Limit = Annotated[int, Field(ge=1, le=100)]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=4096)
    collection: Collection | None = None
    limit: Limit = 6


ContextIds = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=128)]], Field(min_length=1, max_length=6)
]


class HistoryRequest(Question):
    query: str = Field(min_length=1, max_length=2048)
    prior_questions: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(
        min_length=1,
        max_length=3,
        description="Prior user questions, oldest first. Limit all questions and line breaks to 2048 characters.",
    )
    limit: int = Field(default=5, ge=1, le=10, strict=True)


class SourceRequest(Question):
    context_ids: ContextIds
    include_other_sources: bool = Field(
        default=False,
        strict=True,
        description="Also search other authorized documents in this collection. Off by default.",
    )
    limit: int = Field(default=5, ge=1, le=100, strict=True)


class ChatQuestion(Question):
    # Omitting the field is an ordinary question. An explicitly empty or null
    # selection must never widen a follow-up to the entire library.
    context_ids: ContextIds = Field(
        default_factory=list,
        description="One current evidence ID per source to search. Omit for ordinary retrieval.",
    )


class Review(Question):
    choices: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, min_length=2, max_length=16
    )
    evidence_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] | None = Field(
        default=None, min_length=2, max_length=6
    )
    evidence_id: str | None = Field(default=None, min_length=1, max_length=128)
    limit: int = Field(default=4, ge=1, le=6)


class Search(Question):
    group_by: Literal["evidence", "document"] = "evidence"
    query: str = Field(default="", max_length=4096)
    evidence_id: str | None = Field(default=None, min_length=1, max_length=128)
    limit: Limit = 10
    modalities: list[Modality] | None = Field(default=None, min_length=1, max_length=5)
    mode: Mode = "hybrid"
    as_of: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def check_input(self) -> Search:
        if not self.query and not self.evidence_id:
            raise ValueError("Provide query or evidence_id")
        if self.evidence_id and self.mode == "lexical":
            raise ValueError("Evidence queries require hybrid or dense retrieval")
        return self


class SoundStatus(BaseModel):
    mode: Literal["clap", "hybrid"]
    translation: bool
    total: int
    indexed: int
    audible: int
    pending: int


class PhotoInput(BaseModel):
    mode: Literal["jpeg", "rgb"]
    jpeg: int
    rgb: int


class Status(BaseModel):
    photo_input: PhotoInput | None
    answer_reader: Literal["default", "context", "span", "quote", "fact"]
    sound_index: SoundStatus | None
    version: str
    perception: bool
    allowed_collections: list[str] | None
    encoder: str
    tenant: str
    write: bool
    documents: int
    segments: int
    collections: int


class TourStatus(Status):
    tour: Literal[True] = True


class Shelf(BaseModel):
    name: str
    documents: int
    segments: int


class Document(BaseModel):
    id: str
    collection: str
    title: str
    source: str
    modality: str
    created_at: str
    tags: list[str]
    segments: int
    version: int
    size: int
    sha256: str | None = None
    retired_at: str | None = None


class Hit(BaseModel):
    id: str
    document_id: str
    collection: str
    title: str
    source: str
    modality: str
    text: str
    start: float | None
    end: float | None
    page: int | None
    score: float
    meta: dict
    version: int
    created_at: str
    retired_at: str | None
    is_current: bool
    pos: int
    scores: dict
    tags: list[str]


class TextRange(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class Binding(TextRange):
    text_id: str
    media_id: str


class Removal(BaseModel):
    removed: bool


class SequenceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    first: str = Field(min_length=1, max_length=4096)
    then: str = Field(min_length=1, max_length=4096)
    max_gap: float = Field(default=60, ge=0, le=21600, allow_inf_nan=False)
    collection: Collection | None = None
    limit: Limit = 10
    as_of: str | None = Field(default=None, max_length=64)


class PageRequest(Question):
    limit: int = Field(default=5, ge=1, le=100, strict=True)


class AttachmentRequest(Question):
    limit: int = Field(default=5, ge=1, le=20, strict=True)
    attachment_limit: int = Field(default=5, ge=1, le=10, strict=True)


class AttachmentResults(BaseModel):
    hits: list[Hit]
    attachments: list[Hit]


class MomentRequest(Question):
    limit: Limit = 5
    min_query_score: float | None = Field(
        default=None, ge=0, le=1, strict=True, allow_inf_nan=False
    )
    max_gap: float = Field(default=3, ge=0, le=21600, allow_inf_nan=False)
    as_of: str | None = Field(default=None, max_length=64)


class Moment(BaseModel):
    document_id: str
    start: float
    end: float
    score: float
    segments: list[Hit]


class EventPair(BaseModel):
    first: Hit
    then: Hit
    gap: float
    score: float


class Support(BaseModel):
    """Code-point offsets into citations[citation - 1].text, end excluded."""

    citation: int = Field(ge=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: str = Field(min_length=1)


class Answer(BaseModel):
    answer: str
    grounded: bool
    citations: list[Hit]
    supports: list[Support] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_supports(self) -> Answer:
        for span in self.supports:
            if span.citation > len(self.citations):
                raise ValueError("Unknown citation")
            text = self.citations[span.citation - 1].text
            if span.end > len(text) or text[span.start : span.end] != span.quote:
                raise ValueError("Invalid source offsets")
        return self


@contextmanager
def _stage(file: UploadFile, max_bytes: int) -> Iterator[tuple[Path, str]]:
    """Retain a label and extension. The supplied name never becomes a path."""
    label = (file.filename or "").replace("\\", "/").split("/")[-1].strip()
    suffix = Path(label).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) or len(label) > 512 or not label.isprintable():
        raise HTTPException(422, "Provide a filename with a supported extension")
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(413, "File exceeds the configured size limit")
    with TemporaryDirectory(prefix="omnimind-") as tmp:
        path = Path(tmp) / ("content" + suffix)
        total = 0
        with path.open("wb") as output:
            while block := file.file.read(1 << 20):
                total += len(block)
                if total > max_bytes:
                    raise HTTPException(413, "File exceeds the configured size limit")
                output.write(block)
        if not total:
            raise HTTPException(422, "Empty file")
        yield path, label


def _errors(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError):
        err = exc.errors()[0]
        return _error(422, f"Invalid {'.'.join(map(str, err['loc']))}: {err['msg']}")

    @app.exception_handler(PermissionError)
    async def forbidden(_: Request, _exc: PermissionError):
        return _error(403, "Operation or collection unavailable")

    @app.exception_handler(KeyError)
    @app.exception_handler(FileNotFoundError)
    async def missing(_: Request, _exc: Exception):
        return _error(404, "Resource unavailable")

    @app.exception_handler(ValueError)
    async def invalid_data(_: Request, _exc: ValueError):
        return _error(422, "Invalid data. Check file format, metadata and query parameters")

    @app.exception_handler(RuntimeError)
    async def unavailable(_: Request, _exc: RuntimeError):
        return _error(503, "Processing unavailable. Check index and model configuration")


def create_shared_app() -> FastAPI:
    """ASGI factory for a shared library behind a trusted reverse proxy."""
    for name in ("OMNIMIND_HOME", "OMNIMIND_ACCESS_FILE"):
        if not Path(os.getenv(name, "")).is_absolute():
            raise ValueError(f"Set an absolute {name} before starting the shared service")
    return create_app(require_existing=True)


def create_app(
    kb: KnowledgeBase | None = None, *, tour: bool = False, require_existing: bool = False
) -> FastAPI:
    """Construct the app once per worker. The data directory is never served statically."""
    access = Access()
    if tour and (kb is None or not access.local):
        raise ValueError("The local tour requires its own temporary catalog")
    max_bytes = int(os.getenv("OMNIMIND_MAX_UPLOAD_MB", "512")) * (1 << 20)
    if max_bytes < 1:
        raise ValueError("OMNIMIND_MAX_UPLOAD_MB must be positive")
    usage = Usage()
    owned = kb is None
    if owned:
        from .core import KnowledgeBase

        kb = KnowledgeBase(existing_home() if require_existing else data_home())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            if owned:
                await run_in_threadpool(kb.close)

    app = FastAPI(
        title="OmniMind",
        lifespan=lifespan,
        version=__version__,
        openapi_url="/api/openapi.json",
        docs_url=None,
        redoc_url=None,
        form_limits={"max_fields": 12, "max_files": 1, "max_part_size": 32 * 1024},
    )
    app.add_middleware(_Boundary, access=access, max_bytes=max_bytes, usage=usage, read_only=tour)
    _errors(app)
    api = APIRouter(prefix="/api", dependencies=[Depends(HTTPBearer(auto_error=False))])

    @app.get("/healthz", include_in_schema=False)
    def health() -> Response:
        """Anonymous readiness probe. Never return catalog metadata or error details."""
        return Response(status_code=204 if access.ready() and kb.ready() else 503)

    @api.get("/usage")
    def usage_for_grant(who: Who) -> dict:
        """Current worker's counters for the authenticated scope. Polling is excluded."""
        return usage.view(who)

    @api.get("/status", response_model=TourStatus if tour else Status)
    def status(who: Who):
        from .perception import is_configured

        return {
            "version": __version__,
            "photo_input": kb.photo_status(who) if hasattr(kb, "photo_status") else None,
            "perception": is_configured(),
            "answer_reader": reader_mode(),
            "sound_index": kb.sound.status(kb, who) if hasattr(kb, "sound") else None,
            "allowed_collections": None if "*" in who.collections else sorted(who.collections),
            "encoder": kb.encoder.name,
            "tenant": who.tenant,
            "write": who.write,
            **kb.stats(who),
        }

    @api.get("/collections", response_model=list[Shelf])
    def collections(who: Who):
        return kb.collections(who)

    @api.get("/documents", response_model=list[Document])
    def documents(who: Who, collection: Collection | None = None):
        return kb.documents(who, collection=collection)

    @api.post("/documents", response_model=Document)
    def ingest(
        who: Who,
        file: UploadFile,
        collection: Annotated[str, Form(min_length=1, max_length=80)],
        title: Annotated[str | None, Form(max_length=512)] = None,
        source: Annotated[str | None, Form(max_length=512)] = None,
        tags: Annotated[str | None, Form(max_length=4096)] = None,
        keep_tags: Annotated[bool, Form()] = False,
        keep_title: Annotated[bool, Form()] = False,
        if_collection_empty: Annotated[bool, Form()] = False,
    ):
        """Index one file. Return 409 if a conditional upload conflicts with a current document."""
        if keep_title and title:
            raise HTTPException(422, "Cannot supply a title while keeping the existing title")
        with _stage(file, max_bytes) as (path, label):
            try:
                return kb.ingest(
                    who,
                    path,
                    collection,
                    title=title or label,
                    source=source or label,
                    tags=[tag.strip() for tag in (tags or "").split(",") if tag.strip()],
                    keep_tags=keep_tags,
                    keep_title=keep_title,
                    if_collection_empty=if_collection_empty,
                )
            except RevisionChanged as exc:
                raise HTTPException(409, str(exc)) from exc

    @api.get("/documents/{document_id}", response_model=Document)
    def document(who: Who, document_id: str):
        return kb.document(who, document_id)

    @api.get("/documents/{document_id}/segments", response_model=list[Hit])
    def segments(
        who: Who,
        document_id: str,
        offset: Annotated[int, Field(ge=0, le=20000)] = 0,
        limit: Limit = 20,
    ):
        return kb.segments(who, document_id, offset=offset, limit=limit)

    @api.get("/documents/{document_id}/versions", response_model=list[Document])
    def versions(who: Who, document_id: str):
        return kb.versions(who, document_id)

    @api.delete("/documents/{document_id}", status_code=204)
    def delete(who: Who, document_id: str, if_current: bool = False) -> Response:
        """Remove all revisions. With if_current, return 409 if this revision is no longer current."""
        try:
            kb.delete(who, document_id, if_current=if_current)
        except RevisionChanged as exc:
            raise HTTPException(409, str(exc)) from exc
        return Response(status_code=204)

    @api.head("/documents/{document_id}/content", include_in_schema=False)
    @api.get("/documents/{document_id}/content", response_class=FileResponse)
    def content(who: Who, document_id: str) -> FileResponse:
        """Read original bytes. HTTP Range supports playback and seeking."""
        path = kb.content(who, document_id)
        doc = kb.document(who, document_id)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        inline = (
            doc["modality"] in {"audio", "video"} and mime.startswith(("video/", "audio/"))
        ) or mime in {
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/gif",
            "application/pdf",
        }
        label = re.sub(r"[\x00-\x1f/\\]", "_", doc["title"])
        if not label.lower().endswith(path.suffix.lower()):
            label += path.suffix
        return FileResponse(
            path,
            media_type=mime,
            filename=label,
            content_disposition_type="inline" if inline else "attachment",
        )

    @api.post("/search/quotes")
    def search_quotes(who: Who, body: MomentQuoteRequest) -> dict:
        """Find exact words in timed subtitles or speech transcripts."""
        return observed(locate_quotes(kb, who, body))

    @api.post("/evidence/{evidence_id}/regions")
    def regions(who: Who, evidence_id: str, body: RegionRequest) -> dict:
        """Locate a literal quotation on a PDF or OCR preview."""
        return observed(locate_regions(kb, who, evidence_id, body))

    @api.post("/policy")
    def policy(who: Who, body: PolicyRequest) -> dict:
        """Check a field against an explicit policy ID, department and calendar date."""
        return observed(resolve_policy(kb, who, body))

    @api.post("/ticket")
    def ticket(who: Who, body: TicketRequest) -> dict:
        """Check a support question against records for a single model and version."""
        return observed(resolve_ticket(kb, who, body))

    @api.post("/lookup")
    def lookup_code(who: Who, body: LookupRequest) -> dict:
        """Find complete identifiers in current authorized texts, filtered by every required tag."""
        return observed(lookup(kb, who, body))

    @api.post("/review")
    def review(who: Who, body: ReviewRequest) -> dict:
        """Check a literal field or inspect selected original media. No implicit fallback search."""
        return observed(review_evidence(kb, who, body))

    @api.post("/search", response_model=list[Hit])
    def search(who: Who, body: Search):
        """Search by query, evidence_id or both. For as_of, supply an ISO timestamp with timezone."""
        return observed(kb.search(who, **body.model_dump()))

    @api.post("/search/history", response_model=list[Hit])
    def search_history(who: Who, body: HistoryRequest):
        """Keep the first two current matches, then fill using explicit earlier questions."""
        return observed(kb.search_history(who, **body.model_dump()))

    @api.post("/search/sources", response_model=list[Hit])
    def search_sources(who: Who, body: SourceRequest):
        """Restrict to 1..6 cited sources unless other sources are explicitly requested."""
        return observed(kb.search_sources(who, **body.model_dump()))

    @api.post("/search/pages", response_model=list[Hit])
    def search_pages(who: Who, body: PageRequest):
        """Search PDF pages using passage and whole-page rankings."""
        return observed(kb.search_pages(who, **body.model_dump()))

    @api.post("/search/attachments", response_model=AttachmentResults)
    def search_with_attachments(who: Who, body: AttachmentRequest):
        """Search documents and follow explicit media links from anywhere in each revision."""
        return observed(kb.search_with_attachments(who, **body.model_dump()))

    @api.post("/search/moments", response_model=list[Moment])
    def moments(who: Who, body: MomentRequest):
        """Match one event or a short series in order and return the original segments."""
        return observed(kb.moments(who, **body.model_dump()))

    @api.post("/search/sequence", response_model=list[EventPair])
    def sequence(who: Who, body: SequenceQuery):
        """Find one ordered pair per audio or video revision. max_gap is in seconds."""
        return observed(kb.sequence(who, **body.model_dump()))

    @api.post("/search/media", response_model=list[Hit])
    def search_media(
        who: Who,
        file: UploadFile,
        query: Annotated[str, Form(max_length=4096)] = "",
        collection: Annotated[str | None, Form(min_length=1, max_length=80)] = None,
        limit: Annotated[int, Form(ge=1, le=100)] = 10,
        mode: Annotated[Literal["hybrid", "dense"], Form()] = "hybrid",
        group_by: Annotated[Literal["evidence", "document"], Form()] = "evidence",
        modalities: Annotated[str | None, Form(max_length=64)] = None,
        as_of: Annotated[str | None, Form(max_length=64)] = None,
    ):
        """Use a file as a query. Optional modalities is a comma-separated filter."""
        kinds = [m.strip() for m in modalities.split(",")] if modalities else None
        if kinds and (len(kinds) != len(set(kinds)) or len(kinds) > 5):
            raise HTTPException(422, "Expected up to five distinct modalities")
        with _stage(file, max_bytes) as (path, _label):
            return observed(
                kb.search(
                    who,
                    query,
                    media=path,
                    collection=collection,
                    limit=limit,
                    mode=mode,
                    modalities=kinds,
                    group_by=group_by,
                    as_of=as_of,
                )
            )

    @api.get("/evidence/{evidence_id}", response_model=Hit)
    def evidence(who: Who, evidence_id: str):
        return observed(kb.evidence(who, evidence_id))

    @api.put("/bindings/{text_id}/{media_id}", response_model=Binding)
    def bind_media(who: Who, text_id: str, media_id: str, body: TextRange):
        """Set the text range associated with one media segment in the same collection."""
        return kb.bind_media(who, text_id, media_id, **body.model_dump())

    @api.delete("/bindings/{text_id}/{media_id}", response_model=Removal)
    def unbind_media(who: Who, text_id: str, media_id: str):
        """Remove a connection without changing either evidence record."""
        return kb.unbind_media(who, text_id, media_id)

    @api.get("/evidence/{evidence_id}/attachments", response_model=list[Hit])
    def attachments(who: Who, evidence_id: str, limit: Limit = 5):
        """List distinct original attachments across this evidence's whole revision."""
        return kb.attachments(who, evidence_id, limit=limit)

    @api.get("/evidence/{evidence_id}/related", response_model=list[Hit])
    def related(who: Who, evidence_id: str, limit: Limit = 10):
        return kb.related(who, evidence_id, limit=limit)

    @api.get(
        "/evidence/{evidence_id}/preview",
        response_class=Response,
        responses={200: {"content": {"image/jpeg": {}}}},
    )
    def preview(who: Who, evidence_id: str):
        return Response(kb.preview(who, evidence_id), media_type="image/jpeg")

    @api.post("/answer", response_model=Answer)
    def answer(who: Who, body: ChatQuestion):
        """Ask a new question, optionally restricted to previously cited sources."""
        return observed(kb.answer(who, **body.model_dump(exclude_unset=True)))

    @api.post("/perceive", response_model=Answer)
    def perceive(who: Who, body: Review):
        """Review retrieved media, a single pin, or two to six explicitly selected segments."""
        return observed(kb.perceive(who, **body.model_dump()))

    @api.post("/perceive/media", response_model=Answer)
    def perceive_media(
        who: Who,
        file: UploadFile,
        query: Annotated[str, Form(min_length=1, max_length=4096)],
        collection: Annotated[str | None, Form(min_length=1, max_length=80)] = None,
        limit: Annotated[int, Form(ge=1, le=6)] = 4,
        evidence_id: Annotated[str | None, Form(include_in_schema=False)] = None,
        evidence_ids: Annotated[str | None, Form(include_in_schema=False)] = None,
        choices: Annotated[str | None, Form(include_in_schema=False)] = None,
    ):
        """Find similar sources using an upload and answer from those indexed sources."""
        if evidence_id is not None or evidence_ids is not None or choices is not None:
            raise HTTPException(422, "To select evidence by ID, send JSON to /api/perceive")
        with _stage(file, max_bytes) as (path, _label):
            return observed(kb.perceive(who, query, collection=collection, limit=limit, media=path))

    from .mcp_remote import bridge_router

    api.include_router(bridge_router(kb, Who))
    app.include_router(api)
    if os.getenv("OMNIMIND_LAMP_CONFIG"):
        from . import lampos

        app.include_router(lampos.router(kb))

    @app.get("/api/docs.css", include_in_schema=False)
    def docs_stylesheet() -> Response:
        return Response(_DOCS_CSS, media_type="text/css")

    @app.get("/api/docs", include_in_schema=False)
    def docs() -> HTMLResponse:
        """Offline interactive contract browser. No CDN, network calls or telemetry."""
        spec = app.openapi()
        blocks = []
        for path, routes in spec["paths"].items():
            for verb, operation in routes.items():
                blocks.append(
                    f"<details><summary><code>{verb.upper()} {escape(path)}</code> "
                    f"{escape(operation['summary'])}</summary>"
                    f"<pre>{escape(json.dumps(operation, indent=2))}</pre></details>"
                )
        models = escape(json.dumps(spec["components"]["schemas"], indent=2))
        return HTMLResponse(
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/api/docs.css">'
            f"<title>OmniMind {__version__} · API</title><main><h1>OmniMind API</h1>"
            '<p><a href="/">Knowledge desk</a> · <a href="/api/openapi.json">OpenAPI JSON</a></p>'
            "<p>Use <code>Authorization: Bearer &lt;token&gt;</code> with configured access. "
            "Local mode is loopback only. Expand a route to see its schema.</p>"
            + "".join(blocks)
            + f"<details><summary>Data models</summary><pre>{models}</pre></details></main></html>"
        )

    @app.get("/", include_in_schema=False)
    def home() -> FileResponse:
        return FileResponse(_STATIC / "index.html", media_type="text/html")

    app.mount("/static", StaticFiles(directory=_STATIC), name="static")
    return app
