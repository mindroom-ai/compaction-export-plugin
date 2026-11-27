# ruff: noqa: INP001
"""Bootstrap the compaction-export plugin package for standalone pytest runs."""

from __future__ import annotations

import sys
from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from mindroom.constants import resolve_runtime_paths
from mindroom.history.types import HistoryScope
from mindroom.plugin_api import (
    EVENT_COMPACTION_AFTER,
    CompactionHookContext,
    TranscriptLine,
)

if TYPE_CHECKING:
    from collections.abc import Callable

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_NAME = f"mindroom_plugin_{PLUGIN_ROOT.name.replace('-', '_')}"

package = sys.modules.get(PACKAGE_NAME)
if not isinstance(package, ModuleType):
    package = ModuleType(PACKAGE_NAME)
    sys.modules[PACKAGE_NAME] = package

init_path = PLUGIN_ROOT / "__init__.py"
if init_path.is_file():
    package.__file__ = str(init_path)
else:
    package.__dict__.pop("__file__", None)
package.__package__ = PACKAGE_NAME
package.__path__ = [str(PLUGIN_ROOT)]
spec = util.spec_from_loader(PACKAGE_NAME, loader=None, is_package=True)
if spec is not None:
    spec.submodule_search_locations = [str(PLUGIN_ROOT)]
package.__spec__ = spec


@pytest.fixture
def make_context(tmp_path: Path) -> Callable[..., CompactionHookContext]:
    """Return a factory building realistic CompactionHookContext instances."""
    runtime_paths = resolve_runtime_paths(
        config_path=tmp_path / "config.yaml", storage_path=tmp_path / "mindroom_data"
    )

    def _build(**overrides: Any) -> CompactionHookContext:  # noqa: ANN401
        agent_name = overrides.pop("agent_name", "coder")
        scope_kind = overrides.pop("scope_kind", "agent")
        scope_id = overrides.pop("scope_id", agent_name)
        defaults: dict[str, Any] = {
            "event_name": EVENT_COMPACTION_AFTER,
            "config": SimpleNamespace(),
            "runtime_paths": runtime_paths,
            "correlation_id": "corr-1",
            "plugin_name": "compaction-export",
            "settings": {},
            "logger": MagicMock(),
            "turn_id": "turn-1",
            "parent_turn_id": None,
            "agent_name": agent_name,
            "scope": HistoryScope(scope_kind, scope_id),
            "room_id": "!room:mindroom.chat",
            "thread_id": "$thread-root",
            "transcript": (
                TranscriptLine("user", "@alice:mindroom.chat", "Alice", "Hello"),
                TranscriptLine("assistant", None, None, "Hi there"),
            ),
            "session_id": "sess-1",
            "token_count_before": 12000,
            "token_count_after": 2500,
            "compaction_summary": "Summary of earlier work.",
            "workspace_root": None,
            "kind": "pre_reply",
            "mode": "auto",
            "summary_model": "claude-sonnet",
            "compacted_at": "2026-11-27T18:30:05Z",
            "compacted_run_count": 4,
            "requester_id": "@alice:mindroom.chat",
        }
        return CompactionHookContext(**(defaults | overrides))

    return _build
