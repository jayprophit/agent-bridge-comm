# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only audit of Agent-Bridge Comm GitHub issues. Python 3.10+."""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.request
from collections import Counter, defaultdict

REPO = "jayprophit/agent-bridge-comm"
PROGRAMME = "prg-93bbc3a82de3"
VERSION = "1.2.0-owner-context-build-order"
MARKER = re.compile(r"<!-- eb-(report|review):([A-Za-z0-9_-]{1,100}) -->\r?\n")
MAX_PAGE = 16 * 1024 * 1024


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


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_page(page):
    url = (f"https://api.github.com/repos/{REPO}/issues?state=all"
           f"&labels=engineering-bridge&sort=created&direction=asc&per_page=100&page={page}")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "agent-bridge-comm"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    with urllib.request.build_opener(NoRedirect()).open(
            urllib.request.Request(url, headers=headers), timeout=20) as response:
        data = response.read(MAX_PAGE + 1)
        if len(data) > MAX_PAGE:
            raise ValueError("oversize page")
        return decode(data)


def collect(fetch=fetch_page):
    issues = []
    seen = set()
    for page in range(1, 21):
        batch = fetch(page)
        if not isinstance(batch, list) or len(batch) > 100:
            raise ValueError("bad page")
        for item in batch:
            number = item["number"]
            if type(number) is not int or number <= 0 or number in seen:
                raise ValueError("inconsistent pages")
            seen.add(number)
            if "pull_request" not in item:
                issues.append(item)
        if len(batch) < 100:
            return issues
    raise ValueError("pagination limit")


def parse(issue, labels):
    raw = issue["body"]
    match = MARKER.match(raw)
    if not match or issue["user"]["login"] != "jayprophit":
        raise ValueError("marker or publisher")
    kind, mid = match.groups()
    if labels & {"eb-report", "eb-review"} != {"eb-" + kind}:
        raise ValueError("ambiguous labels")
    rest = raw[match.end():]
    if kind == "report":
        metadata, report = re.split(r"\r?\n\r?\n", rest, maxsplit=1)
        env = decode(metadata)
        digest = hashlib.sha256(report.encode("utf-8")).hexdigest()
        if not report.strip() or env["report_sha256"] != digest or mid != "gh-report-" + digest[:24]:
            raise ValueError("report digest")
    else:
        block = re.fullmatch(r"```json\r?\n(.*)\r?\n```\s*", rest, re.S)
        if not block:
            raise ValueError("review framing")
        env = decode(block[1])
        review = decode(env["body"])
        if review["review_id"] != mid or not isinstance(review["tasks"], list):
            raise ValueError("review schema")
        if not re.fullmatch(r"gh-report-[0-9a-f]{24}", env["reply_to"]):
            raise ValueError("reply target")
    if (env["message_id"] != mid or env["programme_id"] != PROGRAMME
            or env["protocol_version"] != VERSION
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", env["cycle_id"])
            or not re.fullmatch(r"[0-9a-f]{64}", env["report_sha256"])):
        raise ValueError("invalid binding")
    return kind, env


def audit(issues):
    """Produce only issue numbers and status codes. Never emit untrusted bodies."""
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
            if "engineering-bridge" not in labels:
                continue
            kind, env = parse(issue, labels)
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
    return {"counts": dict(Counter(rows.values())), "issues": dict(sorted(rows.items()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="read a JSON issue array from stdin")
    args = parser.parse_args()
    try:
        issues = decode(sys.stdin.read()) if args.offline else collect()
        if not isinstance(issues, list):
            raise ValueError("expected array")
        result = audit(issues)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        print("Audit incomplete. Check access, pagination and input format.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(any(code != "closed_ack" for code in result["counts"]))


if __name__ == "__main__":
    sys.exit(main())
