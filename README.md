# Municipal Official Gazette CLI (Regista and eMOL)

Read municipal decisions, dispositions and notices (and, on Regista towns, the public reports map, the e-forms catalogue and the request status check) from the two platforms that publish Romania's Monitorul Oficial Local for towns: Regista (`<town>.regista.ro`) and eMOL (`emol.ro/<town>-<county code>`). Livezi (Regista, `livezi`) and Dej (eMOL, `dej-cj`) were verified live on 29/11/2026; the code is the same for every town on each platform.

## Install

From a checkout with Python 3.11 or later:

```sh
python3 -m pip install .
```

Use an activated virtual environment if your system manages its Python installation.
The included `./regista-mol` also runs from the checkout.

Configuration: no credentials. There is no default town: pass `--municipality`, or set your town once (see Configuration below); without one every command except offline `doctor` and `selftest` exits 2 `no_municipality`. The cache lives in `$XDG_CACHE_HOME/regista-mol` (default `~/.cache/regista-mol`; `--cache DIR` overrides).

Unofficial client, not affiliated with Regista, eMOL or any town hall. Keep request rates low; the sites can block automated clients.

## Commands

<!-- command-inventory:start -->
| Command | Purpose | Flags |
| --- | --- | --- |
| `regista-mol` | Read published municipal decisions, dispositions and notices from Regista | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--register`, `--kind`, `--old`, `--year`, `--query`, `--from`, `--to`, `--limit`, `--amount`, `--count`, `--max`, `--all`, `--all-pages`, `--fields`, `--cursor`, `--dry-run` |
| `regista-mol registers` | registers the municipality publishes (id, section, title) | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift` |
| `regista-mol doctor` | offline state report: cache, robots.txt, request clocks (no network unless --live) | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--live` |
| `regista-mol selftest` | verify local diagnostics and optionally every live read | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--live` |
| `regista-mol list` | list and filter public records (by text, date range or month) | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--register`, `--kind`, `--old`, `--year`, `--cursor`, `--dry-run`, `--query`, `--from`, `--to`, `--limit`, `--amount`, `--count`, `--max`, `--all`, `--all-pages`, `--fields` |
| `regista-mol download` | save one record's PDF or ZIP attachment | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--register`, `--kind`, `--old`, `--year`, `--cursor`, `--dry-run`, `--all`, `--all-pages`, `--annexes`, `--attachment`, `--out` |
| `regista-mol forms` | Regista only: the town's electronic forms (category, title, URL); the forms themselves need an account | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--query`, `--from`, `--to`, `--limit`, `--amount`, `--count`, `--max`, `--all`, `--all-pages`, `--fields` |
| `regista-mol reports` | Regista only: the public map of citizen reports (sesizari): type, status, date, place, text | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--query`, `--from`, `--to`, `--limit`, `--amount`, `--count`, `--max`, `--all`, `--all-pages`, `--fields`, `--type`, `--status` |
| `regista-mol report` | Regista only: one report from the public map, with the town's answer | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift` |
| `regista-mol status` | Regista only: check the status of a request you filed (registry, applicant name, number, year) | `--help`, `--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`, `--year`, `--name`, `--number`, `--registry` |
<!-- command-inventory:end -->

## Examples

```bash
./regista-mol --municipality livezi registers --json                 # every register the town publishes
./regista-mol --municipality livezi list --year 2026 --query 'buget' --json   # approved decisions (default register)
./regista-mol --municipality livezi list --register dispozitiilor --year 2026 --json  # any register: ID, slug fragment or alias
./regista-mol --municipality livezi list --register notices --json
./regista-mol --municipality livezi list --register dispositions --from 2026-10 --to 2026-10 --json  # one month
./regista-mol --municipality livezi download ID --year 2026 --out hcl.pdf --json  # ID from list; prints bytes and SHA-256
./regista-mol --source emol --municipality dej-cj registers --json
./regista-mol --source emol --municipality dej-cj list --year 2026 --json  # registru-hcl; omit --year for every year
./regista-mol --source emol --municipality dej-cj list --register phcl --json
./regista-mol --source emol --municipality dej-cj download ID --year 2026 --annexes --out anexe.zip --json  # annex ZIP
./regista-mol --municipality livezi list --year 2026 --limit 5 --json  # bounded: paging stops once 5 rows are in
./regista-mol --municipality livezi forms --query fiscal --json       # Regista: the town's e-forms (the forms need an account)
./regista-mol --municipality livezi reports --status "in lucru" --from 2025 --json   # Regista: the public map of citizen reports (sesizari)
./regista-mol --municipality livezi report "$REPORT_ID" --json                # one report with its text and the town's answer
./regista-mol --municipality livezi status --name "$APPLICANT" --number "$NUMBER" --year 2026 --json   # status of a request you filed
./regista-mol selftest --municipality livezi --live                # discover IDs and exercise all public reads
./regista-mol doctor [--live] --json                               # offline state report; --live = exactly one robots.txt GET (no retry, no redirect)
```

