"""Capture real dashboard screenshots for the README. The dashboard must be running.

Uses an installed Microsoft Edge or Chrome, so no browser download is needed.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import Error, Page, sync_playwright

OUTPUT = Path(__file__).resolve().parents[1] / "assets" / "screenshots"
PAGES = {
    "executive_overview": "",
    "pricing_intelligence": "pricing",
    "competitor_intelligence": "competitors",
    "demand_elasticity": "demand",
    "scenario_simulator": "scenarios",
    "pricing_assistant": "assistant",
    "governance": "governance",
    "company_data": "data",
}


def _settle(page: Page) -> None:
    page.wait_for_selector("h1", timeout=60_000)
    page.wait_for_timeout(1_000)
    page.wait_for_function(
        '() => !document.querySelector(\'[data-testid="stStatusWidget"], '
        '[data-testid="stSpinner"]\')',
        timeout=60_000,
    )
    page.wait_for_timeout(1_500)


def _browser(playwright):
    for channel in ("msedge", "chrome"):
        try:
            return playwright.chromium.launch(channel=channel)
        except Error:
            continue
    return playwright.chromium.launch()


def main() -> None:
    """Capture each page at the height of its content."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:8501")
    parser.add_argument("--max-height", type=int, default=1500)
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = _browser(playwright)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        for name, path in PAGES.items():
            page.set_viewport_size({"width": 1440, "height": 1000})
            page.goto(f"{args.url}/{path}")
            _settle(page)
            if name == "pricing_assistant":
                page.get_by_role("button", name="Which prices should we raise first?").click()
                _settle(page)
            height = page.evaluate(
                "() => document.querySelector('[data-testid=\"stMain\"]').scrollHeight"
            )
            page.set_viewport_size({"width": 1440, "height": min(height, args.max_height)})
            page.wait_for_timeout(1_500)
            page.screenshot(path=OUTPUT / f"{name}.png")
            print(f"saved {name}.png")
        browser.close()


if __name__ == "__main__":
    main()
