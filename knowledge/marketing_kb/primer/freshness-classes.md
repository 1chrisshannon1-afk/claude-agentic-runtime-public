---
verified_at: 2026-10-22
freshness: evergreen
---

# Freshness classes

Every knowledge file declares `verified_at: YYYY-MM-DD` and `freshness:` in front matter. A file with no class is unverified: re-check its facts against a primary source before relying on them (older files outside `primer/` are pending backfill).

| Class | Max age | Typical content |
|---|---|---|
| compliance | 45 days | advertising-claim rules, state packs, platform policy, sender requirements |
| tactics | 180 days | channel tactics, benchmarks, cost ranges, platform feature behavior |
| evergreen | 365 days | methods, frameworks, definitions, process |

Past its max age a file is stale. The reader re-checks the live primary source before relying on it, or reports the answer as unverified. Refreshing means a real re-check against the source on that date, then updating `verified_at`; never bump the date without the check. Within 14 days of expiry a file is listed as due.
