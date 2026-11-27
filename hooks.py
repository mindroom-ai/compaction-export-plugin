"""Hook entrypoint for the MindRoom compaction-export plugin."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from mindroom.plugin_api import EVENT_COMPACTION_AFTER, hook

from .storage import write_compaction_export

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from mindroom.plugin_api import CompactionHookContext

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _bool_setting(
    settings: Mapping[str, Any], key: str, *, default: bool, ctx: CompactionHookContext
) -> bool:
    """Parse one boolean setting safely, falling back to ``default``."""
    raw = settings.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in {0, 1}:
        return bool(raw)
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
    ctx.logger.warning(
        "Invalid boolean setting for compaction-export; using default",
        **_log_fields(ctx),
        setting=key,
        default=default,
    )
    return default


def _log_fields(ctx: CompactionHookContext) -> dict[str, Any]:
    return {
        "agent_name": ctx.agent_name,
        "scope_key": ctx.scope.key,
        "room_id": ctx.room_id,
        "thread_id": ctx.thread_id,
        "correlation_id": ctx.correlation_id,
    }


def _export_sync(
    ctx: CompactionHookContext,
    root: Path | None,
    *,
    include_transcript: bool,
    redact_secrets: bool,
) -> Path:
    return write_compaction_export(
        ctx,
        root=ctx.state_root if root is None else root,
        include_transcript=include_transcript,
        redact_secrets=redact_secrets,
    )


@hook(event=EVENT_COMPACTION_AFTER, name="compaction-export", timeout_ms=5000)
async def export_compaction(ctx: CompactionHookContext) -> None:
    """Persist each completed compaction to a collision-resistant snapshot file."""
    settings = ctx.settings or {}
    include_transcript = _bool_setting(
        settings, "include_transcript", default=False, ctx=ctx
    )
    redact_secrets = _bool_setting(settings, "redact_secrets", default=True, ctx=ctx)
    export_team = _bool_setting(
        settings, "export_team_compactions", default=True, ctx=ctx
    )

    if ctx.scope.kind == "team":
        if not export_team:
            return
        root: Path | None = None
    elif ctx.workspace_root is None:
        ctx.logger.warning(
            "Skipping compaction export: agent workspace root unavailable",
            **_log_fields(ctx),
        )
        return
    else:
        root = ctx.workspace_root

    try:
        await asyncio.to_thread(
            _export_sync,
            ctx,
            root,
            include_transcript=include_transcript,
            redact_secrets=redact_secrets,
        )
    except Exception as exc:
        ctx.logger.warning(
            "Failed to export compaction snapshot",
            **_log_fields(ctx),
            error=repr(exc),
        )


__all__ = ["export_compaction"]
