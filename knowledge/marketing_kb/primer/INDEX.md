---
verified_at: 2026-10-22
freshness: evergreen
---

# Marketing knowledge primer - index

This primer is the entry point for the `marketing-domain-expert` seat and for any session consulting the marketing knowledge base. It sits beside the per-domain directories in `~/.claude/knowledge/marketing_kb/` (see `../shared/INDEX.md` for the domain list). Read only the section that answers the question.

| File | Read when | Freshness class |
|---|---|---|
| `how-the-seat-works.md` | dispatching or being the seat; how an answer and a KB edit are shaped | evergreen |
| `lanes.md` | mapping a question to one of the 14 new lanes or the existing domains | evergreen |
| `primary-source-rule.md` | any legal, regulatory or platform-policy claim | evergreen |
| `freshness-classes.md` | reading or writing `verified_at`; deciding if a file is stale | evergreen |
| `never-do.md` | before answering anything touching patients, codes or legal questions | evergreen |

Every file in this primer carries `verified_at` and a `freshness` class in its front matter. Older knowledge-base files outside `primer/` do not yet (backfill pending): treat a file without front matter as unverified, re-check a fact against its primary source before relying on it, and add front matter only after that re-check. The classes are: compliance 45 days, tactics 180 days, evergreen 365 days.
