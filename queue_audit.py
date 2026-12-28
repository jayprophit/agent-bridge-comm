# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only audit of Agent-Bridge Comm GitHub issues. Python 3.10+.

v2 (ABC-F001..F012 partial remediation):
- configurable authorised repository and labels (F001)
- multi-programme and protocol-version negotiation (F002/F003)
- optional cryptographic signature verification hook (F004/F008)
- configurable pagination with resumable checkpoint (F005)
- separate queue health and delivery health indicators (F010)
- optional programme/sender/cycle scoped report identity (F011)
- optional mandatory review payload digest binding (F012)

The auditor remains strictly read-only. Delivery/acknowledgement service,
private transport and independent receipt verification belong to separate
components (F006/F007/F009) and are not implemented here.
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass

REPO = "jayprophit/agent-bridge-comm"
PROGRAMME = "prg-93bbc3a82de3"
VERSION = "1.2.0-owner-context-build-order"
LABELS = ("engineering-bridge",)
PUBLISHERS = ("jayprophit",)
MARKER = re.compile(r"<!-- eb-(report|review):([A-Za-z0-9_-]{1,100}) -->\r?\n")
MAX_PAGE_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_PAGES = 20
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate field")
        obj[key] = value
    return obj


def reject_constant(value):
    raise ValueError("invalid number")


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)


@dataclass(frozen=True)
class AuditConfig:
    repo: str = REPO
    programmes: tuple = (PROGRAMME,)
    protocol_versions: tuple = (VERSION,)
    labels: tuple = LABELS
    authorised_publishers: tuple = PUBLISHERS
    max_pages: int = DEFAULT_MAX_PAGES
    page_size: int = 100
    allow_scoped_ids: bool = False
    require_review_digest: bool = False
    require_signature: bool = False

    def validate(self):
        if not isinstance(self.repo, str) or not REPO_RE.fullmatch(self.repo):
            raise ValueError("invalid repository name")
        for name in ("programmes", "protocol_versions", "labels", "authorised_publishers"):
            v = getattr(self, name)
            if (not isinstance(v, tuple) or not v
                    or not all(isinstance(x, str) and 0 < len(x) <= 100 for x in v)):
                raise ValueError("invalid " + name)
        if type(self.max_pages) is not int or not (1 <= self.max_pages <= 1000):
            raise ValueError("invalid max_pages")
        if type(self.page_size) is not int or not (1 <= self.page_size <= 100):
            raise ValueError("invalid page_size")
        for name in ("allow_scoped_ids", "require_review_digest", "require_signature"):
            if type(getattr(self, name)) is not bool:
                raise ValueError("invalid " + name)
        return self


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_page(page, config=None):
    cfg = (config or AuditConfig()).validate()
    url = (f"https://api.github.com/repos/{cfg.repo}/issues?state=all"
           f"&labels={','.join(cfg.labels)}&sort=created&direction=asc"
           f"&per_page={cfg.page_size}&page={page}")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "agent-bridge-comm"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    with urllib.request.build_opener(NoRedirect()).open(
            urllib.request.Request(url, headers=headers), timeout=20) as response:
        data = response.read(MAX_PAGE_BYTES + 1)
        if len(data) > MAX_PAGE_BYTES:
            raise ValueError("oversize page")
        return decode(data)


def collect(fetch=fetch_page, configuration=None, start_page=1, checkpoint=None):
    """Collect issues across pages.

    `configuration` is an AuditConfig. `checkpoint` (optional dict) is updated
    after each page with {"next_page": n} so callers can resume after failure
    without re-reading earlier pages.
    """
    cfg = (configuration or AuditConfig()).validate()
    if type(start_page) is not int or start_page < 1:
        raise ValueError("invalid start_page")
    issues = []
    seen = set()
    page = start_page
    last_page = start_page + cfg.max_pages - 1
    while page <= last_page:
        batch = fetch(page, cfg) if fetch is fetch_page else fetch(page)
        if not isinstance(batch, list) or len(batch) > cfg.page_size:
            raise ValueError("bad page")
        for item in batch:
            number = item["number"]
            if type(number) is not int or number <= 0 or number in seen:
                raise ValueError("inconsistent pages")
            seen.add(number)
            if "pull_request" not in item:
                issues.append(item)
        if len(batch) < cfg.page_size:
            if checkpoint is not None:
                checkpoint["complete"] = True
            return issues
        if checkpoint is not None:
            checkpoint["next_page"] = page + 1
            checkpoint["issues_seen"] = len(issues)
        page += 1
    raise ValueError("pagination limit")


