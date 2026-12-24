---
name: regista-mol-cli
description: "Romanian town council decisions (HCL), dispoziții, sesizări map, request status on Regista/eMOL via the regista-mol CLI."
---

# Municipal Official Gazette (Regista and eMOL)

Run `regista-mol` from PATH. The repo README has the register list, the JSON and exit-code contract and the notes on sessions.

- First `registers --json` to see what the town publishes (the same code works for every Regista town). Pass `--municipality SUBDOMAIN` (eMOL: the locality code, e.g. `dej-cj`) and `--source emol` for eMOL towns. There is no default town: without the flag the CLI reads `REGISTA_MOL_MUNICIPALITY` / `REGISTA_MOL_EMOL_LOCALITY` from the environment or `~/.config/regista-mol/config`, else exits 2 `no_municipality`.
- `list --year YEAR --query TEXT --json`: approved decisions by default. `--register` takes an ID, a slug fragment or an alias (`decisions`, `drafts`, `dispositions`, `draft-dispositions`, `statute`; Regista also `financial`, `minutes`, `marriages`, `notices`; eMOL also `hcl`, `phcl`, `dp`, `pdp`; anything else: a category key from `registers`). `--from`/`--to` (YYYY, YYYY-MM or YYYY-MM-DD) keep records dated in a range, e.g. one month. Matching ignores case and accents. Without `--year`, Regista scans the whole register. eMOL scans every listed year for its four main registers and two input registries. Its finance and other-document routes show only the year served anonymously (other years need a session POST the CLI does not make). An unavailable requested year returns exit 4.
- `list --limit N` bounds the result and, without `--query`/`--from`/`--to`, the paging (`outcome` `truncated`). A run sends at most 20 requests (200 with `--all`; a Regista page is 10 rows): `data.truncated` says rows are left and `data.next_cursor` where to carry on (null, usual on eMOL and with `--query`/`--from`/`--to`: raise `--limit`), pass it back as `--cursor` with the same `--register`/`--year`; `download` of a record deep in a register may need `--cursor`/`--all` too; `--dry-run` prints the request estimate and sends nothing.
- Regista towns only: `list --old` reads the register's legacy page with older records; `forms` (the e-forms catalogue; the forms need an account), `reports [--type T] [--status S] [--from Y]` and `report ID` (the public citizen-reports map and one report with the answer), `status --name N --number NR [--year Y] [--registry R]` (state of a request: `not_found`, `in_progress`, `solved`; the number is at most 6 characters). Never put a real person's name in a probe: use the applicant's own data only when asked.
- Not possible: listing every supported town (no public index; try the subdomain or locality code) or searching inside the PDFs (download, then read the PDF).
- `download ID --register R --year YEAR --out FILE --json` with the ID from `list`; on eMOL `--annexes` gets the decision's annex ZIP instead (exit 4 `no_attachment` when it has none); the JSON gives bytes and SHA-256, so compare against any earlier copy. It refuses to overwrite.
- A town with an empty list may simply not have started publishing (some towns have only a draft register, many small towns have nothing): say "not published", not "does not exist".
- Cite the record with raw path, URL and UTC time from the JSON `responses`. Read the signed decision and annex before interpreting a title, and verify a name against independent identifiers (cadastral number, address) before attributing the record.
- The public routes require no login, token, cookie or session. Global flags (`--json`, `--fresh`, `--max-age`, `--source`, `--municipality`) work before or after the command; `--help` lists them. Exit 5 means refused, throttled or challenged (any status code): stop; the CLI writes a per-host cool-down (honouring `Retry-After`) and refuses that host until it ends (`doctor --json` shows `cooldowns`). Exit 4 with `retryable: true` = 5xx or network, try once later. Flags are never abbreviated.
- `outcome` separates `empty` (register has no rows or none that year: say "not published") from `not_found` (rows exist, query matches none). Items carry `source_url` and `retrieved_utc` to cite. `--year` on a static document (statute, regulations) is exit 4, not an empty list. `doctor --json` is the offline health check.

- Run `selftest --live` for the configured town to exercise its public reads and download a discovered attachment to a temporary directory. `selftest` alone is offline. Exit 4 `drift` names a changed response field and command. Missing or invalid optional fields produce warnings in `note` and return the available data. `--soft-drift` remains accepted for existing callers.

## Traps

- Pipes: `set -o pipefail` first, or the exit code you see is the pipe's, not the CLI's. Never `| head -c N` on JSON (it cuts the envelope mid-object): use `--json | jq '...'` or the limit flag (`--limit N`).
- Exit codes: 0 ok, 1 local failure, 2 usage, 4 upstream failed, drift or no attachment, 5 refused, throttled or challenged (stop); 3 is not used. Read `ok`, `outcome`, `exit_code` and the `next_step` hint of the JSON envelope, not the message text.
- There is no default town: pass `--municipality SUBDOMAIN` (`--source emol` for eMOL, with its locality code): `regista-mol --municipality livezi list --year 2025 --query TEXT --json`, then `regista-mol --municipality livezi download ID --register decisions --year 2025 --out FILE --json`. The register flag is `--register` (alias `--kind`).
- `outcome: empty` means the town published nothing that year; `not_found` means rows exist and none matches.
