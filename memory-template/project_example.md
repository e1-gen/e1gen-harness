---
name: project_example
description: Current state of the example project
type: project
updated: 2026-01-01
---

# Example project — current state

- **Repository:** `~/src/example` (branch `main`).
- **Purpose:** one sentence describing what the product does.
- **Runtime:** service `example-api`, port `8080`, managed by systemd.
- **Data:** PostgreSQL `example` on the same host; backups in `~/backups/example`.
- **State:** active development; the import pipeline is paused until the schema migration lands.
- **Key decision (2026-01-01):** keep the public API versioned under `/v1`; do not add new
  unversioned endpoints.
- **Next step:** finish the migration in `migrations/0007_*` and run the acceptance query.

This file describes **now**. Replace outdated bullets instead of appending. Chronology goes to
`~/src/example/CHANGELOG.md`.
