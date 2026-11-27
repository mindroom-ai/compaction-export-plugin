# Compaction Export

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/mindroom-ai/compaction-export-plugin/actions/workflows/plugin-ci.yml/badge.svg)](https://github.com/mindroom-ai/compaction-export-plugin/actions/workflows/plugin-ci.yml)
[![Docs](https://img.shields.io/badge/docs-plugins-blue)](https://docs.mindroom.chat/plugins/)
[![Hooks](https://img.shields.io/badge/docs-hooks-blue)](https://docs.mindroom.chat/hooks/)

<picture>
  <source media="(prefers-reduced-motion: no-preference)" srcset="https://raw.githubusercontent.com/mindroom-ai/mindroom/main/assets/logo/logo-mark-animated.svg" />
  <img src="https://raw.githubusercontent.com/mindroom-ai/mindroom/main/assets/logo/logo-mark.svg" alt="MindRoom Logo" align="right" width="120" />
</picture>

A [MindRoom](https://github.com/mindroom-ai/mindroom) hook plugin that exports every completed conversation compaction (`pre_reply`, `mid_turn`, `run_local`, and provider-`native`) to a collision-resistant per-compaction YAML snapshot (timestamp + UUID).

- **Workspace-local for agents:** agent compactions land inside each agent's own workspace under `compaction_exports/`, keeping per-agent history isolated and inspectable.
- **Separate team archive:** team compactions write into this plugin's private state directory (`teams/<team>/...`), or can be disabled via settings.
- **Redacted and safe by default:** summaries and optional transcripts run through MindRoom's secret redactor, and every write is atomic, mode `0600` in `0700` directories, and symlink-confined.

## Quick start

```bash
mindroom plugins install compaction-export-plugin
```

Enable the plugin in `config.yaml`:

```yaml
plugins:
  - path: plugins/compaction-export-plugin
    settings:
      include_transcript: false
      redact_secrets: true
      export_team_compactions: true
```

All settings are optional; omitting `settings` uses the defaults shown above.

Update later with `mindroom plugins update compaction-export-plugin`.
Needs MindRoom plugin API **1.40** or later.

## Settings

| Setting | Default | Description |
|---------|---------|-------------|
| `include_transcript` | `false` | When `true`, include the compacted `transcript` entries (`role`, `sender`, `display_name`, `text`) in each YAML file. |
| `redact_secrets` | `true` | Pass `summary` and transcript `text` through `mindroom.plugin_api.redact_sensitive_text` before writing to disk (fails closed to `[redaction failed]` for any single string exceeding 64 KiB). |
| `export_team_compactions` | `true` | Export team-scoped compactions to `<plugin_state_root>/teams/...`. Set to `false` to skip team compactions silently. |

Invalid boolean setting values log a warning and fall back to the safe default.

## Hook

| Hook | Event | Timeout | Purpose |
|------|-------|---------|---------|
| `compaction-export` | `compaction:after` | `5000ms` | Serialize and atomically write one YAML snapshot after each compaction. |

## File layout

- **Agent compactions:**
  `<workspace_root>/compaction_exports/<room_id>/<thread_id_or__room>/<YYYYMMDDTHHMMSSZ>-<uuid>.yaml`
- **Team compactions** (when `export_team_compactions: true`):
  `<plugin_state_root>/teams/<team_id>/<room_id>/<thread_id_or__room>/<YYYYMMDDTHHMMSSZ>-<uuid>.yaml`

Path segments are percent-encoded (`quote(value, safe="")` with `.`/`..` escaped to `%2E` and segments longer than 180 characters truncated with a SHA-256 suffix). Room-level sessions (`thread_id: null`) use `_room`, which cannot collide with encoded Matrix `$...` thread IDs (`%24...`). Each snapshot uses a UTC timestamp plus a 32-character random UUID hex suffix (`uuid4().hex`) so concurrent compactions produce distinct files.

If an agent compaction arrives without a resolved `workspace_root`, the hook logs a warning and skips it without writing to the team archive.

## YAML schema (`version: 1`)

```yaml
version: 1
compacted_at: '2026-11-27T18:30:05Z'
correlation_id: corr-1
agent_name: coder
scope:
  kind: agent
  id: coder
  key: agent:coder
room_id: '!room:mindroom.chat'
thread_id: '$thread-root'
session_id: sess-1
turn_id: turn-1
parent_turn_id: null
requester_id: '@alice:mindroom.chat'
kind: pre_reply
mode: auto
summary_model: claude-sonnet
token_count_before: 12000
token_count_after: 2500
compacted_run_count: 4
summary_encrypted: false
summary: Summary of earlier work.
# Included only when include_transcript: true
transcript:
  - role: user
    sender: '@alice:mindroom.chat'
    display_name: Alice
    text: Hello
```

For provider-native encrypted checkpoints (such as OpenAI Responses encrypted compaction items), `kind` is `"native"`, `summary_encrypted` is `true`, and `summary` is `null`. Plaintext native summaries record `summary_encrypted: false` with the summary text.

## Security and failure handling

- **Symlink confinement and atomicity:** every write calls `mindroom.plugin_api.write_file_within_root` anchored at `workspace_root` (or `state_root`) with the full relative path (`compaction_exports/...` or `teams/...`), `file_mode=0o600`, and `dir_mode=0o700`. Symlinks at `compaction_exports` or any child directory are refused via `O_NOFOLLOW`, and files are published atomically via temp file + rename.
- **Redaction:** enabled by default (`redact_secrets: true`) on both `summary` and every `transcript[].text` line via MindRoom's `redact_sensitive_text`, which fails closed to `[redaction failed]` for any single string exceeding 64 KiB.
- **Workspace visibility:** `<workspace>/compaction_exports/` is visible to the agent's own tools and sandbox; keep `redact_secrets: true` when enabling `include_transcript: true`.
- **Non-blocking and fail-open:** serialization and file I/O run off the event loop via `asyncio.to_thread`. Unexpected export errors are caught and logged as warnings so a failed write never interrupts an agent turn.
