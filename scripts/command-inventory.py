#!/usr/bin/env python3
"""Regenerate the command table in README.md from the installed CLI."""
import argparse
import os
from pathlib import Path
import re
import subprocess

START = "<!-- command-inventory:start -->"
END = "<!-- command-inventory:end -->"
README = Path(__file__).resolve().parents[1] / "README.md"


def help_for(*path):
    return subprocess.check_output(
        ["regista-mol", *path, "--help"],
        env={**os.environ, "COLUMNS": "88", "LC_ALL": "C", "PYTHON_COLORS": "0"},
        text=True,
    )


def row(name, summary, help_text):
    flags = []
    for line in help_text.splitlines():
        if line.startswith("  -"):
            heading = re.split(r" {2,}", line.strip(), maxsplit=1)[0]
            flags.extend(re.findall(r"--[\w-]+", heading))
    return f"| `{name}` | {summary} | {', '.join(f'`{flag}`' for flag in flags)} |"


def commands():
    root = help_for()
    usage, summary, *_ = root.split("\n\n")
    listed = re.search(r"\{([a-z0-9_,-]+)\}\s+\.\.\.", usage)[1].split(",")
    section = root.split("\npositional arguments:\n", 1)[1].split("\n\n", 1)[0]
    descriptions = dict(re.findall(r"^    ([a-z0-9-]+) +([^\n]+(?:\n {8,}[^\n]+)*)", section, re.M))
    yield row("regista-mol", summary.splitlines()[0], root)
    for name in listed:
        yield row(f"regista-mol {name}", " ".join(descriptions[name].split()), help_for(name))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if README.md is out of sync")
    args = parser.parse_args()
    current = README.read_text()
    before, tail = current.split(START)
    _, after = tail.split(END)
    updated = "\n".join((before + START, "| Command | Purpose | Flags |",
                         "| --- | --- | --- |", *commands(), END + after))
    if args.check:
        if current != updated:
            parser.exit(1, "README command inventory is stale. Run scripts/command-inventory.py.\n")
    elif current != updated:
        README.write_text(updated)


if __name__ == "__main__":
    main()
