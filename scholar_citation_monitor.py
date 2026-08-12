#!/usr/bin/env python3
"""Monitor total and per-paper citation counts on a public Scholar profile."""

import argparse
import datetime
import json
import os
import re
import smtplib
import socket
import ssl
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
from email.header import Header
from email.mime.text import MIMEText
from html.parser import HTMLParser


DEFAULT_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.env")
DEFAULT_STATE_FILE = os.path.expanduser(
    "~/.local/state/scholar-citation-monitor/state.json"
)


class ConfigError(Exception):
    pass


class ParseError(Exception):
    pass


class FetchError(Exception):
    pass


class ScholarProfileParser(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self)
        self._capture_name = False
        self._capture_stat = False
        self._capture_title = False
        self._capture_gray = False
        self._capture_paper_citations = False
        self._capture_year = False
        self._name_parts = []
        self._stat_parts = []
        self._paper = None
        self.stats = []
        self.papers = []

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        class_names = attr_map.get("class", "")
        node_id = attr_map.get("id", "")

        if tag == "div" and node_id == "gsc_prf_in":
            self._capture_name = True
            self._name_parts = []
        elif tag == "td" and "gsc_rsb_std" in class_names.split():
            self._capture_stat = True
            self._stat_parts = []
        elif tag == "tr" and "gsc_a_tr" in class_names.split():
            self._paper = {
                "id": attr_map.get("data-cid", "").strip(),
                "title_parts": [],
                "gray_parts": [],
                "citation_parts": [],
                "year_parts": [],
            }
        elif self._paper is not None:
            if tag == "a" and "gsc_a_at" in class_names.split():
                self._capture_title = True
                href = attr_map.get("href", "")
                query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                citation_ids = query.get("citation_for_view", [])
                if citation_ids:
                    self._paper["id"] = citation_ids[0]
            elif tag == "div" and "gs_gray" in class_names.split():
                self._capture_gray = True
                self._paper["gray_parts"].append([])
            elif tag == "a" and "gsc_a_ac" in class_names.split():
                self._capture_paper_citations = True
            elif tag == "td" and "gsc_a_y" in class_names.split():
                self._capture_year = True

    def handle_data(self, data):
        if self._capture_name:
            self._name_parts.append(data)
        if self._capture_stat:
            self._stat_parts.append(data)
        if self._paper is not None:
            if self._capture_title:
                self._paper["title_parts"].append(data)
            if self._capture_gray and self._paper["gray_parts"]:
                self._paper["gray_parts"][-1].append(data)
            if self._capture_paper_citations:
                self._paper["citation_parts"].append(data)
            if self._capture_year:
                self._paper["year_parts"].append(data)

    def handle_endtag(self, tag):
        if tag == "div" and self._capture_name:
            self._capture_name = False
        elif tag == "a" and self._capture_title:
            self._capture_title = False
        elif tag == "div" and self._capture_gray:
            self._capture_gray = False
        elif tag == "td" and self._capture_stat:
            text = "".join(self._stat_parts).strip()
            if text:
                self.stats.append(text)
            self._capture_stat = False
        elif tag == "a" and self._capture_paper_citations:
            self._capture_paper_citations = False
        elif tag == "td" and self._capture_year:
            self._capture_year = False
        elif tag == "tr" and self._paper is not None:
            title = clean_text(self._paper["title_parts"])
            if title:
                gray = [clean_text(parts) for parts in self._paper["gray_parts"]]
                citation_text = clean_text(self._paper["citation_parts"])
                citations = parse_count_text(citation_text)
                year_text = clean_text(self._paper["year_parts"])
                paper_id = self._paper["id"] or fallback_paper_id(title, gray)
                self.papers.append(
                    {
                        "id": paper_id,
                        "title": title,
                        "authors": gray[0] if gray else "",
                        "publication": gray[1] if len(gray) > 1 else "",
                        "year": int(year_text) if year_text.isdigit() else None,
                        "citations": citations if citations is not None else 0,
                    }
                )
            self._paper = None
            self._capture_title = False
            self._capture_gray = False
            self._capture_paper_citations = False
            self._capture_year = False

    @property
    def author_name(self):
        name = " ".join("".join(self._name_parts).split())
        return name or None


def now_utc():
    return datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def parse_bool(value, default=False):
    if value is None or value == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "y", "on")


