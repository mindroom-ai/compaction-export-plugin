# ruff: noqa: INP001
"""Unit tests for compaction export path encoding, YAML schema, and confinement."""

from __future__ import annotations

import errno
import importlib
import re
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml
from mindroom.plugin_api import CompactionHookContext, TranscriptLine

if TYPE_CHECKING:
    from collections.abc import Callable

PACKAGE_NAME = (
    f"mindroom_plugin_{Path(__file__).resolve().parents[1].name.replace('-', '_')}"
)
storage = importlib.import_module(f"{PACKAGE_NAME}.storage")

_SAMPLE_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz1234"  # noqa: S105
type ContextFactory = Callable[..., CompactionHookContext]


def _write(
    ctx: CompactionHookContext,
    root: Path,
    *,
    transcript: bool = False,
    redact: bool = True,
) -> Path:
    return storage.write_compaction_export(
        ctx, root=root, include_transcript=transcript, redact_secrets=redact
    )


def test_safe_path_segment_encoding_and_bounds() -> None:
    """Path segments escape slashes/dots safely and cap length without collisions."""
    assert (
        storage._safe_path_segment("!room:mindroom.chat") == "%21room%3Amindroom.chat"
    )
    assert storage._safe_path_segment("$thread-1") == "%24thread-1"
    assert storage._safe_path_segment(".") == "%2E"
    assert storage._safe_path_segment("..") == "%2E%2E"
    assert storage._safe_path_segment(" .. ") == "%2E%2E"
    assert "/" not in storage._safe_path_segment("../secret/path")
    assert storage._safe_path_segment("   ") == "unknown"

    long_a = storage._safe_path_segment("x" * 220 + "a")
    long_b = storage._safe_path_segment("x" * 220 + "b")
    assert len(long_a) <= 180
    assert len(long_b) <= 180
    assert long_a != long_b


def test_normalize_compacted_at_formats_and_fallback() -> None:
    """Timestamps normalize to UTC ISO-8601 and fall back to current UTC when invalid."""
    expected = (datetime(2026, 11, 27, 18, 30, 5, tzinfo=UTC), "2026-11-27T18:30:05Z")
    assert storage._normalize_compacted_at("2026-11-27T18:30:05Z") == expected
    assert storage._normalize_compacted_at("2026-11-27T10:30:05-08:00") == expected
    for invalid in (
        None,
        "",
        "not-a-timestamp",
        "0001-01-01T00:00:00+01:00",
        "9999-12-31T23:59:59-01:00",
    ):
        dt_now, iso_now = storage._normalize_compacted_at(invalid)
        assert dt_now.tzinfo == UTC
        assert iso_now.endswith("Z")
        assert abs((datetime.now(UTC) - dt_now).total_seconds()) < 10


@pytest.mark.parametrize("inherit_setgid", [False, True], ids=["default", "setgid"])
def test_agent_export_schema_permissions_and_room_level(
    make_context: ContextFactory, tmp_path: Path, inherit_setgid: bool
) -> None:
    """Agent exports use schema v1, private modes, and _room for room sessions."""
    ws = tmp_path / "workspace"
    if inherit_setgid:
        ws.mkdir()
        ws.chmod(0o700 | stat.S_ISGID)

    written = _write(make_context(workspace_root=ws, parent_turn_id="turn-0"), ws)
    rel = written.relative_to(ws)
    assert rel.parts[:3] == (
        "compaction_exports",
        "%21room%3Amindroom.chat",
        "%24thread-root",
    )
    assert re.fullmatch(r"20261127T183005Z-[0-9a-f]{32}\.yaml", rel.name)
    assert stat.S_IMODE(written.stat().st_mode) == 0o600
    assert yaml.safe_load(written.read_text(encoding="utf-8")) == {
        "version": 1,
        "compacted_at": "2026-11-27T18:30:05Z",
        "correlation_id": "corr-1",
        "agent_name": "coder",
        "scope": {"kind": "agent", "id": "coder", "key": "agent:coder"},
        "room_id": "!room:mindroom.chat",
        "thread_id": "$thread-root",
        "session_id": "sess-1",
        "turn_id": "turn-1",
        "parent_turn_id": "turn-0",
        "requester_id": "@alice:mindroom.chat",
        "kind": "pre_reply",
        "mode": "auto",
        "summary_model": "claude-sonnet",
        "token_count_before": 12000,
        "token_count_after": 2500,
        "compacted_run_count": 4,
        "summary_encrypted": False,
        "summary": "Summary of earlier work.",
    }

    room_file = _write(make_context(workspace_root=ws, thread_id=None), ws)
    assert room_file.relative_to(ws).parts[:3] == (
        "compaction_exports",
        "%21room%3Amindroom.chat",
        "_room",
    )
    assert yaml.safe_load(room_file.read_text(encoding="utf-8"))["thread_id"] is None

    # Directories can inherit setgid from their parent; every other mode bit must match.
    for directory in (*written.parents[:3], room_file.parent):
        assert stat.S_IMODE(directory.stat().st_mode) & ~stat.S_ISGID == 0o700


def test_native_encrypted_and_plaintext_checkpoints(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """Native encrypted checkpoints set summary_encrypted=True; plaintext keeps summary."""
    ws = tmp_path / "workspace"
    enc_doc = yaml.safe_load(
        _write(
            make_context(
                workspace_root=ws,
                kind="native",
                compaction_summary=None,
                compacted_run_count=None,
            ),
            ws,
        ).read_text(encoding="utf-8")
    )
    assert enc_doc["summary_encrypted"] is True
    assert enc_doc["summary"] is None

    plain_doc = yaml.safe_load(
        _write(
            make_context(
                workspace_root=ws, kind="native", compaction_summary="Provider summary"
            ),
            ws,
        ).read_text(encoding="utf-8")
    )
    assert plain_doc["summary_encrypted"] is False
    assert plain_doc["summary"] == "Provider summary"


def test_transcript_and_secret_redaction_flags(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """include_transcript and redact_secrets control transcript export and redaction."""
    ws = tmp_path / "workspace"
    ctx = make_context(
        workspace_root=ws,
        compaction_summary=f"Used Authorization: Bearer {_SAMPLE_TOKEN}",
        transcript=(
            TranscriptLine(
                "user", "@alice:mindroom.chat", "Alice", f"Token {_SAMPLE_TOKEN}"
            ),
            TranscriptLine("assistant", None, None, "Ack."),
        ),
    )

    redacted = yaml.safe_load(
        _write(ctx, ws, transcript=True, redact=True).read_text("utf-8")
    )
    assert _SAMPLE_TOKEN not in redacted["summary"]
    assert redacted["transcript"][0]["role"] == "user"
    assert redacted["transcript"][0]["sender"] == "@alice:mindroom.chat"
    assert redacted["transcript"][0]["display_name"] == "Alice"
    assert _SAMPLE_TOKEN not in redacted["transcript"][0]["text"]

    raw = yaml.safe_load(
        _write(ctx, ws, transcript=True, redact=False).read_text("utf-8")
    )
    assert _SAMPLE_TOKEN in raw["summary"]
    assert _SAMPLE_TOKEN in raw["transcript"][0]["text"]


def test_symlinked_compaction_exports_directory_refused(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """Symlinked compaction_exports is refused without writing outside the workspace."""
    ws, outside = tmp_path / "workspace", tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (ws / "compaction_exports").symlink_to(outside)

    with pytest.raises(OSError) as exc_info:  # noqa: PT011
        _write(make_context(workspace_root=ws), ws)
    assert exc_info.value.errno in {errno.ELOOP, errno.ENOTDIR}
    assert list(outside.rglob("*")) == []
