"""Captures screenshots of the running UI into docs/screenshots/ for the README.

Usage (stack running with FAULT_INJECTION_ENABLED=true so the degraded-mode shots can be taken):
  python -m playwright install chromium     (once)
  python scripts/take_screenshots.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _client import call, login  # noqa: E402

BASE = "http://localhost:8206"
OUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"


def sign_in(page, user_id: str) -> None:
    page.select_option("select[aria-label='demo identity']", user_id)
    page.wait_for_selector(".signin .chip:not(.warn)", timeout=15000)
    page.wait_for_timeout(400)


def nav(page, label: str) -> None:
    page.get_by_role("button", name=label, exact=False).first.click()
    page.wait_for_timeout(900)


def shot(page, name: str) -> None:
    page.wait_for_timeout(1200)
    page.screenshot(path=str(OUT / name), full_page=True)
    print("saved", name, flush=True)


def fault(sre_token: str, body: dict | None) -> None:
    if body is None:
        call("http://localhost:8113", "/v1/chaos/faults", method="DELETE", token=sre_token)
    else:
        call("http://localhost:8113", "/v1/chaos/faults", method="POST", token=sre_token, body=body)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sre_token = login("sre-kofi")
    status, _ = call("http://localhost:8113", "/v1/status", token=sre_token)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(BASE)
        sign_in(page, "mx-tomas")

        # 1. Normal, generated answer with citations and the workflow stepper.
        page.get_by_role("button", name="Ask the assistant").click()
        page.wait_for_timeout(600)
        page.get_by_role("button", name="Ask", exact=True).click()
        page.wait_for_timeout(2600)
        shot(page, "01-ask-generated.png")

        # 2. Abstention for a partner observer with no roles.
        sign_in(page, "partner-guest")
        page.fill("textarea[aria-label='question']", "How is crew duty time reset after a long delay?")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.wait_for_timeout(2600)
        shot(page, "02-ask-abstained-no-roles.png")

        # 3. Dependency outage: open the model breaker, then show retrieval-only answers and the breaker view.
        fault_enabled = bool(call("http://localhost:8113", "/v1/status", token=sre_token)[1].get("fault_injection_enabled"))
        if fault_enabled:
            sign_in(page, "mx-tomas")
            fault(sre_token, {"dependency": "model", "mode": "fail"})
            for _ in range(3):
                page.fill("textarea[aria-label='question']", "What is the fault isolation step for an APU bleed air valve fault?")
                page.get_by_role("button", name="Ask", exact=True).click()
                page.wait_for_timeout(1500)
            shot(page, "03-ask-retrieval-only-degraded.png")
            sign_in(page, "sre-kofi")
            nav(page, "Dependency health")
            page.wait_for_timeout(3500)
            shot(page, "04-dependency-health-model-open.png")
            fault(sre_token, None)
            time.sleep(2.5)

        # 4. Snapshots and disaster recovery (knowledge steward view).
        sign_in(page, "steward-lena")
        nav(page, "Snapshots & DR")
        shot(page, "05-snapshots-and-dr.png")

        # 5. Chaos lab after one experiment (needs the dev flag).
        sign_in(page, "sre-kofi")
        nav(page, "Chaos lab")
        if fault_enabled:
            page.get_by_role("button", name="Run experiment").nth(4).click()
            page.wait_for_timeout(9000)
        shot(page, "06-chaos-lab.png")

        # 6. Evidence and audit (traces never show question text).
        nav(page, "Evidence & audit")
        shot(page, "07-evidence-and-audit.png")

        # 7. Policies and release evidence.
        nav(page, "Policies & release")
        shot(page, "08-policies-and-release.png")

        # 8. API reference rendered from the live OpenAPI documents.
        nav(page, "API reference")
        shot(page, "09-api-reference.png")

        # 9-12. Knowledge Base.
        nav(page, "About this Project")
        shot(page, "10-kb-about.png")
        nav(page, "Term Glossary")
        shot(page, "11-kb-glossary.png")
        nav(page, "Tools & Frameworks")
        shot(page, "12-kb-tools.png")
        nav(page, "Explain the Code")
        shot(page, "13-kb-code.png")

        # 13. Check My Understanding (bottom of the left menu).
        page.get_by_role("button", name="Check My Understanding").click()
        page.wait_for_timeout(900)
        shot(page, "14-check-understanding.png")
        browser.close()


if __name__ == "__main__":
    main()
