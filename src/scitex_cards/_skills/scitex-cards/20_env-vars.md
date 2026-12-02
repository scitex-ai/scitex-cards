---
description: |
  [TOPIC] Environment Variables & Local State
  [DETAILS] {~,<project-root>}/.scitex/cards/config.json names the PostgreSQL
  store (no password; ~/.pgpass); $SCITEX_STORE_DSN overrides it; no SQLite fallback. SCITEX_DIR relocates local runtime sidecars.
tags: [scitex-cards-env-vars]
---

# Environment Variables & Local State

| Name                | Default                      | Purpose                                              |
|---------------------|------------------------------|------------------------------------------------------|
| `SCITEX_STORE_DSN`    | (unset)                       | Shared PostgreSQL store DSN (port 55432); an explicit override of `store.target` in `.scitex/cards/config.json` (see below). A filesystem path is rejected; there is no SQLite fallback. |
| `SCITEX_CARDS_NOTIFY_DSN` | notification service default | Optional separate PostgreSQL LISTEN/NOTIFY transport (port 55433). Never selects the state store. |
| `SCITEX_CARDS_AGENT_ID` | (unset)                   | This agent's identity — stamps every write's `created_by`/`updated_by`, keys the channel inbox, and is the `--mine` filter. Fail-loud when unresolved. (Renamed 2026-07-02 from the now-rejected `SCITEX_CARDS_AGENT`.) **Headless lever:** leave it UNSET and `scitex-cards mcp start` runs TOOLS-ONLY — the inbox poll loop is not started and the session receives ZERO channel pushes. This is the intended mode for solver / headless capsules that must not receive unsolicited pushes. |
| `SCITEX_CARDS_CHANNEL_SOURCE` | `scards` | `mcp channel` `meta.source` (drives the `<- scards` render — the fleet's short sender-identity label, deliberately distinct from the `scitex-cards` agent id). Overridden by `--name`. |
| `SCITEX_CARDS_CHANNEL_INTERVAL` | `5.0`             | `mcp channel` poll interval (seconds) between inbox drains. Overridden by `--interval`. |
| `SCITEX_DIR`        | `~/.scitex`                  | Relocates the user-scope state root (runtime sidecars, per-task prose). Also moves the user-scope `cards/config.json` that names the store. |

Copy [`.env.example`](../../../../.env.example) to `.env` at your project root
to set these; CLI flags always override env vars.

## Store resolution

1. An explicit `store=` argument wins for that function call.
2. `$SCITEX_STORE_DSN`, as an explicit override only.
3. `store.target` in `<project-root>/.scitex/cards/config.json`, layered over
   `~/.scitex/cards/config.json` (`$SCITEX_DIR/cards/`). This is where a host
   names its store, so every process finds it whatever launched it (systemd,
   cron, `env -i`, agent shells):

   ```json
   {"store": {"target": "postgresql://scitex-primary:55432/scitex"}}
   ```

   The DSN must not carry a password: libpq reads it from `~/.pgpass`. A
   password, or a value that is not a PostgreSQL DSN, is refused loudly.

   Optional `store.role` names the login role for a shell with no `$PGUSER`
   (e.g. `"role": "<user>__cli"`). It is used only when `$PGUSER` is unset and
   the DSN names no user, so an agent's own `$PGUSER` role always wins. A
   value shared with another package lives in one file symlinked into
   `.scitex/cards/`, never copied.
4. Otherwise scitex-dev's `host_store` default (per-user local store; refused
   on a host that manages a deployment node).

The DM exchange ledger resolves through the same chain. There is no SQLite
fallback.

## Local state directories

| Path                                  | Scope         | Purpose                  |
|---------------------------------------|---------------|--------------------------|
| `~/.scitex/cards/*.json`              | user-global   | local runtime/UI preferences only; never shared task, DM, or inbox state |

See `general/01_ecosystem_04_environment-variables.md` and
`general/01_ecosystem_06_local-state-directories.md`.
