"""Drive the primary analyst flow and the analysis pages in a real browser, keyboard only, recording every request.

Not part of the test suite: it needs Playwright and a browser. See docs/testing.md for how to run it.
    BROWSER=firefox python scripts/browser_check.py http://127.0.0.1:8765 out/     # chromium (default), firefox, webkit
Exits non-zero if any step fails, any request leaves the app's own origin, the console logs an error, or a page
fails the accessibility checks: every control has an accessible name, one h1, a main landmark, a page language,
and every chart is labelled. Those checks read the DOM; they do not replace a screen reader.
"""

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

BASE, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2])
ORIGIN = urlsplit(BASE).netloc
ENGINE = os.environ.get("BROWSER", "chromium")
steps: list[str] = []
access: dict[str, list[str]] = {}
A11Y = """(() => {
  const out = [];
  const named = el => [el.getAttribute('aria-label'), el.labels && el.labels[0] && el.labels[0].textContent,
    el.getAttribute('aria-labelledby') && (document.getElementById(el.getAttribute('aria-labelledby')) || {}).textContent,
    el.getAttribute('title'), el.textContent, el.type === 'submit' ? el.value : '', el.getAttribute('alt')]
    .some(v => v && v.trim());
  for (const el of document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary'))
    if (!named(el)) out.push('unnamed ' + el.outerHTML.slice(0, 90));
  const h1 = document.querySelectorAll('h1').length;
  if (h1 !== 1) out.push(h1 + ' h1 elements');
  if (!document.querySelector('main')) out.push('no main landmark');
  if (!document.documentElement.lang) out.push('no page language');
  for (const svg of document.querySelectorAll('svg'))
    if (svg.getAttribute('aria-hidden') !== 'true' && !svg.getAttribute('aria-label') && !svg.querySelector('title'))
      out.push('unlabelled chart ' + svg.outerHTML.slice(0, 60));
  return out;
})()"""


def tab_to(page: Page, test: str, limit: int = 600, back: bool = False) -> None:
    """Press Tab until document.activeElement satisfies the JS predicate `test` (given `el`)."""
    for _ in range(limit):
        page.keyboard.press("Shift+Tab" if back else "Tab")
        if page.evaluate(f"(() => {{ const el = document.activeElement; return !!el && ({test}); }})()"):
            return
    raise AssertionError(f"Could not reach an element matching {test} with the keyboard")


