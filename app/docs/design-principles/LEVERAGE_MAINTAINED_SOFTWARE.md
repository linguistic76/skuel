---
title: "Design Principle: Leverage Maintained Software"
updated: 2026-12-15
status: current
category: design-principles
tags: [design, principles, open-source, dependencies, maintenance]
related: [VALUES.md]
---

# Leverage Maintained Software

> When established, well-maintained software solves a problem, adopt it — don't build a bespoke alternative.

## Statement

SKUEL is built by a non-technical founder through analog-to-digital partnership. Every custom subsystem is a maintenance liability. When maintained software with an active community solves a problem, SKUEL adopts it rather than building a custom solution.

Adopting is the first half. The second is using what was adopted the way its authors intend, which [SKUEL's values](VALUES.md) state: listen to the library and stay out of its way.

## Why This Matters

Custom code requires custom maintenance. A bespoke metrics system needs custom dashboards, custom alerting, custom query languages. Prometheus + Grafana provide all of that with zero custom code and decades of community knowledge. The founder cannot debug a custom metrics pipeline — but can read Grafana documentation.

## In Practice

### The core technologies

These are the technologies [SKUEL's values](VALUES.md) name. SKUEL is made possible by them.

| Role | Technology |
|------|------------|
| Language | Python |
| Web framework | FastHTML |
| Document format | HTML, rendered on the server |
| Server communication | HTMX |
| Client-side state | Alpine.js |
| Styling | Tailwind CSS, pre-compiled; SKUEL's components are thin Python over Tailwind classes ([ADR-071](../decisions/ADR-071-skuel-tailwind-component-layer.md)) |
| Graph database | Neo4j, hosted on AuraDB ([ADR-044](../decisions/ADR-044-neo4j-committed-architectural-choice.md)) |

### Other adopted software

| Problem | Custom Alternative (rejected) | Adopted |
|---------|------------------------------|---------|
| Package management | Poetry (abandoned) | uv |
| Content management | Custom CMS | Obsidian vault + ingestion pipeline |
| Mobile delivery | Native apps / Hyperview | PWA, on web standards ([ADR-050](../decisions/ADR-050-pwa-mobile-strategy.md)) |
| Icons | Custom icon set | Lucide, rendered on the server as inline SVG ([ADR-072](../decisions/ADR-072-server-rendered-inline-svg-icons.md)) |
| Charts and graph views | Custom drawing code | Chart.js, Vis.js Network |
| Observability | Custom logging/dashboards | Prometheus + Grafana |
| Finance | SKUEL's own expense, budget and reporting modules | Firefly III ([ADR-052](../decisions/ADR-052-firefly-iii-finance-integration.md)) |
| Embeddings | Neo4j plugin | OpenAI `text-embedding-3-small`, a paid service behind a port ([ADR-068](../decisions/ADR-068-openai-embeddings-now-bge-later.md)); BGE-M3 is the committed end state ([ADR-083](../decisions/ADR-083-qwen-bge-end-state-commitment.md)) |

## Decision Criteria

Before building custom:
1. **Does maintained software exist?** Search for established solutions first.
2. **Is it actively maintained?** Check commit frequency, issue response time, community size.
3. **Does it solve 80%+ of the need?** Perfect fit isn't required — 80% coverage with 0% maintenance beats 100% coverage with 100% maintenance.
4. **Is it a core technology or a provider?** A core technology is committed to, not held as swappable: Neo4j is ([ADR-044](../decisions/ADR-044-neo4j-committed-architectural-choice.md)). A paid external provider (LLM, embeddings) sits behind a port so the provider can change ([ADR-063](../decisions/ADR-063-llm-embeddings-sdk-ports.md)).

## Enforcement

- **ADR process:** New infrastructure choices require an ADR documenting alternatives considered
- **SKUEL016:** Linter catches stale references to replaced tools (e.g., Poetry after uv migration)
- **Code review:** Custom implementations of solved problems are rejected

## See Also

- [SKUEL Values](VALUES.md)
- [ADR-050: PWA over native apps](../decisions/ADR-050-pwa-mobile-strategy.md)
