"""Read a ticket, policy or subtitle card from authenticated LampOS Agent API responses.

Pass the original backend request and the responses fetched as that same viewer.
This is a presentation helper, not an authentication or authorization service.
Never accept a transcript from an end user or turn model prose into a receipt.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .record_fields import CODE_PATTERN, Span
from .record_scope import RecordScope

_ID = re.compile("[a-f0-9]{32}")
_REASONS = {
    "ambiguous_tags",
    "missing_tags",
    "multiple_codes",
    "no_code",
    "unknown_field",
    "historical_request",
    "truncated",
    "no_match",
    "missing_field",
}


def _need(valid, part):
    if not valid:
        raise ValueError(f"Cannot display this LampOS receipt ({part})")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _same(obj, **fields):
    return isinstance(obj, dict) and all(
        k in obj and type(obj[k]) is type(v) and obj[k] == v for k, v in fields.items()
    )


def _unique(items):
    result = dict(items)
    _need(len(items) == len(result), "duplicate field")
    return result


def _object(raw):
    _need(_text(raw) and len(raw) <= 1 << 20, "tool payload")
    result = json.loads(raw, object_pairs_hook=_unique)
    _need(isinstance(result, dict), "tool object")
    return result


@dataclass(frozen=True, kw_only=True)
class _Exchange:
    arguments: dict
    result: dict


@dataclass(frozen=True, kw_only=True)
class _Turn:
    """Expected identity and request for one fresh GROUP session, from the backend."""

    app_id: str
    agent_id: str
    user_id: str
    actor_id: str
    external_session_key: str
    external_message_id: str
    question: str
    agent_version: int | None = None

    def __post_init__(self):
        _need(
            all(
                _text(x)
                for x in (
                    self.app_id,
                    self.agent_id,
                    self.user_id,
                    self.actor_id,
                    self.external_session_key,
                    self.external_message_id,
                    self.question,
                )
            )
            and len(self.question) <= 1024,
            "request",
        )
        if self.agent_version is not None:
            _need(type(self.agent_version) is int and self.agent_version > 0, "agent version")

    def card(self, *, receipt: dict, session: dict, run: dict, events: list[dict]) -> dict:
        """Return a JSON-ready card, or raise ValueError without displaying an uncertain turn."""
        try:
            self._identity(receipt, session, run)
            pairs = self._exchanges(receipt, events)
            _need(pairs[0].arguments == self._arguments(), "tool arguments")
            return self._render(*pairs)
        except (
            AttributeError,
            IndexError,
            KeyError,
            TypeError,
            RecursionError,
            json.JSONDecodeError,
        ):
            raise ValueError("Incomplete LampOS receipt data") from None

    def _identity(self, receipt, session, run):
        event_count = 2 + 2 * len(self._tools)
        _need(
            _same(receipt, seq_no=1, delivery_mode="TRIGGER_RUN", duplicate=False)
            and all(_text(receipt[x]) for x in ("event_id", "session_id", "run_id")),
            "receipt",
        )
        _need(
            _same(
                session,
                id=receipt["session_id"],
                app_id=self.app_id,
                agent_id=self.agent_id,
                external_session_key=self.external_session_key,
                topology="GROUP",
                status="ACTIVE",
                kind="TASK_SUBSESSION",
                active_head_seq_no=event_count,
                last_seq_no=event_count,
                fork_point_seq_no=0,
                lineage_revision=0,
            )
            and not any(
                session.get(k)
                for k in ("forked_from_session_id", "parent_session_id", "spawned_from_event_id")
            )
            and _text(session["dot_id"]),
            "fresh session",
        )
        if self.agent_version is not None:
            _need(_same(session, agent_version=self.agent_version), "agent version")
        _need(
            _same(
                session["viewer"],
                app_id=self.app_id,
                user_id=self.user_id,
                tenant_id=f"app.{self.app_id}",
                actor_id=self.actor_id,
                actor_type="HUMAN",
            ),
            "viewer",
        )
        _need(
            _same(
                run,
                id=receipt["run_id"],
                session_id=receipt["session_id"],
                dot_id=session["dot_id"],
                origin="USER_TURN",
                run_kind="TURN",
                status="COMPLETED",
                origin_event_seq=1,
                trigger_external_message_id=self.external_message_id,
            ),
            "completed run",
        )

    def _exchanges(self, receipt, events):
        steps = (("assistant", "TOOL"), ("tool", "TOOL")) * len(self._tools)
        order = (("user", "TEXT"), *steps, ("assistant", "TEXT"))
        _need(isinstance(events, list) and len(events) == len(order), "event count")
        for n, (e, (role, modality)) in enumerate(zip(events, order, strict=True), 1):
            # Business events can omit run_id. The run links back to the first external message.
            _need(
                _same(e, session_id=receipt["session_id"], seq_no=n, role=role, modality=modality)
                and _text(e["id"])
                and e.get("run_id", "") in ("", receipt["run_id"])
                and not any(
                    e.get(k)
                    for k in (
                        "source_session_id",
                        "personal_pulse",
                        "proactive",
                        "media",
                        "call",
                        "subtype",
                        "covered_through",
                    )
                ),
                "history",
            )
            if role == "assistant":
                _need(
                    _same(
                        e["participant"],
                        actor_type="AGENT",
                        actor_id=self.agent_id,
                        reply_to_external_message_id=self.external_message_id,
                    ),
                    "agent",
                )
        _need(len({e["id"] for e in events}) == len(events), "duplicate event")
        user, final = events[0], events[-1]
        _need(
            _same(
                user,
                id=receipt["event_id"],
                text=self.question,
                external_message_id=self.external_message_id,
            )
            and _same(user["participant"], actor_id=self.actor_id, actor_type="HUMAN")
            and not user.get("tool")
            and not user.get("bot_hop_count")
            and not user["participant"].get("reply_to_external_message_id"),
            "question",
        )
        _need(not final.get("tool"), "unexpected final tool")
        pairs, used = [], set()
        for name, proposal, result in zip(self._tools, events[1:-1:2], events[2:-1:2], strict=True):
            _need(
                not result.get("participant") and not result.get("external_message_id"),
                "unexpected event",
            )
            request, reply = proposal["tool"], result["tool"]
            _need(
                not request.get("ToolCallID")
                and not reply.get("ToolCalls")
                and len(request["ToolCalls"]) == 1
                and len(reply["Parts"]) == 1,
                "call count",
            )
            call, part = request["ToolCalls"][0], reply["Parts"][0]
            _need(
                _same(call, Name=name) and _text(call["ID"]) and call["ID"] not in used,
                "tool call",
            )
            used.add(call["ID"])
            _need(_same(reply, ToolCallID=call["ID"]) and not part.get("ImageURL"), "tool response")
            pairs.append(
                _Exchange(arguments=_object(call["Arguments"]), result=_object(part["Text"]))
            )
        return pairs


@dataclass(frozen=True, kw_only=True)
class TicketTurn(_Turn):
    """One support question, passed to the ticket tool verbatim."""

    code: str | None = None
    collection: str | None = None
    required_tags: tuple[str, ...] | list[str] = ()
    field: str | None = None

    _tools = ("omnimind_ticket",)

    def __post_init__(self):
        from .ticket import TicketRequest

        super().__post_init__()
        _need(isinstance(self.required_tags, (tuple, list)), "ticket tags")
        object.__setattr__(self, "required_tags", tuple(self.required_tags))
        TicketRequest.model_validate(self._arguments())

    def _arguments(self):
        args = {"question": self.question}
        for name in ("code", "collection", "field"):
            value = getattr(self, name)
            if value is not None:
                args[name] = value
        if self.required_tags:
            args["required_tags"] = list(self.required_tags)
        return args

    @staticmethod
    def _render(ticket):
        return _card(ticket.result, ticket.arguments)


@dataclass(frozen=True, kw_only=True)
class PolicyTurn(_Turn):
    """One policy question with the exact fields and filters chosen by the backend."""

    code: str
    department: str
    on: str
    field: str
    collection: str | None = None
    required_tags: tuple[str, ...] | list[str] = ()

    _tools = ("omnimind_policy",)

    def __post_init__(self):
        from .policy import PolicyRequest

        super().__post_init__()
        _need(isinstance(self.required_tags, (tuple, list)), "policy tags")
        # Snapshot the backend's filters, including arrays read from a saved JSON turn.
        object.__setattr__(self, "required_tags", tuple(self.required_tags))
        PolicyRequest.model_validate(self._arguments())

    def _arguments(self):
        args = dict(code=self.code, department=self.department, on=self.on, field=self.field)
        if self.collection is not None:
            args["collection"] = self.collection
        if self.required_tags:
            args["required_tags"] = list(self.required_tags)
        return args

    @staticmethod
    def _render(policy):
        from .lampos_policy import policy_card

        return policy_card(policy.result, policy.arguments)


@dataclass(frozen=True, kw_only=True)
class QuoteTurn(_Turn):
    """One named literal subtitle hit, reopened by its exact evidence ID in the same turn."""

    phrase: str
    voice: str
    collection: str | None = None
    required_tags: tuple[str, ...] | list[str] = ()
    channel: str | None = None

    _tools = ("omnimind_quotes", "omnimind_evidence")

    def __post_init__(self):
        from .moment_quotes import MomentQuoteRequest

        super().__post_init__()
        _need(_text(self.voice) and self.channel in (None, "subtitle"), "subtitle selection")
        _need(isinstance(self.required_tags, (tuple, list)), "subtitle tags")
        object.__setattr__(self, "required_tags", tuple(self.required_tags))
        MomentQuoteRequest.model_validate(self._arguments())

    def _arguments(self):
        args = {"phrase": self.phrase, "voice": self.voice}
        if self.channel is not None:
            args["channel"] = self.channel
        if self.collection is not None:
            args["collection"] = self.collection
        if self.required_tags:
            args["required_tags"] = list(self.required_tags)
        return args

    @staticmethod
    def _render(located, opened):
        from .lampos_quotes import quote_card

        return quote_card(located.arguments, located.result, opened.arguments, opened.result)


def _span(row, name="quote"):
    a, b = row[name + "_start"], row[name + "_end"]
    _need(
        _text(row[name]) and type(a) is type(b) is int and 0 <= a < b and b - a == len(row[name]),
        "offsets",
    )
    return Span(a, row[name])


def _quad(points):
    _need(
        isinstance(points, list)
        and len(points) == 4
        and all(
            isinstance(p, list)
            and len(p) == 2
            and all(type(x) in (int, float) and 0 <= x <= 1 for x in p)
            for p in points
        ),
        "page coordinates",
    )
    return [p.copy() for p in points]


def _location(row, *, pdf):
    line = _span(row)
    result = dict(quote=line.text, quote_start=line.start, quote_end=line.end)
    if pdf:
        result["quad"] = _quad(row["quad"])
    return result


def _scope_details(row, tags, code, *, table):
    # Keep just the printed declarations, with positions in this revision.
    source = row["scope"]
    _need(isinstance(source, dict) and source and source.keys() <= {"model", "version"}, "scope")
    selector = RecordScope(tags, tags)
    details = {}
    for kind, item in source.items():
        saved = _location(item, pdf=table)
        value = item["value"]
        _need(_text(value), "scope value")
        if table:
            saved["header"] = _location(item["header"], pdf=True)
            _need(
                saved["quote"] == value and selector.classify(saved["header"]["quote"]) == kind,
                "scope column",
            )
        else:
            label = selector.declaration(_span(item), code)
            _need(label and label.kind == kind and label.value == value, "scope declaration")
        details[kind] = dict(saved, value=value)
    _need(selector.accepts(**{k: v["value"] for k, v in details.items()}), "scope tags")
    return details


def _citation(row, code, field, collection, tags):
    _need(
        all(_ID.fullmatch(row[key]) for key in ("document_id", "evidence_id"))
        and all(
            _text(row[key])
            for key in ("title", "collection", "created_at", "modality", "value", "quote")
        )
        and type(row["version"]) is int
        and row["version"] >= 1
        and row["code"].lower() == code.lower()
        and (collection is None or row["collection"] == collection),
        "citation",
    )
    _span(row, "code")
    _span(row)
    if "table" in row:
        _need(
            row["modality"] == "pdf"
            and type(row["page"]) is int
            and row["page"] > 0
            and row["quote"] == row["value"]
            and row["table"]["header"]["quote"].strip() == field,
            "table value",
        )
    else:
        match = re.fullmatch(rf"\s*{re.escape(field)}\s*[:：=]\s*(.+?)\s*", row["quote"])
        _need(match and match[1] == row["value"], "quoted value")
    result = {
        k: row[k]
        for k in (
            "document_id",
            "evidence_id",
            "title",
            "collection",
            "created_at",
            "version",
            "modality",
            "page",
            "value",
            "quote",
            "quote_start",
            "quote_end",
            "code",
            "code_start",
            "code_end",
        )
    }
    if "table" in row:
        grid = row["table"]
        result["table"] = dict(
            header=_location(grid["header"], pdf=True),
            code_quad=_quad(grid["code_quad"]),
            value_quad=_quad(grid["value_quad"]),
        )
    if "scope" in row:
        result["scope"] = _scope_details(row, tags, code, table="table" in row)
    return result


def _card(tool, arguments):
    filters = {k: v for k, v in arguments.items() if k != "question"}
    field = filters.get("field", "处理办法")
    status, reason = tool["status"], tool["reason"]
    answer, rows, missing = tool["answer"], tool["citations"], tool["missing_ids"]
    _need(
        _same(tool, field=field, expected=None)
        and tool.get("requested", {}) == filters
        and isinstance(rows, list)
        and len(rows) <= 48
        and isinstance(missing, list)
        and len(missing) <= 6
        and all(_ID.fullmatch(k) for k in missing),
        "ticket shape",
    )
    if status == "insufficient":
        _need(
            reason in _REASONS
            and answer == ""
            and (bool(missing) if reason == "missing_field" else not missing and not rows),
            "insufficient result",
        )
        return dict(status=status, reason=reason, answer="", citations=[])
    code, tags = tool["code"], tool["required_tags"]
    required = filters.get("required_tags", [])
    _need(
        _text(code)
        and 2 <= len(code) <= 64
        and re.fullmatch(CODE_PATTERN, code)
        and isinstance(tags, list)
        and 2 <= len(tags) <= 8
        and all(_text(t) for t in tags)
        and len(tags) == len(set(tags))
        and ("code" not in filters or code == filters["code"])
        and tags[: len(required)] == required
        and reason == status,
        "ticket scope",
    )
    citations = [_citation(row, code, field, filters.get("collection"), tags) for row in rows]
    values = {row["value"] for row in citations}
    _need(
        (status == "consistent" and _text(answer) and not missing and values == {answer})
        or (status == "conflict" and answer == "" and len(values) > 1),
        "decision",
    )
    return dict(
        status=status,
        reason=reason,
        answer=answer,
        code=code,
        required_tags=list(tags),
        field=tool["field"],
        citations=citations,
    )
