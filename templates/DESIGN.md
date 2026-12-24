# DESIGN — interface standard

> Canonical UI state, not a diary. Move stale details to `docs/DESIGN_history.md`
> (never read by default, never delete). Limit: <= 4096 B / <= 80 lines.

## Taste (what "premium" means here)
- One strong concept per screen: hierarchy, whitespace, calm grid, at most 1–2 accents.
- Typography: 2–3 sizes, ~60–75 characters per line, local/self-hosted fonts (no external CDN).
- Palette: <base> + <accent>; WCAG AA contrast (text >= 4.5:1); no neon rainbow.
- Motion: purposeful transitions; respect `prefers-reduced-motion`; nothing auto-flashes.
- Media: real product and data screenshots; without a source, keep an honest placeholder in the
  mockup, never in production.

## Forbidden (AI-slop and cheap placeholders)
- Lorem ipsum, "Your headline here", empty cards, "coming soon", dead buttons/links, fake reviews,
  fake logos or metrics, invented case studies or numbers.
- Purple gradients, glass for glass's sake, emoji headings, cards inside cards, default shadows,
  random radii or spacing.
- Clichés ("Revolutionize your workflow with AI..."), hype and filler; bare `alert()`, unstyled
  default links, forms without states.

## Required states and layout
- Every screen/component: **loading / empty / error / success**; human error text with a way out;
  empty state explains the next step.
- Real `<a href>` links (a button without `href` is for actions only), visible `:focus-visible`,
  hover/active; no broken links or dead CTAs.
- Responsive: **390px** and **1440px**; no horizontal scroll, clipped text or overlap; touch
  targets >= 44px; menus and tabs keyboard-operable.
- Copy only from facts in `docs/PRODUCT.md`, repo and logs; no invented names, prices or promises.
- Strict CSP: no `unsafe-inline`/`unsafe-eval`; third-party scripts/fonts only with approval.

## UI Definition of Done
1. Full **desktop 1440** and **mobile 390** screenshots attached to the task.
2. `0` console errors, `0` failed requests, `0` Strict CSP violations, no horizontal scroll.
3. Every link/CTA works or is intentionally non-clickable by owner decision.
4. Automated checks cover empty/error states, axe without critical findings, sane Lighthouse.
5. No placeholders or demo data in production.
6. Copy proofread: no public prices, deadlines or access promises without owner approval.
