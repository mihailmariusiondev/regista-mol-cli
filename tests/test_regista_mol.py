"""Offline tests: the URL opener is faked, sockets are blocked by pytest-socket (--disable-socket)."""
import html
from http.client import IncompleteRead
import importlib
import io
import json
import pathlib
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
COMMANDS = {"registers", "doctor", "list", "download", "selftest", "forms", "reports", "report", "status"}
SITE = [(r"/counter/", b"%PDF-1.4 synthetic"), (r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", (FIX / "home.html").read_bytes()),
        (r"/910012\?draw", (FIX / "records.json").read_bytes()), (r"/910012$", (FIX / "register.html").read_bytes())]
EMOL = [(r"emol\.ro/robots\.txt$", b""), (r"emol\.ro/example-xx/$", (FIX / "emol-home.html").read_bytes()),
        (r"/registru-hcl/\?an=2026&page=1$", (FIX / "emol-hcl.html").read_bytes())]


class Resp:
    def __init__(self, body, headers=None):
        self.status, self.body, self.headers = 200, body, headers or {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))  # never the real user config
    monkeypatch.setenv("REGISTA_MOL_MUNICIPALITY", "exampletown")
    monkeypatch.setenv("REGISTA_MOL_EMOL_LOCALITY", "example-xx")
    sys.path.insert(0, str(ROOT))
    mod = importlib.reload(importlib.import_module("regista_mol"))
    sys.path.remove(str(ROOT))
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    calls, routes, posts = [], [], []

    class Opener:
        def open(self, request, timeout=None):
            calls.append(request.full_url)
            posts.append((request.full_url, request.data.decode()) if request.data else None)
            for pattern, reply in routes:
                if re.search(pattern, request.full_url):
                    if isinstance(reply, int):
                        raise mod.HTTPError(request.full_url, reply, "err", {"Retry-After": "120"}, io.BytesIO(b""))
                    if isinstance(reply, Exception):
                        raise reply
                    reply = reply(request) if callable(reply) else reply
                    return reply if isinstance(reply, Resp) else Resp(reply)
            raise AssertionError(f"unexpected request {request.full_url}")
    monkeypatch.setattr(mod, "build_opener", lambda *handlers: Opener())

    def run(*argv, route=()):
        routes[:] = list(route)
        monkeypatch.setattr(sys, "argv", ["regista-mol", "--cache", str(tmp_path / "cache"), *argv])
        return mod.main()

    run.calls, run.posts, run.mod, run.home = calls, posts, mod, tmp_path
    return run


def envelope(capsys):
    env = json.loads(capsys.readouterr().out)
    assert set(env) >= {"schema_version", "ok", "outcome", "exit_code", "data", "error"}
    if env["error"]:
        assert set(env["error"]) == {"code", "message", "retryable", "write_happened", "next_step"}
        assert env["error"]["write_happened"] is False
    return env


def test_live_request_refused_outside_a_mise_install(cli, monkeypatch, capsys):
    from cli_session import installed
    monkeypatch.setattr(installed, "INSTALLS", pathlib.Path("/nonexistent"))
    code = cli("--json", "registers", route=SITE)
    assert code != 0 and cli.calls == [] and "not from a mise install" in capsys.readouterr().err


def test_registers(cli, capsys):
    assert cli("--json", "registers", route=SITE) == 0
    regs = envelope(capsys)["data"]["registers"]
    assert [r["id"] for r in regs] == ["910012", "910015"]
    assert regs[0]["url"] == "https://exampletown.regista.ro/monitorul-oficial-local/hotarari-ale-autoritatii-deliberative/registrul-pentru-evidenta-hotararilor/910012"


def test_list_parses_records(cli, capsys):
    assert cli("--json", "list", route=SITE) == 0
    env = envelope(capsys)
    first = env["data"]["items"][0]
    assert (first["id"], first["number"], first["title"], first["date"], first["type"]) == ("950001", "12", "Aprobarea bugetului local fictiv pe anul 2026", "2026-01-01", "Individual")
    assert first["attachments"] == ["https://exampletown.regista.ro/counter/download_approved_council_decision_files/fixture-record/910012"]
    assert first["initiators"] == ["Irina Exemplu-Fixtură"] and first["source_url"] and first["retrieved_utc"]


def test_emol_registers_and_list(cli, capsys):
    assert cli("--json", "--source", "emol", "registers", route=EMOL) == 0
    assert [r["id"] for r in envelope(capsys)["data"]["registers"]] == ["registru-hcl", "registru-dp"]
    assert cli("--json", "--source", "emol", "list", "--year", "2026", route=EMOL) == 0
    items = envelope(capsys)["data"]["items"]
    assert [(i["id"], i["number"], i["year"], i["date"], i["status"]) for i in items] == [
        ("970001", "7", "2026", "2026-02-10", "Adoptată"), ("970002", "8", "2026", "2026-03-05", "Adoptată")]
    assert items[1]["title"] == "Hotărâre fictivă fără anexă & statului de funcții" and items[1]["attachments"] == []
    assert items[0]["attachments"] == ["https://emol.ro/pluginfile.php/987654321/fixture-hcl-7.pdf", "https://emol.ro/pluginfile.php/987654321/fixture-hcl-7-v1.pdf"]


def test_list_query_miss_is_not_found(cli, capsys):
    assert cli("--json", "list", "--query", "nimic", route=SITE) == 0
    env = envelope(capsys)
    assert env["outcome"] == "not_found" and env["data"]["rows_scanned"] > 0
    assert cli("list", "--qury", "nimic") == 2
    assert "--query nimic" in capsys.readouterr().err  # the correction is not only in --json


def test_a_filter_on_a_cut_read_says_how_many_rows_it_saw(cli, capsys):
    assert cli("--json", "list", "--query", "nimic", route=regista_site(500)) == 0
    env = envelope(capsys)
    assert env["outcome"] == "truncated" and 0 < env["data"]["rows_scanned"] < 500
    assert f"only the {env['data']['rows_scanned']} rows" in env["note"]


