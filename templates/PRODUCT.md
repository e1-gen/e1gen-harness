# PRODUCT — <product name>

> Canonical product state, not a diary. Move stale details to `docs/PRODUCT_history.md`
> (never read by default, never delete). Limit: <= 4096 B / <= 80 lines.

## What it is
<One paragraph: the problem, the outcome, and what is explicitly out of scope.>

## Who it is for
- <Primary customer or team profile and the long-horizon workflow it serves.>
- <Secondary audience; who it is not for.>

## Value
1. **<Pillar 1>** — <concrete outcome, not a slogan>.
2. **<Pillar 2>** — <concrete outcome for the daily workflow>.
3. **<Pillar 3>** — <trust, reliability or cost outcome>.

## Business model
- <How it is sold: packaging, onboarding, support.>
- <Pricing rules; default public stance; what requires owner approval before publishing.>
- <Pilot or contract constraints; who approves price, scope and timeline.>

## Metrics
| Metric | Rule |
|---|---|
| <Metric 1> | <direction and target> |
| <Metric 2> | <direction and target> |
| Cost per task | stays within `approved_budget_usd` |
| Secret leaks | **0**; report path/type/`hash12`, never the value |
| Production regressions | **0**; irreversible actions only with owner approval |

## Boundaries
- <What this product is and is not; link `docs/DESIGN.md` and `docs/SECURITY.md`.>
- Do not promise price, deadline or access without owner approval; do not publish internal hosts,
  addresses or private conversations.