def parse_int(value, default):
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigError("Invalid integer value: %s" % value)


def load_env_file(path):
    if not path or not os.path.exists(path):
        return

    with open(path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key:
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            os.environ.setdefault(key, value)


def build_profile_url():
    profile_url = os.environ.get("SCHOLAR_PROFILE_URL", "").strip()
    user_id = os.environ.get("SCHOLAR_USER_ID", "").strip()

    if profile_url:
        return profile_url
    if user_id:
        query = urllib.parse.urlencode({"user": user_id, "hl": "en"})
        return "https://scholar.google.com/citations?%s" % query
    raise ConfigError("Set SCHOLAR_PROFILE_URL or SCHOLAR_USER_ID in config.env.")


def read_text(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def fetch_profile_html(url, timeout, user_agent):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Connection": "close",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "")
            charset = "utf-8"
            match = re.search(r"charset=([^;]+)", content_type, re.I)
            if match:
                charset = match.group(1).strip()
            return response.read().decode(charset, "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise FetchError(
                "Google Scholar returned 403 Forbidden. This usually means Scholar "
                "blocked this machine, IP address, proxy, or automated request shape."
            )
        raise FetchError("Google Scholar returned HTTP %s: %s" % (exc.code, exc.reason))
    except urllib.error.URLError as exc:
        raise FetchError("Could not reach Google Scholar: %s" % exc.reason)
    except socket.timeout:
        raise FetchError("Timed out while reading Google Scholar response.")


def parse_count_text(text):
    cleaned = text.replace("\xa0", " ")
    cleaned = re.sub(r"[,\s]", "", cleaned)
    if re.match(r"^\d+$", cleaned):
        return int(cleaned)
    return None


def clean_text(parts):
    return " ".join("".join(parts).split())


def fallback_paper_id(title, gray_parts):
    key = "|".join([title] + gray_parts).strip().lower()
    key = re.sub(r"\s+", " ", key)
    return "title:" + key


def parse_google_scholar_profile(html_text):
    lower_html = html_text.lower()
    if "unusual traffic" in lower_html or "not a robot" in lower_html:
        raise ParseError("Google Scholar returned an anti-bot page.")

    parser = ScholarProfileParser()
    parser.feed(html_text)

    numbers = []
    for stat in parser.stats:
        count = parse_count_text(stat)
        if count is not None:
            numbers.append(count)

    if not numbers:
        raise ParseError("Could not find citation metrics on the profile page.")

    papers = {}
    for paper in parser.papers:
        paper_id = paper.pop("id")
        papers[paper_id] = paper

    return {
        "citations": numbers[0],
        "author_name": parser.author_name,
        "metric_values": numbers,
        "papers": papers,
        "papers_available": bool(parser.papers),
    }


def build_paginated_profile_url(profile_url, start, page_size):
    parsed = urllib.parse.urlparse(profile_url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key not in ("cstart", "pagesize")]
    query.extend([("cstart", str(start)), ("pagesize", str(page_size))])
    return urllib.parse.urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urllib.parse.urlencode(query),
            parsed.fragment,
        )
    )


def load_state(path):
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_state(path, state):
    directory = os.path.dirname(path)
    if directory and not os.path.exists(directory):
        os.makedirs(directory)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp_path, path)


def build_state(profile_url, old_state, result):
    checked_at = now_utc()
    history = old_state.get("history", [])
    history.append(
        {
            "checked_at": checked_at,
            "citations": result["citations"],
            "author_name": result.get("author_name"),
        }
    )

    state = {
        "profile_url": profile_url,
        "author_name": result.get("author_name"),
        "last_citations": result["citations"],
        "last_checked_at": checked_at,
        "history": history[-100:],
    }
    if result.get("papers_available"):
        state["papers"] = result["papers"]
        state["paper_count"] = len(result["papers"])
        listed_total = sum_paper_citations(result["papers"])
        state["citation_reconciliation"] = {
            "profile_total": result["citations"],
            "listed_paper_total": listed_total,
            "profile_citation_gap": result["citations"] - listed_total,
        }
        state["citation_accounts"] = build_citation_accounts(
            result["papers"], result["citations"]
        )
        state["citation_account_total"] = sum_citation_accounts(
            state["citation_accounts"]
        )
        if state["citation_account_total"] != result["citations"]:
            raise ParseError("Citation accounts do not reconcile to profile total.")
        state["papers_last_checked_at"] = checked_at
    elif isinstance(old_state.get("papers"), dict):
        state["papers"] = old_state["papers"]
        state["paper_count"] = len(old_state["papers"])
        state["papers_last_checked_at"] = old_state.get("papers_last_checked_at")
    return state


