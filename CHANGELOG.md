# Changelog

## Unreleased

- A damaged request clock (empty, not a number, `NaN`, infinite or in the future) counts as a request just now: the run waits its normal pause and writes a good one, and `doctor` works (both ended in an error).
- A damaged cool-down file counts as a block (exit 5, with a new cool-down of six hours) and `doctor` reports it; both ended in exit 1 or 4, and an end time of `NaN` read as no block.
- An empty `XDG_CACHE_HOME` means the default cache directory (it put the cache in the current directory).
- `--from`/`--to` refuse a month above 12, a day above 31 and a range that starts after it ends (exit 2; they were `not_found`, exit 0). On a static document the error names `--from`/`--to` too.
- An eMOL `--cursor` of the wrong shape for the register (`YEAR:PAGE`, or `PAGE` for a document listing) is exit 2 with the right shape, not an upstream error.
- A block that says `Retry-After: 0` (or a date already past) still starts a cool-down of one minute at least (it was none).
- `list` says `rows_scanned`: with `--query`, `--from` or `--to` a cut answer covers only the rows read in that run, and the note says how many. Usage errors print the next step in text mode too.
- `list` gives `next_cursor: null` when `--limit` cuts rows it had already read (eMOL pages, `--query`, `--from`, `--to`): the cursor skipped them.
- A browser challenge cut half-way starts the cool-down at once (it was sent three times). A page that arrives without its `</html>` is exit 4, `retryable: true`, and is not cached (a short list of registers or forms passed as complete for 24 h).
- `registers`, `list`, `forms` and `reports` always carry `truncated` and `next_cursor` in `data`.
- An answer cut half-way or a dropped connection is retried like any network error, then exit 4 with `retryable: true` (it was exit 1).
- The "Did you mean" of a usage error comes from `cli-session` and only corrects one slip (one letter added, missing or changed, or two neighbours swapped).

- Live requests are refused outside a mise install (`cli-session`'s installed-copy check runs before every network request). Requires Python 3.11; new dependency `cli-session`.

- Request budget per run (CLI contract rule 16): 20 requests, 200 with `--all`, then stop with `next_cursor` and `truncated`; `list` and `download` take `--cursor` (Regista: a row offset; eMOL: `YEAR:PAGE`) and `--dry-run`, which prints the estimated request count.
- A Regista table is read 10 rows per request, the page length of the site's own table (it was 250).
- Add the Regista pages beyond the gazette: `forms`, `reports`, `report` and `status` (one-run CSRF cookie; POST support in the fetcher). Add `docs/COVERAGE.md`.
- Generate the command inventory from CLI help and add an example configuration.
- Use fictional record titles, parties, identifiers and attachment paths in fixtures.

- Add offline and live self-tests that discover register and attachment IDs.
- Check public response shapes on every read, with named drift errors for required fields and warnings for missing or invalid optional fields by default. Existing `--soft-drift` invocations still work. Verify the schemas with held-out captures and offline field mutations.
- Respect active cooldowns before cache hits, pace network requests and distinguish recovery steps for network errors and robots refusals.
- `--register` aliases `drafts`, `dispositions`, `draft-dispositions`, `statute` on both platforms and `financial`, `minutes`, `marriages` on Regista; its help lists them and says to run `registers` for anything else.
- `list --from/--to` filter by record date (YYYY, YYYY-MM = a whole month, or YYYY-MM-DD).
- `--register`, `--year`, `--query`, `--from`, `--to` and `--limit` also work before the command.

## 2.1.0 (2026-11-29)

- `--municipality` is case-insensitive (`Livezi` = `livezi`); its help says it is required unless configured.
- Release files: MIT `LICENSE`, `SECURITY.md`, this changelog, licence in `pyproject.toml`.

## 2

- Read-only client with the JSON envelope (schema 2), documented exit codes, offline `doctor`, cool-down on 403/429/challenges and an offline test suite. Earlier history is in git.
