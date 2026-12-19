"""Live, evidence-first company research. No database, AI API, or saved history."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from threading import BoundedSemaphore
from urllib.parse import urljoin, urlsplit, urlunsplit, quote, urlencode
from urllib.robotparser import RobotFileParser

USER_AGENT = "CompanyLensResearch/1.1 (public company information reader)"
BOT_NAME = "CompanyLensResearch"
MAX_BODY = 1_500_000
MAX_REQUESTS = 20
MAX_SECONDS = 60
SLOTS = BoundedSemaphore(2)
MISSING = "Not found in accessible sources"
FIELDS = ("Company name", "Business activities", "Established", "CEO", "Founder",
          "Co-founder", "Owner / parent company", "Business phone", "Business email",
          "Headquarters", "Customer rating")
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
DATE = rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}\.?\s+(?:1[6-9]|20)\d{{2}}|{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+(?:1[6-9]|20)\d{{2}}|(?:1[6-9]|20)\d{{2}}-\d{{2}}-\d{{2}}|{MONTH}\.?\s+(?:1[6-9]|20)\d{{2}}|(?:1[6-9]|20)\d{{2}})"
PERSON = r"[A-ZÀ-ÖØ-Þ][\wÀ-ž’'.-]+(?:\s+[A-ZÀ-ÖØ-Þ][\wÀ-ž’'.-]+){1,4}"
PHONE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,5}\)|\d{2,5})[\s.-]?\d{2,5}[\s.-]?\d{3,5}(?:[\s.-]\d{2,4})?(?!\w)")
EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,24}\b")
ORG_TYPES = {"organization", "corporation", "localbusiness", "professionalservice",
             "store", "restaurant", "medicalorganization", "educationalorganization",
             "financialservice", "hotel", "insuranceagency", "legalservice",
             "accountingservice", "ngo", "airline", "automotivebusiness",
             "realestateagent", "travelagency", "healthandbeautybusiness", "bankorcreditunion"}

class ResearchError(Exception):
    pass


def clean(value, max_len=500):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:max_len]


def normalize_url(raw):
    raw = raw.strip()
    if not raw or len(raw) > 1000 or any(ord(c) < 33 or ord(c) == 127 for c in raw) or "\\" in raw:
        raise ResearchError("Enter a valid public website address, e.g. https://example.com.")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        port = u.port
    except (ValueError, UnicodeError):
        raise ResearchError("Invalid website address.") from None
    if u.scheme not in ("https", "http") or not host or u.username or u.password:
        raise ResearchError("Only public HTTP and HTTPS websites are supported.")
    if port not in (None, 443 if u.scheme == "https" else 80):
        raise ResearchError("Only standard web ports are supported.")
    if "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host) or host.endswith((".local", ".internal", ".localhost", ".lan", ".test")):
        raise ResearchError("Enter a public domain name.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ResearchError("IP address inputs are not supported.")
    # No user-supplied query strings or fragments: avoid transferring tokens.
    path = quote(u.path or "/", safe="/%:@!$&'()*+,;=~.-_")
    return urlunsplit((u.scheme, host, path, "", ""))


def domain(url):
    return (urlsplit(url).hostname or "").removeprefix("www.").lower()


def same_site(a, b):
    return bool(domain(a) and domain(a) == domain(b))


def public_addresses(host, port):
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise ResearchError("Website DNS could not be resolved.") from None
    ips = sorted(dict.fromkeys(a[4][0] for a in answers), key=lambda ip: ":" in ip)
    for addr in ips:
        ip = ipaddress.ip_address(addr)
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_unspecified or getattr(ip, "ipv4_mapped", None):
            raise ResearchError("Non-public network addresses are blocked.")
    if not ips:
        raise ResearchError("No public address found.")
    return ips


class SafeReader:
    """DNS pinning prevents public-facing SSRF via rebinding; redirects are revalidated."""

    def __init__(self):
        self.deadline = time.monotonic() + MAX_SECONDS
        self.requests = 0
        self.robots = {}

    def remaining(self):
        return self.deadline - time.monotonic()

    def request(self, raw_url):
        url = normalize_url(raw_url)
        if self.remaining() <= 0 or self.requests >= MAX_REQUESTS:
            raise ResearchError("Research time or request budget reached.")
        self.requests += 1
        u = urlsplit(url)
        port = 443 if u.scheme == "https" else 80
        ips = public_addresses(u.hostname, port)
        timeout = max(0.1, min(5, self.remaining()))
        conn = (http.client.HTTPSConnection(u.hostname, port, timeout=timeout, context=ssl.create_default_context())
                if u.scheme == "https" else http.client.HTTPConnection(u.hostname, port, timeout=timeout))
        # Pin to a validated numeric address while preserving original Host and TLS SNI.
        def pinned(_address, timeout=timeout, source_address=None):
            last = None
            for ip in ips[:3]:
                try:
                    return socket.create_connection((ip, port), min(timeout, max(.1, self.remaining())), source_address)
                except OSError as exc:
                    last = exc
            raise last or OSError("No public address responded.")
        conn._create_connection = pinned
        try:
            conn.request("GET", u.path or "/", headers={
                "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
                "Accept-Encoding": "identity", "Connection": "close",
            })
            res = conn.getresponse()
            status = res.status
            headers = {k.lower(): v for k, v in res.getheaders()}
            if not 200 <= status < 300:
                return status, headers, b""
            if headers.get("content-encoding", "identity").lower() not in ("", "identity"):
                raise ResearchError("Compressed response not supported.")
            content_type = headers.get("content-type", "").lower()
            if not any(x in content_type for x in ("text/html", "application/xhtml+xml", "text/plain")):
                raise ResearchError("Only public HTML or text pages are supported.")
            body = bytearray()
            while len(body) <= MAX_BODY:
                if self.remaining() <= 0:
                    raise ResearchError("Research timed out.")
                chunk = res.read(min(16384, MAX_BODY + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            if len(body) > MAX_BODY:
                raise ResearchError("Page is too large to read.")
            return status, headers, bytes(body)
        except (OSError, http.client.HTTPException, UnicodeError):
            raise ResearchError("Website did not respond or refused the request.") from None
        finally:
            conn.close()

    def allowed(self, url):
        u = urlsplit(url)
        root = f"{u.scheme}://{u.netloc}"
        if root not in self.robots:
            # Follow a small number of public, revalidated robots.txt redirects.
            try:
                target = root + "/robots.txt"
                for _ in range(3):
                    status, headers, body = self.request(target)
                    if status in (301, 302, 303, 307, 308) and headers.get("location"):
                        target = normalize_url(urljoin(target, headers["location"]))
                        continue
                    break
                if status == 200:
                    rp = RobotFileParser()
                    rp.parse(body.decode("utf-8", "replace").splitlines())
                    self.robots[root] = rp
                elif status in (404, 410):
                    self.robots[root] = True
                else:
                    self.robots[root] = False
            except ResearchError:
                self.robots[root] = False
        rule = self.robots[root]
        return rule if isinstance(rule, bool) else rule.can_fetch(BOT_NAME, url)

    def fetch(self, url):
        url = normalize_url(url)
        for _ in range(4):
            if not self.allowed(url):
                raise ResearchError("Website crawling is disallowed or robots.txt could not be checked.")
            status, headers, body = self.request(url)
            if status in (301, 302, 303, 307, 308) and headers.get("location"):
                url = normalize_url(urljoin(url, headers["location"]))
                continue
            if status != 200:
                raise ResearchError(f"Website returned HTTP {status}.")
            charset = re.search(r"charset=([\w-]+)", headers.get("content-type", ""))
            try:
                html = body.decode(charset.group(1) if charset else "utf-8", "replace")
            except LookupError:
                html = body.decode("utf-8", "replace")
            return url, html
        raise ResearchError("Too many redirects.")


class PageParser(HTMLParser):
    blocks = {"p", "li", "h1", "h2", "h3", "h4", "div", "section", "article", "address", "tr", "br", "footer", "header", "main", "title"}
    hidden_tags = {"style", "noscript", "template", "svg", "iframe", "canvas"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.links, self.jsonld, self.lines = {}, [], [], []
        self.current, self.anchor, self.anchor_text = [], None, []
        self.script, self.script_text, self.hidden = None, [], []
        self.in_title = False
        self.title = ""

    def flush(self):
        line = clean(" ".join(self.current), 1400)
        if line and len(self.lines) < 1400:
            self.lines.append(line)
        self.current = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.hidden:
            if tag in self.hidden_tags:
                self.hidden.append(tag)
            return
        if tag in self.hidden_tags:
            self.hidden.append(tag)
            return
        if tag == "script":
            self.script = str(a.get("type") or "").lower()
            self.script_text = []
            return
        if self.script is not None:
            return
        if tag in self.blocks:
            self.flush()
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            key = a.get("property") or a.get("name")
            if key and a.get("content"):
                self.meta[key.lower()] = clean(a["content"], 1000)
        if tag == "a" and a.get("href"):
            self.anchor, self.anchor_text = a["href"], []

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == "script" and self.script is not None:
            if "ld+json" in self.script:
                try:
                    self.jsonld.append(json.loads("".join(self.script_text)))
                except (ValueError, RecursionError):
                    pass
            self.script = None
            return
        if self.script is not None:
            return
        if tag == "a" and self.anchor:
            if len(self.links) < 1800:
                self.links.append((self.anchor, clean(" ".join(self.anchor_text), 150)))
            self.anchor = None
        if tag == "title":
            self.in_title = False
        if tag in self.blocks:
            self.flush()

    def handle_data(self, data):
        if self.hidden:
            return
        if self.script is not None:
            if "ld+json" in self.script:
                self.script_text.append(data)
            return
        if self.in_title:
            self.title += clean(data)
        self.current.append(data)
        if self.anchor:
            self.anchor_text.append(data)

    def finish(self, html):
        self.feed(html)
        self.close()
        self.flush()
        return self


@dataclass
class Evidence:
    value: str
    url: str
    excerpt: str
    kind: str


@dataclass
class Report:
    submitted: str
    resolved: str = ""
    site_label: str = ""
    facts: dict[str, list[Evidence]] = field(default_factory=lambda: {key: [] for key in FIELDS})
    pages: dict[str, str] = field(default_factory=dict)
    leads: list[dict] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))

    def add(self, key, value, url, excerpt, kind):
        if not isinstance(value, (str, int, float)):
            return
        v = clean(value, 420)
        if not v or v.lower() in ("none", "null", "n/a", "unknown", "true", "false"):
            return
        entries = self.facts[key]
        if len(entries) < 5 and not any(x.value.casefold() == v.casefold() and x.url == url for x in entries):
            entries.append(Evidence(v, url, clean(excerpt, 650), kind))

    def values(self, key):
        entries = self.facts[key]
        seen = {}
        for e in entries:
            seen.setdefault(e.value.casefold(), e.value)
        return list(seen.values())

    def display(self, key):
        vals = self.values(key)
        if not vals:
            return MISSING
        if key == "Business activities":
            return vals[0]
        if key == "Established":
            # Never turn a year into an invented date. Prefer a matching fuller date only.
            complete = [v for v in vals if not re.fullmatch(r"\d{4}", v)]
            if complete:
                years = {y for v in complete for y in re.findall(r"\b(?:1[6-9]|20)\d{2}\b", v)}
                vals = [v for v in vals if not (re.fullmatch(r"\d{4}", v) and v in years)]
        return " / ".join(vals)

    def summary(self):
        name = self.display("Company name")
        company = name if name != MISSING else f"The website {domain(self.resolved or self.submitted)}"
        if name != MISSING:
            first = f"{company} is identified by the accessible sources as the organization associated with {domain(self.resolved or self.submitted)}."
        else:
            first = f"{company} could not be linked to a confirmed company name in the accessible sources."
        description = self.display("Business activities")
        if description != MISSING:
            first += f" Its available business description is: “{description.rstrip('.')}.”"
        else:
            first += " Its business activities could not be reliably identified."
        labels = [("Established", "Establishment"), ("CEO", "CEO"), ("Founder", "Founder"),
                  ("Co-founder", "Co-founder"), ("Owner / parent company", "Owner or parent company")]
        known = [f"{label}: {self.display(key)}" for key, label in labels if self.facts[key]]
        if known:
            first += " " + "; ".join(known) + "."
        missing = [label for key, label in labels if not self.facts[key]]
        if missing:
            first += " Not found: " + ", ".join(missing) + "."
        labels2 = [("Business phone", "Business phone"), ("Business email", "Business email"),
                   ("Headquarters", "Headquarters / published address"), ("Customer rating", "Customer rating")]
        contacts = [f"{label}: {self.display(key)}" for key, label in labels2 if self.facts[key]]
        second = "Published contact and reputation information: " + ("; ".join(contacts) if contacts else "none found in accessible sources") + ". "
        missing2 = [label for key, label in labels2 if not self.facts[key]]
        if missing2 and contacts:
            second += "Not found: " + ", ".join(missing2) + ". "
        if self.facts["Customer rating"]:
            second += "The rating is reported by the linked source, not independently calculated or verified. "
        second += f"This overview is based on {len(self.pages)} accessible source(s); missing information is not guessed. Where sources disagree, review the evidence below."
        return first + "\n\n" + second


def walk_json(obj, depth=0):
    if depth > 16:
        return
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk_json(v, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:100]:
            yield from walk_json(item, depth + 1)


def names(obj):
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return names(obj.get("name") or obj.get("legalName"))
    if isinstance(obj, list):
        return [n for item in obj[:10] for n in names(item)]
    return []


def valid_phone(value):
    value = clean(value, 80).removeprefix("tel:")
    digits = re.sub(r"\D", "", value)
    return value if 7 <= len(digits) <= 15 and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else ""


def address_text(obj):
    if isinstance(obj, str):
        return clean(obj)
    if isinstance(obj, dict):
        return ", ".join(clean(obj.get(k)) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry") if isinstance(obj.get(k), str))
    return ""


def org_node(node, url):
    raw = node.get("@type", [])
    types = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    if not any(isinstance(t, str) and t.rsplit("/", 1)[-1].lower() in ORG_TYPES for t in types):
        return False
    target = node.get("url")
    if not isinstance(target, str) or not target:
        return False
    try:
        return same_site(normalize_url(urljoin(url, target)), url)
    except ResearchError:
        return False


def extract_structured(report, parser, url):
    # Only organization schema explicitly linked to this website, never product/review ratings.
    for data in parser.jsonld:
        for node in walk_json(data):
            if not org_node(node, url):
                continue
            kind = "Website structured data"
            company_names = names(node.get("legalName") or node.get("name"))
            for name in company_names[:1]:
                report.add("Company name", name, url, f"Organization name: {name}", kind)
            for key, prop in (("Business activities", "description"), ("Established", "foundingDate"),
                              ("Business phone", "telephone"), ("Business email", "email")):
                value = node.get(prop)
                if isinstance(value, str):
                    if key == "Business phone":
                        value = valid_phone(value)
                    if key == "Established" and not re.fullmatch(DATE, value.strip(), re.I):
                        continue
                    report.add(key, value, url, f"{prop}: {value}", kind)
            # A generic employee is not a CEO; do not infer leadership.
            for key, prop in (("Founder", "founder"), ("Co-founder", "coFounder"),
                              ("CEO", "ceo"), ("Owner / parent company", "parentOrganization"),
                              ("Owner / parent company", "owner")):
                for n in names(node.get(prop)):
                    report.add(key, n, url, f"{prop}: {n}", kind)
            for emp in node.get("employee", []) if isinstance(node.get("employee"), list) else [node.get("employee")]:
                if isinstance(emp, dict) and isinstance(emp.get("jobTitle"), str) and re.search(r"\b(?:CEO|chief executive officer)\b", emp["jobTitle"], re.I):
                    for n in names(emp):
                        report.add("CEO", n, url, f"{n}, {emp['jobTitle']}", kind)
            address = address_text(node.get("address"))
            if address:
                report.add("Headquarters", address + " (published address; HQ status not confirmed)", url, address, kind)
            contact = node.get("contactPoint", [])
            for c in contact if isinstance(contact, list) else [contact]:
                if not isinstance(c, dict):
                    continue
                for key, prop in (("Business phone", "telephone"), ("Business email", "email")):
                    val = c.get(prop)
                    if isinstance(val, str):
                        report.add(key, valid_phone(val) if key == "Business phone" else val, url, f"contactPoint {prop}: {val}", kind)
            rating = node.get("aggregateRating")
            if isinstance(rating, dict) and rating.get("ratingValue") is not None:
                try:
                    score = float(rating["ratingValue"])
                    scale = float(rating.get("bestRating", 5))
                    if not 0 <= score <= scale or scale <= 0:
                        continue
                    count = rating.get("reviewCount", rating.get("ratingCount"))
                    count_text = f"; {int(count)} reviews/ratings" if count is not None and str(count).isdigit() else "; count not disclosed"
                    val = f"{score:g}/{scale:g}{count_text} (website-reported)"
                    report.add("Customer rating", val, url, f"aggregateRating: {val}", kind)
                except (TypeError, ValueError, OverflowError):
                    pass


def text_facts(report, parser, url, official):
    kind = "Submitted website" if official else "External linked source"
    # A publisher's explicit legal-name copyright can support a company identity;
    # plain site titles or arbitrary domain names are only unconfirmed labels.
    if official and not report.facts["Company name"]:
        legal = re.compile(r"(?i)(?:©|copyright)\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?\s*)?([\w&.,'’ -]{2,78}?\b(?:Ltd\.?|Limited|Inc\.?|LLC|LLP|Corporation|PLC|GmbH|Pvt\.?\s*Ltd\.?|S\.A\.))(?:\s|$|[|•;])")
        for line in parser.lines:
            match = legal.search(line)
            if match:
                name = match.group(1).strip()
                report.add("Company name", name, url, line, kind)
                break
    if official and not report.facts["Company name"]:
        label = clean(parser.meta.get("og:site_name", ""), 100)
        token = re.sub(r"[^a-z0-9]", "", label.casefold())
        host = re.sub(r"[^a-z0-9]", "", domain(url).split(".")[0].casefold())
        if label and len(host) >= 4 and token and (host in token or token == host):
            report.add("Company name", label, url, f"Website-reported name (og:site_name): {label}; not a verified legal name.", kind)
    company_names = report.values("Company name")
    # External pages are only eligible for named company-specific statements.
    def relevant(line):
        return official or any(len(n) >= 4 and n.casefold() in line.casefold() for n in company_names)

    description = parser.meta.get("og:description") or parser.meta.get("description")
    if official and description and len(description) >= 35 and not re.search(r"cookie|javascript|access denied", description, re.I):
        report.add("Business activities", description, url, description, kind)
    for line in parser.lines:
        if not relevant(line):
            continue
        if official and not report.facts["Company name"]:
            m = re.search(r"(?:©|copyright)\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?\s*)?([^|•;]{3,90})", line, re.I)
            if m:
                candidate = re.split(r"\s*(?:\bAll rights reserved\b|\bPowered by\b|\.\s+)", m.group(1), maxsplit=1, flags=re.I)[0].strip(" .-")
                if re.search(r"[A-Za-z]{2}", candidate):
                    report.site_label = report.site_label or candidate
        for match in re.finditer(rf"\b(?:founded|established|incorporated|launched)\s*(?:on|in|:)?\s*({DATE})\b", line, re.I):
            # Incorporation and launch are not necessarily founding dates.
            prefix = match.group(0).split(match.group(1), 1)[0].strip()
            if re.search(r"incorporated|launched", prefix, re.I):
                continue
            report.add("Established", match.group(1), url, line, kind)
        for key, role in (("CEO", r"(?:CEO|Chief Executive Officer)"), ("Founder", r"(?<!co-)(?<!co )Founder"),
                          ("Co-founder", r"Co[- ]?Founder"), ("Owner / parent company", r"(?:Owner|Parent Company)")):
            # Strongly labeled name; do not identify a name from loose nearby text.
            if official:
                label_pattern = rf"(?:^|[|;•])\s*(?i:{role})\s*[:–—-]\s*({PERSON})"
                for m in re.finditer(label_pattern, line):
                    report.add(key, m.group(1), url, line, kind)
            if key in ("CEO", "Founder", "Co-founder"):
                for m in re.finditer(rf"({PERSON})\s+(?i:is (?:the|its) {role})\b", line):
                    report.add(key, m.group(1), url, line, kind)
        if re.search(r"\b(?:founded|established)\b.{0,30}\bby\s", line, re.I):
            m = re.search(rf"(?i:\b(?:founded|established)\b.{{0,30}}\bby)\s+({PERSON})", line)
            if m:
                report.add("Founder", m.group(1), url, line, kind)
        # Explicit company-level ratings from a related source. Require the company
        # name and rating language in one short line, never use product ratings.
        if company_names and any(n.casefold() in line.casefold() for n in company_names) and not re.search(r"\b(?:product|item|employee|job|interview|seller) ratings?\b", line, re.I):
            rating_match = re.search(r"(?i)\b(?:customer rating|overall rating|trustscore|rated)\s*[:–—-]?\s*(\d(?:\.\d{1,2})?)\s*(?:/|out of)\s*(5|10)\b", line)
            if rating_match:
                score, scale = map(float, rating_match.groups())
                if 0 <= score <= scale:
                    count = re.search(r"(?i)\b([\d,]+)\s+(?:customer )?(?:reviews|ratings)\b", line)
                    value = f"{score:g}/{scale:g}; " + (f"{count.group(1)} reviews/ratings" if count else "count not disclosed") + f" ({domain(url)})"
                    report.add("Customer rating", value, url, line, kind)
        if official:
            if re.search(r"\b(?:phone|call us|telephone|tel\.?|contact number|hotline)\b", line, re.I):
                for m in PHONE.finditer(line):
                    phone = valid_phone(m.group())
                    if phone:
                        report.add("Business phone", phone, url, line, kind)
            if re.search(r"\b(?:email|contact us|support|sales)\b", line, re.I):
                for em in EMAIL.findall(line):
                    report.add("Business email", em, url, line, kind)
            m = re.search(r"(?i)\b(?:headquarters|head office|corporate office)\s*[:–—-]\s*(.{8,200})", line)
            if m:
                report.add("Headquarters", m.group(1), url, line, kind)
            if not report.facts["Business activities"] and 45 <= len(line) <= 420 and re.search(r"\b(?:we (?:provide|offer|specialize|deliver|manufacture|develop)|our company (?:provides|offers|specializes))\b", line, re.I):
                report.add("Business activities", line, url, line, kind)
    if official:
        for href, label in parser.links:
            if href.lower().startswith("tel:"):
                report.add("Business phone", valid_phone(href), url, f"Telephone link: {href}", kind)
            elif href.lower().startswith("mailto:"):
                match = EMAIL.search(href[7:].split("?")[0])
                if match:
                    report.add("Business email", match.group(), url, f"Email link: {match.group()}", kind)


def independent_rating(report, parser, url):
    target = report.resolved or report.submitted
    for data in parser.jsonld:
        for node in walk_json(data):
            raw_types = node.get("@type", [])
            types = [raw_types] if isinstance(raw_types, str) else raw_types if isinstance(raw_types, list) else []
            if not any(isinstance(t,str) and t.rsplit("/",1)[-1].lower() in ORG_TYPES for t in types):
                continue
            websites = [node.get("url")]
            same_as = node.get("sameAs", [])
            websites += same_as if isinstance(same_as,list) else [same_as]
            matched = False
            for website in websites:
                if not isinstance(website,str):
                    continue
                try:
                    if same_site(normalize_url(website), target):
                        matched = True
                        break
                except ResearchError:
                    pass
            if not matched:
                continue
            rating = node.get("aggregateRating")
            if not isinstance(rating,dict):
                continue
            try:
                score = float(rating.get("ratingValue"))
                scale = float(rating.get("bestRating",5))
                if not 0 <= score <= scale or not 0 < scale <= 100:
                    continue
                count = rating.get("reviewCount", rating.get("ratingCount"))
                count_text = f"; {int(count)} reviews/ratings" if count is not None and str(count).isdigit() else "; count not disclosed"
                value = f"{score:g}/{scale:g}{count_text} ({domain(url)})"
                report.add("Customer rating",value,url,f"Organization aggregateRating, matched website: {value}","Independent review-page structured data")
            except (TypeError,ValueError,OverflowError):
                continue


def internal_candidates(parser, page_url):
    choices = {}
    for href, label in parser.links:
        try:
            u = normalize_url(urljoin(page_url, href))
        except ResearchError:
            continue
        if not same_site(u, page_url) or u == page_url:
            continue
        phrase = (urlsplit(u).path.replace("-", " ").replace("_", " ") + " " + label).lower()
        score = 0
        if re.search(r"\b(?:about(?: us)?|who we are|our story|company profile|history)\b", phrase):
            score += 10
        if re.search(r"\b(?:contact(?: us)?|get in touch)\b", phrase):
            score += 9
        if re.search(r"\b(?:leadership|management|executive|our team|founder)\b", phrase):
            score += 8
        if score:
            choices[u] = score
    return sorted(choices, key=lambda u: -choices[u])[:4]


# Independent, no-key knowledge-base lookup. The fixed HTTPS endpoint is not
# controlled by the submitted URL. Search results are only identity candidates.
# A current P856 (official website) domain match and organization evidence are
# mandatory before any company claim is accepted.
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIDATA_KIND = "Wikidata (community-maintained; check statement references)"


def wikidata_json(params, timeout=5):
    from urllib.request import Request, build_opener, HTTPRedirectHandler
    from urllib.error import URLError, HTTPError
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    query = {"format": "json", "formatversion": "2", "maxlag": "5", **params}
    # A fixed HTTPS API endpoint; the user cannot influence hostname/port.
    # Honors the host's configured Internet proxy, if any. No redirects/cookies.
    request = Request(WIKIDATA_API + "?" + urlencode(query), headers={
        "User-Agent": "CompanyLensResearch/1.1 (https://websiteanalyzer.streamlit.app/; read-only public company research)",
        "Accept": "application/json", "Accept-Encoding": "identity"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            raw = bytearray()
            deadline = time.monotonic() + timeout
            while len(raw) <= 8_000_000:
                if time.monotonic() > deadline:
                    raise ResearchError("Wikidata response timed out.")
                chunk = response.read(min(16384, 8_000_001 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
        if len(raw) > 8_000_000:
            raise ResearchError("Wikidata response exceeded the size limit.")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("error"):
            raise ResearchError("Wikidata returned an API error.")
        return data
    except HTTPError as exc:
        raise ResearchError(f"Wikidata returned HTTP {exc.code}.") from None
    except (URLError, http.client.HTTPException, ValueError, OSError):
        raise ResearchError("Wikidata service could not be reached.") from None


def wd_value(statement):
    return statement.get("mainsnak", {}).get("datavalue", {}).get("value")


def wd_time(value):
    """Preserve the recorded Wikidata precision rather than inventing day/month."""
    if not isinstance(value, dict):
        return ""
    raw = value.get("time", "")
    match = re.match(r"^\+(\d{4})-(\d{2})-(\d{2})T", raw)
    if not match or value.get("calendarmodel", "").rsplit("/", 1)[-1] not in ("", "Q1985727"):
        return ""
    year, month, day = map(int, match.groups())
    precision = value.get("precision", 0)
    try:
        if precision >= 11:
            return datetime(year, month, day).strftime("%d %B %Y").lstrip("0")
        if precision == 10:
            return datetime(year, month, 1).strftime("%B %Y")
        if precision == 9:
            return str(year)
    except ValueError:
        pass
    return ""


def wd_current(statement, today=None):
    if statement.get("rank") == "deprecated":
        return False
    today = today or datetime.now(timezone.utc).date()
    qualifiers = statement.get("qualifiers", {})
    # Identity/leadership facts with an end date at or before today are historical.
    # For year/month precision use the end of that period to avoid premature exclusion.
    for key, is_end in (("P582", True), ("P580", False)):
        for snak in qualifiers.get(key, []):
            value = snak.get("datavalue", {}).get("value", {})
            if not isinstance(value, dict):
                continue
            raw = value.get("time", "")
            m = re.match(r"^\+(\d{4})-(\d{2})-(\d{2})T", raw)
            if not m:
                continue
            y, mo, d = map(int, m.groups())
            try:
                precision = value.get("precision", 0)
                if precision < 9:
                    continue
                if precision == 9:
                    boundary = datetime(y, 12 if is_end else 1, 31 if is_end else 1).date()
                elif precision == 10:
                    import calendar
                    boundary = datetime(y, mo, calendar.monthrange(y, mo)[1] if is_end else 1).date()
                else:
                    boundary = datetime(y, mo, d).date()
                if (is_end and boundary <= today) or (not is_end and boundary > today):
                    return False
            except ValueError:
                continue
    return True


def wd_statements(entity, prop, current=False):
    statements = [s for s in entity.get("claims", {}).get(prop, [])
                  if isinstance(s, dict) and s.get("rank") != "deprecated" and wd_value(s) is not None
                  and (not current or wd_current(s))]
    preferred = [s for s in statements if s.get("rank") == "preferred"]
    return preferred or statements


def wd_label(entity):
    return clean(entity.get("labels", {}).get("en", {}).get("value", ""), 180)


def wd_site_match(entity, target_urls):
    for s in wd_statements(entity, "P856", current=True):
        website = wd_value(s)
        if not isinstance(website, str):
            continue
        try:
            if any(same_site(normalize_url(website), url) for url in target_urls):
                return True
        except ResearchError:
            continue
    return False


def wd_is_company(entity):
    # Avoid mistaking a person, song, product, or article sharing a publisher's
    # website for the actual company. Require business traits or organization
    # language, and reject obvious human records.
    claims = entity.get("claims", {})
    if "P21" in claims or "P569" in claims:
        return False
    description = entity.get("descriptions", {}).get("en", {}).get("value", "")
    return bool(any(claims.get(p) for p in ("P159", "P169", "P112", "P452", "P749"))
                or re.search(r"\b(company|corporation|business|bank|organization|organisation|firm|enterprise|retailer|manufacturer|publisher|university|agency)\b", description, re.I))


def wd_search_terms(report):
    seed = domain(report.resolved or report.submitted)
    parts = seed.split(".")
    # Handle the common country-code second-level domains, without inferring
    # organization identity from the domain itself.
    index = -3 if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov") and len(parts[-1]) == 2 else -2
    brand = parts[index].replace("-", " ") if len(parts) >= abs(index) else seed
    candidates = []
    if report.values("Company name"):
        candidates.append(report.values("Company name")[0])
    candidates.append(brand)
    if report.site_label:
        label = re.split(r"\s+[|–—-]\s+", report.site_label.strip(), maxsplit=1)[0]
        if 2 <= len(label) <= 80 and not re.search(r"\b(home|welcome|official website|access denied|just a moment)\b", label, re.I):
            candidates.append(label)
    seen = set()
    return [c for c in candidates if c and not (c.casefold() in seen or seen.add(c.casefold()))][:2]


def lookup_wikidata(report, remaining, api=wikidata_json):
    """Add source-linked facts from an exact, current official-website match."""
    end = time.monotonic() + min(15, max(0, remaining() - 10))
    def ask(params):
        limit = min(5, end - time.monotonic(), remaining())
        if limit < 0.5:
            raise ResearchError("Wikidata lookup timed out.")
        return api(params, timeout=limit)
    targets = [report.submitted]
    if report.resolved:
        targets.append(report.resolved)
    selected = None
    api_success = False
    for term in wd_search_terms(report):
        if end - time.monotonic() < 1:
            break
        try:
            candidates = ask({"action": "wbsearchentities", "search": term, "language": "en", "uselang": "en", "type": "item", "limit": 8})
            api_success = True
            ids = [x.get("id") for x in candidates.get("search", []) if re.fullmatch(r"Q[1-9]\d*", str(x.get("id", "")))]
            if not ids:
                continue
            entities = ask({"action": "wbgetentities", "ids": "|".join(ids),
                            "props": "labels|descriptions|claims", "languages": "en", "languagefallback": "1"}).get("entities", {})
            matches = [entity for entity in entities.values() if wd_is_company(entity) and wd_site_match(entity, targets)]
            if len(matches) > 1 and report.values("Company name"):
                known = {s.casefold() for s in report.values("Company name")}
                exact = [e for e in matches if wd_label(e).casefold() in known]
                if len(exact) == 1:
                    matches = exact
            if len(matches) == 1:
                selected = matches[0]
                break
        except ResearchError:
            # Continue to another candidate when budget allows.
            continue
    if not selected:
        return "no_match" if api_success else "unavailable"
    qid = selected.get("id", "")
    if not re.fullmatch(r"Q[1-9]\d*", qid):
        return "no_match"
    base = f"https://www.wikidata.org/wiki/{qid}"
    label = wd_label(selected)
    if not label:
        return "no_match"
    report.pages[base] = "Wikidata company record (official domain matched)"
    report.add("Company name", label, base, "Official website matched in Wikidata property P856.", WIKIDATA_KIND)
    desc = clean(selected.get("descriptions", {}).get("en", {}).get("value", ""), 250)
    if desc and not report.facts["Business activities"]:
        report.add("Business activities", desc, base, f"Wikidata description: {desc}", WIKIDATA_KIND)
    for s in wd_statements(selected, "P571"):
        date = wd_time(wd_value(s))
        if date:
            report.add("Established", date, base + "#P571", f"Inception (P571): {date}", WIKIDATA_KIND)
    # Retrieve human/location/organization labels in one small API request.
    properties = {"P169": "CEO", "P112": "Founder", "P749": "Owner / parent company",
                  "P127": "Owner / parent company", "P159": "Headquarters", "P452": "Business activities"}
    records = []
    for prop, key in properties.items():
        for statement in wd_statements(selected, prop, current=prop != "P112"):
            val = wd_value(statement)
            if isinstance(val, dict) and re.fullmatch(r"Q[1-9]\d*", str(val.get("id", ""))):
                records.append((prop, key, val["id"]))
    labels = {}
    if records:
        ids = list(dict.fromkeys(q for _, _, q in records))[:50]
        try:
            result = ask({"action": "wbgetentities", "ids": "|".join(ids),
                          "props": "labels", "languages": "en", "languagefallback": "1"})
            labels = {q: wd_label(e) for q, e in result.get("entities", {}).items()}
        except ResearchError:
            report.notices.append("The company record was found, but some people or location labels could not be retrieved.")
    founders = list(dict.fromkeys(q for p, _, q in records if p == "P112" and labels.get(q)))
    for prop, key, linked in records:
        val = labels.get(linked)
        if not val:
            continue
        if prop == "P127":
            val += " (listed owner; sole ownership not established)"
        if prop == "P749":
            val += " (listed parent organization)"
        if prop == "P452":
            val = "Industry: " + val
        report.add(key, val, base + "#" + prop, f"{prop}: {val}", WIKIDATA_KIND)
        if prop == "P112" and len(founders) > 1:
            report.add("Co-founder", val, base + "#P112", f"Listed jointly with other founders: {val}", WIKIDATA_KIND)
    # These are properties of the matched organization, not of individuals.
    for prop, key in (("P1329", "Business phone"), ("P968", "Business email")):
        for s in wd_statements(selected, prop, current=True):
            val = wd_value(s)
            if not isinstance(val, str):
                continue
            if prop == "P1329":
                value = valid_phone(val)
            else:
                m = EMAIL.fullmatch(val.removeprefix("mailto:").strip())
                value = m.group() if m else ""
            if value:
                report.add(key, value, base + "#" + prop, f"Published organization contact ({prop}): {value}", WIKIDATA_KIND)
    return "matched"


def public_search(query):
    # No credentials or API subscription. Engines can rate-limit/block this client.
    try:
        from ddgs import DDGS
        raw = DDGS(timeout=5).text(query, max_results=5, backend="auto")
    except Exception:
        return [], False
    found = []
    for item in raw or []:
        try:
            u = normalize_url(item.get("href") or item.get("url") or "")
        except (ResearchError, AttributeError):
            continue
        found.append({"url": u, "title": clean(item.get("title") or domain(u), 150), "snippet": clean(item.get("body") or item.get("snippet"), 320)})
    return found, True


def research(raw_url, progress=lambda _: None, reader_factory=SafeReader, search=public_search, knowledge=lookup_wikidata):
    url = normalize_url(raw_url)
    if not SLOTS.acquire(blocking=False):
        raise ResearchError("The free server is busy. Please try again shortly.")
    try:
        report = Report(url)
        reader = reader_factory()
        progress("Reading the submitted website…")
        page = None
        final = url
        try:
            final, html = reader.fetch(url)
            if final != url and not same_site(final, url):
                report.notices.append(f"The submitted address redirects to {domain(final)}. Check that this is the intended company.")
            report.resolved = final
            page = PageParser().finish(html)
            report.site_label = page.meta.get("og:site_name") or clean(page.title, 100)
            report.pages[final] = "Submitted website"
            extract_structured(report, page, final)
            text_facts(report, page, final, True)
        except (ResearchError, ValueError, RecursionError) as exc:
            report.notices.append(f"Submitted website could not be read: {exc}")
        progress("Checking Wikidata for an independent company record…")
        try:
            status = knowledge(report, reader.remaining)
            if status == "unavailable":
                report.notices.append("Wikidata lookup unavailable; website and search sources will still be checked.")
        except (ResearchError, ValueError, TypeError, KeyError, AttributeError):
            report.notices.append("Independent company record lookup could not complete.")
        if page is not None:
            progress("Checking company, contact and leadership pages…")
            for candidate in internal_candidates(page, final)[:3]:
                if reader.remaining() < 20:
                    break
                try:
                    actual, body = reader.fetch(candidate)
                    if not same_site(actual, final) or actual in report.pages:
                        continue
                    report.pages[actual] = "Company website"
                    parsed = PageParser().finish(body)
                    extract_structured(report, parsed, actual)
                    text_facts(report, parsed, actual, True)
                except (ResearchError, ValueError, RecursionError):
                    continue
        progress("Looking for independent public sources…")
        seed = domain(report.resolved or url)
        # Only domain and company name are sent to the search provider; no query parameters/history.
        queries = [f'site:{seed} contact phone email about company', f'"{seed}" company founder CEO headquarters rating']
        if report.values("Company name"):
            queries.append(f'"{report.values("Company name")[0]}" founded CEO owner customer reviews')
        elif report.site_label:
            queries.append(f'"{seed}" company about reviews')
        successes = 0
        seen = set()
        for query in queries:
            if reader.remaining() < 10:
                break
            try:
                results, ok = search(query)
            except Exception:
                results, ok = [], False
            successes += int(ok)
            for lead in results:
                if lead["url"] not in seen:
                    report.leads.append(lead)
                    seen.add(lead["url"])
        if not successes:
            report.notices.append("Independent web search was unavailable or timed out. Results may be limited to the company website and Wikidata records.")
        elif not report.leads:
            report.notices.append("Independent web search returned no candidate sources.")
        # Read a few independent candidates. Require an explicit link back to the submitted website
        # and an established organization name before accepting any external facts.
        if report.leads:
            checked = 0
            for lead in report.leads:
                if checked >= 3 or reader.remaining() < 8:
                    break
                if lead["url"] in report.pages:
                    continue
                checked += 1
                try:
                    actual, body = reader.fetch(lead["url"])
                    if actual in report.pages:
                        continue
                    parsed = PageParser().finish(body)
                    if same_site(actual, report.resolved or url):
                        report.pages[actual] = "Company website (search-discovered)"
                        extract_structured(report, parsed, actual)
                        text_facts(report, parsed, actual, True)
                        continue
                    linked = False
                    for href, _ in parsed.links:
                        try:
                            if same_site(normalize_url(urljoin(actual, href)), report.resolved or url):
                                linked = True
                                break
                        except ResearchError:
                            continue
                    if linked and any(n.casefold() in " ".join(parsed.lines).casefold() for n in report.values("Company name")):
                        report.pages[actual] = "Independent page linked to company"
                        text_facts(report, parsed, actual, False)
                        independent_rating(report, parsed, actual)
                except (ResearchError, ValueError, RecursionError):
                    continue
        progress("Preparing the two-paragraph overview…")
        if not report.facts["Company name"] and report.site_label:
            report.notices.append(f"Website label: {report.site_label}. This is not confirmed as the legal company name.")
        if not report.facts["Customer rating"]:
            report.notices.append("No supported company-level rating was found. Search leads may include review platforms; product ratings are excluded.")
        return report
    finally:
        SLOTS.release()