def sum_paper_citations(papers):
    return sum(paper.get("citations", 0) for paper in papers.values())


PROFILE_ONLY_ACCOUNT_ID = "profile-only:google-scholar"


def build_citation_accounts(papers, profile_total):
    accounts = {}
    for paper_id, paper in papers.items():
        accounts[paper_id] = {
            "kind": "listed_paper",
            "title": paper.get("title") or paper_id,
            "citations": paper.get("citations", 0),
        }
    listed_total = sum_paper_citations(papers)
    profile_only = profile_total - listed_total
    if profile_only < 0:
        raise ParseError("Listed-paper citations exceed the Scholar profile total.")
    if profile_only:
        accounts[PROFILE_ONLY_ACCOUNT_ID] = {
            "kind": "profile_only",
            "title": "Google Scholar profile-only records",
            "citations": profile_only,
        }
    return accounts


def sum_citation_accounts(accounts):
    return sum(account.get("citations", 0) for account in accounts.values())


def listed_citations_from_state(state):
    reconciliation = state.get("citation_reconciliation")
    if isinstance(reconciliation, dict):
        value = reconciliation.get("listed_paper_total")
        if isinstance(value, int):
            return value
    legacy_value = state.get("visible_paper_citations")
    if isinstance(legacy_value, int):
        return legacy_value
    papers = state.get("papers")
    if isinstance(papers, dict):
        return sum_paper_citations(papers)
    return None


def reconciliation_gap_from_state(state):
    reconciliation = state.get("citation_reconciliation")
    if isinstance(reconciliation, dict):
        value = reconciliation.get("profile_citation_gap")
        if isinstance(value, int):
            return value
    legacy_value = state.get("unattributed_citations")
    if isinstance(legacy_value, int):
        return legacy_value
    return None


def is_reconciliation_correction(
    old_state,
    new_state,
    previous_count,
    current_count,
    previous_listed_citations,
    current_listed_citations,
):
    if previous_count is None or previous_count != current_count:
        return False
    if previous_listed_citations is None or current_listed_citations is None:
        return False
    previous_gap = reconciliation_gap_from_state(old_state)
    current_gap = reconciliation_gap_from_state(new_state)
    if previous_gap is None or current_gap is None:
        return False
    return (
        previous_gap > 0
        and current_gap == 0
        and current_listed_citations - previous_listed_citations == previous_gap
    )


def reconcile_change(
    previous_count,
    current_count,
    previous_listed_citations,
    current_listed_citations,
):
    if previous_listed_citations is None or current_listed_citations is None:
        return None
    aggregate_delta = current_count - previous_count
    listed_delta = current_listed_citations - previous_listed_citations
    profile_only_delta = aggregate_delta - listed_delta
    return {
        "aggregate_delta": aggregate_delta,
        "listed_paper_delta": listed_delta,
        "profile_only_delta": profile_only_delta,
        "complete": profile_only_delta == 0,
    }


def compare_papers(previous_papers, current_papers):
    changes = []
    previous_ids = set(previous_papers)
    current_ids = set(current_papers)

    for paper_id in sorted(previous_ids & current_ids):
        previous = previous_papers[paper_id]
        current = current_papers[paper_id]
        old_count = previous.get("citations", 0)
        new_count = current.get("citations", 0)
        if old_count != new_count:
            changes.append(
                {
                    "kind": "citation_change",
                    "id": paper_id,
                    "title": current.get("title") or previous.get("title") or paper_id,
                    "previous_citations": old_count,
                    "current_citations": new_count,
                    "delta": new_count - old_count,
                }
            )

    for paper_id in sorted(current_ids - previous_ids):
        current = current_papers[paper_id]
        changes.append(
            {
                "kind": "new_paper",
                "id": paper_id,
                "title": current.get("title") or paper_id,
                "current_citations": current.get("citations", 0),
            }
        )

    for paper_id in sorted(previous_ids - current_ids):
        previous = previous_papers[paper_id]
        changes.append(
            {
                "kind": "removed_paper",
                "id": paper_id,
                "title": previous.get("title") or paper_id,
                "previous_citations": previous.get("citations", 0),
            }
        )

    kind_order = {"citation_change": 0, "new_paper": 1, "removed_paper": 2}
    return sorted(
        changes,
        key=lambda item: (
            kind_order[item["kind"]],
            -abs(item.get("delta", 0)),
            item["title"].lower(),
        ),
    )