def test_list_limit_truncates(cli, capsys):
    assert cli("--json", "list", "--limit", "1", route=SITE) == 0
    env = envelope(capsys)
    assert env["outcome"] == "truncated" and env["data"]["count"] == 1
    assert (env["data"]["truncated"], env["data"]["next_cursor"]) == (True, None) and "raise --limit" in env["note"]
    assert cli("--json", "list", route=SITE) == 0
    data = envelope(capsys)["data"]
    assert (data["truncated"], data["next_cursor"]) == (False, None)


def test_download_writes_only_the_new_local_file(cli, capsys):
    out = cli.home / "hcl.pdf"
    assert cli("--json", "download", "950001", "--out", str(out), route=SITE) == 0
    assert out.read_bytes().startswith(b"%PDF") and envelope(capsys)["data"]["bytes"] == len(out.read_bytes())
    assert cli("--json", "download", "950001", "--out", str(out), route=SITE) == 2  # never overwrites
    capsys.readouterr()


def test_usage_error(cli, capsys):
    assert cli("--json", "list", "--year", "12") == 2
    assert envelope(capsys)["outcome"] == "usage" and cli.calls == []


@pytest.mark.parametrize("code", [401, 403, 429])
def test_refusal_blocks_with_durable_cooldown(cli, capsys, code):
    # these sites have no credentials, so 401/403 map to blocked (exit 5), like 429
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", code)]) == 5
    assert envelope(capsys)["outcome"] == "blocked"
    cli.calls.clear()
    assert cli("--json", "registers", "--fresh", route=[(r"/robots\.txt$", b"")]) == 5
    assert all(u.endswith("/robots.txt") for u in cli.calls)  # the register page is never re-requested
    capsys.readouterr()


def test_a_block_that_says_retry_after_0_still_waits_a_minute(cli, capsys):
    refusal = cli.mod.HTTPError("https://example.test/", 429, "err", {"Retry-After": "0"}, io.BytesIO(b""))
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", refusal)]) == 5
    path, = (cli.home / "cache").glob("*.cooldown.json")
    assert json.loads(path.read_text())["until"] > cli.mod.time.time() + 50


def test_browser_challenge_blocks(cli, capsys):
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", b"<p>Verifying your browser</p>")]) == 5
    assert envelope(capsys)["outcome"] == "blocked"


def test_upstream_5xx_three_attempts_then_exit_4(cli, capsys):
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", 503)]) == 4
    env = envelope(capsys)
    assert env["error"]["retryable"] is True and sum(u.endswith("/monitorul-oficial-local") for u in cli.calls) == 3


@pytest.mark.parametrize("flag", ["--lim", "--js"])
def test_abbreviated_flags_rejected(cli, capsys, flag):
    assert cli("list", flag, *["1"] * (flag == "--lim"), "--dry-run", "--json") == 2
    assert flag in envelope(capsys)["error"]["message"]


def test_doctor_offline(cli, capsys):
    assert cli("--json", "doctor") == 0 and cli.calls == []
    data = envelope(capsys)["data"]
    assert set(data["exit_codes"]) == {"0", "1", "2", "3", "4", "5"}
    assert data["auth_source"] == "none" and data["secret_names"] == []


def test_doctor_live_is_one_request_even_on_503(cli, capsys):
    assert cli("--json", "doctor", "--live", route=[(r"/robots\.txt$", 503)]) == 4
    assert envelope(capsys)["outcome"] != "ok" and len(cli.calls) == 1


CF_PAGE = b'<!doctype html><title>Just a moment...</title><script src="/cdn-cgi/challenge-platform/x"></script>'


