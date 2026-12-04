"""Headless-browser tests for the share feature, with the Supabase function mocked.

Run from the repository root:  python3 tests/test_share.py
Needs Python with the playwright package and a Chromium browser. Not part of the website.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(tempfile.gettempdir(), "brain-arcade-shots")
os.makedirs(SHOTS, exist_ok=True)
PORT = 8765
BASE = f"http://localhost:{PORT}/"
results = []
TODAY = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if (detail and not condition) else ""))


def snapshot(**kw):
    base = dict(puzzleDate="2026-10-19", category="Wordplay", question="What has keys but cannot open locks?",
                attempts=0, hintsUsed=0, completed=False, solved=False, elapsedSeconds=5)
    base.update(kw)
    return base


SOLVED = dict(completed=True, solved=True, correct=True, answer="A piano", explanation="Keys of a piano.")


def make_context(browser, steps, init_script=None, storage=None, viewport=None, auto_sheets=False):
    ctx = browser.new_context(viewport=viewport or {"width": 1024, "height": 800}, permissions=["clipboard-read", "clipboard-write"])
    if init_script:
        ctx.add_init_script(init_script)
    if storage:
        ctx.add_init_script("; ".join(f"localStorage.setItem({json.dumps(k)}, {json.dumps(v)})" for k, v in storage.items()))
    if not auto_sheets:
        # Mark every puzzle date as already shown, so the automatic popups do not cover the page.
        dates = sorted({d.get("puzzleDate") for v in steps.values() for d in v if isinstance(d, dict) and d.get("puzzleDate")} | {"2026-10-19", TODAY})
        ctx.add_init_script(f"try {{ if (!localStorage.getItem('brainArcadeSheetsDone')) localStorage.setItem('brainArcadeSheetsDone', JSON.stringify({json.dumps(dates)})); }} catch (e) {{}}")
    page = ctx.new_page()
    queue = {k: list(v) for k, v in steps.items()}
    calls = []

    def handle(route):
        req = route.request
        if req.method == "OPTIONS":
            route.fulfill(status=200, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
            return
        body = json.loads(req.post_data or "{}")
        action = body.get("action")
        is_archive = req.url.endswith("/archive-api")
        key = ("archive_" + action) if is_archive else action
        calls.append(dict(body, _fn="archive" if is_archive else "daily"))
        data = dict(queue[key].pop(0)) if queue.get(key) else {"error": "unexpected call"}
        status = data.pop("_status", 200 if "error" not in data else 500)
        route.fulfill(status=status, content_type="application/json", headers={"access-control-allow-origin": "*"}, body=json.dumps(data))

    page.route("**/functions/v1/swift-task", handle)
    page.route("**/functions/v1/archive-api", handle)
    page.route("**/www.googletagmanager.com/**", lambda r: r.abort())
    page.on("pageerror", lambda e: check("no page errors", False, str(e)))
    return ctx, page, calls


def open_sheet(page, name):
    if not page.is_visible(f"#{name}-panel"):
        page.click(f"#open-{name}-button")
        page.wait_for_selector(f"#{name}-panel:not([hidden])")


def skip_share_to_reminder(page):
    # Nothing opens by itself any more: open the reminder from its row.
    page.click("#open-reminder-button")
    page.wait_for_selector("#reminder-panel:not([hidden])")


def click_share(page):
    open_sheet(page, "share")
    page.click("#share-button")


def play_to_solution(page, solved=True):
    page.goto(BASE)
    page.click("#start-button")
    page.wait_for_selector("#game-screen:not([hidden])")
    page.fill("#answer-input", "piano")
    page.click("#submit-button")
    page.wait_for_selector("#completion-screen:not([hidden])")


server = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--directory", ROOT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1)
try:
    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ---- A. solved: default choice, switching, copy ----
        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)],
        })
        play_to_solution(page)
        open_sheet(page, "share")
        check("A1 share panel visible after a solve", page.is_visible("#share-panel"))
        check("A2 there is nothing to choose: no share switch", page.locator('input[name="share-content"]').count() == 0 and not page.is_visible("#share-choice"))
        preview = page.text_content("#share-preview")
        full = "🧠 🧩 Brain Arcade\n\nI solved it in 2 tries with 1 hint, taking 02:14. Can you beat that?\n\n" + BASE + "?d=2026-10-19&a=2&h=1&t=134"
        check("A3 result preview has tries, hints and time", preview == full, repr(preview))
        check("A4 attempts and time are no longer separate choices", page.locator('input[value="time"], input[value="attempts"]').count() == 0)
        check("A6 one Share button always shown, even without a share sheet", page.is_visible("#share-button") and page.locator("#copy-button").count() == 0)
        check("A7 copy button is the primary action when sharing unsupported", "primary-button" in page.get_attribute("#share-button", "class"))
        click_share(page)
        page.wait_for_function("document.getElementById('share-status').textContent.length > 0")
        copied = page.evaluate("navigator.clipboard.readText()")
        check("A8 clipboard text has message and a link carrying the time", copied == full, repr(copied))
        check("A9 copied status shown", "Copied" in page.inner_text("#share-status"))
        check("A10 answer and explanation never in share text", "piano" not in copied.lower() and "keys" not in copied.lower())
        page.screenshot(path=os.path.join(SHOTS, "desktop_completion.png"), full_page=True)
        ctx.close()

        # ---- B. failed puzzle: share the puzzle only, no result ----
        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "guess": [snapshot(attempts=3, completed=True, solved=False, correct=False, answer="A piano", explanation="x")],
        })
        play_to_solution(page)
        open_sheet(page, "share")
        check("B1 share panel shown when unsolved", page.is_visible("#share-panel"))
        check("B2 no choice offered when unsolved", page.locator('input[name="share-content"]').count() == 0)
        preview = page.text_content("#share-preview")
        check("B3 puzzle-only preview", preview == "🧠 🧩 Brain Arcade\n\nI couldn't crack this one. Can you?\n\n" + BASE + "?d=2026-10-19", repr(preview))
        check("B4 note says no result shared", "No result is shared" in page.inner_text("#share-note"))
        click_share(page)
        page.wait_for_function("document.getElementById('share-status').textContent.length > 0")
        copied = page.evaluate("navigator.clipboard.readText()")
        check("B5 copied text matches preview, no answer", copied == preview and "piano" not in copied.lower(), repr(copied))
        ctx.close()

        # ---- C. reload of a completed puzzle restores the panel ----
        ctx, page, calls = make_context(browser, {
            "start": [snapshot(attempts=1, hintsUsed=0, elapsedSeconds=61, **SOLVED)],
        }, storage={"brainArcadeSessionId": "11111111-1111-4111-8111-111111111111"})
        page.goto(BASE)
        page.click("#start-button")
        page.wait_for_selector("#completion-screen:not([hidden])")
        open_sheet(page, "share")
        check("C1 panel visible after reload of a solved puzzle", page.is_visible("#share-panel"))
        check("C3 result preview after reload", "01:01" in page.text_content("#share-preview") and "1 try with no hints" in page.text_content("#share-preview"))
        ctx.close()

        # ---- D. singular and plural wording ----
        for attempts, hints, expected in [(1, 0, "in 1 try with no hints"), (3, 2, "in 3 tries with 2 hints"), (2, 1, "in 2 tries with 1 hint")]:
            ctx, page, calls = make_context(browser, {
                "start": [snapshot()],
                "guess": [snapshot(attempts=attempts, hintsUsed=hints, elapsedSeconds=90, **SOLVED)],
            })
            play_to_solution(page)
            check(f"D wording {expected}", expected in page.text_content("#share-preview"), page.text_content("#share-preview"))
            ctx.close()

        # ---- E. native share ----
        stub = """
        window.__shared = [];
        navigator.share = (data) => { window.__shared.push(data); return window.__shareBehaviour ? window.__shareBehaviour() : Promise.resolve(); };
        """
        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)],
        }, init_script=stub)
        play_to_solution(page)
        open_sheet(page, "share")
        check("E1 native share button visible when supported", page.is_visible("#share-button"))
        check("E2 only one action button in the share sheet", page.locator("#share-panel button:not(.sheet-close)").count() == 1)
        click_share(page)
        page.wait_for_function("window.__shared.length === 1")
        shared = page.evaluate("window.__shared[0]")
        check("E3 native share payload", shared == {"title": "Brain Arcade", "text": "🧠 🧩 Brain Arcade\n\nI solved it in 2 tries with 1 hint, taking 02:14. Can you beat that?\n\n" + BASE + "?d=2026-10-19&a=2&h=1&t=134"}, repr(shared))
        # user cancels the share sheet: no error, no copy
        page.evaluate("(() => { window.__shareBehaviour = () => Promise.reject(Object.assign(new Error('cancel'), {name: 'AbortError'})); })()")
        click_share(page)
        page.wait_for_function("window.__shared.length === 2")
        page.wait_for_timeout(200)
        check("E4 cancelling the share sheet shows nothing", page.inner_text("#share-status") == "")
        # share fails for another reason: falls back to copy
        page.evaluate("(() => { window.__shareBehaviour = () => Promise.reject(Object.assign(new Error('nope'), {name: 'NotAllowedError'})); })()")
        click_share(page)
        page.wait_for_function("document.getElementById('share-status').textContent.includes('Copied')")
        check("E5 other share failure falls back to copy", "Copied" in page.inner_text("#share-status"))
        page.screenshot(path=os.path.join(SHOTS, "desktop_native_share.png"), full_page=True)
        ctx.close()

        # ---- F. clipboard unavailable: friendly message, no crash ----
        block = """
        Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('denied')) } });
        document.execCommand = () => false;
        """
        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)],
        }, init_script=block)
        play_to_solution(page)
        click_share(page)
        page.wait_for_function("document.getElementById('share-status').textContent.length > 0")
        check("F1 copy failure shows a friendly error", "Couldn't copy" in page.inner_text("#share-status") and "error" in page.get_attribute("#share-status", "class"))
        ctx.close()

        # ---- G. phone layout ----
        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)],
        }, init_script=stub, viewport={"width": 320, "height": 640})
        play_to_solution(page)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check("G1 no horizontal scroll at 320 px", overflow <= 0, f"overflow {overflow}px")
        open_sheet(page, "share")
        box = page.eval_on_selector("#share-panel", "e => { const r = e.getBoundingClientRect(); return [r.left, r.right]; }")
        check("G2 share panel inside the 320 px screen", box[0] >= 0 and box[1] <= 320, str(box))
        sizes = page.eval_on_selector_all("#share-button, #open-share-button, #open-feedback-button, #open-reminder-button", "els => els.filter(e => !e.hidden).map(e => e.getBoundingClientRect().height)")
        check("G3 touch targets at least 44 px", all(s >= 44 for s in sizes), str(sizes))
        page.screenshot(path=os.path.join(SHOTS, "phone_completion.png"), full_page=True)
        ctx.close()

        # ---- H. challenge links: receiving a friend's result ----
        def open_challenge(query, final=None, init=None):
            steps = {"start": [snapshot(puzzleDate=TODAY)]}
            if final is not None:
                steps["guess"] = [snapshot(puzzleDate=TODAY, **final)]
            ctx, page, calls = make_context(browser, steps, init_script=init)
            page.goto(BASE + query)
            return ctx, page

        def finish(page):
            page.click("#start-button")
            page.wait_for_selector("#game-screen:not([hidden])")
            page.fill("#answer-input", "anything")
            page.click("#submit-button")
            page.wait_for_selector("#completion-screen:not([hidden])")

        def datalayer(page):
            return page.evaluate("Array.from(window.dataLayer || []).map(a => Array.from(a))")

        ctx, page = open_challenge(f"?d={TODAY}&t=134")
        banner = page.inner_text("#challenge-banner") if page.is_visible("#challenge-banner") else ""
        pn = "today's puzzle"
        day = int(TODAY[8:]); mon = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][int(TODAY[5:7]) - 1]
        check("H1 time challenge banner", banner == f"Your friend solved {pn} in 02:14. Can you beat that?", repr(banner))
        check("H1b opening a challenge is recorded", ["event", "challenge_opened", {"game_name": "Brain Arcade", "challenge_type": "time"}] in datalayer(page))
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}&a=2&h=1")
        check("H2 attempts challenge banner", page.is_visible("#challenge-banner") and "in 2 tries with 1 hint. Can you beat that?" in page.inner_text("#challenge-banner"))
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}")
        check("H2a puzzle-only challenge banner", page.is_visible("#challenge-banner") and "Your friend couldn't crack" in page.inner_text("#challenge-banner") and page.inner_text("#challenge-banner").endswith("Can you?"), page.inner_text("#challenge-banner"))
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}", win0 := dict(attempts=2, hintsUsed=0, elapsedSeconds=50, **SOLVED))
        finish(page)
        check("H2c solving a puzzle-only challenge", "cracked the puzzle your friend couldn't" in page.inner_text("#challenge-result"))
        check("H2d puzzle challenge recorded", ["event", "challenge_completed", {"game_name": "Brain Arcade", "challenge_type": "puzzle", "outcome": "cracked"}] in datalayer(page))
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}", dict(attempts=3, completed=True, solved=False, correct=False, answer="x", explanation="y"))
        finish(page)
        check("H2e both unsolved", "tough one for both" in page.inner_text("#challenge-result"))
        ctx.close()

        ctx, page = open_challenge("?d=2020-01-05&t=134")
        check("H2b other-day challenge says it is not comparable", "new one" in page.inner_text("#challenge-banner"))
        ctx.close()

        bad = ["?d=" + TODAY + "&t=abc", "?d=2026-13-40&t=5", "?d=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E&t=5", "?a=2&h=1",
               "?d=" + TODAY + "&a=9&h=1", "?d=" + TODAY + "&t=0", "?d=" + TODAY + "&a=2", "?d=" + TODAY + "&t=99999999", "?d=" + TODAY + "&t=-5", "?d=" + TODAY + "&x=1", "?d=" + TODAY + "&h=1"]
        for q in bad:
            ctx, page = open_challenge(q)
            check(f"H3 invalid link ignored {q[:34]}", not page.is_visible("#challenge-banner") and page.query_selector("img:not(#share-image):not(#question-image-img)") is None)
            ctx.close()

        win = dict(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)
        cases = [
            (f"?d={TODAY}&t=200", win, "beat"), (f"?d={TODAY}&t=134", win, "tied"), (f"?d={TODAY}&t=100", win, "behind"),
            (f"?d={TODAY}&a=2&h=1", win, "tied"), (f"?d={TODAY}&a=3&h=0", win, "beat"), (f"?d={TODAY}&a=2&h=0", win, "behind"),
            (f"?d={TODAY}&a=1&h=0", win, "behind"), (f"?d={TODAY}&a=2&h=3", win, "beat"),
            (f"?d={TODAY}&a=2&h=1", dict(attempts=3, completed=True, solved=False, correct=False, answer="x", explanation="y"), "unsolved"),
        ]
        expect_text = {"beat": "You beat your friend", "tied": "You matched your friend", "behind": "a little better", "unsolved": "Try again with tomorrow"}
        for q, final, outcome in cases:
            ctx, page = open_challenge(q, final)
            finish(page)
            visible = page.is_visible("#challenge-result")
            text = page.inner_text("#challenge-result") if visible else ""
            check(f"H4 {q[12:]} -> {outcome}", visible and expect_text[outcome] in text, text)
            ctx.close()

        ctx, page = open_challenge("?d=2020-01-05&t=134", win)
        finish(page)
        check("H5 no comparison when the puzzle day differs", not page.is_visible("#challenge-result"))
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}&t=200", win)
        finish(page)
        events = datalayer(page)
        check("H6 completion outcome recorded", ["event", "challenge_completed", {"game_name": "Brain Arcade", "challenge_type": "time", "outcome": "beat"}] in events, str(events))
        click_share(page)
        page.wait_for_function("document.getElementById('share-status').textContent.length > 0")
        copied = page.evaluate("navigator.clipboard.readText()")
        check("H7 new link carries own result, not the friend's", "t=134" in copied and "t=200" not in copied and "a=2" in copied, copied)
        check("H8 sharing is recorded with method and content", ["event", "share_result", {"game_name": "Brain Arcade", "method": "copy", "content": "result"}] in datalayer(page))
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}&t=200", dict(attempts=1, hintsUsed=0, elapsedSeconds=30, **SOLVED))
        page.screenshot(path=os.path.join(SHOTS, "phone_challenge_welcome.png"))
        ctx.close()

        # ---- I. activity tracking ----
        def events(page):
            return [(a[1], a[2] if len(a) > 2 else {}) for a in page.evaluate("Array.from(window.dataLayer || []).map(a => Array.from(a))") if a and a[0] == "event"]

        def names(page):
            return [n for n, _ in events(page)]

        def first(page, name):
            return next((p for n, p in events(page) if n == name), None)

        SESSION = "22222222-2222-4222-8222-222222222222"
        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "hint": [dict(snapshot(hintsUsed=1), hint="It makes music.")],
            "guess": [dict(snapshot(attempts=1, hintsUsed=1), correct=False, message="Not quite."),
                      snapshot(attempts=2, hintsUsed=1, elapsedSeconds=90, **SOLVED)],
        }, storage={"brainArcadeSessionId": SESSION})
        page.goto(BASE)
        page.click("#start-button")
        page.wait_for_selector("#game-screen:not([hidden])")
        page.click("#hint-button")
        page.wait_for_selector("#hint-box:not([hidden])")
        for word in ("secretguess", "piano"):
            page.fill("#answer-input", word)
            page.click("#submit-button")
            page.wait_for_timeout(250)
        page.wait_for_selector("#completion-screen:not([hidden])")
        ev = names(page)
        check("I1 funnel events in order", [n for n in ev if n in ("puzzle_started", "hint_used", "answer_submitted", "puzzle_completed")] == ["puzzle_started", "hint_used", "answer_submitted", "answer_submitted", "puzzle_completed"], str(ev))
        check("I2 started carries category and puzzle date", first(page, "puzzle_started") == {"game_name": "Brain Arcade", "puzzle_category": "Wordplay", "puzzle_date": "2026-10-19"}, str(first(page, "puzzle_started")))
        check("I3 completed carries date, attempts, hints, time", first(page, "puzzle_completed") == {"game_name": "Brain Arcade", "puzzle_date": "2026-10-19", "solved": True, "attempts_used": 2, "hints_used": 1, "completion_time_seconds": 90}, str(first(page, "puzzle_completed")))
        check("I4 hint and answer events carry the puzzle date", first(page, "hint_used")["puzzle_date"] == "2026-10-19" and first(page, "answer_submitted")["puzzle_date"] == "2026-10-19")
        check("I5 a fresh play is not reported as resumed", "puzzle_resumed" not in ev)
        blob = json.dumps(events(page))
        check("I6 no answer text, session id or answer in any event", "secretguess" not in blob and SESSION not in blob and "piano" not in blob.lower() and "A piano" not in blob, blob[:200])
        ctx.close()

        ctx, page, calls = make_context(browser, {"start": [snapshot(attempts=1, hintsUsed=1)]}, storage={"brainArcadeSessionId": SESSION})
        page.goto(BASE)
        page.click("#start-button")
        page.wait_for_selector("#game-screen:not([hidden])")
        check("I8 returning to a game in progress", first(page, "puzzle_resumed") == {"game_name": "Brain Arcade", "puzzle_date": "2026-10-19", "state": "in_progress"}, str(first(page, "puzzle_resumed")))
        ctx.close()

        ctx, page, calls = make_context(browser, {"start": [snapshot(attempts=1, elapsedSeconds=61, **SOLVED)]}, storage={"brainArcadeSessionId": SESSION})
        page.goto(BASE)
        page.click("#start-button")
        page.wait_for_selector("#completion-screen:not([hidden])")
        check("I9 returning to a finished puzzle", first(page, "puzzle_resumed") == {"game_name": "Brain Arcade", "puzzle_date": "2026-10-19", "state": "completed"}, str(first(page, "puzzle_resumed")))
        ctx.close()

        ctx, page, calls = make_context(browser, {"start": [{"error": "boom"}]})
        page.goto(BASE)
        page.click("#start-button")
        page.wait_for_function("document.getElementById('welcome-error').textContent.length > 0")
        check("I10 failed start is recorded with status only", first(page, "game_error") == {"game_name": "Brain Arcade", "action": "start", "status_code": 500}, str(first(page, "game_error")))
        ctx.close()

        ctx, page, calls = make_context(browser, {"start": [snapshot()], "guess": [{"error": "boom"}]})
        page.goto(BASE)
        page.click("#start-button")
        page.wait_for_selector("#game-screen:not([hidden])")
        page.fill("#answer-input", "x")
        page.click("#submit-button")
        page.wait_for_function("document.getElementById('feedback').textContent.includes('may not have been recorded')")
        check("I11 failed answer is recorded", first(page, "game_error") == {"game_name": "Brain Arcade", "action": "guess", "status_code": 500}, str(first(page, "game_error")))
        ctx.close()

        ctx, page, calls = make_context(browser, {
            "start": [snapshot()],
            "guess": [snapshot(attempts=1, elapsedSeconds=20, **SOLVED)],
        }, init_script=stub)
        play_to_solution(page)
        page.evaluate("(() => { window.__shareBehaviour = () => Promise.reject(Object.assign(new Error('cancel'), {name: 'AbortError'})); })()")
        click_share(page)
        page.wait_for_function("window.__shared.length === 1")
        page.wait_for_timeout(200)
        check("I12 closing the share sheet is recorded as dismissed, not shared", "share_dismissed" in names(page) and "share_result" not in names(page), str(names(page)))
        ctx.close()

        # ---- J. no record or notice anywhere ----
        ctx, page, calls = make_context(browser, {"start": [snapshot()], "guess": [snapshot(attempts=1, elapsedSeconds=20, **SOLVED)]})
        page.goto(BASE)
        check("J0 front page has no banner and no record", page.locator("#record-notice, #record-welcome, #record-completion").count() == 0 and "record" not in page.inner_text("body").lower())
        page.click("#start-button")
        page.wait_for_selector("#game-screen:not([hidden])")
        page.fill("#answer-input", "piano")
        page.click("#submit-button")
        page.wait_for_selector("#completion-screen:not([hidden])")
        check("J1 completion screen shows no record or totals", "puzzles so far" not in page.inner_text("body").lower() and "record" not in page.inner_text("#completion-screen").lower())
        page.screenshot(path=os.path.join(SHOTS, "record_completion.png"), full_page=True)
        ctx.close()

        # ---- L. combined result links (tries, hints and time) ----
        for q, final, want in [
            (f"?d={TODAY}&a=2&h=1&t=134", dict(attempts=2, hintsUsed=1, elapsedSeconds=100, **SOLVED), "beat"),
            (f"?d={TODAY}&a=2&h=1&t=134", dict(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED), "tied"),
            (f"?d={TODAY}&a=2&h=1&t=134", dict(attempts=2, hintsUsed=1, elapsedSeconds=200, **SOLVED), "behind"),
            (f"?d={TODAY}&a=2&h=1&t=134", dict(attempts=1, hintsUsed=2, elapsedSeconds=500, **SOLVED), "beat"),
        ]:
            ctx, page = open_challenge(q)
            if q.endswith("t=134") and want == "beat" and final["elapsedSeconds"] == 100:
                check("L1 combined challenge banner", page.inner_text("#challenge-banner") == f"Your friend solved {pn} in 2 tries with 1 hint, taking 02:14. Can you beat that?", page.inner_text("#challenge-banner"))
            ctx.close()
            ctx, page = open_challenge(q, final)
            finish(page)
            got = page.inner_text("#challenge-result")
            msg = {"beat": "beat", "tied": "matched", "behind": "a little better"}[want]
            check(f"L2 combined challenge {want} ({final['attempts']} tries, {final['elapsedSeconds']}s)", msg in got, got)
            ctx.close()

        # ---- K. picture, saving, rematch, link preview ----
        stub_files = """
        window.__shared = [];
        navigator.canShare = (d) => !!(d && d.files && d.files.length);
        navigator.share = (d) => { window.__shared.push({title: d.title, text: d.text, files: (d.files || []).map(f => ({name: f.name, type: f.type, size: f.size}))}); return Promise.resolve(); };
        """
        ctx, page, calls = make_context(browser, {"start": [snapshot()], "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)]}, init_script=stub_files)
        play_to_solution(page)
        page.wait_for_function("document.getElementById('share-image') && !document.getElementById('share-image').hidden")
        page.evaluate("window.dataLayer = []")
        click_share(page)
        page.wait_for_function("window.__shared.length === 1")
        sent = page.evaluate("window.__shared[0]")
        check("K0 phones get the picture plus text and link", len(sent["files"]) == 1 and sent["files"][0]["type"] == "image/png" and sent["files"][0]["size"] > 5000 and "?d=2026-10-19&a=2&h=1&t=134" in sent["text"], str(sent)[:300])
        check("K0b native image share is recorded", ["event", "share_result", {"game_name": "Brain Arcade", "method": "native", "content": "result", "format": "image"}] in datalayer(page), str(datalayer(page)))
        ctx.close()

        ctx, page, calls = make_context(browser, {"start": [snapshot()], "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)]}, init_script=stub)
        play_to_solution(page)
        page.wait_for_function("document.getElementById('share-image') && !document.getElementById('share-image').hidden && document.getElementById('share-image').naturalWidth > 0")
        size = page.evaluate("[document.getElementById('share-image').naturalWidth, document.getElementById('share-image').naturalHeight]")
        check("K1 a picture is shown, 1080 x 1350", size == [1080, 1350], str(size))
        alt = page.get_attribute("#share-image", "alt")
        check("K1b the picture has a text description without numbers or answers", alt == "🧠 🧩 Brain Arcade I solved it in 2 tries with 1 hint, taking 02:14. Can you beat that?" and "piano" not in alt.lower(), repr(alt))
        check("K1c no WhatsApp text button, no puzzle number anywhere in the share", page.locator("#whatsapp-button").count() == 0 and "#" not in page.text_content("#share-preview"))
        check("K2 no save or copy buttons", page.locator("#save-button").count() == 0 and page.locator("#copy-button").count() == 0)
        ctx.close()

        ctx, page = open_challenge(f"?d={TODAY}&t=134", dict(attempts=1, hintsUsed=0, elapsedSeconds=50, **SOLVED), init=stub)
        check("K5 no rematch button before playing", page.locator("#rematch-button").count() == 0)
        finish(page)
        check("K5b no rematch button after the challenge result", page.locator("#rematch-button").count() == 0 and "Challenge them back" not in page.inner_text("body"))
        check("K5c friend's result is still shown", page.is_visible("#challenge-result"))
        open_sheet(page, "share")
        check("K5d the normal Share button is still there", page.is_visible("#share-button"))
        ctx.close()

        ctx, page, calls = make_context(browser, {"start": [snapshot()]})
        page.goto(BASE)
        metas = page.evaluate("Object.fromEntries(Array.from(document.querySelectorAll('meta[property^=og], meta[name^=twitter]')).map(m => [m.getAttribute('property') || m.name, m.content]))")
        check("K6 link preview tags present", metas.get("og:image", "").endswith("/og-image.png") and metas.get("og:title") and metas.get("twitter:card") == "summary_large_image", str(metas))
        check("K6b og-image file exists", os.path.exists(os.path.join(os.path.dirname(__file__), "..", "og-image.png")))
        ctx.close()

        import re as _re
        if _re.search(r'const ARCHIVE_ENABLED = true;', open(os.path.join(ROOT, 'script.js'), encoding='utf-8').read()):
            # ---- M. past puzzles (archive) ----
            from datetime import timedelta
            start_day = datetime(2026, 10, 14)
            today_dt = datetime.strptime(TODAY, "%Y-%m-%d")
            past = [start_day + timedelta(days=i) for i in range((today_dt - start_day).days)]
            listing = {"startDate": "2026-10-14", "today": TODAY, "puzzles": [{"date": d.strftime("%Y-%m-%d"), "number": (d - start_day).days + 1} for d in past]}

            def archive_snapshot(**kw):
                kw.setdefault("revealedHints", [])
                return snapshot(puzzleNumber=6, **kw)

            def events_of(page):
                return [(e[1], e[2]) for e in datalayer(page) if e[0] == "event"]

            ctx, page, calls = make_context(browser, {
                "archive_list": [listing, listing, listing],
                "archive_start": [archive_snapshot(attempts=1, hintsUsed=1, revealedHints=["It has black and white parts"]), archive_snapshot(attempts=1, hintsUsed=1, revealedHints=["It has black and white parts"])],
                "archive_guess": [archive_snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **SOLVED)],
            }, init_script=stub)
            page.goto(BASE)
            check("M0 calendar is not shown at first", not page.is_visible("#archive-screen") and page.is_visible("#archive-open-button"))
            page.evaluate("window.dataLayer = []")
            page.click("#archive-open-button")
            page.wait_for_selector("#calendar-grid button")
            check("M1 calendar shows October 2026 with a record of the visit", page.inner_text("#calendar-title") == "October 2026" and ("archive_opened", {"game_name": "Brain Arcade"}) in events_of(page))
            check("M1b first month: previous disabled", page.is_disabled("#calendar-prev"))
            playable = page.eval_on_selector_all("button.cal-day", "els => els.map(e => e.dataset.date)")
            check("M2 playable days are 14 Oct up to today", playable[0] == "2026-10-14" and playable[-1] == TODAY and len(playable) == len(past) + 1, str(playable))
            off = page.locator(".cal-off").count()
            check("M2b days before puzzle 1 are not playable", off >= 13, str(off))
            check("M2c today is highlighted", "cal-today" in page.get_attribute(f'button[data-date="{TODAY}"]', "class"))
            page.click('button[data-date="2026-10-19"]')
            page.wait_for_selector("#game-screen:not([hidden])")
            check("M3 past puzzle opens with its number", page.inner_text("#game-eyebrow") == "PUZZLE #6", page.inner_text("#game-eyebrow"))
            check("M3b start call goes to the archive with the date", calls[-1]["_fn"] == "archive" and calls[-1]["date"] == "2026-10-19" and calls[-1]["action"] == "start", str(calls[-1]))
            check("M3c earlier hints come back", "black and white" in page.inner_text("#hint-text"), page.inner_text("#hint-text"))
            check("M3d back link and share link shown", page.is_visible("#archive-back-button") and page.is_visible("#share-puzzle-button"))
            page.click("#archive-back-button")
            page.wait_for_selector("#calendar-grid button")
            page.click('button[data-date="2026-10-19"]')
            page.wait_for_selector("#game-screen:not([hidden])")
            page.fill("#answer-input", "piano")
            page.click("#submit-button")
            page.wait_for_selector("#completion-screen:not([hidden])")
            check("M4 guess call carries the date", calls[-1]["_fn"] == "archive" and calls[-1]["date"] == "2026-10-19" and calls[-1]["answer"] == "piano", str(calls[-1]))
            check("M4b completion words for a past puzzle", "puzzle #6" in page.inner_text("#completion-message"))
            check("M4c navigation buttons", page.is_visible("#archive-nav-calendar") and page.is_visible("#archive-nav-today"))
            names = [n for n, _ in events_of(page)]
            check("M4d archive events only, daily numbers untouched", "archive_started" in names and "archive_completed" in names and not ({"puzzle_started", "puzzle_completed", "answer_submitted", "hint_used", "puzzle_resumed"} & set(names)), str(names))
            check("M4e share text for a past puzzle result", "#6" in page.text_content("#share-preview") and "d=2026-10-19" in page.text_content("#share-preview"))
            rec = page.evaluate("JSON.parse(localStorage.getItem('brainArcadeRecord'))")
            check("M4f record updated for that day", rec["puzzles"].get("2026-10-19", {}).get("s") == 1, str(rec))
            page.click("#archive-nav-calendar")
            page.wait_for_selector("#archive-screen:not([hidden]) #calendar-grid button.cal-solved")
            check("M5 solved day is marked", "cal-solved" in page.get_attribute('button[data-date="2026-10-19"]', "class") and "solved" in page.get_attribute('button[data-date="2026-10-19"]', "aria-label"))
            page.click("#archive-home-button")
            check("M5b back to today's puzzle", page.is_visible("#welcome-screen") and not page.is_visible("#archive-screen"))
            ctx.close()

            ctx, page, calls = make_context(browser, {"archive_list": [listing], "archive_start": [archive_snapshot()]})
            page.goto(BASE)
            page.click("#archive-open-button")
            page.wait_for_selector("#calendar-grid button")
            page.click('button[data-date="2026-10-19"]')
            page.wait_for_selector("#game-screen:not([hidden])")
            page.click("#share-puzzle-button")
            page.wait_for_function("document.getElementById('share-puzzle-button').textContent.includes('copied')")
            copied = page.evaluate("navigator.clipboard.readText()")
            check("M6 share a puzzle without playing", copied == "🧠 🧩 Brain Arcade\n\nCan you solve this one?\n\n" + BASE + "?d=2026-10-19", repr(copied))
            ctx.close()

            ctx, page, calls = make_context(browser, {"archive_list": [listing], "archive_start": [{"error": "Use the daily game", "code": "use_daily", "_status": 409}]})
            page.goto(BASE)
            page.click("#archive-open-button")
            page.wait_for_selector("#calendar-grid button")
            page.click(f'button[data-date="{(today_dt - timedelta(days=1)).strftime("%Y-%m-%d")}"]')
            page.wait_for_selector("#welcome-screen:not([hidden])")
            check("M7 a day that became today goes to the daily game", page.is_visible("#start-button"))
            ctx.close()

            ctx, page, calls = make_context(browser, {"archive_list": [{"error": "boom"}, listing]})
            page.goto(BASE)
            page.click("#archive-open-button")
            page.wait_for_selector("#archive-retry-button:not([hidden])")
            check("M8 friendly error when the list fails", "Couldn't load" in page.inner_text("#archive-error"))
            page.click("#archive-retry-button")
            page.wait_for_selector("#calendar-grid button")
            check("M8b retry works", page.is_hidden("#archive-retry-button") and page.inner_text("#archive-error") == "")
            ctx.close()

            ctx, page, calls = make_context(browser, {"archive_start": [archive_snapshot()], "archive_guess": [archive_snapshot(attempts=1, elapsedSeconds=60, **SOLVED)]}, init_script=stub)
            page.goto(BASE + "?d=2026-10-19&a=2&h=1&t=134")
            check("M9 challenge to a past puzzle offers to play it", page.inner_text("#start-button") == "Play puzzle #6" and "direct comparison" not in page.inner_text("#challenge-banner"), page.inner_text("#start-button"))
            page.click("#start-button")
            page.wait_for_selector("#game-screen:not([hidden])")
            check("M9b it opens that archive puzzle", calls[-1]["_fn"] == "archive" and calls[-1]["date"] == "2026-10-19", str(calls[-1]))
            page.fill("#answer-input", "piano")
            page.click("#submit-button")
            page.wait_for_selector("#completion-screen:not([hidden])")
            check("M9c friend's result is compared", "beat" in page.inner_text("#challenge-result"), page.inner_text("#challenge-result"))
            ctx.close()

            ctx, page, calls = make_context(browser, {"archive_list": [listing]}, viewport={"width": 320, "height": 640})
            page.goto(BASE)
            page.click("#archive-open-button")
            page.wait_for_selector("#calendar-grid button")
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            sizes = page.eval_on_selector_all("button.cal-day", "els => els.map(e => [e.getBoundingClientRect().width, e.getBoundingClientRect().height])")
            check("M10 calendar fits a 320 px phone, cells at least 31 px wide and 44 px tall", overflow <= 0 and min(w for w, h in sizes) >= 31 and min(h for w, h in sizes) >= 44, f"{overflow} {min(sizes)}")
            page.screenshot(path=os.path.join(SHOTS, "phone_calendar.png"), full_page=True)
            ctx.close()

        else:
            ctx, page, calls = make_context(browser, {"start": [snapshot()]})
            page.goto(BASE)
            check("M-off past puzzles switched off: no button", not page.is_visible("#archive-open-button"))
            ctx.close()

        # ---- N. one-line explanation up front, "Did you know?" on request ----
        EXPL_FACTS = "Aurora is the glowing light show that appears in the sky near the poles.\n\nFun fact 1: The lights begin at the Sun.\n\nFun fact 2: Oxygen glows green. <b>not bold</b>"
        EXPL_SHORT = "A teapot begins and ends with T and is full of tea."
        EXPL_ONE_LONG_LINE = "Uranus is the only planet named after a Greek deity. " + "Mercury, Venus, Mars, Jupiter, Saturn and Neptune are named after Roman gods, and Earth's name comes from old English and German words for ground and soil and land."

        def explain_page(explanation, viewport=None):
            solved = dict(SOLVED, explanation=explanation)
            ctx, page, calls = make_context(browser, {"start": [snapshot()], "guess": [snapshot(attempts=2, hintsUsed=1, elapsedSeconds=134, **solved)]}, init_script=stub_files, viewport=viewport)
            play_to_solution(page)
            page.wait_for_function("document.getElementById('share-image') && !document.getElementById('share-image').hidden && document.getElementById('share-image').naturalWidth > 0")
            return ctx, page

        ctx, page = explain_page(EXPL_FACTS)
        check("N1 one line of explanation is shown up front", page.text_content("#completed-explanation").startswith("Aurora is the glowing light show") and "Fun fact" not in page.text_content("#completed-explanation"), page.text_content("#completed-explanation"))
        check("N2 the answer is shown with it", page.text_content("#completed-answer") == "A piano")
        check("N3 Did you know? is the tip card, with no popup", page.locator("#tip-card").get_attribute("data-tip") == "dyk" and page.is_visible("#tip-card") and page.is_hidden("#sheet-root"))
        order = page.evaluate("(() => { const a = document.getElementById('completed-explanation'); const s = document.getElementById('open-share-button'); return !!(a.compareDocumentPosition(s) & Node.DOCUMENT_POSITION_FOLLOWING); })()")
        check("N4 the explanation comes before the Share panel", order)
        check("N5 no explanation block left at the bottom", page.locator(".solution").count() == 0)
        check("N6 the facts are shown in the card without a tap", page.is_visible("#did-you-know") and "The lights begin at the Sun." in page.text_content("#did-you-know-text"))
        check("N7 the tip shown is recorded", any(e[:2] == ["event", "tip_shown"] and e[2].get("tip") == "dyk" for e in datalayer(page)), str(datalayer(page)))
        check("N8 no action button on the facts card", page.is_hidden("#tip-action-button"))
        size = page.evaluate("[document.getElementById('share-image').naturalWidth, document.getElementById('share-image').naturalHeight]")
        check("N9 the picture is unchanged and has no fact banner", size == [1080, 1350] and "DID YOU KNOW" not in page.content())
        ctx.close()

        ctx, page = explain_page(EXPL_FACTS)
        labels = page.eval_on_selector_all("#did-you-know-text strong", "els => els.map(e => e.textContent)")
        weight = page.evaluate("parseInt(getComputedStyle(document.querySelector('#did-you-know-text strong')).fontWeight, 10)")
        full = page.text_content("#did-you-know-text")
        check("N13 each Fun fact label is shown in bold", labels == ["Fun fact 1:", "Fun fact 2:"] and weight >= 700, f"{labels} {weight}")
        check("N14 the fact text and line breaks are kept", full == "Fun fact 1: The lights begin at the Sun.\n\nFun fact 2: Oxygen glows green. <b>not bold</b>", repr(full))
        check("N15 text from the database is never treated as HTML", page.locator("#did-you-know-text b").count() == 0)
        ctx.close()

        ctx, page = explain_page(EXPL_SHORT)
        check("N10 a one-line explanation has no facts card", page.text_content("#completed-explanation") == EXPL_SHORT and not page.is_visible("#did-you-know") and page.locator("#tip-card").get_attribute("data-tip") != "dyk")
        ctx.close()

        ctx, page = explain_page(EXPL_ONE_LONG_LINE)
        lead = page.text_content("#completed-explanation")
        check("N11 a very long first line is cut at a sentence", lead == "Uranus is the only planet named after a Greek deity." and page.is_visible("#did-you-know"), lead)
        ctx.close()

        ctx, page = explain_page(EXPL_FACTS, viewport={"width": 320, "height": 640})
        overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        check("N12 no sideways scroll at 320 px", not overflow)
        ctx.close()

        # ---- O. a puzzle can carry a picture ----
        def question_page(question, viewport=None):
            ctx, page, calls = make_context(browser, {"start": [snapshot(question=question)]}, viewport=viewport)
            page.requested = []
            page.on("request", lambda r: page.requested.append(r.url))
            page.goto(BASE)
            page.click("#start-button")
            page.wait_for_selector("#game-screen:not([hidden])")
            return ctx, page

        TRI = "How many triangles can you count?\n\n[[img:images/triangles-13.svg|A large triangle split into nine small triangles]]"
        ctx, page = question_page(TRI)
        page.wait_for_function("document.getElementById('question-image-img').naturalWidth > 0")
        check("O1 the picture tag is not shown in the question text", page.text_content("#question") == "How many triangles can you count?", repr(page.text_content("#question")))
        check("O2 the picture is shown with its description", page.is_visible("#question-image") and page.get_attribute("#question-image-img", "src") == "images/triangles-13.svg" and page.get_attribute("#question-image-img", "alt") == "A large triangle split into nine small triangles")
        check("O3 the picture loads", page.evaluate("document.getElementById('question-image-img').naturalWidth") > 0)
        page.screenshot(path=os.path.join(SHOTS, "question_image.png"), full_page=True)
        ctx.close()

        ctx, page = question_page("What has keys but cannot open locks?")
        check("O4 a puzzle without a picture shows none", not page.is_visible("#question-image"))
        ctx.close()

        ctx, page = question_page("Count them.\n\n[[img:https://example.com/x.png|outside picture]]")
        check("O5 a link to another site is never loaded or shown", not page.is_visible("#question-image") and not any("example.com" in u for u in page.requested) and page.text_content("#question") == "Count them.")
        ctx.close()

        ctx, page = question_page("Count them.\n\n[[img:images/../script.js|sneaky]]")
        check("O6 a path that climbs out of the images folder is refused", not page.is_visible("#question-image") and not any(u.endswith("script.js") and "sneaky" in u for u in page.requested) and page.get_attribute("#question-image-img", "src") is None)
        ctx.close()

        ctx, page = question_page("Count them.\n\n[[img:images/does-not-exist.svg|missing]]")
        page.wait_for_timeout(500)
        check("O7 a missing picture is hidden and the question still shows", not page.is_visible("#question-image") and page.text_content("#question") == "Count them.")
        ctx.close()

        ctx, page = question_page(TRI, viewport={"width": 320, "height": 640})
        page.wait_for_function("document.getElementById('question-image-img').naturalWidth > 0")
        check("O8 no sideways scroll at 320 px with a picture", not page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"))
        ctx.close()

        ctx, page = question_page("Which society?\n\n[[img:images/pigpen-freemason.svg|A pigpen cipher key with a coded message below it]]", viewport={"width": 360, "height": 740})
        page.wait_for_function("document.getElementById('question-image-img').naturalWidth > 0")
        box = page.evaluate("(() => { const r = document.getElementById('question-image-img').getBoundingClientRect(); return [r.width, r.height]; })()")
        check("O10 pigpen picture shows at 360 px, wide enough to read (at least 250 px)", page.is_visible("#question-image") and box[0] >= 250, str(box))
        ctx.close()

        ctx, page = question_page('<img src=x onerror=alert(1)> Count them.')
        check("O9 HTML in the question is still shown as text", page.locator("#question img").count() == 0 and "<img" in page.text_content("#question"))
        ctx.close()

        RAIL = "THE ZIGZAG NOTE\n\nMIINGTDH\n\n[[img:images/rail-fence-zigzag.svg|Three rails with eight numbered dots joined by a zigzag line]]"
        ctx, page = question_page(RAIL)
        page.wait_for_function("document.getElementById('question-image-img').naturalWidth > 0")
        check("O10 the rail fence picture loads", page.evaluate("document.getElementById('question-image-img').naturalWidth") > 0 and page.get_attribute("#question-image-img", "src") == "images/rail-fence-zigzag.svg")
        ctx.close()

        # ---- P. popups: reminder until confirmed, then share ----
        two = {
            "start": [snapshot(), snapshot()],
            "guess": [snapshot(attempts=1, elapsedSeconds=40, **SOLVED), snapshot(attempts=1, elapsedSeconds=40, **SOLVED)],
        }
        ctx, page, calls = make_context(browser, two, auto_sheets=True)
        play_to_solution(page)
        skip_share_to_reminder(page)
        check("P1 the reminder row opens the reminder sheet", page.is_visible("#reminder-panel") and page.is_visible("#sheet-dim"))
        check("P1b only one sheet at a time", page.is_hidden("#share-panel") and page.is_hidden("#survey-panel"))
        check("P2 default time is 09:00", page.input_value("#reminder-time") == "09:00")
        page.fill("#reminder-time", "18:45")
        with page.expect_download() as dl:
            page.click("#reminder-button")
        download = dl.value
        ics = open(download.path(), "rb").read().decode("utf-8")
        check("P3 file is named as an .ics", download.suggested_filename.endswith(".ics"), download.suggested_filename)
        check("P4 repeats daily", "RRULE:FREQ=DAILY" in ics)
        check("P5 starts at the chosen time", "DTSTART:" in ics and "T184500" in ics)
        check("P6 has an alarm at the start time", "BEGIN:VALARM" in ics and "TRIGGER:PT0S" in ics)
        check("P7 lines end with CRLF and the calendar is closed", ics.endswith("END:VCALENDAR\r\n") and "\r\n" in ics)
        check("P8 no answer in the file", "piano" not in ics.lower())
        check("P9 after the download it asks the player to confirm", page.is_visible("#reminder-confirm") and page.is_hidden("#reminder-form"))
        check("P9b not counted as done until confirmed", page.evaluate("localStorage.getItem('brainArcadeReminderDone')") is None)
        page.click("#reminder-confirm-button")
        page.wait_for_selector("#sheet-root", state="hidden")
        check("P10 confirming saves it and closes the sheet", page.evaluate("localStorage.getItem('brainArcadeReminderDone')") == "18:45" and page.is_hidden("#reminder-panel"))
        page.keyboard.press("Escape")
        check("P11 Escape closes the last sheet and the page is usable again", page.is_hidden("#sheet-root") and page.is_visible("#open-share-button"))
        page.reload()
        play_to_solution(page)
        page.wait_for_timeout(1800)
        check("P16 no popups again for the same puzzle after a reload", page.is_hidden("#sheet-root"))
        page.click("#open-reminder-button")
        check("P17 the reminder button shows the confirmed note", page.is_visible("#reminder-done") and "18:45" in page.inner_text("#reminder-done") and page.is_hidden("#reminder-form"))
        page.click("#reminder-change-button")
        check("P18 change the time brings the form back with a warning", page.is_visible("#reminder-form") and page.input_value("#reminder-time") == "18:45" and "delete the old reminder" in page.inner_text("#reminder-note"))
        page.fill("#reminder-time", "")
        page.click("#reminder-button")
        check("P19 empty time shows a message and no file", "pick a time" in page.inner_text("#reminder-status").lower())
        ctx.close()

        # "Not yet" keeps the reminder pending; it comes back the next day
        ctx, page, calls = make_context(browser, two, auto_sheets=True)
        play_to_solution(page)
        skip_share_to_reminder(page)
        with page.expect_download():
            page.click("#reminder-button")
        page.click("#reminder-notyet-button")
        page.wait_for_selector("#sheet-root", state="hidden")
        check("P20 Not yet leaves the reminder unconfirmed and closes it", page.evaluate("localStorage.getItem('brainArcadeReminderDone')") is None)
        page.evaluate("localStorage.setItem('brainArcadeSheetsDone', '[]')")
        page.reload()
        play_to_solution(page)
        skip_share_to_reminder(page)
        check("P22 the reminder row still offers the form until it is confirmed", page.is_visible("#reminder-form"))
        ctx.close()

        # "I already have a reminder" skips to share, and the reminder is never asked again
        ctx, page, calls = make_context(browser, two, auto_sheets=True)
        play_to_solution(page)
        skip_share_to_reminder(page)
        check("P23 first visit shows the I-already-have-one link", page.is_visible("#reminder-have-button") and "once" in page.inner_text("#reminder-note"))
        page.click("#reminder-have-button")
        page.wait_for_selector("#sheet-root", state="hidden")
        check("P24 I already have one saves it and closes it", page.evaluate("localStorage.getItem('brainArcadeReminderDone')") == "existing")
        page.evaluate("localStorage.setItem('brainArcadeSheetsDone', '[]')")
        page.reload()
        play_to_solution(page)
        page.wait_for_timeout(1800)
        check("P25 nothing opens by itself and the row says the reminder is set", page.is_hidden("#sheet-root") and "Reminder set" in page.inner_text("#open-reminder-button"))
        page.click("#open-share-button")
        page.wait_for_selector("#share-panel:not([hidden])")
        page.click("#sheet-dim", position={"x": 5, "y": 5})
        check("P26 tapping outside closes it", page.is_hidden("#sheet-root"))
        ctx.close()

        # ---- Q. one tip card under the result ----
        FACTS = "Keys of a piano.\n\nFun fact 1: A grand piano has about 230 strings."
        facts_steps = {"start": [snapshot(), snapshot()], "guess": [snapshot(attempts=1, elapsedSeconds=40, **dict(SOLVED, explanation=FACTS))] * 2}
        ctx, page, calls = make_context(browser, facts_steps, auto_sheets=True)
        play_to_solution(page)
        page.wait_for_timeout(1800)
        check("Q1 nothing pops up by itself after a solve", page.is_hidden("#sheet-root"))
        check("Q2 with facts the card is Did you know? and shows them", page.locator("#tip-card").get_attribute("data-tip") == "dyk" and "230 strings" in page.inner_text("#tip-card"))
        check("Q3 the two shortcuts are still there", page.is_visible("#open-reminder-button") and page.is_visible("#open-share-button"))
        page.click("#open-share-button")
        check("Q4 the share shortcut opens Challenge a friend", page.is_visible("#share-panel"))
        page.keyboard.press("Escape")
        ctx.close()
        # no facts: reminder and share alternate by puzzle number (19 Oct is puzzle 6, even: reminder)
        ctx, page, calls = make_context(browser, two)
        play_to_solution(page)
        check("Q4b a first-ever solve never gets the reminder tip, even on an even puzzle", page.locator("#tip-card").get_attribute("data-tip") == "share")
        ctx.close()
        ctx, page, calls = make_context(browser, two, storage={"brainArcadeSolvedDates": json.dumps(["2026-10-18"])})
        play_to_solution(page)
        check("Q5 without facts an even puzzle number suggests the reminder", page.locator("#tip-card").get_attribute("data-tip") == "reminder" and page.inner_text("#tip-title") == "Never miss a puzzle" and page.is_visible("#tip-action-button"))
        page.click("#tip-action-button")
        check("Q6 its button opens the reminder", page.is_visible("#reminder-panel"))
        ctx.close()
        odd = {"start": [snapshot(puzzleDate="2026-10-20")] * 2, "guess": [snapshot(puzzleDate="2026-10-20", attempts=1, elapsedSeconds=40, **SOLVED)] * 2}
        ctx, page, calls = make_context(browser, odd, storage={"brainArcadeSolvedDates": json.dumps(["2026-10-18"])})
        play_to_solution(page)
        check("Q7 an odd puzzle number suggests Challenge a friend", page.locator("#tip-card").get_attribute("data-tip") == "share" and page.inner_text("#tip-title") == "Challenge a friend")
        page.click("#tip-action-button")
        check("Q8 its button opens Challenge a friend", page.is_visible("#share-panel"))
        ctx.close()
        # once the reminder is confirmed, only share is suggested
        ctx, page, calls = make_context(browser, two, storage={"brainArcadeReminderDone": "09:00"})
        play_to_solution(page)
        check("Q9 with a confirmed reminder the tip is always share", page.locator("#tip-card").get_attribute("data-tip") == "share" and "Reminder set" in page.inner_text("#open-reminder-button"))
        ctx.close()
        # facts still win when the reminder is confirmed
        ctx, page, calls = make_context(browser, facts_steps, storage={"brainArcadeReminderDone": "09:00"})
        play_to_solution(page)
        check("Q10 facts still come first when the reminder is confirmed", page.locator("#tip-card").get_attribute("data-tip") == "dyk")
        ctx.close()

        # ---- R. one-tap rating on the result page ----
        ctx, page, calls = make_context(browser, two)
        sent = []
        def fb(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=200, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
                return
            sent.append(json.loads(req.post_data or "{}"))
            route.fulfill(status=201, headers={"access-control-allow-origin": "*"}, body="")
        page.route("**/rest/v1/puzzle_feedback", fb)
        play_to_solution(page)
        check("R1 the rating box is on the page, not a popup", page.is_visible("#rating-box") and page.is_hidden("#sheet-root"))
        check("R2 reasons and comment are hidden at first", page.is_hidden("#rating-reasons") and page.is_hidden("#rating-more"))
        page.click('#rating-box [data-liked="yes"]')
        page.wait_for_function("document.getElementById('rating-status').textContent.length > 0")
        check("R3 Liked it posts straight away", len(sent) == 1 and sent[0].get("liked") is True and sent[0].get("reason") is None and sent[0].get("puzzle_date") == "2026-10-19" and sent[0].get("solved") is True, str(sent))
        check("R4 Liked it offers Tell us more but no reasons", page.is_visible("#rating-more-button") and page.is_hidden("#rating-reasons"))
        page.click('#rating-box [data-liked="no"]')
        check("R5 Not for me shows the reasons", page.is_visible("#rating-reasons") and page.locator("#rating-reasons .pill").count() == 5)
        page.click('#rating-box [data-reason="confusing"]')
        page.wait_for_timeout(300)
        check("R6 a reason posts a new row with liked false and the reason", sent[-1].get("liked") is False and sent[-1].get("reason") == "confusing", str(sent[-1]))
        page.click("#rating-more-button")
        page.fill("#rating-comment", "Too wordy")
        page.click("#rating-send-button")
        page.wait_for_timeout(300)
        check("R7 the comment posts with the rating", sent[-1].get("comment") == "Too wordy" and sent[-1].get("reason") == "confusing" and sent[-1].get("liked") is False, str(sent[-1]))
        check("R8 a note asks for no personal details", "personal details" in page.text_content("#rating-box").lower())
        page.reload()
        play_to_solution(page)
        check("R9 the choice is remembered after a reload", page.get_attribute('#rating-box [data-liked="no"]', "aria-pressed") == "true" and page.get_attribute('#rating-box [data-reason="confusing"]', "aria-pressed") == "true")
        check("R9b a finished rating shows the closed card with a Change button", page.is_visible("#rating-collapsed") and page.is_hidden("#rating-body") and "Thanks" in page.inner_text("#rating-collapsed"))
        page.click("#rating-change-button")
        check("R9c Change reopens the card", page.is_visible("#rating-body") and page.is_hidden("#rating-collapsed"))
        ctx.close()

        # colours and closing the card
        ctx, page, calls = make_context(browser, two)
        page.route("**/rest/v1/puzzle_feedback", fb)
        play_to_solution(page)
        page.click('#rating-box [data-liked="yes"]')
        green = page.eval_on_selector('#rating-box [data-liked="yes"]', "e => getComputedStyle(e).backgroundColor")
        check("R11 Liked it fills green", green == "rgb(31, 157, 85)", green)
        page.wait_for_selector("#rating-collapsed:not([hidden])", timeout=4000)
        check("R12 the card closes by itself after Liked it", page.is_hidden("#rating-body"))
        page.click("#rating-change-button")
        page.click('#rating-box [data-liked="no"]')
        red = page.eval_on_selector('#rating-box [data-liked="no"]', "e => getComputedStyle(e).backgroundColor")
        check("R13 Not for me fills red", red == "rgb(214, 69, 69)", red)
        page.wait_for_timeout(1800)
        check("R14 it stays open until a reason is chosen", page.is_visible("#rating-body"))
        page.click('#rating-box [data-reason="too_hard"]')
        page.wait_for_selector("#rating-collapsed:not([hidden])", timeout=4000)
        check("R15 it closes once the reason is chosen", page.is_hidden("#rating-body"))
        page.click("#rating-change-button")
        page.click('#rating-box [data-liked="yes"]')
        page.click("#rating-more-button")
        page.wait_for_timeout(1800)
        check("R16 while writing a comment the card stays open", page.is_visible("#rating-more"))
        page.fill("#rating-comment", "Nice")
        page.click("#rating-send-button")
        page.wait_for_selector("#rating-collapsed:not([hidden])", timeout=4000)
        check("R17 it closes after the comment is sent", page.is_hidden("#rating-body"))
        ctx.close()

        ctx, page, calls = make_context(browser, two)
        page.route("**/rest/v1/puzzle_feedback", lambda r: r.fulfill(status=500, headers={"access-control-allow-origin": "*"}, body="") if r.request.method != "OPTIONS" else r.fulfill(status=200, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"}))
        play_to_solution(page)
        page.click('#rating-box [data-liked="yes"]')
        page.wait_for_function("document.getElementById('rating-status').textContent.length > 0")
        check("R10 a failed send shows an error and is not remembered", "did not send" in page.inner_text("#rating-status") and page.evaluate("localStorage.getItem('brainArcadeRatings')") is None)
        ctx.close()

        # ---- S. one-time survey the visit after seven solved days in a row ----
        three = {"start": [snapshot(puzzleDate="2026-10-22")] * 2, "guess": [snapshot(puzzleDate="2026-10-22", attempts=1, elapsedSeconds=40, **SOLVED)] * 2}
        store = {"brainArcadeSolvedDates": json.dumps(["2026-10-15", "2026-10-16", "2026-10-17", "2026-10-18", "2026-10-19", "2026-10-20", "2026-10-21"]), "brainArcadeReminderDone": "existing"}
        ctx, page, calls = make_context(browser, three, storage=store, auto_sheets=True)
        sv = []
        def svr(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=200, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
                return
            sv.append(json.loads(req.post_data or "{}"))
            route.fulfill(status=201, headers={"access-control-allow-origin": "*"}, body="")
        page.route("**/rest/v1/survey_responses", svr)
        play_to_solution(page)
        page.wait_for_selector("#survey-panel:not([hidden])")
        check("S1 the survey opens the visit after seven solved days in a row", page.is_visible("#survey-panel") and "Question 1 of 4" in page.inner_text("#survey-progress"))
        check("S2 Next is off until an answer is picked", page.is_disabled("#survey-next-button"))
        page.click('#survey-panel [data-step="0"] [data-value="friend"]')
        page.click("#survey-next-button")
        page.click('#survey-panel [data-step="1"] [data-value="stories"]')
        page.click('#survey-panel [data-step="1"] [data-value="friends"]')
        check("S3 question two allows several answers", page.locator('#survey-panel [data-step="1"] .pill[aria-pressed="true"]').count() == 2)
        page.click("#survey-next-button")
        page.click("#survey-skip-button")
        check("S4 skipping works and reaches the last question", "Question 4 of 4" in page.inner_text("#survey-progress") and "personal details" in page.inner_text("#survey-panel").lower())
        page.fill("#survey-suggestion", "More word puzzles")
        page.click("#survey-next-button")
        page.wait_for_selector("#sheet-root", state="hidden")
        page.wait_for_timeout(300)
        check("S5 the answers are posted once and the sheet closes", len(sv) == 1 and sv[0].get("found_via") == "friend" and sorted(sv[0].get("reasons")) == ["friends", "stories"] and sv[0].get("difficulty") is None and sv[0].get("suggestion") == "More word puzzles", str(sv))
        page.evaluate("localStorage.setItem('brainArcadeSheetsDone', '[]')")
        page.reload()
        play_to_solution(page)
        page.wait_for_timeout(1800)
        check("S6 the survey never shows again", page.is_hidden("#sheet-root") and len(sv) == 1)
        ctx.close()

        # not on the day of the third solve, and not for fewer than three
        ctx, page, calls = make_context(browser, three, storage={"brainArcadeSolvedDates": json.dumps(["2026-10-16", "2026-10-17", "2026-10-18", "2026-10-19", "2026-10-20", "2026-10-21"]), "brainArcadeReminderDone": "existing"}, auto_sheets=True)
        play_to_solution(page)
        page.wait_for_timeout(1800)
        check("S7 six days in a row, or the seventh solve itself, does not show the survey", page.is_hidden("#survey-panel") and page.evaluate("localStorage.getItem('brainArcadeSurveyDone')") is None)
        ctx.close()
        ctx, page, calls = make_context(browser, three, storage={"brainArcadeSolvedDates": json.dumps(["2026-10-10", "2026-10-11", "2026-10-12", "2026-10-14", "2026-10-15", "2026-10-16", "2026-10-17", "2026-10-18"]), "brainArcadeReminderDone": "existing"}, auto_sheets=True)
        play_to_solution(page)
        page.wait_for_timeout(1800)
        check("S7b eight solved days with a gap, but no seven in a row, show no survey", page.is_hidden("#sheet-root"))
        ctx.close()

        # closing early sends what was answered
        ctx, page, calls = make_context(browser, three, storage=store, auto_sheets=True)
        sv = []
        page.route("**/rest/v1/survey_responses", svr)
        play_to_solution(page)
        page.wait_for_selector("#survey-panel:not([hidden])")
        page.click('#survey-panel [data-step="0"] [data-value="search"]')
        page.click(".sheet-close >> visible=true")
        page.wait_for_timeout(300)
        check("S8 closing early still sends the answered part", len(sv) == 1 and sv[0].get("found_via") == "search", str(sv))
        ctx.close()

        browser.close()
finally:
    server.terminate()

failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