def note(text: str, page: Page, shot: str | None = None) -> None:
    steps.append(text)
    print("ok:", text)
    access[page.url] = page.evaluate(A11Y)
    # Screenshots in Chromium only: WebKit's screenshot code injects a stylesheet, which the app's CSP refuses
    # and logs as a console error that is not the app's.
    if shot and ENGINE == "chromium":
        page.screenshot(path=OUT / f"{shot}.png", full_page=False, caret="initial")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    requests: list[str] = []
    with sync_playwright() as p:
        browser = getattr(p, ENGINE).launch()
        ctx = browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.on("request", lambda r: requests.append(r.url))
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(BASE + "/")
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.textContent") == "Skip to content"
        page.keyboard.press("Enter")
        note("Skip link is the first Tab stop and moves focus to the content", page, "01-queue")

        tab_to(page, "el.tagName === 'A' && el.textContent.includes('Disputed payment') && el.closest('tr')")
        hero = page.evaluate("document.activeElement.getAttribute('href')")
        page.keyboard.press("Enter")
        page.wait_for_url(f"**{hero}")
        assert "₹49,999.00" in page.content()
        note(f"Opened the top disputed incident {hero} from the queue with Enter", page, "02-workspace")

        tab_to(page, "el.tagName === 'BUTTON' && el.textContent.trim() === 'Run investigation'")
        page.keyboard.press("Enter")
        page.wait_for_url("**run=*")
        assert "Evidence supports: possible unauthorized use" in page.content()
        note("Ran a deterministic investigation from the keyboard", page, "03-run")

        tab_to(page, "el.tagName === 'SELECT' && el.name === 'replay'")
        page.keyboard.press("ArrowDown")  # As stored -> approved
        assert page.evaluate("document.activeElement.value") == "approved"
        tab_to(page, "el.tagName === 'BUTTON' && el.textContent.trim() === 'Run investigation'")
        page.keyboard.press("Enter")
        page.get_by_text("Hypothetical replay record").first.wait_for()  # wait_for_function needs eval, which CSP blocks
        assert "Conflict" in page.content()
        note("Replayed with the confirmation changed to approved; contradiction shown", page, "04-replay")

        tab_to(page, "el.tagName === 'A' && el.textContent.includes('Compare the original run')")
        page.keyboard.press("Enter")
        page.wait_for_url("**/compare*")
        assert "Changed" in page.content()
        note("Opened the comparison of original and replay", page, "05-compare")
        page.go_back()

        # A radio group is one Tab stop; arrow keys move between and select its options.
        tab_to(page, "el.type === 'radio' && el.name === 'action'")
        for _ in range(3):
            if page.evaluate("document.activeElement.value") == "request_more_evidence":
                break
            page.keyboard.press("ArrowDown")
        assert page.evaluate("document.activeElement.value === 'request_more_evidence' && document.activeElement.checked")
        tab_to(page, "el.tagName === 'TEXTAREA' && el.name === 'reason'")
        page.keyboard.type("Callback log for the approval is needed before deciding.")
        page.keyboard.press("Tab")
        page.keyboard.type("Keyboard Analyst")
        page.keyboard.press("Enter")
        page.get_by_text("Decision recorded").first.wait_for()
        note("Recorded an analyst decision with a reason, keyboard only", page, "06-decision")

        tab_to(page, "el.tagName === 'BUTTON' && el.textContent.includes('Export evidence pack')", back=True)
        with page.expect_download() as d:
            page.keyboard.press("Enter")
        path = OUT / d.value.suggested_filename
        d.value.save_as(path)
        note(f"Exported the evidence pack {path.name}", page)

        page.goto(BASE + "/benchmark")
        note("Benchmark view renders", page, "07-benchmark")

        def nav(label: str) -> None:
            tab_to(page, f"el.tagName === 'A' && el.closest('nav') && el.textContent.trim() === '{label}'")
            with page.expect_navigation():
                page.keyboard.press("Enter")

        nav("Network")
        assert "Payment rings" in page.content()
        note("Network page reached by keyboard", page, "08-network")

        nav("Analytics")
        tab_to(page, "el.tagName === 'A' && el.textContent.trim() === 'Last 7 days'")
        with page.expect_navigation():
            page.keyboard.press("Enter")
        assert 'aria-current="true">Last 7 days' in page.content()
        tab_to(page, "el.tagName === 'SUMMARY' && el.textContent.includes('Table view')")
        page.keyboard.press("Enter")
        assert page.evaluate("document.activeElement.parentElement.open")
        note("Analytics range filter and a chart's table view by keyboard", page, "09-analytics")

        nav("Monitoring")
        assert "Population stability index" in page.content() or "Monitoring unavailable" in page.content()
        note("Monitoring page reached by keyboard", page, "10-monitoring")

        nav("Backtest")
        tab_to(page, "el.tagName === 'SELECT' && el.id === 'rule'")
        assert page.evaluate("document.activeElement.value") == "auth.failed_burst"
        tab_to(page, "el.tagName === 'BUTTON' && el.textContent.includes('Choose rule')")
        with page.expect_navigation():
            page.keyboard.press("Enter")
        tab_to(page, "el.tagName === 'INPUT' && el.name === 'threshold'")
        page.keyboard.press("Control+A")
        page.keyboard.type("6")
        tab_to(page, "el.tagName === 'BUTTON' && el.textContent.includes('Run backtest')")
        with page.expect_navigation():
            page.keyboard.press("Enter")
        assert "Result over" in page.content()
        note("Backtest run with a changed threshold by keyboard", page, "11-backtest")
        browser.close()

    outside = sorted({u for u in requests if urlsplit(u).netloc != ORIGIN and not u.startswith(("data:", "blob:"))})
    failing = {url: found for url, found in access.items() if found}
    report = {"base": BASE, "browser": ENGINE, "steps": steps, "requests": len(requests), "outside_origin": outside,
              "console_errors": errors, "pages_checked_for_accessibility": len(access), "accessibility_problems": failing}
    (OUT / "browser-check.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "steps"}, indent=2))
    if outside or errors or failing:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
