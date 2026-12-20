# regista-mol-cli
Read public municipal official gazettes on Regista and eMOL and save published attachments; on Regista towns also the public reports map, the e-forms list and the request status check.
Skill: `skill/SKILL.md`

## Commands
| Task | Command |
|------|---------|
| Test | `uv sync --locked --group dev && uv run --locked pytest` |
| Test one | `uv run --locked pytest tests/test_regista_mol.py -k <name>` |
| README command table | `uv run --locked python scripts/command-inventory.py` (`--check` is what CI runs) |

## Runtime
- `uv`, Python >=3.11; one runtime dependency, `cli-session`, only for its installed-copy check (live requests are refused outside a mise install). `regista-mol` is a symlink to `regista_mol.py`.

## Gotchas
- Tests run with sockets disabled (`--disable-socket`) on fictional records in `tests/fixtures/`.
- No credentials. `REGISTA_MOL_MUNICIPALITY` (Regista subdomain) and `REGISTA_MOL_EMOL_LOCALITY` (eMOL locality code): environment first, then `${XDG_CONFIG_HOME:-~/.config}/regista-mol/config`, or `--municipality`. Raw responses cache in `${XDG_CACHE_HOME:-~/.cache}/regista-mol`; keep captures outside the checkout.
- `doctor --live` and `selftest --live` hit the real sites: manual only. Honor the host cooldown.
- `forms`, `reports`, `report`, `status` are Regista-only and need no register discovery; `reports`/`status` POST a form with a one-run CSRF cookie and are never cached. `status --name` is an applicant name: use only invented names in fixtures, tests or probes.
