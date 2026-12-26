#!/usr/bin/env python3
"""Read published municipal decisions, dispositions and notices from Regista (<town>.regista.ro) and eMOL (emol.ro/<town>-<county code>)."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import difflib
from email.utils import parsedate_to_datetime
import fcntl
import hashlib
from html import unescape
import io
import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time
import unicodedata
import zipfile
from http.client import HTTPException
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

from cli_session import require_installed
from cli_session.cli import hint
from regista_mol_schemas import SCHEMAS, violations

VERSION = "2.1.0"
AGENT = f"regista-mol/{VERSION}"
# --register shortcuts: a slug fragment each (the numeric register IDs differ per town); "registrul-pentru-evidenta-" keeps the
# draft aliases off the procedural regulations, whose slugs also contain "proiectelor-de-hotarari/dispozitii".
ALIASES = {"decisions": "registrul-pentru-evidenta-hotararilor", "drafts": "registrul-pentru-evidenta-proiectelor-de-hotarari",
           "dispositions": "registrul-pentru-evidenta-dispozitiilor", "draft-dispositions": "registrul-pentru-evidenta-proiectelor-de-dispozitii",
           "financial": "documente-si-informatii-financiare", "statute": "statutul", "minutes": "procesele-verbale-ale-sedintelor",
           "marriages": "declaratiilor-de-casatorie", "notices": "lit-a-g-si-care"}
EMOL_ALIASES = {"hcl": "registru-hcl", "phcl": "registru-phcl", "dp": "registru-dp", "pdp": "registru-pdp", "decisions": "registru-hcl",
                "drafts": "registru-phcl", "dispositions": "registru-dp", "draft-dispositions": "registru-pdp", "statute": "statut"}
DAY = re.compile(r"\d{4}(?:-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?)?")  # --from/--to: a year, month or day prefix of an ISO date
CHALLENGE_MARKERS = (b"Verifying your browser", b"_cf_chl_opt", b"<title>Just a moment", b"captcha-delivery.com")  # only on a challenge page
WIDGET_MARKERS = (b"/cdn-cgi/challenge-platform/", b"g-recaptcha", b"h-captcha")  # also on normal pages (Cloudflare's JS script, contact forms): count only with an error status
SETTINGS = {False: "REGISTA_MOL_MUNICIPALITY", True: "REGISTA_MOL_EMOL_LOCALITY"}  # keyed by --source emol
# These sources set a PHPSESSID / MoodleSession cookie but serve every register read without it. The cookie jar below exists for the
# Regista forms that check a CSRF token against the session (request status, report filters): it lives for one run and is never saved.
# 401/403 therefore means the site refuses us (exit 5), not an expired session.


class Failure(Exception):
    def __init__(self, code, message, kind=None, retryable=False, next_step=None):
        super().__init__(message)
        self.code, self.retryable, self.next_step = code, retryable, next_step
        self.kind = kind or {1: "error", 2: "usage", 4: "upstream", 5: "blocked"}.get(code, "error")


LIMIT = 100  # default row cap of `list`, `forms` and `reports`
CAP, CAP_ALL = 20, 200  # requests per run, by default and with --all (CLI contract rule 16)
PAGE = 10  # rows per Regista request: the site's own table sets no page length, so DataTables uses its default of 10
LISTING = ("list", "forms", "reports")
EXTRA = ("forms", "reports", "report", "status")  # Regista pages beyond the gazette registers: they need no register discovery
NEXT = {"usage": "run `regista-mol --help` or `regista-mol <command> --help`",
        "no_municipality": "pass --municipality TOWN, or set REGISTA_MOL_MUNICIPALITY (Regista subdomain) / REGISTA_MOL_EMOL_LOCALITY (eMOL locality code) in the environment or in ${XDG_CONFIG_HOME:-~/.config}/regista-mol/config",
        "blocked": "stop: the site refused or throttled. Do not retry before the cool-down in `regista-mol doctor --json` (same cache, cooldowns) ends",
        "upstream": "check the register and record ID with `registers` and `list`; if the public page works, report the CLI error",
        "selftest": "read the failing check and run the named command for details",
        "drift": "check the named field on the public page and report the shape change with the command and source URL",
        "not_found": "list the register without --query (and run `registers`) to see the real IDs and years",
        "year_not_supported": "repeat the command without --year, --from and --to",
        "no_attachment": "the record has no downloadable file; read the record's `attachments` from `list`",
        "error": "run `regista-mol doctor --json` and read the message"}


class Budget(Failure):
    """The run's request budget is spent; the readers turn it into a partial result with a cursor."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, destination):
        return None


def save(path, data, *, exclusive=False):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def wait_seconds(headers, default):
    """Retry-After as seconds (delta or HTTP-date), else default."""
    value = (headers.get("Retry-After") or "").strip() if headers else ""
    if value.isdigit():
        return int(value)
    try:
        return max(0, int(parsedate_to_datetime(value).timestamp() - time.time()))
    except (TypeError, ValueError, IndexError):
        return default


def cooling(path):
    """A cool-down file, or None. One that cannot be read counts as active: it was a block, only its end is lost."""
    try:
        c = json.loads(path.read_text())
        if not 0 <= c["until"] < float("inf"):  # NaN too: it would compare as ended
            raise ValueError
        return {**c, "until_utc": c["until_utc"], "reason": c["reason"], "active": c["until"] > time.time()}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return {"until": None, "until_utc": None, "reason": "the cool-down file cannot be read", "active": True}


def last_request(path):
    """Time of the last request, 0 when there was none. A damaged clock counts as just now: the run waits its pause and the next write repairs it."""
    try:
        last = float(path.read_text())
        return last if 0 <= last <= time.time() else time.time()  # NaN, infinite or a date still to come
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        return time.time()


def challenged(headers, content, status=200):
    """A bot challenge is a block whatever the status code (Cloudflare header or challenge-page marker; a widget marker only with an error status)."""
    head = content[:8192]
    return (((headers or {}).get("cf-mitigated") or "").lower() == "challenge" or any(m in head for m in CHALLENGE_MARKERS)
            or (status >= 400 and any(m in head for m in WIDGET_MARKERS)))


def config_file():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "regista-mol" / "config"


def setting(name):
    """Environment first, then the optional KEY=VALUE config file (# comments, quotes dropped)."""
    if os.environ.get(name, "").strip():
        return os.environ[name].strip()
    try:
        lines = config_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#") and key.strip() == name:
            return value.strip().strip("\"'") or None
    return None


def normalized(value):
    return "".join(letter for letter in unicodedata.normalize("NFKD", unquote(value).casefold())
                   if not unicodedata.combining(letter))


def clean(html):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html or "")).split())


def error_page(error):
    """The body of an HTTP error, whole or cut: the status still says what happened."""
    try:
        with error:
            return error.read()
    except (OSError, HTTPException) as cut:
        return getattr(cut, "partial", b"")


