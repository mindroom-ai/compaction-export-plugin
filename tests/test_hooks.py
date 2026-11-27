# ruff: noqa: INP001
"""Hook unit and end-to-end plugin loading tests for compaction-export."""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
import yaml
from mindroom.hooks import emit
from mindroom.hooks.decorators import get_hook_metadata
from mindroom.plugin_api import (
    EVENT_COMPACTION_AFTER,
    CompactionHookContext,
    TranscriptLine,
    config_plugins,
)
from mindroom.plugin_testing import load_plugin

if TYPE_CHECKING:
    from collections.abc import Callable

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = f"mindroom_plugin_{PLUGIN_ROOT.name.replace('-', '_')}"
hooks = importlib.import_module(f"{PACKAGE_NAME}.hooks")

_SAMPLE_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz1234"  # noqa: S105
type ContextFactory = Callable[..., CompactionHookContext]


def test_hook_metadata() -> None:
    """Hook registers on compaction:after with the expected name and timeout."""
    metadata = get_hook_metadata(hooks.export_compaction)
    assert metadata is not None
    assert metadata.event_name == EVENT_COMPACTION_AFTER
    assert metadata.hook_name == "compaction-export"
    assert metadata.timeout_ms == 5000


@pytest.mark.asyncio
async def test_concurrent_agent_compactions_write_distinct_files(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """Concurrent compactions in the same thread produce two distinct intact files."""
    ws = tmp_path / "workspace"
    await asyncio.gather(
        hooks.export_compaction(
            make_context(workspace_root=ws, correlation_id="a", compaction_summary="A")
        ),
        hooks.export_compaction(
            make_context(workspace_root=ws, correlation_id="b", compaction_summary="B")
        ),
    )

    files = sorted(
        (ws / "compaction_exports" / "%21room%3Amindroom.chat" / "%24thread-root").glob(
            "*.yaml"
        )
    )
    assert len(files) == 2
    docs = [yaml.safe_load(file.read_text("utf-8")) for file in files]
    assert {doc["correlation_id"] for doc in docs} == {"a", "b"}
    assert {doc["summary"] for doc in docs} == {"A", "B"}


@pytest.mark.asyncio
async def test_team_scope_export_and_opt_out(make_context: ContextFactory) -> None:
    """Team compactions write to state_root/teams/... and skip silently when disabled."""
    logger = MagicMock()
    team_ctx = make_context(
        agent_name="ops", scope_kind="team", scope_id="ops-team", logger=logger
    )
    await hooks.export_compaction(team_ctx)

    team_dir = (
        team_ctx.state_root
        / "teams"
        / "ops-team"
        / "%21room%3Amindroom.chat"
        / "%24thread-root"
    )
    files = list(team_dir.glob("*.yaml"))
    assert len(files) == 1
    assert yaml.safe_load(files[0].read_text("utf-8"))["scope"] == {
        "kind": "team",
        "id": "ops-team",
        "key": "team:ops-team",
    }
    logger.warning.assert_not_called()

    skipped = make_context(
        agent_name="ops",
        scope_kind="team",
        scope_id="ops-team",
        settings={"export_team_compactions": False},
        logger=logger,
    )
    await hooks.export_compaction(skipped)
    assert len(list(team_dir.glob("*.yaml"))) == 1
    logger.warning.assert_not_called()


@pytest.mark.asyncio
async def test_unresolved_agent_workspace_skips_with_warning(
    make_context: ContextFactory,
) -> None:
    """Agent compactions without workspace_root warn and never fall back to teams."""
    logger = MagicMock()
    ctx = make_context(workspace_root=None, logger=logger)
    await hooks.export_compaction(ctx)
    logger.warning.assert_called_once()
    assert not (ctx.state_root / "teams").exists()


@pytest.mark.asyncio
async def test_symlink_error_logged_and_cancelled_error_propagates(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """Write failures log without breaking the turn, while CancelledError propagates."""
    ws, outside = tmp_path / "workspace", tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (ws / "compaction_exports").symlink_to(outside)

    logger = MagicMock()
    await hooks.export_compaction(make_context(workspace_root=ws, logger=logger))
    logger.warning.assert_called_once()
    assert list(outside.rglob("*")) == []

    with (
        patch.object(hooks.asyncio, "to_thread", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        await hooks.export_compaction(make_context(workspace_root=tmp_path / "ws2"))


@pytest.mark.asyncio
async def test_string_and_invalid_boolean_settings(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """Boolean settings parse strings safely and warn/default on invalid values."""
    ws, logger = tmp_path / "workspace", MagicMock()
    await hooks.export_compaction(
        make_context(
            workspace_root=ws,
            compaction_summary=f"Bearer {_SAMPLE_TOKEN}",
            settings={"include_transcript": "yes", "redact_secrets": "invalid"},
            logger=logger,
        )
    )
    logger.warning.assert_called_once_with(
        "Invalid boolean setting for compaction-export; using default",
        agent_name="coder",
        scope_key="agent:coder",
        room_id="!room:mindroom.chat",
        thread_id="$thread-root",
        correlation_id="corr-1",
        setting="redact_secrets",
        default=True,
    )
    files = list((ws / "compaction_exports").rglob("*.yaml"))
    assert len(files) == 1
    doc = yaml.safe_load(files[0].read_text("utf-8"))
    assert "transcript" in doc
    assert _SAMPLE_TOKEN not in doc["summary"]


@pytest.mark.asyncio
async def test_load_plugin_end_to_end(
    make_context: ContextFactory, tmp_path: Path
) -> None:
    """mindroom.plugin_testing.load_plugin loads the manifest and runs the hook."""
    ws = tmp_path / "agent_workspace"
    with load_plugin(
        PLUGIN_ROOT,
        tmp_path / "runtime",
        settings={"include_transcript": True, "redact_secrets": True},
    ) as loaded:
        registry = config_plugins(loaded.config, loaded.runtime_paths).hooks
        assert registry.has_hooks(EVENT_COMPACTION_AFTER)

        await emit(
            registry,
            EVENT_COMPACTION_AFTER,
            make_context(
                config=loaded.config,
                runtime_paths=loaded.runtime_paths,
                plugin_name="",
                settings={},
                correlation_id="e2e-agent",
                thread_id=None,
                transcript=(
                    TranscriptLine(
                        "user",
                        "@alice:mindroom.chat",
                        "Alice",
                        f"Secret {_SAMPLE_TOKEN}",
                    ),
                ),
                workspace_root=ws,
                kind="mid_turn",
            ),
        )
        agent_files = list(
            (ws / "compaction_exports" / "%21room%3Amindroom.chat" / "_room").glob(
                "*.yaml"
            )
        )
        assert len(agent_files) == 1
        agent_doc = yaml.safe_load(agent_files[0].read_text("utf-8"))
        assert agent_doc["version"] == 1
        assert agent_doc["kind"] == "mid_turn"
        assert _SAMPLE_TOKEN not in agent_doc["transcript"][0]["text"]

        await emit(
            registry,
            EVENT_COMPACTION_AFTER,
            make_context(
                config=loaded.config,
                runtime_paths=loaded.runtime_paths,
                plugin_name="",
                settings={},
                correlation_id="e2e-team",
                agent_name="ops",
                scope_kind="team",
                scope_id="ops",
                kind="native",
                compaction_summary=None,
                compacted_run_count=None,
            ),
        )
        team_files = list(
            (
                loaded.runtime_paths.storage_root
                / "plugins"
                / "compaction-export"
                / "teams"
                / "ops"
            ).rglob("*.yaml")
        )
        assert len(team_files) == 1
        team_doc = yaml.safe_load(team_files[0].read_text("utf-8"))
        assert team_doc["summary_encrypted"] is True
        assert team_doc["summary"] is None
