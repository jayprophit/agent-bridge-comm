#!/usr/bin/env python3
"""Headless browser dashboard check (Playwright Chromium)."""
import json, os, sys, time, uuid
from playwright.sync_api import expect, sync_playwright

def main():
    url = os.environ.get("QUAL_URL", "https://localhost:8791")
    token = os.environ.get("QUAL_TOKEN", "")
    payload = "browser-check-" + uuid.uuid4().hex[:8]
    result = {"ok": False, "payload": payload, "url": url}
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(ignore_https_errors=True, viewport={"width": 390, "height": 844})
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            resp = page.goto(url, wait_until="networkidle", timeout=30000)
            result["status"] = resp.status if resp else None
            page.fill("#token", token)
            page.click("#saveToken")
            page.fill("#payload", payload)
            page.click("#sendForm button[type=submit]")
            # Locator assertions run without eval in the page's CSP-restricted
            # execution world and wait for the particular new message.
            expect(page.locator("#sendResult")).to_contain_text('"ok": true', timeout=15000)
            page.click("#loadInbox")
            message = page.locator("#inbox .msg").filter(has_text=payload)
            expect(message).to_be_visible(timeout=15000)
            result["message_visible"] = True
            # mobile layout check: no horizontal overflow
            overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 2")
            result["horizontal_overflow"] = bool(overflow)
            os.makedirs("evidence", exist_ok=True)
            page.screenshot(path="evidence/dashboard-mobile.png", full_page=True)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.screenshot(path="evidence/dashboard-desktop.png", full_page=True)
            # Acknowledge this exact message and verify it leaves the inbox.
            message.get_by_role("button", name="Acknowledge").click()
            expect(message).to_have_count(0, timeout=15000)
            result["ack_clicked"] = True
            context.close(); browser.close()
            result["page_errors"] = errors
            result["ok"] = (result.get("status") == 200 and result["message_visible"]
                            and result.get("ack_clicked") is True and not overflow and not errors)
    except Exception as e:
        result["error"] = repr(e)[:300]
    print(json.dumps(result, indent=1))
    return 0 if result.get("ok") else 1

if __name__ == "__main__":
    sys.exit(main())