def split_recipients(value):
    recipients = []
    for item in value.split(","):
        item = item.strip()
        if item:
            recipients.append(item)
    return recipients


def get_smtp_config():
    host = os.environ.get("SMTP_HOST", "").strip()
    to_value = os.environ.get("SMTP_TO", "").strip()
    from_addr = os.environ.get("SMTP_FROM", "").strip()
    if not host:
        raise ConfigError("Set SMTP_HOST before sending email.")
    if not to_value:
        raise ConfigError("Set SMTP_TO before sending email.")
    if not from_addr:
        raise ConfigError("Set SMTP_FROM before sending email.")

    return {
        "host": host,
        "port": parse_int(os.environ.get("SMTP_PORT"), 587),
        "user": os.environ.get("SMTP_USER", "").strip(),
        "password": os.environ.get("SMTP_PASSWORD", ""),
        "from_addr": from_addr,
        "to_addrs": split_recipients(to_value),
        "use_tls": parse_bool(os.environ.get("SMTP_USE_TLS"), True),
        "use_ssl": parse_bool(os.environ.get("SMTP_USE_SSL"), False),
        "timeout": parse_int(os.environ.get("SMTP_TIMEOUT_SECONDS"), 20),
    }


def send_email(smtp_config, subject, body):
    message = MIMEText(body, "plain", "utf-8")
    message["Subject"] = Header(subject, "utf-8")
    message["From"] = smtp_config["from_addr"]
    message["To"] = ", ".join(smtp_config["to_addrs"])

    context = ssl.create_default_context()
    if smtp_config["use_ssl"]:
        server = smtplib.SMTP_SSL(
            smtp_config["host"],
            smtp_config["port"],
            timeout=smtp_config["timeout"],
            context=context,
        )
    else:
        server = smtplib.SMTP(
            smtp_config["host"],
            smtp_config["port"],
            timeout=smtp_config["timeout"],
        )

    try:
        server.ehlo()
        if smtp_config["use_tls"] and not smtp_config["use_ssl"]:
            server.starttls(context=context)
            server.ehlo()
        if smtp_config["user"]:
            server.login(smtp_config["user"], smtp_config["password"])
        server.sendmail(
            smtp_config["from_addr"],
            smtp_config["to_addrs"],
            message.as_string(),
        )
    finally:
        server.quit()