class Client:
    def __init__(self, origin, cache, max_age, attempts=3, budget=CAP):
        self.origin = origin
        self.budget, self.sent = budget, 0  # network attempts of this run; cache hits are free
        self.next_cursor = None  # where a cut-off listing resumes
        self.attempts = attempts  # doctor --live uses 1: exactly one request
        self.cache = cache
        self.max_age = max_age
        self.opener = build_opener(NoRedirect(), HTTPCookieProcessor(CookieJar()))
        self.responses = []
        self.command = "doctor"
        self.warnings = []
        self.partial = False  # True when --limit stopped paging before the register's end
        self.delay = 0
        robots_url = origin + "/robots.txt"
        robots = self.fetch(robots_url, allow_missing=True)
        self.policy = RobotFileParser(robots_url)
        self.policy.parse(robots.decode("utf-8", errors="replace").splitlines())
        self.delay = self.policy.crawl_delay(AGENT) or 0

    def fetch(self, url, *, xhr=False, allow_missing=False, data=None, cache=True, html=False):
        """GET, or POST of the form `data` (urlencoded); cache=False always asks the site (a CSRF page or a live status); html=True wants a page whole to its </html>."""
        url_parts = urlsplit(url)
        if (url_parts.scheme, url_parts.netloc) != ("https", urlsplit(self.origin).netloc):
            raise Failure(4, "URL is outside the municipal site")
        if not allow_missing and not self.policy.can_fetch(AGENT, url):
            raise Failure(5, f"robots.txt disallows {url}", next_step="use the public website manually; robots.txt disallows this automated read")
        body = urlencode(data).encode() if data else None
        key = hashlib.sha256((str(xhr) + url + (body or b"").decode()).encode()).hexdigest()
        index = self.cache / (key + ".json")
        cooldown = self.cache / (url_parts.netloc + ".cooldown.json")

        def halt(message, headers=None, default=6 * 3600):
            until = time.time() + max(60, wait_seconds(headers, default))
            save(cooldown, json.dumps({"until": until, "until_utc": stamp(until), "reason": message}).encode())
            return Failure(5, f"{message}; cool-down until {stamp(until)}")

        cool = cooling(cooldown)  # read under the cache lock, before cache hits
        if cool and cool["active"]:
            if cool["until"] is None:  # start a new one, so that it ends by itself
                raise halt(f"{url_parts.netloc}: {cool['reason']}")
            raise Failure(5, f"{url_parts.netloc} is cooling down until {cool['until_utc']} ({cool['reason']})")
        if cache and index.exists() and self.max_age > 0:
            entry = json.loads(index.read_text())
            raw = self.cache / entry["body"]
            if raw.exists() and time.time() - index.stat().st_mtime <= self.max_age:
                content = raw.read_bytes()
                if hashlib.sha256(content).hexdigest() == entry["sha256"]:
                    self.responses.append({**entry, "raw": str(raw), "cached": True})
                    return content
        headers = {"User-Agent": AGENT}
        if xhr:
            headers.update({"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
        if body:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        clock = self.cache / (url_parts.netloc + ".clock")

        for attempt in range(self.attempts):
            require_installed()  # the one network call is below: refuses outside a mise install
            if self.sent >= self.budget:
                raise Budget(1, f"request budget of {self.budget} used up", "local", next_step=f"run again with the next_cursor of the result, or pass --all ({CAP_ALL} requests)")
            self.sent += 1
            previous = last_request(clock)
            wait = max(self.delay, random.uniform(10, 10.5) * 2**attempt)
            time.sleep(max(0, previous + wait - time.time()))
            save(clock, str(time.time()).encode())
            try:
                with self.opener.open(Request(quote(url, safe=":/?&=%+,;@!$'()*~[]"), data=body, headers=headers, method="POST" if body else "GET"), timeout=30) as response:
                    status, cut = response.status, None
                    try:
                        content = response.read()
                    except (OSError, HTTPException) as error:
                        content, cut = getattr(error, "partial", b""), error
                    if challenged(response.headers, content, status):  # before the retry: a challenge cut half-way is still one
                        raise halt(f"{url_parts.netloc} returned a browser challenge (HTTP {status})", response.headers)
                    if cut:
                        raise cut
                break
            except HTTPError as error:
                status = error.code
                page = error_page(error)
                if challenged(error.headers, page, status):  # before the 5xx branch: a challenge is never retried
                    raise halt(f"{url_parts.netloc} returned a browser challenge (HTTP {status})", error.headers) from error
                if allow_missing and status in (404, 410):
                    content = b""
                    break
                if status in (401, 403, 429):  # terminal: no replay, a durable cool-down for every later run
                    raise halt(f"{url_parts.netloc} refused the request with HTTP {status}", error.headers, 3600 if status == 429 else 6 * 3600) from error
                if not 500 <= status < 600:
                    raise Failure(4, f"{url_parts.netloc} returned HTTP {status}") from error
                if attempt == self.attempts - 1:
                    raise Failure(4, f"{url_parts.netloc} returned HTTP {status} after {self.attempts} attempt(s)", retryable=True) from error
            except (URLError, TimeoutError, ConnectionError, HTTPException) as error:  # a body cut half-way is an HTTPException
                if attempt == self.attempts - 1:
                    raise Failure(4, f"{url_parts.netloc} could not be reached: {error}", retryable=True,
                                  next_step="check connectivity and retry the same read once later") from error
        if html and b"</html>" not in content.lower():  # cut with no length header: never cached, never read as a short list
            raise Failure(4, f"{url} came without its </html>: cut half-way, or the page changed", retryable=True, next_step="retry the same read once later; if it repeats, the page changed")
        digest = hashlib.sha256(content).hexdigest()
        raw = self.cache / (digest + ".body")
        if not raw.exists():
            save(raw, content)
        entry = {"url": url, "utc": datetime.now(timezone.utc).isoformat(),
                 "status": status, "sha256": digest, "body": raw.name}
        if cache:
            save(index, json.dumps(entry).encode())
        self.responses.append({**entry, "raw": str(raw), "cached": False})
        return content

    def drift(self, field, reason):
        raise Failure(4, f"{self.command}: {field}: {reason}", "drift")

    def validate(self, name, value, fields=None):
        for field, reason, optional, location in list(violations(value, SCHEMAS["$defs"][name])):
            label = fields.get(field, field) if fields else field
            if not optional:
                self.drift(label, reason)
            warning = f"{self.command}: {label}: {reason}"
            if warning not in self.warnings:
                self.warnings.append(warning)
            if location is not None:
                container, key = location
                if isinstance(container, list):
                    container[key] = None
                else:
                    del container[key]

    def check_registers(self, registers):
        if not registers:
            self.drift("registers", "no recognizable register links")
        for register in registers:
            self.validate("register", register)
        return list(registers)

    def pick(self, registers, wanted, aliases):
        """One register from numeric ID, alias or normalized slug fragment; ambiguity is an error that lists the matches."""
        wanted = aliases.get(wanted, wanted)
        hits = [r for r in registers if wanted == r["id"] or wanted == r["key"]] \
            or [r for r in registers if normalized(wanted) in normalized(r["key"])]
        if len(hits) != 1:
            raise Failure(4 if not hits else 2, f"register {wanted!r} matches {len(hits)}: " + ", ".join(r["id"] for r in registers), "not_found" if not hits else None)
        return hits[0]


class Regista(Client):
    def registers(self):
        home_url = self.origin + "/monitorul-oficial-local"
        home = self.fetch(home_url, html=True).decode()
        seen = {"source_url": home_url, "retrieved_utc": self.responses[-1]["utc"]}
        found = {}
        for href, label in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', home, re.S):
            path = urlsplit(unescape(href)).path
            m = re.fullmatch(r"/monitorul-oficial-local/(.+)/(\d+)/?", path)
            if m and m.group(2) not in found:
                found[m.group(2)] = {"id": m.group(2), "section": m.group(1).split("/")[0], "key": m.group(1),
                                     "title": clean(label), "url": urljoin(home_url, unescape(href)), **seen}
        return self.check_registers(found.values())

    def records(self, register, year, enough=None, cursor=None):
        """enough = stop paging once this many rows are in (the caller's --limit without --query). cursor = the row offset to start at.
        A spent request budget returns the rows read so far; next_cursor says where to carry on."""
        page = self.fetch(register["url"]).decode()
        block = re.search(r"var columns = (\{.*?\});\s*\n", page, re.S)
        columns = re.findall(r'"data":\s*"([^"]+)"', block.group(1)) if block else []
        if len(columns) < 3:
            self.drift("columns", "missing DataTables column definition")
        rows, start = [], int(cursor or 0)
        first = start
        while True:
            params = {"draw": 1, "start": start, "length": PAGE, "search[value]": "", "search[regex]": "false"}
            for i, name in enumerate(columns):
                prefix = f"columns[{i}]"
                params.update({prefix + "[data]": name, prefix + "[name]": "", prefix + "[orderable]": "false",
                               prefix + "[searchable]": str(i < len(columns) - 1).lower(),
                               prefix + "[search][value]": str(year) if year and i == 2 else "",
                               prefix + "[search][regex]": "false"})
            try:
                body = self.fetch(register["url"] + "?" + urlencode(params), xhr=True)
            except Budget:
                self.partial, self.next_cursor = True, str(start)
                return rows
            try:
                payload = json.loads(body)
            except ValueError:
                self.drift("data", "expected JSON records page")
            self.validate("regista_page", payload)
            batch, total = payload["data"], int(payload["recordsFiltered"])
            if total < 0:
                self.drift("recordsFiltered", "expected a nonnegative count")
            records = [self.record(row, columns, register) for row in batch]
            rows.extend(records)
            start += len(records)
            if enough and len(rows) >= enough and start < total:
                self.partial, self.next_cursor = True, str(first + enough)
                return rows
            if start == total and (first or len({row["id"] for row in rows}) == total):  # a resumed run cannot compare ids with the rows of earlier runs
                return rows
            if not batch or start >= total:
                raise Failure(4, "Regista returned incomplete or repeated records")

    def record(self, row, columns, register):
        if not isinstance(row, dict):
            self.drift("data[]", "expected a record object")

        def get(path):
            value = row
            for part in path.split("."):
                if not isinstance(value, dict) or part not in value:
                    return missing
                value = value[part]
            return value

        missing = object()
        fields = dict(zip(("id", "number", "title", "date", "files"), ("id", *columns[:3], columns[-1])))
        fields.update({name: name for name in ("character", "documentType", "initiators")})
        projected = {name: value for name, path in fields.items() if (value := get(path)) is not missing}
        self.validate("regista_row", projected, fields)
        number, title, when = (projected[name] for name in ("number", "title", "date"))
        stamp = re.search(r"moment\.unix\((\d+)\)", when or "")
        date = datetime.fromtimestamp(int(stamp.group(1)), ZoneInfo("Europe/Bucharest")).date().isoformat() if stamp else None
        initiators = [i.get("name") for i in projected.get("initiators", []) if i and i.get("name")]
        attachments = [urljoin(register["url"], unescape(h)) for h in re.findall(r'href=["\']([^"\']+)["\']', projected["files"] or "")
                       if urlsplit(unescape(h)).path.startswith("/counter/")]
        out = {"id": str(row["id"]), "number": number, "title": clean(title), "date": date, "register": register["id"],
               "attachments": list(dict.fromkeys(attachments))}
        if initiators:
            out["initiators"] = initiators
        kind = projected.get("character") or projected.get("documentType")
        if kind:
            out["type"] = kind
        return out


    # ---- site pages beyond the official gazette: e-forms catalogue, public reports map, request status ------------

    def options(self, page, select_id):
        m = re.search(rf'<select[^>]*id="{select_id}".*?</select>', page, re.S)
        if not m:
            self.drift(select_id, "select not found")
        return [{"id": v, "name": clean(label)} for v, label in re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', m[0], re.S) if v != ""]

    def choose(self, values, wanted, flag):
        """One catalogue entry from an id or a (accent-insensitive) name fragment; several or none is a usage error that lists them."""
        hits = [v for v in values if wanted == v["id"] or normalized(wanted) == normalized(v["name"])] or [v for v in values if normalized(wanted) in normalized(v["name"])]
        if len(hits) != 1:
            raise Failure(2, f"{flag} {wanted!r} matches {len(hits)}: " + ", ".join(f"{v['id']}={v['name']}" for v in (hits or values)))
        return hits[0]

    def forms(self):
        url = self.origin + "/formulare"
        page = self.fetch(url, html=True).decode()
        seen = {"source_url": url, "retrieved_utc": self.responses[-1]["utc"]}
        rows = []
        for block in re.findall(r'<li class="col-lg-6">(.*?)</li>', page, re.S):
            category = re.search(r"<h3>(.*?)</h3>", block, re.S)
            for href, title in re.findall(r'<a class="colored-link" href="([^"]+)">\s*<span>(.*?)</span>', block, re.S):
                path = unescape(href)
                rows.append({"category": clean(category[1]) if category else None, "title": clean(title), "slug": path.strip("/").rsplit("/", 1)[-1],
                             "url": urljoin(url, path), **seen})
        if not rows:
            self.drift("forms", "no form links on the page")
        return rows

    def report_form(self):
        url = self.origin + "/sesizari"
        page = self.fetch(url, cache=False).decode()  # the filter form carries a CSRF token bound to this run's cookie
        token, project = re.search(r'name="petition_type_filter\[_token\]"[^>]*value="([^"]+)"', page), re.search(r"let project = (\d+);", page)
        dates = [re.search(rf'id="petition_type_filter_{n}"[^>]*value="([^"]*)"', page) for n in ("fromDate", "toDate")]
        if not (token and project and all(dates)):
            self.drift("sesizari", "filter form, token or project id not found")
        return {"url": url, "token": token[1], "project": project[1], "dates": [d[1] for d in dates],
                "types": self.options(page, "petition_type_filter_petitionType"), "statuses": self.options(page, "petition_type_filter_petitionStatus")}

    def reports(self, kind, status):
        form = self.report_form()
        types = [self.choose(form["types"], kind, "--type")] if kind else form["types"]
        state = self.choose(form["statuses"], status, "--status") if status else None
        serialized = urlencode([("petition_type_filter[petitionType][]", t["id"]) for t in types] + [
            ("petition_type_filter[petitionStatus]", state["id"] if state else ""), ("petition_type_filter[fromDate]", form["dates"][0]),
            ("petition_type_filter[toDate]", form["dates"][1]), ("petition_type_filter[_token]", form["token"])])
        body = self.fetch(self.origin + "/filter-petition", xhr=True, data={"form": serialized, "project": form["project"]}, cache=False)
        try:
            payload = json.loads(body)["response"]
            names = {v["id"]: v["name"] for v in form["types"]}, {v["id"]: v["name"] for v in form["statuses"]}
            rows = []
            for r in payload:
                where = json.loads(r["coordinates"]) if r.get("coordinates") else {}
                rows.append({"id": str(r["id"]), "date": r["createdAt"]["date"][:10], "type": names[0].get(str(r["type"])), "type_id": str(r["type"]),
                             "status": names[1].get(str(r["status"])), "status_id": str(r["status"]), "lat": where.get("lat"), "lng": where.get("lng"),
                             "description": clean(r.get("description"))})
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self.drift("filter-petition", f"unexpected response ({type(error).__name__})")
        seen = {"source_url": form["url"], "retrieved_utc": self.responses[-1]["utc"]}
        return [{**row, **seen} for row in sorted(rows, key=lambda r: (r["date"], int(r["id"])), reverse=True)], form

    def report(self, report_id):
        if not re.fullmatch(r"\d{1,9}", report_id):
            raise Failure(2, f"invalid report id {report_id!r}, expected digits (see `reports`)")
        url = self.origin + "/sesizari"
        project = re.search(r"let project = (\d+);", self.fetch(url).decode())
        if not project:
            self.drift("sesizari", "project id not found")
        raw = self.fetch(self.origin + "/info-window-data", xhr=True, data={"petition": report_id, "saasInstance": project[1]})
        try:
            card = json.loads(raw)
        except ValueError:
            self.drift("info-window-data", "expected a JSON string")
        if not isinstance(card, str) or "map-tooltip" not in card:
            raise Failure(4, f"report {report_id} is not on the public map", "not_found", next_step="list the reports with `regista-mol reports`")
        parts = {clean(label).rstrip(":").split()[0].casefold(): clean(value) for label, value in re.findall(r"<label>(.*?)</label>(.*?)</div>", card, re.S)}
        head = re.search(r'map-tooltip-header[^>]*>(.*?)</div>', card, re.S)
        return {"id": report_id, "type": clean(head[1]) if head else None, "added": next((v for k, v in parts.items() if k.startswith("adaug")), None),
                "status": next((v for k, v in parts.items() if k.startswith("stare")), None), "description": parts.get("descriere"),
                "answer": next((v for k, v in parts.items() if k.startswith("r")), None), "source_url": url, "retrieved_utc": self.responses[-1]["utc"]}

    def status(self, registry, name, number, year):
        url = self.origin + "/"
        page = self.fetch(url, cache=False).decode()  # token and cookie of this run
        token = re.search(r'name="form\[_token\]"[^>]*value="([^"]+)"', page)
        registries, years = self.options(page, "form_documentType_documentCounter"), self.options(page, "form_documentType_documentYear")
        if not token:
            self.drift("home", "status form token not found")
        chosen = self.choose(registries, registry, "--registry") if registry else registries[0]
        year = str(year) if year else years[0]["id"]
        if year not in {y["id"] for y in years}:
            raise Failure(2, f"--year {year} is not offered by this town: " + ", ".join(y["id"] for y in years))
        body = self.fetch(url, xhr=True, cache=False, data={"form[documentType][documentCounter]": chosen["id"], "form[documentType][lastName]": name,
                                                            "form[documentType][documentNumber]": number, "form[documentType][documentYear]": year, "form[_token]": token[1]})
        try:
            answer = json.loads(body)
            state = {0: "not_found", 1: "in_progress", 2: "solved"}[int(answer["status"])]
        except (ValueError, KeyError, TypeError):
            errors = [clean(m) for m in re.findall(r'class="form-error-message">(.*?)</span>', body.decode(errors="replace"), re.S)]
            if errors:  # the form came back with its own validation messages (HTML instead of JSON)
                raise Failure(2, "the town's form rejected the input: " + "; ".join(dict.fromkeys(errors)), next_step="fix the --name/--number/--year value named in the message")
            self.drift("status", "expected a JSON status 0, 1 or 2")
        return {"registry": chosen, "number": number, "year": year, "status": state, "registration_number": answer.get("registration_number"),
                "registration_year": answer.get("registration_year"), "answer_due": answer.get("solve_date") if state == "in_progress" else None,
                "registries": registries, "source_url": url, "retrieved_utc": self.responses[-1]["utc"]}


class Emol(Client):
    def __init__(self, site, cache, max_age, budget=CAP):
        self.site = site
        super().__init__("https://emol.ro", cache, max_age, budget=budget)

    def page(self, key, query=""):
        return self.fetch("/".join(p for p in (self.origin, self.site, key) if p) + "/" + query, html=True).decode()

    def registers(self):
        home = self.page("")
        seen = {"source_url": f"https://emol.ro/{self.site}/", "retrieved_utc": self.responses[-1]["utc"]}
        found = {}
        menus = set()
        prefix = f"https://emol.ro/{self.site}/"
        for href, label in re.findall(r"""<a[^>]+href=["']([^"']+)["'][^>]*>(.*?)</a>""", home, re.S):
            url = unescape(href)
            if not url.startswith(prefix):
                continue
            key = urlsplit(url.removeprefix(prefix)).path.strip("/")
            if re.fullmatch(r"lista-alte-documente/[a-z-]+", key):
                if key in menus:
                    continue
                menus.add(key)
                menu = self.page(key)
                menu_seen = {"source_url": prefix + key + "/", "retrieved_utc": self.responses[-1]["utc"]}
                for cid, name in re.findall(r'href="[^"]*/(alte-documente-category/[a-z-]+/[0-9]+)"[^>]*>(.*?)</a>', menu, re.S):
                    title = clean(name)
                    count = re.search(r" (\d+) documente?$", title)
                    found[cid] = {"id": cid, "section": "alte-documente", "key": cid, "title": title[:count.start()] if count else title,
                                  "url": prefix + cid + "/", "documents": int(count.group(1)) if count else None, **menu_seen}
            elif re.fullmatch(r"registru-[a-z]+|registratura/[A-Z]+|(?:documente-financiare|alte-documente)/[a-z-]+|statut|regulament-(?:hcl|dispozitii)", key):
                found.setdefault(key, {"id": key, "section": key.split("/")[0] if "/" in key else "registru" if key.startswith("registru-") else "document",
                                       "key": key, "title": clean(label) or key, "url": prefix + key + "/", **seen})
        return self.check_registers(found.values())

    def blob(self, html, attribute):
        m = re.search(rf'{attribute}="([^"]*)"', html)
        if not m:
            self.drift(attribute, "missing embedded JSON block")
        try:
            return json.loads(unescape(m.group(1)))
        except ValueError:
            self.drift(attribute, "invalid embedded JSON")


    def records(self, register, year, enough=None, cursor=None):
        """cursor = YEAR:PAGE for the year registers, PAGE for the document listings: the next page of the site's own listing."""
        key, section = register["key"], register["section"]
        if section == "document":
            return self.static_document(register, year)
        listing = section in ("alte-documente", "documente-financiare")
        if cursor and listing == (":" in cursor):
            raise Failure(2, f"--cursor {cursor!r} is not a next_cursor of {key}, expected {'PAGE' if listing else 'YEAR:PAGE'}")
        if listing:
            return self.documents(register, year, enough, cursor)

        registry = section == "registratura"
        parameter = "year" if registry else "an"
        option = "ani" if registry else "filtruaniregistre"
        filter_key = "selectedAn" if registry else "selectedYearFiltruRegistre"
        if year:
            years = [year]
        else:
            initial = self.blob(self.page(key), "data-data")
            self.validate("emol_page", initial)
            years = initial["options"].get(option)
            if not isinstance(years, list) or any(type(y) not in (int, str) for y in years):
                self.drift(f"options.{option}", "expected a year list")
        rows = []
        resume_year, _, resume_page = (cursor or "").partition(":")
        if cursor and str(resume_year) not in map(str, years):
            raise Failure(2, f"--cursor {cursor!r} names a year this register does not list ({', '.join(map(str, years))})", next_step="use the next_cursor of the previous result with the same --register and --year")
        years = years[[str(y) for y in years].index(resume_year):] if cursor else years
        for y in years:
            if enough and len(rows) >= enough:
                self.partial, self.next_cursor = True, f"{y}:1"
                return rows
            seen = set()
            page = int(resume_page) if cursor and str(y) == resume_year else 1
            before = 0  # rows of this year on the pages before the first one read
            while True:
                try:
                    html = self.page(key, f"?{parameter}={y}&page={page}")
                except Budget:
                    self.partial, self.next_cursor = True, f"{y}:{page}"
                    return rows
                data = self.blob(html, "data-data")
                self.validate("emol_page", data)
                if page > 1 and not seen:
                    before = (page - 1) * int(data.get("elementsperpagedefault") or len(data["elements"]))
                selected = data["options"].get(filter_key)
                if selected is not None and str(selected) != str(y):
                    raise Failure(4, f"eMOL returned year {selected} for {key}, requested {y}")
                batch = data["elements"]
                records = [self.record(e, register, y) for e in batch]
                ids = {record["id"] for record in records}
                if seen & ids or len(ids) != len(batch) or (not batch and before + len(seen) != int(data["totalElements"])):
                    raise Failure(4, f"incomplete or repeated eMOL page for {key}, year {y}")
                seen.update(ids)
                rows.extend(records)
                if before + len(seen) == int(data["totalElements"]):
                    break
                if enough and len(rows) >= enough:
                    self.partial, self.next_cursor = True, f"{y}:{page + 1}"
                    return rows
                if before + len(seen) > int(data["totalElements"]):
                    raise Failure(4, f"eMOL record count changed for {key}, year {y}")
                page += 1
        return rows

    def record(self, e, register, year=None):
        self.validate("emol_row", e)
        attachments = [e.get("fileurl"), (e.get("document") or {}).get("fileurl") if isinstance(e.get("document"), dict) else None]
        attachments.extend(v.get("fileurl") for v in (e.get("documentsversions") or {}).values())
        label = e.get("nume_ro") or e.get("titlu") or e.get("denumire") or e.get("obiect")
        if not label and isinstance(e.get("document"), str):
            label = e["document"]
        state = e.get("stare")
        return {"id": str(e["id"]), "number": e.get("numar"), "year": str(e.get("an") or year or ""),
                "title": clean(label), "date": e.get("dataemitere") or e.get("datainregistrare") or e.get("date"),
                "published": e.get("datapublicare"), "status": state.get("text") if isinstance(state, dict) else state,
                "register": register["id"], "attachments": list(dict.fromkeys(urljoin(register["url"], file) for file in attachments if file))}

    def documents(self, register, year, enough=None, cursor=None):
        key = register["key"]
        page = int(cursor or 1)
        html = self.page(key, f"?an={year}&page={page}" if year else f"?page={page}" if page > 1 else "")
        options = self.blob(html, "data-options")
        self.validate("emol_documents_options", options)
        selected = options.get("selectedYearFiltruRegistre")
        if year and selected and str(year) != str(selected):
            raise Failure(4, f"eMOL serves only year {selected} via anonymous GET for {key}")
        rows = self.blob(html, "data-elements")
        if not isinstance(rows, list):
            self.drift("data-elements", "expected an array")
        rows = [self.record(e, register, selected) for e in rows]
        total = int(options.get("totalElements", len(rows)))
        start = len(rows)
        before = (page - 1) * int(options.get("elementsperpagedefault") or len(rows)) if page > 1 else 0  # rows on the pages of earlier runs
        while before + len(rows) < total:
            if enough and len(rows) >= enough:
                self.partial, self.next_cursor = True, str(page + 1)
                return rows
            page += 1
            query = "?" + urlencode({"an": year or selected or "", "page": page})
            try:
                batch = self.blob(self.page(key, query), "data-elements")
            except Budget:
                self.partial, self.next_cursor = True, str(page)
                return rows
            if not isinstance(batch, list):
                self.drift("data-elements", "expected an array")
            batch = [self.record(e, register, selected) for e in batch]
            if not batch or {e["id"] for e in batch} & {e["id"] for e in rows}:
                raise Failure(4, f"eMOL stopped after {len(rows)} of {total} documents for {key}")
            rows.extend(batch)
        if before + len(rows) != total or len({e["id"] for e in rows}) != len(rows):
            raise Failure(4, f"eMOL advertised {total} documents for {key}, received {before + len(rows)} (first page {start})")
        return rows

    def static_document(self, register, year):
        html = self.page(register["key"])
        cards = re.findall(r'<div class="row document-card\b.*?<!-- End Document -->', html, re.S)
        links = re.findall(r"""href=["']([^"']*/pluginfile\.php/[^"']+)["']""", html)
        cards = [c for c in cards if "document-empty-circle" not in c]
        if year:  # a static page has no years: say so instead of a silent empty list
            raise Failure(4, f"{register['key']} is a static document without years; omit --year, --from and --to", "year_not_supported")
        if not (cards or links):
            return []
        # same keys as the other eMOL rows (year, published, status are empty here); `text` exists only on static documents
        return [{"id": register["id"], "number": None, "year": "", "title": register["title"], "date": None, "published": None, "status": None, "register": register["id"],
                 "text": clean(" ".join(cards)), "attachments": list(dict.fromkeys(urljoin(register["url"], unescape(u)) for u in links))}]


ROOT, ARGV = [], []  # the top-level parser and the arguments being parsed, for the hint of a usage error raised by a sub-parser


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **{"allow_abbrev": False, **kwargs})  # an abbreviation must never resolve to another flag

    def error(self, message):
        raise Failure(2, message, next_step=hint(ROOT[0], ARGV, message) if ROOT else None)


def fields(value):
    return [f for f in value.split(",") if f]


def project(rows, wanted):
    known = {key for row in rows for key in row}
    for field in wanted:
        if rows and field not in known:
            close = difflib.get_close_matches(field, sorted(known), 1, 0.6)
            raise Failure(2, f"unknown field {field!r} in --fields", next_step=(f"Did you mean {close[0]!r}? " if close else "") +
                          "The fields of this command's rows: " + ", ".join(sorted(known)) + ".")
    return [{field: row.get(field) for field in wanted} for row in rows]


def emit(machine, ok, code, data=None, error=None, responses=None, outcome=None, note=None):
    """Build the envelope; the CLI has no upstream writes."""
    if error:
        kind, message, *detail = error
        retryable = bool(detail and detail[0])
        next_step = detail[1] if len(detail) > 1 else None
        error = {"code": kind, "message": message, "retryable": retryable, "write_happened": False,
                 "next_step": next_step or NEXT.get(kind, NEXT["error"])}
    if machine:
        env = {"schema_version": 2, "ok": ok, "outcome": outcome or ("ok" if ok else error["code"]), "exit_code": code,
               "data": data, "error": error, "responses": responses or []}
        if note:
            env["note"] = note
        print(json.dumps(env, ensure_ascii=False))
    elif ok:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if note:
            print(note, file=sys.stderr)
    else:
        print(error["message"], error["next_step"], sep="\n", file=sys.stderr)


def in_range(day, start, end):
    """Prefix compare on ISO dates, so --to 2026-03 keeps the whole of March."""
    if not (isinstance(day, str) and DAY.fullmatch(day[:10])):
        return False
    return (not start or day[:len(start)] >= start) and (not end or day[:len(end)] <= end)


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def doctor(cache, origin, live, town=None):
    """Offline state report from the cache directory; --live makes exactly one robots.txt request (ignoring the cache)."""
    if live:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (cache / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            policy = Client(origin, cache, 0, attempts=1)
        live_result = {"origin": origin, "crawl_delay": policy.delay, "allows_root": policy.policy.can_fetch(AGENT, origin + "/")}
    else:
        live_result = None
    entries = [json.loads(p.read_text()) for p in cache.glob("*.json") if not p.name.endswith(".cooldown.json")] if cache.is_dir() else []
    bodies = list(cache.glob("*.body")) if cache.is_dir() else []
    clocks = [{"host": p.name.removesuffix(".clock"), "last_request_utc": stamp(last_request(p)), "seconds_since": round(time.time() - last_request(p))} for p in sorted(cache.glob("*.clock"))] if cache.is_dir() else []
    return {"version": VERSION, "python": sys.version.split()[0], "live_check": live, "live": live_result, "origin": origin, "municipality": town,
            "config_file": {"path": str(config_file()), "exists": config_file().is_file(), "settings": list(SETTINGS.values())}, "cache": str(cache), "cache_exists": cache.is_dir(),
            "cache_env": bool(os.environ.get("XDG_CACHE_HOME")), "auth_source": "none", "secret_names": [], "credentials": "none: public pages, no login, token or cookie",
            "entries": len(entries), "oldest_utc": min((e["utc"] for e in entries), default=None), "newest_utc": max((e["utc"] for e in entries), default=None),
            "body_files": len(bodies), "body_bytes": sum(p.stat().st_size for p in bodies), "default_max_age_s": 86400,
            "robots": [{"url": e["url"], "utc": e["utc"], "status": e["status"]} for e in entries if e["url"].endswith("/robots.txt")] or "none cached yet",
            "request_clocks": clocks,
            "cooldowns": [{"host": p.name.removesuffix(".cooldown.json"), **cooling(p)} for p in sorted(cache.glob("*.cooldown.json"))] if cache.is_dir() else [],
            "exit_codes": EXIT_CODES}


EXIT_CODES = {"0": "ok (outcome ok, empty, not_found, truncated)", "1": "local failure", "2": "usage", "3": "not used: the sites have no credentials, so a 401/403 is exit 5",
              "4": "upstream missing, unexpected, unreachable (5xx/network after 3 attempts: retryable true) or no such record/year",
              "5": "blocked: 401/403, 429 (Retry-After honoured) or a challenge on any status write a per-host cool-down that stops every later run until it ends; a robots.txt refusal writes none"}


def selftest(options, town, cache):
    results = []
    started = time.time()
    common = ["--json", "--source", options.source, "--cache", str(cache)]
    if town:
        common.extend(("--municipality", town))

    def run(label, *argv):
        step = [*common, *argv]
        if argv[0] != "doctor":
            step.extend(("--max-age", str(max(1, int(time.time() - started)))))
        with redirect_stdout(io.StringIO()) as captured:
            main(step)
        result = json.loads(captured.getvalue())
        results.append({"command": label, "status": "ok" if result["ok"] else "fail",
                        "reason": result["outcome"] if result["ok"] else result["error"]["message"]})
        return result["data"] if result["ok"] else None

    def unavailable(*labels, reason):
        results.extend({"command": label, "status": "n.a.", "reason": reason} for label in labels)

    run("doctor", "doctor")
    if not options.live:
        unavailable("registers", "list", "download", "doctor --live", reason="offline mode; pass --live")
        results[0]["reason"] = f"local diagnostics and {len(SCHEMAS['$defs'])} packaged response schemas"
        return results

    discovered = run("registers", "registers", "--fresh")
    if not discovered:
        unavailable("list", "download", "doctor --live", reason="register discovery failed; stopped live reads")
        return results
    registers = discovered["registers"]
    aliases = EMOL_ALIASES if options.source == "emol" else ALIASES
    preferred = aliases["decisions"]
    ordered = sorted(registers, key=lambda register: preferred not in register["key"])
    for register in ordered:
        listing = run("list", "list", "--register", register["id"], "--limit", "5")
        if listing is None:
            unavailable("download", "doctor --live", reason="listing failed; stopped live reads")
            return results
        row = next((item for item in listing["items"] if item["attachments"]), None)
        if row is not None:
            year = row.get("year")
            year_args = ["--year", year] if year else []
            with tempfile.TemporaryDirectory(prefix="regista-mol-selftest-") as tmp:
                fetched = run("download", "download", row["id"], "--register", register["id"],
                              *year_args, "--out", str(Path(tmp) / "attachment"))
            if fetched is None:
                unavailable("doctor --live", reason="download failed; stopped live reads")
                return results
            break
    else:
        unavailable("download", reason="no attachment among the first five records of each register")
    run("doctor --live", "doctor", "--live")
    return results


def site_command(client, options):
    """forms, reports, report, status: (data, outcome, note). Same row-cap and --fields rules as `list`."""
    if options.command == "report":
        return {"report": client.report(options.id)}, None, None
    if options.command == "status":
        found = client.status(options.registry, options.name, options.number, options.year)
        return found, "not_found" if found["status"] == "not_found" else None, "no request matches this registry, name, number and year" if found["status"] == "not_found" else None
    if options.command == "forms":
        rows = client.forms()
        query = normalized(options.query or "")
        rows = [r for r in rows if query in normalized(f"{r['category']} {r['title']}")]
        key, total = "forms", None
    else:
        rows, form = client.reports(options.type, options.status)
        query = normalized(options.query or "")
        rows = [r for r in rows if query in normalized(f"{r['type']} {r['description']}") and (not (options.date_from or options.date_to) or in_range(r["date"], options.date_from, options.date_to))]
        key, total = "reports", {"types": form["types"], "statuses": form["statuses"]}
    cut = options.limit is not None and len(rows) > options.limit
    items = rows[:options.limit]
    items = project(items, options.fields) if options.fields else items
    data = {"count": len(items), "total": len(rows), "truncated": cut, "next_cursor": None, key: items, **(total or {})}
    return data, "truncated" if cut else "ok" if items else "empty", f"--limit {options.limit}: more rows exist, raise --limit" if cut else None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ARGV[:] = argv
    machine = "--json" in argv
    # Global options sit on the top parser and, with SUPPRESS defaults, on every command, so they work on either side of it.
    common = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", help="emit the JSON envelope (also for usage errors)")
    common.add_argument("--source", choices=("regista", "emol"), help="register platform, default regista")
    common.add_argument("--municipality", help="town: Regista subdomain (e.g. livezi) or eMOL locality code (e.g. dej-cj); required unless REGISTA_MOL_MUNICIPALITY / REGISTA_MOL_EMOL_LOCALITY is set in the environment or the config file")
    common.add_argument("--cache", type=Path, help="directory for raw responses and provenance (default $XDG_CACHE_HOME/regista-mol)")
    common.add_argument("--max-age", type=int, help="cache freshness in seconds, default 86400, zero refreshes")
    common.add_argument("--fresh", action="store_true", help="same as --max-age 0")
    common.add_argument("--soft-drift", action="store_true", help="compatibility flag (optional response drift warns by default)")
    # list/download options also work before the command (same SUPPRESS trick as the global options)
    pick = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    pick.add_argument("--register", "--kind", dest="register",
                      help="register: alias, numeric ID or slug fragment from `registers` (default decisions). Aliases on both platforms: decisions (HCL), "
                           "drafts (draft decisions), dispositions (mayor's), draft-dispositions, statute; regista also: financial (documents and financial "
                           "information), minutes (council meeting minutes), marriages, notices (other public notices); emol also: hcl, phcl, dp, pdp. "
                           "Anything else (refusals, proposals, eMOL finance listings and notice categories): run `registers` first and pass its ID")
    pick.add_argument("--old", action="store_true", help="Regista only: the register's legacy page (/old), which keeps older records (rows may lack attachments)")
    years = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    years.add_argument("--year", type=int, help="restrict to one year (emol without it: every listed year; a static document has none: exit 4); status: the year of the request (default the latest)")
    filters = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    filters.add_argument("--query", help="case- and accent-insensitive title or number")
    filters.add_argument("--from", dest="date_from", metavar="DATE", help="records dated on or after DATE (YYYY, YYYY-MM or YYYY-MM-DD); rows without a date drop out")
    filters.add_argument("--to", dest="date_to", metavar="DATE", help="records dated on or before DATE (YYYY, YYYY-MM = that whole month, or YYYY-MM-DD)")
    filters.add_argument("--limit", "--amount", "--count", "--max", type=int, help=f"keep at most N (>= 1) items (default {LIMIT}, none with --all); without --query/--from/--to paging stops once N rows are in (outcome truncated)")
    filters.add_argument("--all", "--all-pages", action="store_true", help=f"no row cap, and a run budget of {CAP_ALL} requests instead of {CAP}")
    filters.add_argument("--fields", type=fields, metavar="A,B", help="keep only these keys of each item (for example id,number,title)")
    reach = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    reach.add_argument("--cursor", help="carry on at the next_cursor of a cut-off run (Regista: a row offset; eMOL: YEAR:PAGE, or PAGE for a document listing); repeat the same --register, --year and --old")
    reach.add_argument("--dry-run", action="store_true", help="send nothing; print the estimated and the maximum request count")
    parser = Parser(description=__doc__, parents=[common, pick, years, filters, reach], epilog="Choose a command. To search records, use list --query TEXT. Global options (--json, --source, --municipality, --cache, --max-age, --fresh) work before or after the command; so do list/download options (--register, --year, --query, --from, --to, --limit).")
    ROOT[:] = [parser]
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    commands.add_parser("registers", parents=[common], help="registers the municipality publishes (id, section, title)")
    doc = commands.add_parser("doctor", parents=[common], help="offline state report: cache, robots.txt, request clocks (no network unless --live)")
    doc.add_argument("--live", action="store_true", help="make one robots.txt request")
    check = commands.add_parser("selftest", parents=[common], help="verify local diagnostics and optionally every live read")
    check.add_argument("--live", action="store_true", help="exercise public reads using discovered register and record IDs")
    for name, help_text in (("list", "list and filter public records (by text, date range or month)"),
                            ("download", "save one record's PDF or ZIP attachment")):
        command = commands.add_parser(name, parents=[common, pick, years, reach] + ([filters] if name == "list" else []), help=help_text)
        if name != "list":
            command.add_argument("--all", "--all-pages", action="store_true", default=argparse.SUPPRESS, help=f"look for the record with a run budget of {CAP_ALL} requests instead of {CAP}")
            command.add_argument("id", help="native record ID from list")
            command.add_argument("--annexes", action="store_true", help="eMOL hcl only: download the record's annex ZIP. Use --year when the decision year is known.")
            command.add_argument("--attachment", type=int, default=1, help="1-based attachment when a record has several")
            command.add_argument("--out", required=True, type=Path, help="new output file")
    commands.add_parser("forms", parents=[common, filters], help="Regista only: the town's electronic forms (category, title, URL); the forms themselves need an account")
    rep_cmd = commands.add_parser("reports", parents=[common, filters], help="Regista only: the public map of citizen reports (sesizari): type, status, date, place, text")
    rep_cmd.add_argument("--type", help="report type: id or name fragment (the types are listed in the error of a wrong value)")
    rep_cmd.add_argument("--status", help="report status: id or name fragment (new, in progress, solved, partly solved, declined, insufficient information)")
    one = commands.add_parser("report", parents=[common], help="Regista only: one report from the public map, with the town's answer")
    one.add_argument("id", help="report id from `reports`")
    state = commands.add_parser("status", parents=[common, years], help="Regista only: check the status of a request you filed (registry, applicant name, number, year)")
    state.add_argument("--name", required=True, help="applicant name as written on the request")
    state.add_argument("--number", required=True, help="request number")
    state.add_argument("--registry", help="registry: id or name fragment (default the general registry; a wrong value lists them)")
    client = None
    try:
        # a namespace instead of set_defaults: set_defaults would rewrite the parent actions shared with the commands
        options = parser.parse_args(argv, namespace=argparse.Namespace(
            json=False, source="regista", municipality=None, max_age=86400, fresh=False,
            register=None, old=False, year=None, type=None, status=None, query=None, limit=None, date_from=None, date_to=None, all=False, fields=None, cursor=None, dry_run=False,
            cache=Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "regista-mol"))
        machine = machine or options.json
        if options.fresh:
            options.max_age = 0
        emol = options.source == "emol"
        town = (options.municipality or setting(SETTINGS[emol]) or "").lower() or None  # hostnames are case-insensitive
        if not town and not (options.command in ("doctor", "selftest") and not options.live):  # the offline health check runs unconfigured
            raise Failure(2, f"no municipality: pass --municipality or set {SETTINGS[emol]}", "no_municipality")
        if town and not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", town):
            raise Failure(2, "municipality must be a lowercase label such as livezi or dej-cj")
        if options.max_age < 0 or (getattr(options, "year", None) is not None and not 1900 <= options.year <= 9999):
            raise Failure(2, "max-age must be nonnegative and year must be 1900–9999")
        if options.limit is not None and options.limit < 1:
            raise Failure(2, "--limit must be >= 1")
        if options.command in LISTING and options.limit is None and not options.all:
            options.limit = LIMIT
        dated = options.date_from or options.date_to
        if options.command not in ("list", "download") and (options.cursor or options.dry_run):
            raise Failure(2, f"{options.command} takes no --cursor or --dry-run")
        if options.cursor and not re.fullmatch(r"\d+" if not emol else r"\d+(?::\d+)?", options.cursor):
            raise Failure(2, f"--cursor {options.cursor!r} is not a next_cursor of this source", next_step="pass the next_cursor of the previous result unchanged")
        if (options.command not in LISTING and (options.query or options.limit or dated or (options.all and options.command != "download") or options.fields)
                or options.command == "forms" and dated or options.command not in ("list", "download") and options.register):
            raise Failure(2, f"{options.command} takes no --register" + ("" if options.command in LISTING else "/--query/--limit/--from/--to") + (" or --from/--to" if options.command == "forms" else ""))
        if options.old and emol:
            raise Failure(2, "--old exists on Regista only (drop --source emol)")
        if options.command in EXTRA and emol:
            raise Failure(2, f"{options.command} exists on Regista only (drop --source emol)")
        if any(d and not DAY.fullmatch(d) for d in (options.date_from, options.date_to)):
            raise Failure(2, "--from/--to take YYYY, YYYY-MM or YYYY-MM-DD")
        if options.date_from and options.date_to and options.date_from[:len(options.date_to)] > options.date_to:
            raise Failure(2, "--from is after --to")
        if options.year is None and options.date_from and options.date_to and options.date_from[:4] == options.date_to[:4]:
            options.year = int(options.date_from[:4])  # one-year range: let the site filter the year
        if getattr(options, "annexes", False) and not emol:
            raise Failure(2, "--annexes exists on eMOL only (--source emol, hcl register)")
        if options.command == "download" and (options.out.exists() or not options.out.parent.is_dir()):
            raise Failure(2, "output must be a new file in an existing directory")
        if options.dry_run:  # an upper bound: robots.txt, the register index and the register page, then one request per page wanted (cache hits cost nothing)
            cap = CAP_ALL if options.all else CAP
            wanted = options.limit if options.command == "list" and not (options.query or dated) else None
            pages = -(-wanted // (20 if emol else PAGE)) if wanted else cap
            emit(machine, True, 0, {"dry_run": True, "estimated_requests": min(cap, 3 + pages), "max_requests": cap, "requests": 0, "next_cursor": None}, outcome="preview",
                 note="an upper bound; pages already in the cache are not requested")
            return 0
        cache = options.cache.expanduser().resolve()
        if options.command == "selftest":
            results = selftest(options, town, cache)
            failed = any(step["status"] == "fail" for step in results)
            exit_code = 4 if failed else 0
            error = ("selftest", "one or more checks failed; read the selftest table") if failed else None
            if machine:
                emit(True, not failed, exit_code, {"checks": results}, error=error)
            else:
                print(f"{'COMMAND':<15} {'STATUS':<7} REASON")
                for step in results:
                    print(f"{step['command']:<15} {step['status']:<7} {step['reason']}")
            return exit_code
        if options.command == "doctor":
            emit(machine, True, 0, doctor(cache, "https://emol.ro" if emol else town and f"https://{town}.regista.ro", options.live, town))
            return 0
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        outcome = note = None
        with (cache / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            budget = CAP_ALL if options.all else CAP
            client = Emol(town, cache, options.max_age, budget) if emol else Regista(f"https://{town}.regista.ro", cache, options.max_age, budget=budget)
            client.command = options.command
            registers = None if options.command in EXTRA else client.registers()
            if options.command == "registers":
                data = {"count": len(registers), "truncated": False, "next_cursor": None, "registers": registers}
            elif options.command in EXTRA:
                data, outcome, note = site_command(client, options)
            else:
                default = "hcl" if emol else "decisions"
                register = client.pick(registers, options.register or default, EMOL_ALIASES if emol else ALIASES)
                if options.old:  # Regista keeps older records on the register's /old page; same table layout reader
                    register = {**register, "url": register["url"] + "/old"}
                if getattr(options, "annexes", False) and register["id"] != "registru-hcl":
                    raise Failure(2, "--annexes works on the hcl register only")
                rows = client.records(register, options.year, None if options.command != "list" or options.query or dated else options.limit, options.cursor)
                seen = [r["utc"] for r in client.responses if r["url"].startswith(register["url"])]
                source = {"source_url": register["url"], "retrieved_utc": min(seen, default=None)}  # oldest response behind the rows
                if options.command == "list":
                    query = normalized(options.query or "")
                    items = [{**row, **source} for row in rows if query in normalized(f"{row['number']} {row['title']}")
                             and (not dated or in_range(row.get("date") or row.get("published"), options.date_from, options.date_to))]
                    if options.limit is not None and len(items) > options.limit and (emol or query or dated):
                        client.next_cursor = None  # it says where reading stopped: following it would skip the rows cut here
                    cut = options.limit is not None and (len(items) > options.limit or client.partial) or client.next_cursor is not None
                    items = project(items[:options.limit], options.fields) if options.fields else items[:options.limit]
                    data = {"register": register, "count": len(items), "register_total": None if client.partial else len(rows), "rows_scanned": len(rows), "truncated": cut, "next_cursor": client.next_cursor, "requests": client.sent, "items": items}
                    # empty = the register has no rows (nothing published for that year); not_found = rows exist but none match --query
                    outcome = "truncated" if cut else "ok" if items else "not_found" if rows else "empty"
                    note = (f"{CAP_ALL if options.all else CAP}-request budget or --limit {options.limit}: more rows exist, carry on with --cursor {client.next_cursor}" if client.next_cursor
                            else f"--limit {options.limit}: more rows exist, raise --limit") if cut else None if items else ("no record matches the query in %d rows" % len(rows) if rows else "the register has no rows (not published, or none for this year)")
                    if cut and (query or dated):
                        note += f"; the filters saw only the {len(rows)} rows read in this run"
                else:
                    selected = next((row for row in rows if row["id"] == options.id), None)
                    if not selected and client.next_cursor:  # the walk stopped on the request budget before the record turned up
                        raise Failure(1, f"record {options.id} is not in the {client.sent} requests read so far", "local",
                                      next_step=f"look on with --cursor {client.next_cursor} (same --register and --year), or pass --all ({CAP_ALL} requests)")
                    if not selected:
                        raise Failure(4, f"record {options.id} is not in {register['id']}" + (f" for {options.year}" if options.year else ""), "not_found")
                    if options.annexes:  # the record page's "download annexes" button: a plain GET of a ZIP
                        url = client.origin + "/local/emol/ajax/downloadDocumenteAnexeHclArchive.php?" + urlencode({"hotarareid": selected["id"]})
                    elif not 1 <= options.attachment <= len(selected["attachments"]):
                        raise Failure(4, "record has no such downloadable attachment", "no_attachment")
                    else:
                        url = selected["attachments"][options.attachment - 1]
                    content = client.fetch(url)
                    if options.annexes:
                        # eMOL prints a Moodle debugging notice before the ZIP bytes; keep the archive from its first ZIP record
                        start = min((i for i in (content.find(b"PK\x03\x04"), content.find(b"PK\x05\x06")) if i >= 0), default=-1)
                        try:
                            names = zipfile.ZipFile(io.BytesIO(content[start:])).namelist() if start >= 0 else []
                        except zipfile.BadZipFile as error:
                            raise Failure(4, "eMOL returned a broken annex archive") from error
                        if not names:
                            raise Failure(4, "eMOL has no annexes for this decision (empty or missing archive)", "no_attachment")
                        content = content[start:]
                    if not content.startswith((b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"\xff\xd8\xff", b"\x89PNG")):  # PDF, ZIP/OOXML, legacy Office, JPEG, PNG
                        client.drift("attachment", "expected a PDF, Office, ZIP or image signature")
                    save(options.out, content, exclusive=True)
                    data = {"record": {**selected, **source}, "file": str(options.out.resolve()), "bytes": len(content),
                            "sha256": hashlib.sha256(content).hexdigest(), "source_url": url, "retrieved_utc": client.responses[-1]["utc"], **({"annexes": names} if options.annexes else {})}
        if client.warnings:
            warning = "\n".join(client.warnings)
            note = f"{note}\n{warning}" if note else warning
        emit(machine, True, 0, data, responses=client.responses, outcome=outcome, note=note)
        return 0
    except (Failure, OSError, ValueError, KeyError, TypeError) as error:
        code = error.code if isinstance(error, Failure) else 1 if isinstance(error, OSError) else 4
        kind = error.kind if isinstance(error, Failure) else "error" if code == 1 else "upstream"
        emit(machine, False, code, error=(kind, str(error), getattr(error, "retryable", False), getattr(error, "next_step", None)), responses=client.responses if client else None)
        return code
    except Exception as error:  # anything unexpected still gets the envelope
        emit(machine, False, 1, error=("error", f"unexpected {type(error).__name__}: {error}"), responses=client.responses if client else None)
        return 1


if __name__ == "__main__":
    sys.exit(main())
