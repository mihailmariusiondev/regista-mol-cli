#!/usr/bin/env python3
"""Build and replay structural JSON Schemas from local CLI caches and curated fixtures."""
import argparse
from collections import defaultdict
from copy import deepcopy
from html import unescape
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from regista_mol import Client, Failure
from regista_mol_schemas import SCHEMAS

ROOT = Path(__file__).resolve().parents[1]
SHAPES = ROOT / "regista_mol_schemas" / "responses.json"
FIXTURES = ROOT / "tests" / "fixtures"
STABLE = {
    "regista_page": {"data", "recordsFiltered"},
    "regista_row": {"id", "number", "title", "date", "files"},
    "emol_page": {"options", "elements", "totalElements"},
    "emol_row": {"id"},
    "emol_documents_options": set(),
    "register": {"id", "key", "section", "title", "url"},
}
EMOL_PAGE_FIELDS = {"elements", "elementsperpagedefault", "options", "totalElements"}
EMOL_FIELDS = {
    "id", "numar", "an", "nume_ro", "titlu", "denumire", "obiect", "document", "fileurl",
    "dataemitere", "datainregistrare", "date", "datapublicare", "stare", "documentsversions",
}
REGISTA_FIELDS = ("number", "title", "date", "files")
REGISTA_OPTIONAL = ("character", "documentType", "initiators")
EMOL_BLOCKS = {"data-data": "emol_page", "data-options": "emol_documents_options"}


def field_at(row, path):
    value = row
    for key in path.split("."):
        if not isinstance(value, dict) or key not in value:
            return False, None
        value = value[key]
    return True, value


def regista_samples(body, columns):
    page = json.loads(body)
    yield "regista_page", page
    for row in page["data"]:
        projected = {key: row[key] for key in ("id", *REGISTA_OPTIONAL) if key in row}
        for field, column in zip(REGISTA_FIELDS, (*columns[:3], columns[-1])):
            exists, value = field_at(row, column)
            if exists:
                projected[field] = value
        yield "regista_row", projected


def emol_samples(body):
    for block, encoded in re.findall(r'\b(data-data|data-options|data-elements)="([^"]*)"', body):
        payload = json.loads(unescape(encoded))
        if block in EMOL_BLOCKS and isinstance(payload, dict):
            if block == "data-data" and "elements" in payload:
                yield "emol_page", {k: v for k, v in payload.items() if k in EMOL_PAGE_FIELDS}
                yield from (("emol_row", {k: v for k, v in row.items() if k in EMOL_FIELDS}) for row in payload["elements"])
            if block == "data-options" and ("totalElements" in payload or "selectedYearFiltruRegistre" in payload):
                yield "emol_documents_options", payload
        if block == "data-elements" and isinstance(payload, list):
            yield from (("emol_row", {k: v for k, v in row.items() if k in EMOL_FIELDS}) for row in payload)


def register_samples(body, regista):
    for href, text in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', body, re.S):
        path = urlsplit(unescape(href)).path.strip("/")
        if regista:
            match = re.fullmatch(r"monitorul-oficial-local/(.+)/(\d+)", path)
            if not match:
                continue
            key, rid = match.groups()
        else:
            _, _, key = path.partition("/")
            if not re.fullmatch(r"registru-[a-z]+|registratura/[A-Z]+|(?:documente-financiare|alte-documente)/[a-z-]+|alte-documente-category/[a-z-]+/\d+|statut|regulament-(?:hcl|dispozitii)", key):
                continue
            rid = key
        yield "register", {"id": rid, "key": key, "section": key.split("/")[0], "title": text, "url": href}


def fixture_samples():
    yield from regista_samples((FIXTURES / "records.json").read_bytes(), [
        "approvedRegistrationNumberPattern", "councilDecisionMetadata.approvedCouncilDecisionTitle",
        "councilDecisionMetadata.debateDate", "5",
    ])
    yield from emol_samples((FIXTURES / "emol-hcl.html").read_text())
    yield from emol_samples((FIXTURES / "emol-documents.html").read_text())
    for name in ("home.html", "emol-home.html"):
        yield from register_samples((FIXTURES / name).read_text(), name == "home.html")