def build_email(
    profile_url,
    author_name,
    previous_count,
    current_count,
    checked_at,
    paper_changes=None,
    paper_comparison_available=True,
    previous_listed_citations=None,
    current_listed_citations=None,
):
    delta = current_count - previous_count
    sign = "+" if delta > 0 else ""
    display_name = author_name or "Google Scholar profile"
    prefix = os.environ.get("MAIL_SUBJECT_PREFIX", "[Scholar Citations]").strip()
    if delta:
        subject = "%s %s citations %s%d to %d" % (
            prefix,
            display_name,
            sign,
            delta,
            current_count,
        )
    else:
        subject = "%s %s citations unchanged at %d" % (
            prefix,
            display_name,
            current_count,
        )
    lines = [
        "Google Scholar citation data changed.",
        "",
        "Profile: %s" % display_name,
        "URL: %s" % profile_url,
        "Previous citations: %d" % previous_count,
        "Current citations: %d" % current_count,
        "Delta: %s%d" % (sign, delta),
        "Checked at: %s" % checked_at,
    ]
    if current_listed_citations is not None:
        lines.append("Listed-paper citation sum: %d" % current_listed_citations)
        profile_only_total = current_count - current_listed_citations
        if profile_only_total:
            lines.append(
                "Google Scholar profile-only records: %d" % profile_only_total
            )
        lines.append("Reconciled citation sum: %d" % current_count)
        attribution = reconcile_change(
            previous_count,
            current_count,
            previous_listed_citations,
            current_listed_citations,
        )
        if attribution is not None:
            if attribution["complete"]:
                lines.append(
                    "Change attribution: complete "
                    "(aggregate %+d; listed papers %+d)"
                    % (
                        attribution["aggregate_delta"],
                        attribution["listed_paper_delta"],
                    )
                )
            else:
                lines.append(
                    "Change attribution: incomplete "
                    "(aggregate %+d; listed papers %+d)"
                    % (
                        attribution["aggregate_delta"],
                        attribution["listed_paper_delta"],
                    )
                )
                lines.append(
                    "Profile-only change: %+d"
                    % attribution["profile_only_delta"]
                )
    lines.extend(["", "Per-paper changes:"])
    if not paper_comparison_available:
        lines.append(
            "- No previous per-paper baseline was available. "
            "The current paper snapshot has now been saved."
        )
    elif not paper_changes:
        lines.append("- No per-paper citation change was detected in the loaded paper list.")
    else:
        for change in paper_changes:
            if change["kind"] == "citation_change":
                change_sign = "+" if change["delta"] > 0 else ""
                lines.append(
                    "- %s: %d -> %d (%s%d)"
                    % (
                        change["title"],
                        change["previous_citations"],
                        change["current_citations"],
                        change_sign,
                        change["delta"],
                    )
                )
            elif change["kind"] == "new_paper":
                lines.append(
                    "- Newly listed: %s (current citations: %d)"
                    % (change["title"], change["current_citations"])
                )
            else:
                lines.append(
                    "- No longer listed: %s (previous citations: %d)"
                    % (change["title"], change["previous_citations"])
                )
    lines.extend(["", "This message was sent by scholar-citation-monitor."])
    body = "\n".join(lines)
    return subject, body


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Monitor a Google Scholar profile citation count."
    )
    parser.add_argument(
        "--config",
        default=os.environ.get("SCHOLAR_MONITOR_CONFIG", DEFAULT_CONFIG),
        help="Path to config.env. Defaults to ./config.env next to this script.",
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="Override state file path.",
    )
    parser.add_argument(
        "--sample-html",
        default=None,
        help="Parse a saved Google Scholar HTML file instead of fetching.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and parse only; do not write state or send email.",
    )
    parser.add_argument(
        "--init-state",
        action="store_true",
        help="Write the current citation count as the baseline without emailing.",
    )
    parser.add_argument(
        "--force-notify",
        action="store_true",
        help="Send an email even if the citation count did not change.",
    )
    parser.add_argument(
        "--preview-notification",
        action="store_true",
        help="Print the notification without writing state or sending email.",
    )
    return parser.parse_args(argv)


