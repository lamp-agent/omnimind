"""Command line for owners of a local data directory."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from .config import Access, default_principal, existing_home, home

app = typer.Typer(no_args_is_help=True, help="OmniMind · multimodal evidence search")
Library = Annotated[str | None, typer.Option("--collection", "-c")]
Count = Annotated[int, typer.Option("--limit", "-n", min=1, max=100)]
RequireExisting = Annotated[
    bool, typer.Option("--require-existing", help="Check for an existing catalog before startup.")
]


@app.callback(invoke_without_command=True)
def options(
    version: Annotated[
        bool, typer.Option("--version", help="Show the installed version and exit.")
    ] = False,
):
    if version:
        typer.echo(f"OmniMind {__version__}")
        raise typer.Exit()


def _kb(*, create=False):
    from .core import KnowledgeBase

    return KnowledgeBase(home() if create else existing_home())


def _who():
    access = Access()
    if access.local:
        return default_principal()
    return access.authorize(os.getenv("OMNIMIND_TOKEN"))


def output(value):
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


@app.command()
def status(require_existing: RequireExisting = False):
    """Inspect authorized collections and the active encoder."""
    from .answer import reader_mode

    who = _who()
    kb = _kb(create=not require_existing)
    output(
        dict(
            version=__version__,
            tenant=who.tenant,
            encoder=kb.encoder.name,
            enrichment=kb.enricher.name,
            photo_input=kb.photo_status(who),
            answer_reader=reader_mode(),
            sound_index=kb.sound.status(kb, who),
            totals=kb.stats(who),
            collections=kb.collections(who),
        )
    )


@app.command("cache-plan")
def plan_cache(
    collection: Library = None,
    cache_mb: Annotated[
        int | None, typer.Option("--cache-mb", min=0, help="Try this RAM budget in MiB.")
    ] = None,
    spill_mb: Annotated[
        int | None,
        typer.Option("--spill-mb", min=0, max=65536, help="Try this temporary file budget in MiB."),
    ] = None,
):
    """Estimate exact vector cache coverage for one current search without loading models."""
    from .cache_plan import cache_plan

    who = _who()
    output(cache_plan(existing_home(), who, collection, cache_mb=cache_mb, spill_mb=spill_mb))


@app.command("audio-index")
def audio_index(collection: Library = None, history: bool = False):
    """Populate the optional sound index in an existing library. Safe to resume."""
    from .audio_index import SoundIndex
    from .storage import Catalog

    who = _who()
    if not who.write:
        raise PermissionError("A write grant is required to index audio")

    root = existing_home()

    def progress(n):
        if n and n % 160 == 0:
            typer.echo(f"Indexed {n} sound windows", err=True)

    output(
        SoundIndex(mode="clap").fill(
            Catalog(root), who, collection, history=history, progress=progress
        )
    )


@app.command()
def verify(
    collection: Library = None,
    quick: bool = False,
    require_nonempty: Annotated[
        bool, typer.Option("--require-nonempty", help="Fail if no revisions are visible.")
    ] = False,
):
    """Verify visible revisions, originals and indexes. Quick mode skips hashes and norms."""
    from .verify import verify as inspect_library

    report = inspect_library(
        home(), _who(), collection, quick=quick, require_nonempty=require_nonempty
    )
    output(report)
    if not report["ok"]:
        raise typer.Exit(2)


@app.command("sync-folder")
def sync_directory(
    folder: Annotated[Path, typer.Argument(help="Source directory. Symbolic links are excluded.")],
    collection: Annotated[str, typer.Option("--collection", "-c")],
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview changes without publishing.")
    ] = False,
    watch: Annotated[
        float | None, typer.Option("--watch", min=1, help="Seconds to wait between passes.")
    ] = None,
    retire_missing: Annotated[
        bool, typer.Option("--retire-missing", help="Withdraw missing files, keeping history.")
    ] = False,
    allow_empty: Annotated[
        bool, typer.Option("--allow-empty", help="Allow withdrawal when the source is empty.")
    ] = False,
    resume: Annotated[
        bool,
        typer.Option("--resume", help="Require prior sync of this folder, tenant and collection."),
    ] = False,
):
    """Publish changed files in one folder. Missing files stay current by default."""
    from contextlib import closing, nullcontext

    from .folder_sync import catalog_exists, sync_folder, watch_folder
    from .storage import scope

    if dry_run and watch is not None:
        raise typer.BadParameter("Choose --dry-run or --watch")
    if allow_empty and not retire_missing:
        raise typer.BadParameter("--allow-empty requires --retire-missing")
    who = _who()
    if not who.write:
        raise PermissionError("Read-only grant")
    scope(who, collection)
    root = folder.resolve()
    data = home().resolve()
    if root.is_relative_to(data) or data.is_relative_to(root):
        raise ValueError("Keep the source folder and index in separate directory trees")

    def reauthorize():
        active = _who()
        if active != who:
            raise PermissionError("Folder sync grant changed")
        return active

    options = dict(tags=tag, retire_missing=retire_missing, allow_empty=allow_empty, resume=resume)
    # Opening a writable KnowledgeBase binds even an empty catalog to its encoder.
    first_preview = dry_run and not resume and not catalog_exists(data)
    with nullcontext(data) if first_preview else closing(_kb(create=not resume)) as kb:
        if watch is None:
            report = sync_folder(
                kb, who, folder, collection, dry_run=dry_run, authorize=reauthorize, **options
            )
            output(report)
            if not report["ok"]:
                raise typer.Exit(1)
        else:
            for report in watch_folder(
                kb, reauthorize, folder, collection, interval=watch, **options
            ):
                typer.echo(json.dumps(report, ensure_ascii=False, allow_nan=False))


@app.command()
def backup(destination: Path):
    """Create a verified snapshot of the entire local library in a new directory."""
    from .recovery import backup as snapshot

    output(snapshot(home(), destination))


@app.command()
def restore(snapshot: Path, destination: Path):
    """Restore a trusted snapshot into a new directory without changing the active library."""
    from .recovery import restore as recover

    output(recover(snapshot, destination))


@app.command()
def ingest(
    paths: Annotated[list[Path], typer.Argument(exists=True)],
    collection: Library = "inbox",
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
    source: str | None = None,
):
    """Index files or directory trees. Reusing a source publishes a revision."""
    from .media import SUPPORTED_EXTENSIONS

    who = _who()
    if not who.write:
        raise PermissionError("Read-only grant")
    if source and (len(paths) != 1 or paths[0].is_dir()):
        raise ValueError("--source requires exactly one file")
    kb = _kb(create=True)
    errors = 0
    total = 0
    for entry in paths:
        if entry.is_symlink():
            raise ValueError("Choose a file or directory, not a symlink")
        folder = entry.is_dir()
        if folder and entry.resolve().is_relative_to(kb.root):
            raise ValueError("Input tree must be outside the index directory")
        for path in sorted(entry.rglob("*")) if folder else [entry]:
            if folder and (
                path.is_symlink()
                or not path.is_file()
                or path.suffix.lower() not in SUPPORTED_EXTENSIONS
                or any(p.startswith(".") for p in path.relative_to(entry).parts)
                or path.resolve().is_relative_to(kb.root)
            ):
                continue
            origin = entry.name + "/" + path.relative_to(entry).as_posix() if folder else source
            try:
                record = kb.ingest(who, path, collection or "inbox", tags=tag, source=origin)
                total += 1
                typer.echo(json.dumps(record, ensure_ascii=False))
            except (OSError, ValueError, RuntimeError) as exc:
                errors += 1
                typer.echo(f"{path.name}: {exc}", err=True)
    if errors or not total:
        typer.echo(f"{total} indexed, {errors} failed", err=True)
        raise typer.Exit(1)


@app.command()
def demo():
    """Run an offline support case in an isolated temporary library."""
    from .support_demo import run_demo

    output(run_demo())


@app.command()
def tour(
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8766,
    check: Annotated[
        bool, typer.Option("--check", help="Check all five example formats and exit.")
    ] = False,
):
    """Open a temporary, read-only workspace on loopback using only the bundled exhibits."""
    from ._tour import launch

    report = launch(port, check)
    if report is not None:
        output(report)


@app.command("mcp-check")
def check_mcp(
    code: Annotated[
        str | None, typer.Option("--code", help="Look up this code and reopen a current citation.")
    ] = None,
    collection: Library = None,
    expect_evidence: Annotated[
        str | None,
        typer.Option(
            "--expect-evidence",
            help="Require this evidence ID among the first ten results for --code.",
        ),
    ] = None,
):
    """Test the read-only MCP bridge to an existing shared service without an AI client."""
    from .mcp_check import check_bridge

    result = check_bridge(code, collection, expect_evidence)
    output(result)
    if not result["ok"]:
        raise typer.Exit(2)


@app.command("lookup")
def lookup_code(
    code: str,
    collection: Library = None,
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, max=10)] = 5,
    require_hit: Annotated[
        bool, typer.Option("--require-hit", help="Exit with status 2 if no result is returned.")
    ] = False,
    expect_evidence: Annotated[
        str | None,
        typer.Option("--expect-evidence", help="Require this evidence ID in the returned hits."),
    ] = None,
):
    """Find a complete product code in current indexed text. Repeat --tag to require all tags."""
    from .evidence_review import LookupRequest, lookup
    from .storage import Catalog

    request = LookupRequest(code=code, collection=collection, required_tags=tag, limit=limit)
    who = _who()
    report = lookup(Catalog(existing_home()), who, request)
    output(report)
    hits = report["hits"]
    if expect_evidence is not None and not any(h["evidence_id"] == expect_evidence for h in hits):
        typer.echo("Expected evidence ID was not in the returned hits.", err=True)
        raise typer.Exit(2)
    if require_hit and not hits:
        typer.echo("Expected at least one matching code.", err=True)
        raise typer.Exit(2)


@app.command("review")
def review_selected(
    evidence_ids: Annotated[list[str], typer.Argument()],
    field: str | None = None,
    code: Annotated[
        str | None, typer.Option(help="Bind the field to this record identifier.")
    ] = None,
    expected: str | None = None,
    question: str | None = None,
    require_channel: Annotated[
        list[str] | None,
        typer.Option(
            "--require-channel", help="Require cited media from this channel. Can be repeated."
        ),
    ] = None,
    collection: Library = None,
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
):
    """Check a --field across selected texts, or ask a --question about original media."""
    from .evidence_review import ReviewRequest, review_evidence
    from .storage import Catalog

    request = ReviewRequest(
        evidence_ids=evidence_ids,
        code=code,
        field=field,
        expected=expected,
        question=question,
        require_channels=require_channel,
        collection=collection,
        required_tags=tag,
    )
    who = _who()
    output(review_evidence(Catalog(existing_home()), who, request))


@app.command("policy")
def policy(
    code: Annotated[str, typer.Argument()],
    department: Annotated[str, typer.Option("--department")],
    on: Annotated[str, typer.Option("--on", help="Business date YYYY-MM-DD")],
    field: Annotated[str, typer.Option("--field")],
    collection: Library = None,
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
):
    """Check an explicitly dated policy for one department, citing the relevant lines."""
    from .policy import PolicyRequest, resolve_policy
    from .storage import Catalog

    request = PolicyRequest(
        code=code,
        department=department,
        on=on,
        field=field,
        collection=collection,
        required_tags=tag,
    )
    who = _who()
    output(resolve_policy(Catalog(existing_home()), who, request))


@app.command("ticket")
def ticket(
    question: Annotated[str, typer.Argument()],
    collection: Library = None,
    code: str | None = None,
    field: str | None = None,
    expected: str | None = None,
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
):
    """Check one support question against records for a model and firmware version."""
    from .storage import Catalog
    from .ticket import TicketRequest, resolve_ticket

    request = TicketRequest(
        question=question,
        collection=collection,
        code=code,
        field=field,
        expected=expected,
        required_tags=tag,
    )
    who = _who()
    output(resolve_ticket(Catalog(existing_home()), who, request))


@app.command("quotes")
def timed_quotes(
    phrase: Annotated[str, typer.Argument()],
    collection: Library = None,
    channel: str = "any",
    voice: Annotated[
        str | None, typer.Option(help="Exact WebVTT voice label, case sensitive")
    ] = None,
    match: Annotated[
        str, typer.Option(help="literal, words (English pauses) or han (Chinese script variants)")
    ] = "literal",
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
    evidence_id: Annotated[list[str] | None, typer.Option("--evidence-id")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, max=20)] = 5,
):
    """Locate a phrase in timed speech or subtitles and return the original text."""
    from .moment_quotes import MomentQuoteRequest, locate_quotes
    from .storage import Catalog

    request = MomentQuoteRequest(
        phrase=phrase,
        match=match,
        collection=collection,
        channel=channel,
        voice=voice,
        required_tags=tag,
        evidence_ids=evidence_id,
        limit=limit,
    )
    who = _who()
    output(locate_quotes(Catalog(existing_home()), who, request))


@app.command("regions")
def regions(
    evidence_id: Annotated[str, typer.Argument()],
    quote: Annotated[str, typer.Argument()],
    quote_start: int | None = None,
    quote_end: int | None = None,
):
    """Locate a quoted passage on its source PDF page or OCR image."""
    from .regions import RegionRequest, locate_regions
    from .storage import Catalog

    request = RegionRequest(quote=quote, quote_start=quote_start, quote_end=quote_end)
    who = _who()
    output(locate_regions(Catalog(existing_home()), who, evidence_id, request))


@app.command()
def search(
    query: Annotated[str, typer.Argument()] = "",
    collection: Library = None,
    limit: Count = 10,
    media: Path | None = None,
    mode: str = "hybrid",
    evidence_id: str | None = None,
    modality: Annotated[list[str] | None, typer.Option("--modality")] = None,
    group_by: str = "evidence",
    as_of: str | None = None,
):
    """Find evidence by text, a media file, or an existing evidence ID."""
    who = _who()
    output(
        _kb().search(
            who,
            query,
            collection=collection,
            modalities=modality,
            media=media,
            group_by=group_by,
            mode=mode,
            limit=limit,
            as_of=as_of,
            evidence_id=evidence_id,
        )
    )


@app.command()
def page_index(collection: Library = None):
    """Add separate PDF page image and text vectors. Safe to resume."""
    from .page_index import build_page_index

    who = _who()
    if not who.write:
        raise PermissionError("A write grant is required to index PDF pages")
    output(build_page_index(_kb(), who, collection=collection))


@app.command()
def search_history(
    query: str,
    prior: Annotated[
        list[str],
        typer.Option(
            "--prior", help="Earlier user question. Repeat up to three times, oldest first."
        ),
    ],
    collection: Library = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, max=10)] = 5,
):
    """Search using the current question and explicitly supplied earlier questions."""
    who = _who()
    output(
        _kb().search_history(who, query, prior_questions=prior, collection=collection, limit=limit)
    )


@app.command()
def search_sources(
    query: str,
    context: Annotated[
        list[str],
        typer.Option(
            "--context", help="One earlier evidence ID per source. Repeat for up to six files."
        ),
    ],
    collection: Library = None,
    limit: Count = 5,
    include_other_sources: Annotated[
        bool,
        typer.Option(
            "--include-other-sources",
            help="Also search other authorized sources in this collection.",
        ),
    ] = False,
):
    """Search the current sources of previous citations."""
    who = _who()
    output(
        _kb().search_sources(
            who,
            query,
            context_ids=context,
            collection=collection,
            limit=limit,
            include_other_sources=include_other_sources,
        )
    )


@app.command()
def search_pages(query: str, collection: Library = None, limit: Count = 5):
    """Search authorized PDFs and return at most one passage per page."""
    who = _who()
    output(_kb().search_pages(who, query, collection=collection, limit=limit))


@app.command()
def search_attachments(
    query: str,
    collection: Library = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, max=20)] = 5,
    attachment_limit: Annotated[int, typer.Option("--attachment-limit", min=1, max=10)] = 5,
):
    """Search documents and their explicitly linked media files."""
    who = _who()
    output(
        _kb().search_with_attachments(
            who, query, collection=collection, limit=limit, attachment_limit=attachment_limit
        )
    )


@app.command()
def attachments(evidence_id: str, limit: Count = 5):
    """Follow media references across a current document."""
    from .storage import Catalog

    who = _who()
    output(Catalog(existing_home()).attachments(who, evidence_id, limit=limit))


@app.command()
def moments(
    query: str,
    collection: Library = None,
    max_gap: float = 3,
    min_query_score: Annotated[float | None, typer.Option(min=0, max=1)] = None,
    limit: Count = 5,
    as_of: str | None = None,
):
    """Search audio and video for a short sequence described in one sentence."""
    who = _who()
    output(
        _kb().moments(
            who,
            query,
            collection=collection,
            max_gap=max_gap,
            min_query_score=min_query_score,
            limit=limit,
            as_of=as_of,
        )
    )


@app.command()
def sequence(
    first: str,
    then: str,
    collection: Library = None,
    max_gap: float = 60,
    limit: Count = 10,
    as_of: str | None = None,
):
    """Find two separate audio or video events in chronological order."""
    who = _who()
    output(
        _kb().sequence(
            who, first, then, collection=collection, max_gap=max_gap, limit=limit, as_of=as_of
        )
    )


@app.command()
def ask(
    query: str,
    collection: Library = None,
    limit: Count = 6,
    context: Annotated[
        list[str] | None,
        typer.Option(
            "--context",
            help="Restrict to the source of this current evidence ID. Repeat for up to six files.",
        ),
    ] = None,
):
    """Return an answer with inspectable citations or abstain."""
    who = _who()
    output(_kb().answer(who, query, collection=collection, limit=limit, context_ids=context))


@app.command()
def perceive(
    query: str,
    collection: Library = None,
    media: Path | None = None,
    evidence_id: str | None = None,
    choice: Annotated[
        list[str] | None, typer.Option("--choice", help="Repeat for each allowed comparison label.")
    ] = None,
    compare: Annotated[
        list[str] | None,
        typer.Option("--compare", help="Repeat for 2 to 6 exact media evidence IDs."),
    ] = None,
    limit: int = 4,
):
    """Ask a configured multimodal model about authorized original evidence."""
    who = _who()
    output(
        _kb().perceive(
            who,
            query,
            collection=collection,
            media=media,
            evidence_id=evidence_id,
            evidence_ids=compare or None,
            choices=choice or None,
            limit=limit,
        )
    )


@app.command()
def evidence(identifier: str, related: bool = False):
    """Resolve an evidence ID or show adjacent and linked evidence."""
    from .storage import Catalog

    who = _who()
    kb = Catalog(existing_home())
    output(kb.related(who, identifier) if related else kb.evidence(who, identifier))


def _binding_catalog():
    from .storage import Catalog

    who = _who()
    if not who.write:
        raise PermissionError("Read-only grant")
    return Catalog(existing_home()), who


@app.command("bind-media")
def bind_media(
    text_id: str,
    media_id: str,
    start: Annotated[int, typer.Option(min=0)],
    end: Annotated[int, typer.Option(min=1)],
):
    """Set a half-open range of text code points for a specific media segment."""
    catalog, who = _binding_catalog()
    output(catalog.bind_media(who, text_id, media_id, start=start, end=end))


@app.command("unbind-media")
def unbind_media(text_id: str, media_id: str):
    """Remove a text-to-media binding. Preserve both source files."""
    catalog, who = _binding_catalog()
    output(catalog.unbind_media(who, text_id, media_id))


@app.command()
def versions(identifier: str):
    """List revisions of a source, newest first."""
    from .storage import Catalog

    who = _who()
    output(Catalog(existing_home()).versions(who, identifier))


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8765, require_existing: RequireExisting = False):
    """Start the API and web workspace. Non-loopback binds require access control."""
    from .http_runtime import run_server
    from .server import create_app

    if host != "localhost" and not ip_address(host).is_loopback and Access().local:
        raise ValueError("Set OMNIMIND_ACCESS_FILE before binding a network interface")
    run_server(create_app(require_existing=require_existing), host=host, port=port)


@app.command()
def grant(
    tenant: str,
    subject: str,
    collection: Annotated[list[str], typer.Option("--collection", "-c")],
    write: bool = False,
):
    """Print one new application token and a separately storable digest grant, once."""
    from .storage import check_collection

    for name in collection:
        if name != "*":
            check_collection(name)
    if not tenant.strip() or not subject.strip():
        raise ValueError("Tenant and subject required")
    token = secrets.token_urlsafe(32)
    output(
        {
            "token": token,
            "access_file": {
                "tokens": [
                    {
                        "sha256": hashlib.sha256(token.encode()).hexdigest(),
                        "tenant": tenant,
                        "subject": subject,
                        "collections": collection,
                        "write": write,
                    }
                ]
            },
        }
    )


def main():
    try:
        app()
    except (ValueError, KeyError, PermissionError, RuntimeError, OSError) as exc:
        typer.echo(f"OmniMind: {exc}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