def capture_samples(caches, seen):
    for cache in caches:
        for index in sorted(cache.glob("*.json")):
            entry = json.loads(index.read_text())
            if "url" not in entry or entry["status"] != 200:
                continue
            source = urlsplit(entry["url"])
            identity = source.netloc, source.path, entry["sha256"]
            if identity in seen:
                continue
            seen.add(identity)
            payload = (cache / entry["body"]).read_bytes()
            params = parse_qs(source.query)
            if "draw" in params:
                columns = [v[0] for k, v in params.items() if k.endswith("[data]")]
                yield from regista_samples(payload, columns)
            elif source.netloc == "emol.ro" and payload.lstrip().startswith((b"<!DOCTYPE", b"<!doctype", b"<html")):
                body = payload.decode()
                yield from emol_samples(body)
                yield from register_samples(body, False)
            elif source.path == "/monitorul-oficial-local":
                yield from register_samples(payload.decode(), True)


def infer(values, required=()):
    kinds = {dict: "object", list: "array", str: "string", int: "integer", type(None): "null", bool: "boolean"}
    types = sorted({kinds[type(value)] for value in values})
    schema = {"type": types[0] if len(types) == 1 else types}
    objects = [value for value in values if isinstance(value, dict)]
    if objects:
        fields = defaultdict(list)
        for value in objects:
            for key, field in value.items():
                fields[key].append(field)
        schema["properties"] = {name: {"type": infer(observations)["type"]} for name, observations in fields.items()}
        schema["required"] = sorted(required)
    return schema


def generate(groups):
    document = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$defs": {}}
    for name, required in STABLE.items():
        for key in required:
            if not all(value.get(key) is not None for value in groups[name]):
                raise ValueError(f"{name}.{key} is required by the parser but absent or null in the training set")
        document["$defs"][name] = infer(groups[name], required)
    definitions = document["$defs"]
    for name in ("regista_page", "emol_page"):
        field = "data" if name == "regista_page" else "elements"
        definitions[name]["properties"][field] = {"type": "array"}
    definitions["emol_documents_options"]["properties"]["selectedYearFiltruRegistre"]["type"] = ["integer", "string"]
    definitions["regista_row"]["properties"]["initiators"]["items"] = {
        "type": "object", "properties": {"name": {"type": "string"}},
    }
    row_fields = definitions["emol_row"]["properties"]
    file_field = {"type": "object", "properties": {"fileurl": {"type": "string"}}}
    row_fields["document"]["properties"] = file_field["properties"]
    row_fields["documentsversions"]["additionalProperties"] = file_field
    row_fields["stare"]["properties"] = {"text": {"type": "string"}}
    definitions["emol_page"]["properties"]["options"]["properties"] = {
        field: {"type": ["integer", "string"]} for field in ("selectedAn", "selectedYearFiltruRegistre")
    }
    return document


def grouped(samples):
    groups = defaultdict(list)
    for name, value in samples:
        groups[name].append(value)
    return groups


def check(name, value, client):
    client.command = "registers" if name == "register" else "list"
    client.warnings = []
    try:
        client.validate(name, value)
    except Failure as error:
        return error
    return None


def replay(groups, client, label):
    failures = 0
    for name, values in sorted(groups.items()):
        errors = sum(check(name, deepcopy(value), client) is not None for value in values)
        print(f"{label} {name}: {len(values) - errors}/{len(values)} without fatal drift")
        failures += errors
    return failures


