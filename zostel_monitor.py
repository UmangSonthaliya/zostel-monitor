"""
Zostel availability monitor.

Opens each stay page from watches.json in headless Chromium, intercepts the
page's own rooms-availability API response (calling the API directly needs
client credentials the page supplies), and alerts when a watched room can be
booked: an ntfy push (if NTFY_TOPIC is set) and a GitHub issue that mentions
the repo owner, which GitHub emails to them.
"""
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

CONFIG_PATH = Path(__file__).with_name("watches.json")
IST = ZoneInfo("Asia/Kolkata")
PAGE_LOAD_TIMEOUT_MS = 60_000
CAPTURE_WAIT_SECONDS = 60
ATTEMPTS = 2
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

DRY_RUN = os.environ.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()


@dataclass(frozen=True)
class Watch:
    name: str
    page: str  # stay page URL, without query string
    checkin: date
    checkout: date
    rooms: tuple  # substrings of room names to watch; empty = any room

    @property
    def url(self) -> str:
        return f"{self.page}?checkin={self.checkin}&checkout={self.checkout}"

    @property
    def property_code(self) -> str:
        # ".../stay/gokarna-gkrh533" -> "gkrh533"
        return self.page.rsplit("/", 1)[-1].rsplit("-", 1)[-1].lower()

    def wants(self, room_name: str) -> bool:
        return not self.rooms or any(r.lower() in room_name.lower() for r in self.rooms)


def load_watches() -> list:
    try:
        raw = json.loads(CONFIG_PATH.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise SystemExit(f"Could not read {CONFIG_PATH.name}: {e}")
    if not isinstance(raw, list) or not raw:
        raise SystemExit(f"{CONFIG_PATH.name} must be a non-empty list of watches.")

    watches = []
    for i, entry in enumerate(raw, 1):
        where = f"{CONFIG_PATH.name} entry {i}"
        try:
            parts = urlsplit(entry["url"])
            checkin = date.fromisoformat(entry["checkin"])
            checkout = date.fromisoformat(entry["checkout"])
            rooms = tuple(str(r) for r in entry.get("rooms", []))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise SystemExit(f"{where}: missing or invalid field ({e!r}). "
                             "Needs url, checkin and checkout (YYYY-MM-DD).")
        path = parts.path.rstrip("/")
        if not parts.netloc.endswith("zostel.com") or "/stay/" not in path:
            raise SystemExit(f"{where}: url must be a zostel.com stay page, "
                             "like https://www.zostel.com/destination/<place>/stay/<property>.")
        if checkout <= checkin:
            raise SystemExit(f"{where}: checkout must be after checkin.")
        watches.append(Watch(
            name=entry.get("name") or path.rsplit("/", 1)[-1],
            page=f"https://{parts.netloc}{path}",
            checkin=checkin,
            checkout=checkout,
            rooms=rooms,
        ))
    return watches


async def fetch_rooms(browser, watch: Watch):
    """Load the stay page and return its rooms-availability JSON, or None."""
    found = asyncio.get_running_loop().create_future()

    async def on_response(response):
        if found.done() or watch.property_code not in response.url.lower():
            return
        if "application/json" not in (response.headers or {}).get("content-type", ""):
            return
        try:
            body = await response.json()
        except Exception:
            return
        dates = body.get("dates") if isinstance(body, dict) else None
        if (
            isinstance(dates, dict)
            and "rooms" in body
            and dates.get("checkin") == str(watch.checkin)
            and dates.get("checkout") == str(watch.checkout)
            and not found.done()
        ):
            found.set_result(body)

    context = await browser.new_context(user_agent=USER_AGENT,
                                        viewport={"width": 1366, "height": 900})
    try:
        page = await context.new_page()
        page.on("response", lambda r: asyncio.create_task(on_response(r)))
        # The page fires analytics/ad requests forever, so "networkidle" never
        # settles: load the DOM, then wait for the rooms response itself.
        await page.goto(watch.url, wait_until="domcontentloaded",
                        timeout=PAGE_LOAD_TIMEOUT_MS)
        return await asyncio.wait_for(found, CAPTURE_WAIT_SECONDS)
    except asyncio.TimeoutError:
        print(f"  no rooms response for these dates within {CAPTURE_WAIT_SECONDS}s")
        return None
    except PlaywrightError as e:
        print(f"  page load failed: {(str(e).splitlines() or [type(e).__name__])[0]}")
        return None
    finally:
        await context.close()


def available_rooms(watch: Watch, data: dict) -> list:
    """Print every room, and return alert lines for the watched ones that are bookable."""
    currency = (data.get("currency") or {}).get("symbol", "")
    lines = []
    for room in data.get("rooms") or []:
        name = room.get("name") or "Unknown room"
        avail = room.get("availability") or {}
        units = avail.get("units") or 0
        is_available = bool(avail.get("available")) and units > 0
        price = (room.get("price") or {}).get("final")
        price_text = f"{currency}{price:,.0f}" if isinstance(price, (int, float)) else "price unknown"
        watched = watch.wants(name)
        print(f"  - {name}: available={is_available}, units={units}, {price_text}"
              + ("" if watched else "  (not watched)"))
        if is_available and watched:
            lines.append(f"• {name} — {units} left, {price_text} for the stay")
    return lines


def send_push(watch: Watch, body: str) -> None:
    if not NTFY_TOPIC:
        return
    requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers={
            # HTTP headers must be ASCII; the body carries the full text.
            "Title": f"{watch.name} available!".encode("ascii", "ignore").decode().strip(),
            "Priority": "urgent",
            "Tags": "rotating_light,bed",
            "Click": watch.url,
        },
        timeout=15,
    ).raise_for_status()


