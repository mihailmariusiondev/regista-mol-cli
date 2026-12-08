# regista-mol-cli
Read public municipal official gazettes on Regista and eMOL and save published attachments.
Skill: `skill/SKILL.md`

## Commands
| Task | Command |
|------|---------|
| Test | `uv sync --locked --group dev && uv run --locked pytest` |
| Test one | `uv run --locked pytest tests/test_regista_mol.py -k <name>` |
| README command table | `uv run --locked python scripts/command-inventory.py` (`--check` is what CI runs) |

## Runtime
- `uv`, Python >=3.10; no runtime dependencies. `regista-mol` is a symlink to `regista_mol.py`.

## Gotchas
- Tests run with sockets disabled (`--disable-socket`) on fictional records in `tests/fixtures/`.
- No credentials. `REGISTA_MOL_MUNICIPALITY` (Regista subdomain) and `REGISTA_MOL_EMOL_LOCALITY` (eMOL locality code): environment first, then `${XDG_CONFIG_HOME:-~/.config}/regista-mol/config`, or `--municipality`. Raw responses cache in `${XDG_CACHE_HOME:-~/.cache}/regista-mol`; keep captures outside the checkout.
- `doctor --live` and `selftest --live` hit the real sites: manual only. Honor the host cooldown.