def required_mutations(groups, client):
    failures = 0
    for name, values in sorted(groups.items()):
        required = SCHEMAS["$defs"][name]["required"]
        if not required:
            continue
        sampled = list({json.dumps(value, sort_keys=True): value for value in values}.values())[:20]
        observed = len(sampled)
        # Derive additional pages with different totals, or rows with different native IDs.
        varied_field = {"emol_page": "totalElements", "regista_page": "recordsFiltered"}.get(name, "id")
        highest = max((sample[varied_field] for sample in sampled if isinstance(sample[varied_field], int)), default=0)
        for i in range(observed, 20):
            original = sampled[i % observed]
            value = original[varied_field]
            variant = highest + i + 1 if isinstance(value, int) else f"synthetic-{i}"
            page_or_row = {**original, varied_field: variant}
            if name == "regista_page":
                page_or_row["recordsTotal"] = variant
            sampled.append(page_or_row)
        detected = changed = 0
        for sample in sampled:
            for key in required:
                for remove in (True, False):
                    mutated = deepcopy(sample)
                    if remove:
                        del mutated[key]
                    else:
                        mutated[key] = 1.5
                    changed += 1
                    error = check(name, mutated, client)
                    detected += bool(error and error.code == 4 and error.kind == "drift"
                                     and str(error).startswith(f"{client.command}: {key}:"))
        print(f"required_mutations {name}: {detected}/{changed} named exit-4 errors "
              f"(20 samples per field, {observed} distinct source observations, {20 - observed} synthetic)")
        failures += changed - detected
    return failures


def optional_variants(groups, client):
    failures = 0
    for name, values in sorted(groups.items()):
        definition = SCHEMAS["$defs"][name]
        sample = values[0]
        passed = total = 0
        for key, schema in definition["properties"].items():
            if key in definition["required"]:
                continue
            empty = [] if "array" in schema["type"] else {} if "object" in schema["type"] else ""
            for value in (None, empty, 1.5):
                mutated = {**deepcopy(sample), key: value}
                total += 1
                passed += check(name, mutated, client) is None and any(
                    w.startswith(f"{client.command}: {key}:") for w in client.warnings)
            mutated = deepcopy(sample)
            mutated.pop(key, None)
            total += 1
            passed += check(name, mutated, client) is None and any(
                w == f"{client.command}: {key}: missing optional field" for w in client.warnings)
        total += 1
        passed += check(name, {**deepcopy(sample), "new_site_field": {"text": "unknown"}}, client) is None
        print(f"optional_variants {name}: {passed}/{total} accepted")
        failures += total - passed
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", action="append", type=Path, default=[])
    parser.add_argument("--holdout-cache", action="append", type=Path, default=[],
                        help="reserve whole real responses and exclude matching captures from training")
    parser.add_argument("--generate", action="store_true", help="regenerate response schemas from training captures")
    args = parser.parse_args()
    seen = set()
    holdout = grouped(capture_samples(args.holdout_cache, seen))
    if args.holdout_cache and not holdout:
        parser.error("no real hold-out responses found")
    training = grouped(fixture_samples())
    for name, values in grouped(capture_samples(args.cache, seen)).items():
        training[name].extend(values)
    if args.generate:
        SHAPES.write_text(json.dumps(generate(training), sort_keys=True, indent=2) + "\n")
        return 0
    if args.holdout_cache and generate(training) != SCHEMAS:
        parser.error("the packaged schema differs from the schema inferred without hold-out responses")

    client = Client.__new__(Client)  # run the production validator without a transport
    groups = {name: [*holdout.get(name, []), *values] for name, values in training.items()}
    required_errors = sum(value.get(key) is None for name, values in groups.items()
                          for value in values for key in SCHEMAS["$defs"][name]["required"])
    print("Training by shape: " + ", ".join(f"{name}={len(values)}" for name, values in sorted(training.items())))
    print(f"Missing or null required fields in combined corpus: {required_errors}")
    failures = required_errors + replay(holdout, client, "holdout_replay")
    failures += replay(training, client, "training_replay")
    failures += required_mutations(groups, client) + optional_variants(groups, client)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