A usage error names the bad flag and `error.next_step` carries the corrected command (`--qurey` suggests `--query`); `--fields id,title` keeps only those keys of each `list` item. The global options (`--json`, `--source`, `--municipality`, `--cache`, `--max-age`, `--fresh`, `--soft-drift`) work before or after the command, and so do the list/download options (`--register`, `--year`, `--query`, `--from`, `--to`, `--limit`); `--fresh` = `--max-age 0`. Use `--help` or `<command> --help` for the detailed flag descriptions.

`list` reads the result pages within the request budget (`rows_scanned` says how many rows this run looked at) and filters locally by normalized title or number, and with `--from`/`--to` by the record date (Regista `date`, eMOL `dataemitere`, else the publication date; YYYY, YYYY-MM or YYYY-MM-DD compared as a prefix, so `--to 2026-10` keeps all of October; rows without a date drop out; a range inside one year also asks the site for that year); `--limit N` (≥ 1, aliases `--amount`, `--count`, `--max`; default 100, `--all` lifts the cap) keeps N items and, without `--query`, stops paging once N rows are in (`outcome` `truncated`, `register_total` null when the scan stopped early). A Regista table is read 10 rows per request (the page length of the site's own table); an eMOL list is read one site page (20 rows) per request. A run sends at most 20 requests, or 200 with `--all`, whatever the filters: when the budget or the limit stops a listing, `data.truncated` is true, `outcome` is `truncated` and `data.next_cursor` says where to carry on (Regista: a row offset; eMOL: `YEAR:PAGE`, or `PAGE` for a document listing; `null` when `--limit` cut rows already read, which happens inside an eMOL page and with `--query`/`--from`/`--to`: raise `--limit`, since carrying on would skip them). Pass it back as `--cursor` with the same `--register`, `--year` and `--old` (pages already read come from the cache). `download` looks the record up the same way: when the budget ends before it turns up, exit 1 with `--cursor` in `next_step`. `--dry-run` prints the estimated request count and sends nothing. `download` takes the native record ID shown by `list` and requires a new output path (`--attachment N` when a record has several). `download --annexes` (eMOL `hcl` only) fetches the decision's annex archive from the record page's button, `GET /local/emol/ajax/downloadDocumenteAnexeHclArchive.php?hotarareid=ID`; eMOL prints a Moodle debugging notice before the ZIP, so the CLI saves the archive from its first ZIP record and lists `annexes`; an empty archive is exit 4 `no_attachment` (many decisions have none). It validates the file signature (PDF, ZIP/OOXML, legacy Office .doc, JPEG, PNG: some towns attach Word files) and leaves the attachment intact. A municipality may publish only recent years.

Successful responses are cached for 24 hours by default (`--cache DIR`, `--max-age 0` to refresh). Raw files, their URLs, UTC fetch times and SHA-256 digests are in the JSON `responses`. One cache directory shares a lock and rate clock between invocations. Requests to a host are spaced at least 10 seconds apart with exponential backoff on 5xx and network errors (three attempts, then exit 4 with `retryable` true; `doctor --live` makes a single attempt), and robots.txt is read first. HTTP 401/403/429, or a browser challenge (Cloudflare `cf-mitigated: challenge`, Cloudflare/DataDome/captcha page) with any status code, halts at once without a retry (exit 5) and writes `<host>.cooldown.json` (until `Retry-After`, seconds or HTTP-date; else 1 h for 429, 6 h otherwise); every later run refuses that host offline until it ends, checked under the cache lock. Flags are never abbreviated.

Envelope (also for usage errors and unexpected exceptions): `schema_version` (2), `ok`, `outcome`, `exit_code`, `data`, `error`, `responses`, plus `note` when there is something to explain. `error` is `{code, message, retryable, write_happened, next_step}` (`write_happened` is always false: the CLI has no write verbs; `retryable` is true only for exit 4 after 5xx or network failures; `error` was a plain string in schema 1). `outcome` for `list` is `ok`, `truncated` (`--limit`), `empty` (the register has no rows, or none for that year) or `not_found` (rows exist, none match `--query`; `data.register_total` has the row count); the error codes include `drift`, `selftest`, `usage`, `no_municipality` (exit 2), `blocked, upstream, not_found` (record or register missing), `no_attachment`, `year_not_supported` and `error`. Exit codes are in the table below. `schema_version` is the envelope contract version (2; 1 had `error` as a string); it is bumped only when a documented key is removed or retyped, new keys never bump. Callers read `ok`, `outcome`, `exit_code` and ignore unknown keys.

| Exit | Meaning |
|---|---|
| 0 | success (an empty result included) |
| 1 | local failure or unexpected exception |
| 2 | usage, or no municipality configured (`no_municipality`) |
| 3 | not used: the sites have no credentials, so a 401/403 is exit 5 |
| 4 | response shape drift, failed selftest, upstream record unavailable, unexpected or unreachable (5xx/network: `retryable` true), no such record or register, no attachment, or `--year` on a register without years |
| 5 | blocked: HTTP 401/403, 429 or a challenge on any status, `doctor --live` included (cool-down file written), or a robots.txt refusal (no cool-down) |

Offline check (no network): every abbreviated flag must be a usage error.

```bash
for f in --con --conf --sen --com --lim --que; do ./regista-mol list $f 1 --json >/dev/null; [ $? = 2 ] || echo "FAIL $f"; done
```

Every `list` item and the `download` record carry `source_url` (the register page) and `retrieved_utc` (oldest response behind the rows); `download` data also has the attachment `source_url` and its `retrieved_utc`. `responses` still lists every fetch with raw path and SHA-256. Rows of the eMOL static documents (statute, regulations) have the same keys as other eMOL rows (`year`, `published`, `status` empty) plus `text`, which only they have. A static document has no years: `--year` returns exit 4 `year_not_supported`. `registers` rows carry `source_url` and `retrieved_utc` of the page they were discovered on. `doctor --json` shows version, cache path, entries, cached robots.txt, per-host request clocks, cool-downs and the exit codes without any request.

## Registers covered

Regista (all registers found on the town's `/monitorul-oficial-local` page, 17 on Livezi): statute; regulations; draft decisions; approved decisions; draft dispositions; dispositions; financial documents; the "other documents" registers a-i (refusals, suggestions, prior information, minutes, minutes of meetings, marriage notices, public notices, further notices; numeric IDs differ per town). Column layout is read from each register page, so all three layouts (decisions, draft decisions, generic documents) work: records carry `id, number, title, date, type, initiators, attachments`. Aliases (slug fragments, since the numeric IDs differ per town): `decisions`, `drafts` (draft decisions), `dispositions`, `draft-dispositions`, `financial`, `statute`, `minutes`, `marriages`, `notices` (lit. h); eMOL takes `decisions`, `drafts`, `dispositions`, `draft-dispositions` and `statute` too, besides `hcl`, `phcl`, `dp`, `pdp`. Registers with a download link carry `attachments`; most disposition and marriage entries have none.

An eMOL town ([Dej](https://emol.ro/dej-cj/) checked) exposes 91 discoverable sections through the CLI. These include the four decision and disposition registers (`hcl`, `phcl`, `dp`, `pdp`), two public input registers, eight finance listings, statute and two procedural regulations, five direct public-notice listings and 69 notice categories. Use the ID or a unique slug fragment from `registers`. The core registers and public input registers support a year selector via GET. The other document routes show the year served in the anonymous page. If the site ignores an explicitly requested year, the command returns exit 4 with the actual year. Finance and other-document pages expose only their current year through anonymous GET. Requests for unavailable years return exit 4. The CLI follows public attachment URLs embedded in register rows.

`--old` (Regista) reads the register's legacy page `/old`, where a town keeps records from before its current register (same columns reader; rows may carry no attachment links). `forms`, `reports`, `report` and `status` are Regista-only (exit 2 with `--source emol`). `forms` lists the town's electronic forms (category, title, URL, `--query`, `--limit`); opening a form needs an account, so the CLI stops at the catalogue. `reports` reads the public reports map through the site's own filter: `--type` and `--status` take an id or a name fragment (a wrong value lists the choices, accents and case ignored), `--from/--to` filter the report date, and the answer carries the lists of types and statuses; rows give id, date, type, status, place and text. `report ID` adds the town's answer. `status` asks the request-status form of the home page: `--registry` (default the general registry), `--name` as written on the request, `--number`, `--year`; the answer is `not_found`, `in_progress` (with the answer deadline) or `solved`, and the form's own validation messages come back as exit 2. These four read through a CSRF token and a cookie that live for one run only; the status and reports reads are never cached.

Not covered: a list of supported towns (neither platform publishes one: regista.ro links a handful of clients and `emol.ro/` redirects to its login; any town on either platform works by its subdomain or locality code), and search inside the PDFs (`list` matches titles and numbers; download the file and read it with a PDF tool).

The document library’s local and national menus may publish no entries. Its management route redirects to login. The staff and citizen portals, voting and editing views, session-setting POSTs, and bulk export buttons are outside this CLI’s public register and file routes.

For a live attachment check, list a decision by number and year, then pass its record ID to `download`. Its `sha256` can be compared with `sha256sum` on an earlier copy.

## Selftest and response drift

`regista-mol selftest` checks local diagnostics and loads the packaged JSON schemas offline. `regista-mol selftest --live --municipality TOWN` discovers the town's public registers, lists records, downloads one discovered attachment to a temporary file, and runs the live robots check. A table reports `ok`, `fail` or `n.a.` with a reason. A town can have empty registers or no sample attachment. An actual failure stops the remaining live checks and exits 4. Add `--json` for the usual envelope.

`registers`, `list` and `download` check the shape of live and cached data while parsing it. Missing, null or mistyped required fields produce exit 4 `drift` with the command and field. Missing, null, empty or mistyped optional fields produce warnings in `note` (JSON) or stderr and the command returns the available data. `--soft-drift` remains accepted for existing callers. Files must also have a supported signature. `python3 scripts/response-schemas.py --cache DIR` replays the bundled fixtures and any saved response cache without network access. Pass `--holdout-cache DIR` to reserve a separate set of real responses and verify that those captures were excluded from the packaged schema.

## Sessions

Regista and eMOL serve the register reads without a login, token, session or cookies. Both were verified with new cache directories. The Regista forms behind `reports` and `status` check a CSRF token against a session cookie: the CLI opens that session for the one run and drops it. A refusal returns exit 5. The public Regista attachment URLs use opaque record IDs and work without cookies.

## Configuration

No secret. The town is read in this order: `--municipality`, the environment variable, then the optional file `${XDG_CONFIG_HOME:-~/.config}/regista-mol/config` ([example](config.example)) (one `KEY=VALUE` per line, `#` starts a comment, surrounding quotes are dropped); there is no built-in default.

- `REGISTA_MOL_MUNICIPALITY`: Regista subdomain (`livezi` for `livezi.regista.ro`).
- `REGISTA_MOL_EMOL_LOCALITY`: eMOL locality code used with `--source emol` (`dej-cj` for `emol.ro/dej-cj`).

The cache directory is `--cache DIR`, else `$XDG_CACHE_HOME/regista-mol` (default `~/.cache/regista-mol`). `doctor --json` shows the config file path, whether it exists and the town in use.

## Troubleshooting

- Exit 5 with a cool-down: wait until `regista-mol doctor --json` shows the host's cool-down inactive; do not delete the file to force it.
- Exit 2 `no_municipality`: pass `--municipality` or set the variable above.
- `register ... matches 0`: run `registers` for that town and pass an ID from it.
- Exit 4 `year_not_supported`: the register is a static document; drop `--year`.

## Tests

`uv run --group dev pytest` runs the offline suite (sockets blocked by pytest-socket; HTTP is faked with synthetic fixtures in `tests/fixtures/`). CI: `.github/workflows/ci.yml`.

## Release

See [docs/COVERAGE.md](docs/COVERAGE.md) for every site feature and its command. Version 2.1.0. See the [changelog](CHANGELOG.md), [MIT licence](LICENSE) and [security reporting instructions](SECURITY.md).