def main(argv):
    args = parse_args(argv)
    load_env_file(args.config)

    profile_url = build_profile_url()
    state_file = args.state_file or os.environ.get("STATE_FILE", DEFAULT_STATE_FILE)
    state_file = os.path.expanduser(state_file)

    if args.sample_html:
        html_text = read_text(args.sample_html)
        result = parse_google_scholar_profile(html_text)
    else:
        timeout = parse_int(os.environ.get("SCHOLAR_TIMEOUT_SECONDS"), 120)
        fetch_retries = parse_int(os.environ.get("SCHOLAR_FETCH_RETRIES"), 2)
        retry_delay = parse_int(os.environ.get("SCHOLAR_RETRY_DELAY_SECONDS"), 15)
        page_size = min(
            max(parse_int(os.environ.get("SCHOLAR_PAGE_SIZE"), 100), 1),
            100,
        )
        max_pages = max(parse_int(os.environ.get("SCHOLAR_MAX_PAGES"), 10), 1)
        user_agent = os.environ.get(
            "SCHOLAR_USER_AGENT",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        )
        attempts = max(fetch_retries, 1)
        result = None
        all_papers = {}
        for page_number in range(max_pages):
            start = page_number * page_size
            page_url = build_paginated_profile_url(profile_url, start, page_size)
            html_text = None
            for attempt in range(1, attempts + 1):
                try:
                    html_text = fetch_profile_html(page_url, timeout, user_agent)
                    break
                except FetchError as exc:
                    if attempt >= attempts:
                        raise
                    sys.stderr.write(
                        "warning: fetch attempt %d/%d failed: %s; retrying in %d seconds\n"
                        % (attempt, attempts, exc, retry_delay)
                    )
                    time.sleep(retry_delay)

            page_result = parse_google_scholar_profile(html_text)
            if result is None:
                result = page_result
            all_papers.update(page_result["papers"])
            page_paper_count = len(page_result["papers"])
            if page_paper_count < page_size:
                break

        result["papers"] = all_papers
        result["papers_available"] = bool(all_papers)

    current_count = result["citations"]
    author_name = result.get("author_name")
    old_state = load_state(state_file)
    previous_count = old_state.get("last_citations")
    previous_papers = old_state.get("papers")
    paper_comparison_available = (
        isinstance(previous_papers, dict) and result.get("papers_available")
    )
    paper_changes = []
    if paper_comparison_available:
        paper_changes = compare_papers(previous_papers, result["papers"])
    previous_listed_citations = listed_citations_from_state(old_state)
    current_listed_citations = (
        sum_paper_citations(result["papers"])
        if result.get("papers_available")
        else None
    )
    new_state = build_state(profile_url, old_state, result)
    reconciliation_correction = is_reconciliation_correction(
        old_state,
        new_state,
        previous_count,
        current_count,
        previous_listed_citations,
        current_listed_citations,
    )

    if previous_count is None:
        print("current_citations=%d previous_citations=none" % current_count)
    else:
        print(
            "current_citations=%d previous_citations=%d delta=%+d"
            % (current_count, previous_count, current_count - previous_count)
        )
    print(
        "papers_loaded=%d paper_comparison=%s paper_changes=%d"
        % (
            len(result.get("papers", {})),
            str(bool(paper_comparison_available)).lower(),
            len(paper_changes),
        )
    )
    if current_listed_citations is not None:
        reconciliation = new_state["citation_reconciliation"]
        print(
            "listed_paper_citations=%d profile_citation_gap=%d"
            % (
                current_listed_citations,
                reconciliation["profile_citation_gap"],
            )
        )
        print(
            "citation_account_total=%d reconciliation=ok"
            % new_state["citation_account_total"]
        )
        if previous_count is not None:
            attribution = reconcile_change(
                previous_count,
                current_count,
                previous_listed_citations,
                current_listed_citations,
            )
            if attribution is not None:
                print(
                    "change_attribution=%s aggregate_delta=%+d "
                    "listed_paper_delta=%+d profile_only_delta=%+d"
                    % (
                        "complete" if attribution["complete"] else "incomplete",
                        attribution["aggregate_delta"],
                        attribution["listed_paper_delta"],
                        attribution["profile_only_delta"],
                    )
                )
    if reconciliation_correction:
        print("reconciliation_correction=true notification_suppressed=true")

    if args.preview_notification:
        base_count = current_count if previous_count is None else previous_count
        subject, body = build_email(
            profile_url,
            author_name,
            base_count,
            current_count,
            new_state["last_checked_at"],
            paper_changes=paper_changes,
            paper_comparison_available=paper_comparison_available,
            previous_listed_citations=previous_listed_citations,
            current_listed_citations=current_listed_citations,
        )
        print("subject=%s" % subject)
        print(body)
        print("preview_notification=true state_written=false email_sent=false")
        return 0

    if args.dry_run:
        print("dry_run=true state_written=false email_sent=false")
        return 0

    if args.init_state:
        save_state(state_file, new_state)
        print("state_initialized=true email_sent=false state_file=%s" % state_file)
        return 0

    notify_on_first_run = parse_bool(os.environ.get("NOTIFY_ON_FIRST_RUN"), False)
    changed = previous_count is not None and previous_count != current_count
    papers_changed = (
        paper_comparison_available
        and bool(paper_changes)
        and not reconciliation_correction
    )
    first_run_notify = previous_count is None and notify_on_first_run
    should_notify = args.force_notify or changed or papers_changed or first_run_notify

    email_sent = False
    if should_notify:
        base_count = current_count if previous_count is None else previous_count
        subject, body = build_email(
            profile_url,
            author_name,
            base_count,
            current_count,
            new_state["last_checked_at"],
            paper_changes=paper_changes,
            paper_comparison_available=paper_comparison_available,
            previous_listed_citations=previous_listed_citations,
            current_listed_citations=current_listed_citations,
        )
        send_email(get_smtp_config(), subject, body)
        email_sent = True

    save_state(state_file, new_state)
    print("state_written=true email_sent=%s state_file=%s" % (str(email_sent).lower(), state_file))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ConfigError, FetchError, ParseError) as exc:
        sys.stderr.write("error: %s\n" % exc)
        sys.exit(2)
