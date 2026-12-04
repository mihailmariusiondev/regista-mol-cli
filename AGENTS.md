# Municipal Official Gazette CLI

Read public municipal gazettes on Regista and eMOL and save published attachments locally.

- `regista_mol.py` contains the CLI and the two read adapters.
- `regista_mol_schemas/` defines response contracts. `tests/` uses fictional records.
- Run `uv sync --locked --group dev`, then `uv run --locked pytest` for offline tests.
- Run `uv run --locked python scripts/command-inventory.py` after changing CLI help.
- Use public GETs, respect robots.txt and honor the host cooldown.
- Never commit personal data. Keep local settings in `$XDG_CONFIG_HOME/regista-mol/config` or environment variables and raw captures outside the checkout.