def open_alert_issue(watch: Watch, body: str) -> None:
    """Open a GitHub issue that mentions the repo owner, so GitHub emails them.

    One issue per watch: while it is open, later runs don't open another.
    Closing it re-arms the email alert.
    """
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
    if not (token and repo and owner):
        print("  email alert skipped: not running in GitHub Actions")
        return

    api = f"https://api.github.com/repos/{repo}/issues"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    title = f"{watch.name} available: {watch.checkin} to {watch.checkout}"

    resp = requests.get(api, headers=headers, params={"state": "open", "per_page": 100}, timeout=15)
    resp.raise_for_status()
    if any(issue["title"] == title for issue in resp.json()):
        print("  email alert: issue already open for this watch, not opening another")
        return
    if DRY_RUN:
        print(f"  DRY RUN: would open issue '{title}'")
        return

    issue_body = (
        f"@{owner} {body}\n\n"
        f"Book: {watch.url}\n\n"
        "Close this issue to get emailed again the next time a room opens up."
    )
    resp = requests.post(api, headers=headers, json={"title": title, "body": issue_body}, timeout=15)
    resp.raise_for_status()
    print(f"  email alert: opened {resp.json()['html_url']}")


def notify(watch: Watch, lines: list) -> None:
    body = (f"{watch.name}, {watch.checkin:%d %b} → {watch.checkout:%d %b %Y}:\n\n"
            + "\n".join(lines))
    if DRY_RUN:
        print("  DRY RUN: would push:\n    " + body.replace("\n", "\n    "))
    else:
        try:
            send_push(watch, body)
        except Exception as e:
            print(f"  ntfy push failed: {e}")
    try:
        open_alert_issue(watch, body)
    except Exception as e:
        print(f"  email alert failed: {e}")


async def main() -> int:
    watches = load_watches()
    today = datetime.now(IST).date()
    active = []
    for w in watches:
        if w.checkin < today:
            print(f"Skipping {w.name} ({w.checkin} → {w.checkout}): check-in has passed.")
        else:
            active.append(w)
    if not active:
        print("No upcoming watches. Add one to watches.json.")
        return 0
    if DRY_RUN:
        print("DRY RUN: alerts are printed, not sent.")

    failed = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            for w in active:
                print(f"\n{w.name}: {w.checkin} → {w.checkout}")
                data = None
                for attempt in range(1, ATTEMPTS + 1):
                    data = await fetch_rooms(browser, w)
                    if data:
                        break
                    print(f"  attempt {attempt}/{ATTEMPTS}: rooms response not captured")
                if not data:
                    failed.append(w.name)
                    continue
                lines = available_rooms(w, data)
                if lines:
                    print("  AVAILABLE — sending alerts")
                    notify(w, lines)
                else:
                    print("  Nothing watched is available.")
        finally:
            await browser.close()

    if failed:
        # Fail the run so GitHub flags it, instead of a green run that checked nothing.
        print(f"\nERROR: could not read availability for: {', '.join(failed)}. "
              "Zostel may have changed the page, or the url in watches.json is wrong.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
