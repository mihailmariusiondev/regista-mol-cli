# Coverage

What the two municipal platforms offer to an anonymous visitor, and the command
that covers each feature. Inventory taken 15/12/2026 on one town of each
platform (Regista `livezi`, eMOL `dej-cj`), from the pages, their navigation,
forms and scripts. Status: **done** (before this audit), **added** (this audit),
**impossible** (with the reason). Both platforms are read without an account; the
only write forms (a citizen report, an e-form, a request) belong to a citizen
account, so there is nothing to prove on a test account and nothing is sent.

## Regista (`<town>.regista.ro`)

| Feature | Command | Status |
|---|---|---|
| Monitorul Oficial Local index: every register of the town (statute, regulations, decisions, drafts, dispositions, financial documents, other documents a-i) | `registers` | done |
| A register's table: columns read from the page, year filter, paging | `list --register --year --limit` | done |
| Local filters on a table: text or number, date range | `list --query --from --to` | done |
| A register's legacy page (`/old`) with older records | `list --old`, `download --old` | added |
| Attachment of a record (PDF, ZIP, Office, image) | `download ID --out` | done |
| Home page: "Check the status of a request" (registry, applicant name, number, year) | `status` | added (not-found path proven live with a fictitious request; found paths proven on fixtures) |
| Reports map (`/sesizari`): list with type, status and date filters | `reports --type --status --from --to` | added |
| Reports map: one report with the town's answer | `report ID` | added |
| E-forms catalogue (`/formulare`) | `forms` | added |
| A single e-form page | none | impossible: the page redirects to the citizen login |
| Sending an e-form, a report or a request; "My account", registration, login, video identification | none | impossible: citizen account features, write operations on a real town hall; no test town exists |
| Online payments and appointments (modules a town may switch on) | none | impossible: citizen account features; the inspected town has neither |
| Language switch, mobile app links, weather widget, the regista.ro marketing site | none | not data |

## eMOL (`emol.ro/<town>-<county code>`)

| Feature | Command | Status |
|---|---|---|
| Sections of the main menu: decisions and their drafts, dispositions and their drafts (4 registers) | `registers`, `list --register hcl\|phcl\|dp\|pdp --year` | done |
| Statute and the two procedural regulations (static documents) | `list --register statut\|regulament-hcl\|regulament-dispozitii` | done |
| Finance listings (8 in the inspected town) and notice categories (69) | `list --register ID` (ids from `registers`) | done |
| Public-input registers (refusals, proposals) | `list --register registratura/...` | done |
| Other-document pages (minutes, marriage notices, public notices) | `list --register alte-documente/...` | done |
| Attachment of a record | `download ID --out` | done |
| Annex archive of a decision | `download ID --annexes --out` | done |
| Library of documents (local, national, general) and its categories | none | impossible: the three pages answer "no rights" without an account |
| Language switch, links to the ministry pages, login | none | not data |

Counts: Regista 12 features (4 done before this audit, 5 added, 3 impossible: account
or write requirement); eMOL 8 features (7 done, 1 impossible). Pure interface items
(language switch, widgets, marketing pages) are listed as not data and not counted.