@pytest.mark.parametrize("argv", [("doctor", "--live"), ("registers",)])
def test_503_challenge_blocks_with_cooldown_and_no_retry(cli, capsys, argv):
    if argv == ("registers",):  # header only, on a data page
        route = [(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", challenge_503(cli, {"cf-mitigated": "challenge"}, b""))]
    else:  # header and body, on doctor's single robots.txt request
        route = [(r"/robots\.txt$", challenge_503(cli, {"cf-mitigated": "challenge"}, CF_PAGE))]
    assert cli("--json", *argv, route=route) == 5
    assert envelope(capsys)["outcome"] == "blocked"
    assert len([u for u in cli.calls if not u.endswith("/robots.txt")]) == (1 if argv == ("registers",) else 0)
    assert list((cli.home / "cache").glob("*.cooldown.json"))


def challenge_503(cli, headers, body):
    return cli.mod.HTTPError("https://exampletown.regista.ro/x", 503, "challenge", headers, io.BytesIO(body))


def test_200_challenge_header_blocks(cli, capsys):
    reply = Resp(b"<html></html>", {"cf-mitigated": "challenge"})
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", reply)]) == 5
    assert envelope(capsys)["outcome"] == "blocked"


def test_municipality_required_without_default(cli, capsys, monkeypatch):
    monkeypatch.delenv("REGISTA_MOL_MUNICIPALITY")
    assert cli("--json", "registers") == 2
    env = envelope(capsys)
    assert env["outcome"] == "no_municipality" and "REGISTA_MOL_MUNICIPALITY" in env["error"]["next_step"] and cli.calls == []
    assert cli("--json", "doctor") == 0  # the offline health check still works unconfigured
    assert envelope(capsys)["data"]["municipality"] is None


def test_municipality_is_case_insensitive(cli, capsys):
    assert cli("--json", "--municipality", "OtherTown", "registers", route=SITE) == 0
    assert cli.calls[0] == "https://othertown.regista.ro/robots.txt"


def test_municipality_from_config_file(cli, capsys, monkeypatch):
    monkeypatch.delenv("REGISTA_MOL_MUNICIPALITY")
    monkeypatch.delenv("REGISTA_MOL_EMOL_LOCALITY")
    conf = cli.home / "config" / "regista-mol" / "config"
    conf.parent.mkdir(parents=True)
    conf.write_text("# setup\nREGISTA_MOL_MUNICIPALITY=othertown\nREGISTA_MOL_EMOL_LOCALITY='other-yy'\n")
    assert cli("--json", "registers", route=SITE) == 0
    assert cli.calls[0] == "https://othertown.regista.ro/robots.txt"
    capsys.readouterr()
    assert cli("--json", "--source", "emol", "doctor") == 0
    assert envelope(capsys)["data"]["municipality"] == "other-yy"


def test_no_remote_write_verbs():
    help_text = subprocess.run([sys.executable, str(ROOT / "regista_mol.py"), "--help"], capture_output=True, text=True).stdout
    assert set(re.search(r"\{(registers[^}]*)\}", help_text).group(1).split(",")) == COMMANDS


def test_every_command_has_help():
    for cmd in COMMANDS:
        r = subprocess.run([sys.executable, str(ROOT / "regista_mol.py"), cmd, "--help"], capture_output=True, text=True)
        assert r.returncode == 0 and "usage:" in r.stdout


def test_config_example_uses_fictional_settings(cli, capsys, monkeypatch):
    monkeypatch.delenv("REGISTA_MOL_MUNICIPALITY")
    monkeypatch.delenv("REGISTA_MOL_EMOL_LOCALITY")
    config = cli.home / "config" / "regista-mol" / "config"
    config.parent.mkdir(parents=True)
    config.write_text((ROOT / "config.example").read_text())
    for source, town in (("regista", "exampletown"), ("emol", "example-xx")):
        assert cli("doctor", "--source", source, "--json") == 0
        assert envelope(capsys)["data"]["municipality"] == town


def test_date_range_and_options_before_the_command(cli, capsys):
    assert cli("--json", "--from", "2026-01", "--to", "2026-01", "list", route=SITE) == 0  # list options before the command
    env = envelope(capsys)
    assert env["data"]["items"] and all(i["date"].startswith("2026-01") for i in env["data"]["items"])
    assert cli("--json", "list", "--from", "2027", route=SITE) == 0
    assert envelope(capsys)["outcome"] == "not_found"
    assert cli("--json", "list", "--to", "26-01") == 2
    capsys.readouterr()


def test_register_aliases_skip_the_regulations(cli):
    regs = [{"id": str(i), "key": k} for i, k in enumerate((
        "regulamentele-privind-procedurile-administrative/regulamentul-circulatia-proiectelor-de-hotarari-ale-autoritatii-deliberative",
        "regulamentele-privind-procedurile-administrative/regulamentul-circulatia-proiectelor-de-dispozitii-ale-autoritatii-executive",
        "hotararile-autoritatii-deliberative/registrul-pentru-evidenţa-proiectelor-de-hotarari-ale-autoritatii-deliberative",
        "hotararile-autoritatii-deliberative/registrul-pentru-evidenta-hotararilor-autoritatii-deliberative",
        "dispozitiile-autoritatii-executive/registrul-pentru-evidenta-proiectelor-de-dispozitii-ale-autoritatii-executive",
        "dispozitiile-autoritatii-executive/registrul-pentru-evidenta-dispozitiilor-autoritatii-executive",
        "documente-si-informatii-financiare"))]
    def pick(alias):
        return cli.mod.Client.pick(None, regs, alias, cli.mod.ALIASES)["id"]
    assert [pick(a) for a in ("drafts", "decisions", "draft-dispositions", "dispositions", "financial")] == ["2", "3", "4", "5", "6"]


def test_drift_reports_missing_record_title(cli, capsys):
    records = json.loads((FIX / "records.json").read_text())
    del records["data"][0]["councilDecisionMetadata"]["approvedCouncilDecisionTitle"]
    route = [(r"/910012\?draw", json.dumps(records).encode()), *SITE]
    assert cli("--json", "list", route=route) == 4
    env = envelope(capsys)
    assert env["outcome"] == "drift"
    assert "list" in env["error"]["message"]
    assert "councilDecisionMetadata.approvedCouncilDecisionTitle" in env["error"]["message"]
    assert cli("--json", "list", "--fresh", route=SITE) == 0
    assert envelope(capsys)["data"]["items"][0]["title"] == "Aprobarea bugetului local fictiv pe anul 2026"


def test_selftest_offline_never_opens_http(cli, capsys):
    assert cli("selftest", "--json") == 0
    assert not cli.calls
    assert [step["status"] for step in envelope(capsys)["data"]["checks"]] == ["ok", "n.a.", "n.a.", "n.a.", "n.a."]


def test_selftest_discovers_download_id(cli, capsys):
    assert cli("selftest", "--live", "--json", route=SITE) == 0
    checks = envelope(capsys)["data"]["checks"]
    assert [(step["command"], step["status"]) for step in checks] == [
        ("doctor", "ok"), ("registers", "ok"), ("list", "ok"), ("download", "ok"), ("doctor --live", "ok"),
    ]
    assert sum("/counter/" in url for url in cli.calls) == 1


@pytest.mark.parametrize("command,field,pattern,body", [
    ("registers", "registers", r"/monitorul-oficial-local$", b"<html></html>"),
    ("list", "recordsFiltered", r"/910012\?draw", b'{"data": [], "recordsFiltered": []}'),
    ("download", "attachment", r"/counter/", b"<html>Not a PDF</html>"),
])
def test_selftest_drift_row_names_command_and_field(cli, capsys, command, field, pattern, body):
    assert cli("selftest", "--live", "--json", route=[(pattern, body), *SITE]) == 4
    checks = envelope(capsys)["data"]["checks"]
    failed, = [row for row in checks if row["status"] == "fail"]
    assert failed["command"] == command
    assert failed["reason"].startswith(f"{command}: {field}:")


def test_selftest_stops_after_block(cli, capsys):
    assert cli("selftest", "--live", "--json", route=[(r"/robots\.txt$", 403)]) == 4
    checks = envelope(capsys)["data"]["checks"]
    assert [step["status"] for step in checks] == ["ok", "fail", "n.a.", "n.a.", "n.a."]
    assert len(cli.calls) == 1


@pytest.mark.parametrize("status", [401, 403, 429])
def test_block_next_step_and_recovery(cli, capsys, status):
    home = r"/monitorul-oficial-local$"
    assert cli("registers", "--json", route=SITE) == 0
    envelope(capsys)
    assert cli("registers", "--json", "--fresh", route=[(home, status), *SITE]) == 5
    assert "doctor --json" in envelope(capsys)["error"]["next_step"]
    cli.calls.clear()
    assert cli("doctor", "--json") == 0
    cooldowns = envelope(capsys)["data"]["cooldowns"]
    assert cooldowns[0]["active"] and not cli.calls
    assert cli("registers", "--json", route=SITE) == 5 and not cli.calls
    envelope(capsys)
    path, = (cli.home / "cache").glob("*.cooldown.json")
    path.write_text(json.dumps({**cooldowns[0], "until": 0}))
    assert cli("registers", "--json", route=SITE) == 0
    assert envelope(capsys)["data"]["count"] == 2


def test_network_next_step_matches_recovery(cli, capsys):
    failed = r"/monitorul-oficial-local$", cli.mod.URLError("network offline")
    assert cli("registers", "--json", route=[failed, *SITE]) == 4
    error = envelope(capsys)["error"]
    assert error["code"] == "upstream" and error["retryable"]
    assert error["next_step"] == "check connectivity and retry the same read once later"
    assert cli("registers", "--json", route=SITE) == 0
    assert envelope(capsys)["data"]["count"] == 2


@pytest.mark.parametrize("replacement,flag", [
    ("", ()),
    ("&quot;dataemitere&quot;: null, ", ()),
    ("&quot;dataemitere&quot;: &quot;&quot;, ", ()),
    ("&quot;dataemitere&quot;: [1], ", ()),
    ("&quot;dataemitere&quot;: [1], ", ("--soft-drift",)),
])
def test_optional_emol_field_warns_and_keeps_records(cli, capsys, replacement, flag):
    body = (FIX / "emol-hcl.html").read_text().replace(
        "&quot;dataemitere&quot;: &quot;2026-02-10&quot;, ", replacement)
    route = ((r"/registru-hcl/", body.encode()), *EMOL)
    assert cli("list", "--year", "2026", "--source", "emol", "--json", *flag, route=route) == 0
    output = envelope(capsys)
    assert "list: dataemitere:" in output["note"]
    assert output["data"]["items"][0]["date"] is None
    assert output["data"]["count"] == 2


def test_optional_nested_emol_attachment_keeps_other_versions(cli, capsys):
    body = (FIX / "emol-hcl.html").read_text().replace(
        "&quot;documentsversions&quot;: {", "&quot;documentsversions&quot;: {&quot;invalid&quot;: [42], ")
    assert cli("list", "--year", "2026", "--source", "emol", "--json",
               route=[(r"/registru-hcl/", body.encode()), *EMOL]) == 0
    output = envelope(capsys)
    assert "list: documentsversions['invalid']:" in output["note"]
    assert len(output["data"]["items"][0]["attachments"]) == 2


def test_optional_regista_fields_keep_record(cli, capsys):
    records = json.loads((FIX / "records.json").read_text())
    records["data"][0]["initiators"] = [42, {"name": "Council"}]
    records["data"][0]["character"] = {}
    records["data"][0]["new_site_field"] = {"unexpected": True}
    assert cli("list", "--json", route=[(r"/910012\?draw", json.dumps(records).encode()), *SITE]) == 0
    output = envelope(capsys)
    assert "list: initiators[0]:" in output["note"] and "list: character:" in output["note"]
    assert "new_site_field" not in output["note"]
    assert output["data"]["items"][0]["initiators"] == ["Council"]


@pytest.mark.parametrize("args", [(), ("list", "--limit", "0")])
def test_flag_usage_errors_never_fetch(cli, capsys, args):
    assert cli("--json", *args) == 2
    assert envelope(capsys)["error"]["code"] == "usage"
    assert cli.calls == []


def test_download_existing_path_fails_before_request(cli, capsys):
    path = cli.home / "existing"
    path.write_bytes(b"previous")
    assert cli("--json", "download", "950001", "--out", str(path), route=SITE) == 2
    assert envelope(capsys)["error"]["code"] == "usage"
    assert path.read_bytes() == b"previous" and not cli.calls


def test_download_race_preserves_existing_path(cli, capsys, monkeypatch):
    path = cli.home / "raced"
    save = cli.mod.save

    def racing_save(destination, data, *, exclusive=False):
        if destination == path:
            path.write_bytes(b"another writer's file")
        save(destination, data, exclusive=exclusive)

    monkeypatch.setattr(cli.mod, "save", racing_save)
    assert cli("--json", "download", "950001", "--out", str(path), route=SITE) == 1
    assert envelope(capsys)["error"]["code"] == "error"
    assert path.read_bytes() == b"another writer's file"


def test_robots_denial_is_not_a_retryable_cooldown(cli, capsys):
    robots = r"/robots\.txt$", b"User-agent: *\nDisallow: /monitorul-oficial-local\n"
    assert cli("registers", "--json", route=[robots, *SITE]) == 5
    assert "robots.txt" in envelope(capsys)["error"]["next_step"]
    assert len(cli.calls) == 1


@pytest.mark.parametrize("site,pattern,old,new,field", [
    ("regista", r"/910012\?draw", '"recordsFiltered"', '"differentCount"', "recordsFiltered"),
    ("emol", r"/registru-hcl/", "&quot;elements&quot;", "&quot;differentRows&quot;", "elements"),
    ("emol", r"/registru-hcl/", "&quot;id&quot;", "&quot;differentID&quot;", "id"),
])
def test_page_and_record_required_fields(cli, capsys, site, pattern, old, new, field):
    fixtures, name = (SITE, "records.json") if site == "regista" else (EMOL, "emol-hcl.html")
    changed = (FIX / name).read_text().replace(old, new, 1)
    assert cli("list", "--source", site, "--year", "2026", "--json", "--soft-drift",
               route=[(pattern, changed.encode()), *fixtures]) == 4
    error = envelope(capsys)["error"]
    assert error["code"] == "drift" and field in error["message"]
    assert "public page" in error["next_step"]
    assert cli("list", "--source", site, "--year", "2026", "--json", "--fresh", route=fixtures) == 0
    assert envelope(capsys)["data"]["count"] == 2


def test_emol_document_variants(cli, capsys):
    home = b'<a href="https://emol.ro/example-xx/documente-financiare/bugete/">Budgets</a></html>'
    route = [(r"emol\.ro/example-xx/$", home),
             (r"/documente-financiare/bugete/$", (FIX / "emol-documents.html").read_bytes()), *EMOL]
    assert cli("list", "--json", "--source", "emol", "--register", "bugete", route=route) == 0
    items = envelope(capsys)["data"]["items"]
    assert [(row["id"], row["title"], row["date"]) for row in items] == [
        ("1", "Budget notice (synthetic)", None), ("2", "Signed extract (synthetic)", "2026-01-02"),
        ("3", "Supporting note (synthetic)", "2026-01-03"),
    ]
    assert items[0]["attachments"] == ["https://emol.ro/pluginfile.php/987654321/fixture-notice.pdf"]


def test_regista_limit_stops_before_requesting_second_page(cli, capsys):
    records = json.loads((FIX / "records.json").read_text())
    records["recordsFiltered"] = 999
    route = [(r"/910012\?draw.*&start=0&", json.dumps(records).encode()),
             *(entry for entry in SITE if entry[0] != r"/910012\?draw")]
    assert cli("list", "--limit", "1", "--json", route=route) == 0
    result = envelope(capsys)
    assert result["outcome"] == "truncated" and result["data"]["register_total"] is None
    assert sum("?draw=" in url for url in cli.calls) == 1


# Incident test (static eMOL pages): --year used to return a silent empty list.
def test_static_document_with_year_is_exit_4_not_an_empty_list(cli, capsys):
    home = b'<a href="https://emol.ro/example-xx/statut/">Statute</a></html>'
    route = [(r"emol\.ro/example-xx/$", home), (r"/statut/$", b"<html><body>Statute text</body></html>"), *EMOL]
    assert cli("list", "--json", "--source", "emol", "--register", "statut", "--year", "2026", route=route) == 4
    error = envelope(capsys)["error"]
    assert error["code"] == "year_not_supported" and "omit --year" in error["message"] + error["next_step"]


# Chaos matrix: corrupt cooldown, unrecognised 200 pages, expired cooldown.
def cooldowns(cli):
    return list((cli.home / "cache").glob("*.cooldown.json"))


@pytest.mark.parametrize("garbage", ["", "{not json", '"x"', "[]", '{"until": "soon"}', '{"until": NaN, "until_utc": "x", "reason": "x"}'])
def test_corrupt_cooldown_file_counts_as_a_block(cli, capsys, garbage):
    assert cli("--json", "registers", route=SITE) == 0  # creates the cache and reaches the host name
    capsys.readouterr()
    file = cli.home / "cache" / "exampletown.regista.ro.cooldown.json"
    file.write_text(garbage)
    cli.calls.clear()
    assert cli("--json", "doctor") == 0
    assert envelope(capsys)["data"]["cooldowns"][0]["active"] is True
    assert cli("--json", "registers", "--fresh", route=SITE) == 5 and cli.calls == []
    assert envelope(capsys)["outcome"] == "blocked"
    assert json.loads(file.read_text())["until"] > cli.mod.time.time() + 3600  # it ends by itself


def test_an_empty_xdg_cache_home_means_the_default_cache(cli, capsys, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", "")
    monkeypatch.setenv("HOME", str(cli.home))
    assert cli.mod.main(["doctor", "--json"]) == 0
    assert envelope(capsys)["data"]["cache"] == str(cli.home / ".cache" / "regista-mol")


@pytest.mark.parametrize("body", [b"", b"\x00\xff garbage", b'{"error":"login"}'])
def test_200_without_register_page_is_not_ok(cli, capsys, body):
    route = [(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", body)]
    assert cli("--json", "registers", route=route) != 0
    assert envelope(capsys)["ok"] is False


def test_expired_cooldown_lets_reads_through_again(cli, capsys, monkeypatch):
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", 429)]) == 5
    capsys.readouterr()
    assert cooldowns(cli)
    now = json.loads(cooldowns(cli)[0].read_text())["until"] + 1
    monkeypatch.setattr(cli.mod.time, "time", lambda: now)
    assert cli("--json", "registers", "--fresh", route=SITE) == 0
    assert envelope(capsys)["ok"] is True


def test_challenged_needs_a_challenge_marker_not_a_widget_word(cli):
    page = b"<html><form><div class='g-recaptcha'></div><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script></form></html>"
    assert not cli.mod.challenged({}, page, 200)  # a normal page with a contact form and Cloudflare's JS script
    assert cli.mod.challenged({}, page, 403)  # the same markers with an error status
    assert cli.mod.challenged({}, b"<title>Just a moment...</title>", 200)
    assert cli.mod.challenged({"cf-mitigated": "challenge"}, b"", 200)


def test_hints_aliases_and_fields(cli, capsys):
    for argv, word, fix in ((("--json", "lst"), "lst", "--json list`?"),  # the fixture adds --cache DIR to the arguments
                            (("--json", "list", "--qurey", "x"), "--qurey", "--json list --query x`?"),
                            (("--json", "list", "--zzz"), "--zzz", "Run `regista-mol list --help`.")):
        assert cli(*argv) == 2
        e = envelope(capsys)["error"]
        assert word in e["message"] and e["next_step"].endswith(fix)
    assert cli("--json", "list", "--amount", "1", "--fields", "id,title", route=SITE) == 0
    env = envelope(capsys)
    assert env["outcome"] == "truncated" and [set(r) for r in env["data"]["items"]] == [{"id", "title"}]
    assert cli("--json", "list", "--fields", "titel", route=SITE) == 2
    assert "Did you mean 'title'?" in envelope(capsys)["error"]["next_step"]
    assert cli("--json", "list", "--all", route=SITE) == 0 and envelope(capsys)["outcome"] == "ok"


# ---- Regista pages beyond the gazette: forms, reports, report, status ------------------------------------------------------

TOWN = "https://exampletown.regista.ro"
ROBOTS = (r"/robots\.txt$", b"")


def site(name, *, post=None, home=None):
    """Route for one page; a POST to the same URL gets its own reply."""
    body = (FIX / name).read_bytes()
    return lambda request: Resp(post if post is not None and request.data else body)


def test_forms_lists_every_form_without_register_discovery(cli, capsys):
    assert cli("--json", "forms", route=[ROBOTS, (r"/formulare$", (FIX / "formulare.html").read_bytes())]) == 0
    data = envelope(capsys)["data"]
    assert data["count"] == 3 and [f["slug"] for f in data["forms"]] == ["trimite-orice-cerere", "cerere-permis", "cerere-certificat-fiscal"]
    assert data["forms"][0]["category"] == "Solicitări generale" and data["forms"][0]["title"] == "Trimite cerere & altele"
    assert data["forms"][2]["url"] == TOWN + "/formulare/taxe-si-impozite/cerere-certificat-fiscal/"
    assert not any("monitorul-oficial-local" in c for c in cli.calls)  # no register discovery for a page that is not a register
    assert cli("--json", "forms", "--query", "fiscal", "--fields", "slug", route=[ROBOTS, (r"/formulare$", (FIX / "formulare.html").read_bytes())]) == 0
    assert envelope(capsys)["data"]["forms"] == [{"slug": "cerere-certificat-fiscal"}]


def test_forms_reports_report_status_are_regista_only_and_reject_dates(cli, capsys):
    for argv in (("forms",), ("reports",), ("report", "1"), ("status", "--name", "X", "--number", "1")):
        assert cli("--json", "--source", "emol", *argv) == 2 and cli.calls == [], argv
        assert "Regista only" in envelope(capsys)["error"]["message"]
    assert cli("--json", "forms", "--from", "2026") == 2 and cli.calls == []
    assert cli("--json", "report", "1", "--limit", "2") == 2 and cli.calls == []


def test_reports_posts_the_filter_form_and_parses_rows(cli, capsys):
    route = [ROBOTS, (r"/sesizari$", (FIX / "sesizari.html").read_bytes()), (r"/filter-petition$", (FIX / "reports.json").read_bytes())]
    assert cli("--json", "reports", "--status", "declinat", "--type", "alta", route=route) == 0
    env = envelope(capsys)
    url, body = cli.posts[-1]
    assert url == TOWN + "/filter-petition"
    from urllib.parse import parse_qs
    form = parse_qs(parse_qs(body)["form"][0])
    assert parse_qs(body)["project"] == ["4242"]
    assert form["petition_type_filter[petitionType][]"] == ["12"] and form["petition_type_filter[petitionStatus]"] == ["6"]
    assert form["petition_type_filter[_token]"] == ["TOKENREPORTS123"] and form["petition_type_filter[fromDate]"] == ["01.01.2020"]
    first = env["data"]["reports"][0]
    assert (first["id"], first["date"], first["type"], first["status"], first["lat"]) == ("501", "2026-03-02", "Parcări neregulamentare", "În lucru", "45.1000")
    assert env["data"]["total"] == 2 and [r["id"] for r in env["data"]["reports"]] == ["501", "502"]  # newest first
    assert {t["id"] for t in env["data"]["types"]} == {"1", "2", "12"} and env["data"]["statuses"][0] == {"id": "1", "name": "Nouă"}
    assert cli("--json", "reports", "--from", "2026-01", "--fields", "id", route=route) == 0  # a live second run: the form is never cached
    assert envelope(capsys)["data"]["reports"] == [{"id": "501"}]
    form = parse_qs(parse_qs(cli.posts[-1][1])["form"][0], keep_blank_values=True)
    assert form["petition_type_filter[petitionType][]"] == ["1", "2", "12"] and form["petition_type_filter[petitionStatus]"] == [""]  # all types, any status


def test_reports_ambiguous_type_lists_the_choices(cli, capsys):
    assert cli("--json", "reports", "--type", "parc", route=[ROBOTS, (r"/sesizari$", (FIX / "sesizari.html").read_bytes())]) == 2
    err = envelope(capsys)["error"]
    assert "matches 2" in err["message"] and "1=Parcări neregulamentare" in err["message"] and "2=Parcări publice" in err["message"]
    assert not any(cli.posts)  # nothing was posted


def test_report_card_and_missing_report(cli, capsys):
    route = [ROBOTS, (r"/sesizari$", (FIX / "sesizari.html").read_bytes()), (r"/info-window-data$", (FIX / "report-card.json").read_bytes())]
    assert cli("--json", "report", "501", route=route) == 0
    card = envelope(capsys)["data"]["report"]
    assert card["type"] == "Parcări neregulamentare" and card["added"] == "02.03.2026" and card["status"] == "În lucru"
    assert card["description"] == "Groapa fictivă. Mulțumesc" and card["answer"] == "Am preluat sesizarea. Cu stimă"
    assert cli.posts[-1] == (TOWN + "/info-window-data", "petition=501&saasInstance=4242")
    assert cli("--json", "report", "999", route=[ROBOTS, (r"/sesizari$", (FIX / "sesizari.html").read_bytes()), (r"/info-window-data$", b'""')]) == 4
    assert envelope(capsys)["outcome"] == "not_found"
    assert cli("--json", "report", "../x") == 2


@pytest.mark.parametrize("reply,state,due", [({"status": 0}, "not_found", None), ({"status": 1, "registration_number": "7", "registration_year": 2026, "solve_date": "30.12.2026"}, "in_progress", "30.12.2026"),
                                              ({"status": 2, "registration_number": "7", "registration_year": 2026}, "solved", None)])
def test_status_posts_the_form_and_maps_the_answer(cli, capsys, reply, state, due):
    route = [ROBOTS, (r"/$", site("home-status.html", post=json.dumps(reply).encode()))]
    assert cli("--json", "status", "--name", "Nume Fictiv", "--number", "7", "--registry", "test", route=route) == 0
    env = envelope(capsys)
    from urllib.parse import parse_qs
    sent = parse_qs(cli.posts[-1][1])
    assert sent == {"form[documentType][documentCounter]": ["222"], "form[documentType][lastName]": ["Nume Fictiv"], "form[documentType][documentNumber]": ["7"],
                    "form[documentType][documentYear]": ["2026"], "form[_token]": ["TOKENSTATUS456"]}
    data = env["data"]
    assert (data["status"], data["answer_due"], data["registry"]["name"]) == (state, due, "Registrul de test") and "Nume Fictiv" not in json.dumps(data)
    assert env["outcome"] == ("not_found" if state == "not_found" else "ok")


def test_status_validation_page_is_a_usage_error_and_year_is_checked(cli, capsys):
    route = [ROBOTS, (r"/$", site("home-status.html", post=(FIX / "status-invalid.html").read_bytes()))]
    assert cli("--json", "status", "--name", "X", "--number", "12345678", route=route) == 2
    err = envelope(capsys)["error"]
    assert err["code"] == "usage" and "cel mult 6 caractere" in err["message"]
    assert cli("--json", "status", "--name", "X", "--number", "1", "--year", "1999", route=route) == 2
    assert "2026, 2025" in envelope(capsys)["error"]["message"]
    assert cli("--json", "status", "--name", "X", "--number", "1", "--registry", "nonesuch", route=route) == 2
    assert "111=Registratură generală" in envelope(capsys)["error"]["message"]


def test_old_register_page_is_read_with_the_same_layout_reader(cli, capsys):
    route = [(r"/910012/old\?draw", (FIX / "records.json").read_bytes()), (r"/910012/old$", (FIX / "register.html").read_bytes()), *SITE]
    assert cli("--json", "list", "--old", "--limit", "1", route=route) == 0
    env = envelope(capsys)
    assert env["data"]["register"]["url"].endswith("/910012/old") and env["data"]["items"][0]["source_url"].endswith("/910012/old")
    assert any(call.endswith("/910012/old") for call in cli.calls) and not any(call.endswith("/910012") for call in cli.calls)
    assert cli("--json", "--source", "emol", "list", "--old") == 2
    assert "Regista only" in envelope(capsys)["error"]["message"]


# ---- rule 16: the site's own page size, a request budget and cursors -----------------------------------------------

def regista_table(total):
    """A DataTables answer for the start and length the request asks for, over `total` synthetic rows."""
    base = json.loads((FIX / "records.json").read_text())
    row = base["data"][0]

    def reply(request):
        query = parse_qs(urlsplit(request.full_url).query)
        start, length = int(query["start"][0]), int(query["length"][0])
        assert length == 10  # the site's own DataTables page length
        data = [{**row, "id": start + i + 1} for i in range(max(0, min(length, total - start)))]
        return json.dumps({**base, "recordsFiltered": total, "recordsTotal": total, "data": data}).encode()
    return reply


def regista_site(total):
    return [(r"/counter/", b"%PDF-1.4 synthetic"), (r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", (FIX / "home.html").read_bytes()),
            (r"/910012\?draw", regista_table(total)), (r"/910012$", (FIX / "register.html").read_bytes())]


def test_regista_walk_stops_at_20_requests_then_resumes(cli, capsys):
    assert cli("--json", "list", "--query", "no such title", route=regista_site(5000)) == 0
    env = envelope(capsys)
    assert len(cli.calls) == 20 and env["outcome"] == "truncated"  # robots, index, register page, then 17 data pages
    assert (env["data"]["next_cursor"], env["data"]["requests"]) == ("170", 20)
    cli.calls.clear()
    assert cli("--json", "list", "--query", "no such title", "--cursor", "170", route=regista_site(5000)) == 0
    assert "start=170" in cli.calls[0] and len(cli.calls) == 20 and envelope(capsys)["data"]["next_cursor"] == "370"  # the index and the first page come from the cache


def test_regista_all_stops_at_200_requests(cli, capsys):
    assert cli("--json", "list", "--query", "no such title", "--all", route=regista_site(5000)) == 0
    assert len(cli.calls) == 200 and envelope(capsys)["data"]["next_cursor"] == "1970"


def test_regista_limit_cursor_is_the_exact_row_offset(cli, capsys):
    assert cli("--json", "list", "--limit", "25", route=regista_site(5000)) == 0
    env = envelope(capsys)
    assert env["outcome"] == "truncated" and env["data"]["count"] == 25 and env["data"]["next_cursor"] == "25"
    cli.calls.clear()
    assert cli("--json", "list", "--limit", "25", "--cursor", "25", route=regista_site(5000)) == 0
    assert envelope(capsys)["data"]["items"][0]["id"] == "26"


def test_regista_resumed_walk_to_the_end_is_complete(cli, capsys):
    assert cli("--json", "list", "--cursor", "20", "--all", route=regista_site(35)) == 0
    env = envelope(capsys)
    assert env["outcome"] == "ok" and env["data"]["count"] == 15 and env["data"]["next_cursor"] is None


def test_regista_download_that_runs_out_of_budget_says_where_to_look_on(cli, capsys):
    assert cli("--json", "download", "999999", "--out", str(cli.home / "x.pdf"), route=regista_site(5000)) == 1
    err = envelope(capsys)["error"]
    assert err["code"] == "local" and "--cursor 170" in err["next_step"]


def test_dry_run_sends_nothing_and_cursor_is_checked(cli, capsys):
    assert cli("--json", "list", "--limit", "30", "--dry-run", route=regista_site(5000)) == 0
    env = envelope(capsys)
    assert cli.calls == [] and env["outcome"] == "preview" and (env["data"]["estimated_requests"], env["data"]["max_requests"]) == (6, 20)
    assert cli("--json", "list", "--cursor", "abc") == 2 and cli.calls == []
    assert cli("--json", "registers", "--dry-run") == 2 and cli.calls == []
    capsys.readouterr()


def emol_page(total, per=20):
    def reply(request):
        page = int(parse_qs(urlsplit(request.full_url).query)["page"][0])
        elements = [{"id": 100000 + i, "numar": str(i), "an": 2026, "nume_ro": f"Fictiv {i}", "dataemitere": "2026-02-10", "stare": {"text": "Adoptata"}}
                    for i in range((page - 1) * per, min(page * per, total))]
        blob = json.dumps({"options": {"filtruaniregistre": [2026], "selectedYearFiltruRegistre": 2026}, "totalElements": total,
                           "elementsperpagedefault": per, "elements": elements})
        return f'<div data-data="{html.escape(blob)}"></div></html>'.encode()
    return reply


def emol_site(total):
    return [(r"emol\.ro/robots\.txt$", b""), (r"emol\.ro/example-xx/$", (FIX / "emol-home.html").read_bytes()), (r"/registru-hcl/\?an=2026&page=", emol_page(total))]


def test_emol_walk_stops_at_20_requests_then_resumes_inside_the_year(cli, capsys):
    assert cli("--json", "--source", "emol", "list", "--year", "2026", "--query", "no such title", route=emol_site(2000)) == 0
    env = envelope(capsys)
    assert len(cli.calls) == 20 and (env["outcome"], env["data"]["next_cursor"]) == ("truncated", "2026:19")  # robots, index, then 18 pages
    cli.calls.clear()
    assert cli("--json", "--source", "emol", "list", "--year", "2026", "--query", "no such title", "--cursor", "2026:99", route=emol_site(2000)) == 0
    assert cli.calls[0].endswith("page=99") and envelope(capsys)["data"]["next_cursor"] is None  # pages 99 and 100 are the last two


def test_emol_resumed_last_page_is_complete(cli, capsys):
    assert cli("--json", "--source", "emol", "list", "--year", "2026", "--cursor", "2026:3", route=emol_site(45)) == 0
    env = envelope(capsys)
    assert env["outcome"] == "ok" and env["data"]["count"] == 5 and env["data"]["next_cursor"] is None


def test_emol_unknown_cursor_year_is_usage(cli, capsys):
    assert cli("--json", "--source", "emol", "list", "--year", "2026", "--cursor", "1999:2", route=emol_site(45)) == 2
    assert envelope(capsys)["error"]["code"] == "usage"


class Cut(Resp):
    """A body cut half-way: http.client.IncompleteRead, which is not an OSError."""
    def read(self):
        raise IncompleteRead(b"%PDF", 100)


def test_a_body_cut_half_way_is_retried_then_exit_4_retryable(cli, capsys):
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", Cut(b""))]) == 4
    error = envelope(capsys)["error"]
    assert (error["code"], error["retryable"]) == ("upstream", True) and len(cli.calls) == 1 + 3


def test_a_refusal_with_a_cut_body_still_blocks(cli, capsys):
    class Page(io.BytesIO):
        def read(self, *_):
            raise IncompleteRead(b"no", 100)
    refusal = cli.mod.HTTPError("https://exampletown.regista.ro/x", 403, "err", {}, Page())
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", refusal)]) == 5
    assert len(cooldowns(cli)) == 1


@pytest.mark.parametrize("headers,partial", [({"cf-mitigated": "challenge"}, b""), ({}, b"<html><title>Just a moment")])
def test_a_200_challenge_cut_half_way_is_sent_once_and_cools_down(cli, capsys, headers, partial):
    class Page(Resp):
        def read(self):
            raise IncompleteRead(partial, 100)
    assert cli("--json", "registers", route=[(r"/robots\.txt$", b""), (r"/monitorul-oficial-local$", Page(b"", headers))]) == 5
    assert len(cli.calls) == 2 and len(cooldowns(cli)) == 1 and envelope(capsys)["outcome"] == "blocked"


def test_a_limit_that_cuts_rows_already_read_gives_no_cursor(cli, capsys):
    for argv, route in ((("--source", "emol", "list", "--year", "2026"), emol_site(45)), (("list", "--query", "bugetului"), regista_site(500)),
                        (("list", "--from", "2020"), regista_site(500))):
        assert cli("--json", *argv, "--limit", "5", route=route) == 0
        env = envelope(capsys)
        assert (env["outcome"], env["data"]["count"], env["data"]["truncated"], env["data"]["next_cursor"]) == ("truncated", 5, True, None), argv
        assert "raise --limit" in env["note"]
    assert cli("--json", "--source", "emol", "list", "--year", "2026", "--limit", "20", route=emol_site(45)) == 0
    assert envelope(capsys)["data"]["next_cursor"] == "2026:2"  # nothing read was cut: page 2 is the next row


@pytest.mark.parametrize("argv,page,fixture", [
    (("registers",), r"/monitorul-oficial-local$", "home.html"), (("--source", "emol", "registers"), r"example-xx/$", "emol-home.html"), (("forms",), r"/formulare$", "formulare.html")])
def test_a_page_cut_with_no_length_header_is_not_a_short_list_and_is_not_cached(cli, capsys, argv, page, fixture):
    whole = (FIX / fixture).read_bytes()
    robots = (r"/robots\.txt$", b"")
    assert cli("--json", *argv, route=[robots, (page, whole[:whole.rindex(b"</a>") + 4])]) == 4
    error = envelope(capsys)["error"]
    assert (error["code"], error["retryable"]) == ("upstream", True) and "</html>" in error["message"]
    assert cli("--json", *argv, route=[robots, (page, whole)]) == 0


def test_an_impossible_date_or_a_reversed_range_is_a_usage_error(cli, capsys):
    for argv in (("--from", "2026-13"), ("--to", "2026-01-32"), ("--from", "2026-12", "--to", "2026-01"), ("--from", "2026-02-10", "--to", "2026-01"), ("--from", "2027", "--to", "2026-05")):
        assert cli("--json", "list", *argv, route=SITE) == 2 and cli.calls == [], argv
        assert "--from" in envelope(capsys)["error"]["message"]
    for argv in (("--from", "2026-01-31", "--to", "2026-01"), ("--from", "2026", "--to", "2026-01")):  # --to a month or a year is the whole of it
        assert cli("--json", "list", *argv, route=SITE) == 0, argv
        capsys.readouterr()


def test_an_emol_cursor_of_the_wrong_shape_is_a_usage_error(cli, capsys):
    home = b'<a href="https://emol.ro/example-xx/documente-financiare/bugete/">Budgets</a></html>'
    for argv, route, shape in ((("--register", "bugete", "--cursor", "2026:3"), [(r"example-xx/$", home), *EMOL], "expected PAGE"),
                               (("--year", "2026", "--cursor", "2026", "--fresh"), emol_site(45), "expected YEAR:PAGE")):
        assert cli("--json", "--source", "emol", "list", *argv, route=route) == 2, argv
        assert shape in envelope(capsys)["error"]["message"]