def _review_block_raw(raw, match):
    rest = raw[match.end():]
    block = re.fullmatch(r"```json\r?\n(.*)\r?\n```\s*", rest, re.S)
    return rest, block


def _verify_optional_signature(env, verifier):
    sig = env.get("signature")
    if not isinstance(sig, str) or not sig:
        return False
    payload = {k: v for k, v in env.items() if k != "signature"}
    try:
        return bool(verifier(sig, payload))
    except Exception:
        return False


def parse(issue, labels, config=None, verify_signature=None):
    cfg = (config or AuditConfig()).validate()
    raw = issue["body"]
    match = MARKER.match(raw)
    if not match or issue["user"]["login"] not in cfg.authorised_publishers:
        raise ValueError("marker or publisher")
    kind, mid = match.groups()
    if labels & {"eb-report", "eb-review"} != {"eb-" + kind}:
        raise ValueError("ambiguous labels")
    rest = raw[match.end():]
    if kind == "report":
        metadata, report = re.split(r"\r?\n\r?\n", rest, maxsplit=1)
        env = decode(metadata)
        digest = hashlib.sha256(report.encode("utf-8")).hexdigest()
        if not report.strip() or env["report_sha256"] != digest:
            raise ValueError("report digest")
        if cfg.allow_scoped_ids:
            scope_input = (env["programme_id"] + "|" + issue["user"]["login"] + "|"
                           + env["cycle_id"] + "|" + digest)
            expected = "gh-report-" + hashlib.sha256(scope_input.encode()).hexdigest()[:24]
            if mid != expected:
                raise ValueError("report id scope")
        elif mid != "gh-report-" + digest[:24]:
            raise ValueError("report digest")
    else:
        rest, block = _review_block_raw(raw, match)
        if not block:
            raise ValueError("review framing")
        review_raw = block[1]
        env = decode(review_raw)
        review = decode(env["body"])
        if review["review_id"] != mid or not isinstance(review["tasks"], list):
            raise ValueError("review schema")
        if not re.fullmatch(r"gh-report-[0-9a-f]{24}", env["reply_to"]):
            raise ValueError("reply target")
        if cfg.require_review_digest:
            body_text = env.get("body")
            expected_digest = hashlib.sha256(str(body_text).encode("utf-8")).hexdigest()
            if not isinstance(body_text, str) or env.get("review_sha256") != expected_digest:
                raise ValueError("review digest")
    if (env["message_id"] != mid or env["programme_id"] not in cfg.programmes
            or env["protocol_version"] not in cfg.protocol_versions
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", env["cycle_id"])
            or not HEX64.fullmatch(env["report_sha256"])):
        raise ValueError("invalid binding")
    if cfg.require_signature or "signature" in env:
        if not verify_signature or not _verify_optional_signature(env, verify_signature):
            raise ValueError("signature")
    return kind, env


