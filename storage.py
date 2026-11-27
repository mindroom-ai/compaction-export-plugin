"""Path encoding, YAML serialization, and atomic file export for compaction snapshots."""

from __future__ import annotations

import hashlib
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote
from uuid import uuid4

import yaml
from mindroom.plugin_api import redact_sensitive_text, write_file_within_root

if TYPE_CHECKING:
    from mindroom.plugin_api import CompactionHookContext

_MAX_SEGMENT_LENGTH = 180
_HASH_SUFFIX_LENGTH = 16


def _safe_path_segment(value: str) -> str:
    """Encode one path component safely and bound its length below OS filename limits."""
    raw = value.strip() or "unknown"
    encoded = quote(raw, safe="")
    if encoded in {".", ".."}:
        encoded = encoded.replace(".", "%2E")
    if len(encoded) > _MAX_SEGMENT_LENGTH:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:_HASH_SUFFIX_LENGTH]
        encoded = f"{encoded[: _MAX_SEGMENT_LENGTH - _HASH_SUFFIX_LENGTH - 1]}-{digest}"
    return encoded


def _normalize_compacted_at(value: str | None) -> tuple[datetime, str]:
    """Parse ``value`` into a UTC datetime and normalized ISO-8601 UTC string."""
    parsed: datetime | None = None
    if isinstance(value, str) and value.strip():
        with suppress(ValueError, OverflowError):
            dt = datetime.fromisoformat(value.strip())
            parsed = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    if parsed is None:
        parsed = datetime.now(UTC).replace(microsecond=0)
    return parsed, parsed.isoformat().replace("+00:00", "Z")


def _relative_export_path(ctx: CompactionHookContext, timestamp: datetime) -> Path:
    room = _safe_path_segment(ctx.room_id)
    thread = "_room" if ctx.thread_id is None else _safe_path_segment(ctx.thread_id)
    name = f"{timestamp.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex}.yaml"
    if ctx.scope.kind == "team":
        return (
            Path("teams")
            / _safe_path_segment(ctx.scope.scope_id)
            / room
            / thread
            / name
        )
    return Path("compaction_exports") / room / thread / name


def _export_document(
    ctx: CompactionHookContext,
    compacted_at: str,
    *,
    include_transcript: bool,
    redact_secrets: bool,
) -> dict[str, Any]:
    summary = (
        None
        if ctx.compaction_summary is None
        else redact_sensitive_text(ctx.compaction_summary)
        if redact_secrets
        else ctx.compaction_summary
    )
    doc: dict[str, Any] = {
        "version": 1,
        "compacted_at": compacted_at,
        "correlation_id": ctx.correlation_id,
        "agent_name": ctx.agent_name,
        "scope": {
            "kind": ctx.scope.kind,
            "id": ctx.scope.scope_id,
            "key": ctx.scope.key,
        },
        "room_id": ctx.room_id,
        "thread_id": ctx.thread_id,
        "session_id": ctx.session_id,
        "turn_id": ctx.turn_id,
        "parent_turn_id": ctx.parent_turn_id,
        "requester_id": ctx.requester_id,
        "kind": ctx.kind,
        "mode": ctx.mode,
        "summary_model": ctx.summary_model,
        "token_count_before": ctx.token_count_before,
        "token_count_after": ctx.token_count_after,
        "compacted_run_count": ctx.compacted_run_count,
        "summary_encrypted": bool(
            ctx.kind == "native" and ctx.compaction_summary is None
        ),
        "summary": summary,
    }
    if include_transcript:
        doc["transcript"] = [
            {
                "role": line.role,
                "sender": line.sender,
                "display_name": line.display_name,
                "text": redact_sensitive_text(line.text)
                if redact_secrets
                else line.text,
            }
            for line in ctx.transcript
        ]
    return doc


def write_compaction_export(
    ctx: CompactionHookContext,
    *,
    root: Path,
    include_transcript: bool,
    redact_secrets: bool,
) -> Path:
    """Serialize and atomically write one compaction export file under ``root``."""
    timestamp, compacted_at = _normalize_compacted_at(ctx.compacted_at)
    relative_path = _relative_export_path(ctx, timestamp)
    doc = _export_document(
        ctx,
        compacted_at,
        include_transcript=include_transcript,
        redact_secrets=redact_secrets,
    )
    payload = yaml.safe_dump(
        doc, default_flow_style=False, sort_keys=False, allow_unicode=True
    ).encode("utf-8")
    write_file_within_root(
        root, relative_path, payload, file_mode=0o600, dir_mode=0o700
    )
    return root / relative_path


__all__ = ["write_compaction_export"]
