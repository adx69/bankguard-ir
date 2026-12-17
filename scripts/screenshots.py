"""Capture README screenshots from a running demo server (Playwright; run like browser_check.py).
    python scripts/screenshots.py http://127.0.0.1:8765 docs/images
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": 1280, "height": 820}, device_scale_factor=1.5).new_page()
        page.goto(BASE + "/?disputed=1")
        page.screenshot(path=OUT / "queue.png")
        hero = page.locator("table.grid tbody a").first.get_attribute("href")
        page.goto(BASE + hero)
        page.locator("button", has_text="Run investigation").click()
        page.wait_for_url("**run=*")
        base_run = page.url.split("run=")[1].split("#")[0]
        page.locator("article.run").screenshot(path=OUT / "investigation.png")
        page.locator("#score").screenshot(path=OUT / "score.png")
        page.locator("#playbook").screenshot(path=OUT / "playbook.png")
        page.select_option("select[name=replay]", "approved")
        page.locator("button", has_text="Run investigation").click()
        page.wait_for_function("document.body.textContent.includes('Hypothetical replay record')")
        replay_run = page.url.split("run=")[1].split("#")[0]
        page.goto(f"{BASE}{hero}/compare?a={base_run}&b={replay_run}")
        page.locator("main").screenshot(path=OUT / "compare.png")
        page.goto(BASE + "/benchmark")
        page.screenshot(path=OUT / "benchmark.png")
        browser.close()


if __name__ == "__main__":
    main()