def audit(issues, configuration=None, verify_signature=None):
    """Produce only issue numbers and status codes. Never emit untrusted bodies."""
    cfg = (configuration or AuditConfig()).validate()
    reports, reviews, ids = {}, defaultdict(list), defaultdict(list)
    rows = {}
    for issue in issues:
        if "pull_request" in issue:
            continue
        n = issue.get("number", issue.get("issue_number"))
        if type(n) is not int or n <= 0 or n in rows:
            raise ValueError("invalid or repeated issue number")
        rows[n] = "invalid_or_legacy"
        try:
            labels = {x["name"] for x in issue["labels"]}
            if not any(l in labels for l in cfg.labels):
                continue
            kind, env = parse(issue, labels, cfg, verify_signature)
            state = issue["state"]
            if state not in ("open", "closed"):
                continue
        except (KeyError, TypeError, ValueError, RecursionError):
            continue
        ids[env["message_id"]].append(n)
        if kind == "report":
            reports[env["message_id"]] = (n, env)
        else:
            reviews[env["reply_to"]].append((n, env))
        if (state == "closed") != ("eb-ack" in labels):
            rows[n] = "ack_state_mismatch"
        else:
            rows[n] = "closed_ack" if state == "closed" else "pending_" + kind

    for target, replies in reviews.items():
        if target not in reports:
            for n, _ in replies:
                rows[n] = "unmatched_review"
            continue
        n, report = reports[target]
        if len(replies) > 1 or len(ids[target]) > 1 or any(
                len(ids[r["message_id"]]) > 1 for _, r in replies):
            rows[n] = "ambiguous_pair"
            for other, _ in replies:
                rows[other] = "ambiguous_pair"
            continue
        other, review = replies[0]
        if any(report[k] != review[k] for k in ("cycle_id", "report_sha256")):
            rows[n] = rows[other] = "binding_mismatch"
        elif rows[n] == "pending_report":
            rows[n] = "review_exists_awaiting_ack"
    for numbers in ids.values():
        if len(numbers) > 1:
            for n in numbers:
                rows[n] = "duplicate_id"

    counts = dict(Counter(rows.values()))
    pending = sum(v for k, v in counts.items() if k.startswith("pending_"))
    bad = sum(v for k, v in counts.items()
              if k in ("invalid_or_legacy", "ack_state_mismatch", "binding_mismatch",
                       "ambiguous_pair", "unmatched_review", "duplicate_id"))
    return {
        "counts": counts,
        "issues": dict(sorted(rows.items())),
        "queue_health": {"ok": bool(rows) and pending == 0 and bad == 0,
                         "empty": not rows, "invalid_or_unhealthy": bad},
        "delivery_health": {"ok": pending == 0 and bad == 0, "pending": pending,
                            "unhealthy": bad},
    }


def hmac_verifier(secret):
    """Build a verifier for envelope['signature'] = HMAC-SHA256(secret, canonical env)."""
    if not isinstance(secret, (str, bytes)) or not secret:
        raise ValueError("secret required")
    key = secret.encode("utf-8") if isinstance(secret, str) else secret

    def verify(signature, payload):
        canon = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False).encode("utf-8")
        expected = hmac.new(key, canon, hashlib.sha256).hexdigest()
        return isinstance(signature, str) and hmac.compare_digest(signature, expected)
    return verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="read a JSON issue array from stdin")
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--programme", action="append", dest="programmes")
    parser.add_argument("--protocol-version", action="append", dest="protocol_versions")
    parser.add_argument("--label", action="append", dest="labels")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--scoped-ids", action="store_true")
    parser.add_argument("--require-review-digest", action="store_true")
    parser.add_argument("--require-signature", action="store_true")
    parser.add_argument("--hmac-key-env", default="")
    args = parser.parse_args()
    try:
        configuration = AuditConfig(
            repo=args.repo,
            programmes=tuple(args.programmes or (PROGRAMME,)),
            protocol_versions=tuple(args.protocol_versions or (VERSION,)),
            labels=tuple(args.labels or LABELS),
            max_pages=args.max_pages,
            allow_scoped_ids=args.scoped_ids,
            require_review_digest=args.require_review_digest,
            require_signature=args.require_signature,
        ).validate()
        verifier = None
        if args.hmac_key_env:
            secret = os.environ.get(args.hmac_key_env, "")
            if not secret:
                raise ValueError("hmac key env missing")
            verifier = hmac_verifier(secret)
        checkpoint = {}
        issues = decode(sys.stdin.read()) if args.offline else collect(
            configuration=configuration, start_page=args.start_page, checkpoint=checkpoint)
        if not isinstance(issues, list):
            raise ValueError("expected array")
        result = audit(issues, configuration, verifier)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        print("Audit incomplete. Check access, pagination and input format.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if (result["queue_health"]["ok"] and result["delivery_health"]["ok"]) else 1


if __name__ == "__main__":
    sys.exit(main())
