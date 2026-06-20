# TSK-100 Agent/Ops Control Plane final-push UX

## Goal
Provide a read-only visibility layer for CEO-MM/Hydra operations that operators can poll locally while Telegram/gateway sessions stay final-push-only.

## Implemented slice
- New `hermes ops snapshot` CLI subcommand.
- Reads only local config, cron job metadata, kanban board status, and redacted log tails.
- Writes a markdown status artifact by default to `~/.hermes/ops/status/latest.md` or to `--output`.
- Supports `--json` for dashboard/automation consumers and `--board` for board-specific kanban views.
- Does not send, edit, or delete gateway messages.

## Validation
- Unit tests cover redaction, final-push artifact semantics, kanban/cron aggregation, default artifact path, and parser wiring.
- Smoke run against the live `hydra-infra` board wrote `/tmp/hermes-ops-status.md` successfully.

## Follow-up candidates
- Optional web-dashboard card can consume `hermes ops snapshot --json`; not required for this acceptance slice because the CLI/artifact path already provides the no-push visibility layer.
