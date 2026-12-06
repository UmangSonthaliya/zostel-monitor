"""
Zostel Availability Monitor — GitHub Actions edition
Intercepts the rooms-availability JSON API call directly instead of scraping text.
"""
import os
import asyncio
import requests
from playwright.async_api import async_playwright

CHECKIN = "2026-12-17"
CHECKOUT = "2026-12-19"
URL = (
    f"https://www.zostel.com/destination/gokarna/stay/"
    f"gokarna-gkrh533"
    f"?checkin={CHECKIN}&checkout={CHECKOUT}"
)
NTFY_TOPIC = os.environ["NTFY_TOPIC"]

# Only notify for rooms whose name contains one of these (case-insensitive).
# Empty list = notify for ANY available room.
# Example: ["mixed dorm"] to only watch the mixed dorm.
ROOM_FILTER = ["mixed dorm"]  # Superior + Deluxe 6 Bed Mixed Dorm


def send_push(title: str, body: str) -> None:
    requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers={
            "Title": title.encode("ascii", "ignore").decode("ascii").strip(),
            "Priority": "urgent",
            "Tags": "rotating_light,bed",
            "Click": URL,
        },
        timeout=15,
    )


def open_alert_issue(body: str) -> None:
    """Open a GitHub issue that @mentions the repo owner, so GitHub emails them.

    Opens at most one issue per stay window: while an alert issue for these
    dates is still open, later runs skip it. Close the issue to be emailed again.
    """
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
    if not (token and repo and owner):
        print("GitHub issue alert skipped: GITHUB_TOKEN/REPOSITORY not set.")
        return

    api = f"https://api.github.com/repos/{repo}/issues"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    title = f"Zostel Gokarna mixed dorm available: {CHECKIN} to {CHECKOUT}"

    resp = requests.get(api, headers=headers, params={"state": "open", "per_page": 100}, timeout=15)
    resp.raise_for_status()
    if any(issue["title"] == title for issue in resp.json()):
        print("Alert issue already open for these dates; not opening another.")
        return

    issue_body = (
        f"@{owner} {body}\n\n"
        f"Book: {URL}\n\n"
        "Close this issue to get emailed again the next time a bed opens up."
    )
    resp = requests.post(api, headers=headers, json={"title": title, "body": issue_body}, timeout=15)
    resp.raise_for_status()
    print(f"Opened alert issue: {resp.json()['html_url']}")


async def fetch_rooms():
    captured = {"data": None}

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 900},
        )
        page = await context.new_page()

        async def on_response(response):
            try:
                ct = (response.headers or {}).get("content-type", "")
                if "application/json" not in ct:
                    return
                body = await response.json()
                if (
                    isinstance(body, dict)
                    and "rooms" in body
                    and "dates" in body
                    and body.get("dates", {}).get("checkin") == CHECKIN
                    and body.get("dates", {}).get("checkout") == CHECKOUT
                ):
                    captured["data"] = body
            except Exception:
                pass

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        # The page keeps firing analytics/ad requests forever, so "networkidle"
        # never settles. Load the DOM, then poll until the rooms call lands.
        await page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        for _ in range(60):
            if captured["data"] is not None:
                break
            await page.wait_for_timeout(1000)

        await browser.close()

    return captured["data"]


async def main():
    data = await fetch_rooms()

    if not data:
        print("ERROR: Did not capture the rooms availability API response.")
        print("Either the site changed its API or the page didn't load in time.")
        return

    currency = data.get("currency", {}).get("symbol", "")
    print(f"Checking {data['dates']['checkin']} -> {data['dates']['checkout']}")

    matching_available = []
    for room in data.get("rooms", []):
        name = room.get("name", "Unknown")
        avail = room.get("availability", {}) or {}
        units = avail.get("units", 0) or 0
        is_available = bool(avail.get("available")) and units > 0
        price = (room.get("price") or {}).get("final", 0)

        print(f"  - {name}: available={is_available}, units={units}, price={currency}{price}")

        if not is_available:
            continue
        if ROOM_FILTER and not any(f.lower() in name.lower() for f in ROOM_FILTER):
            continue
        matching_available.append(
            {"name": name, "units": units, "price": price}
        )

    if matching_available:
        lines = [
            f"• {r['name']} — {r['units']} unit(s) at {currency}{r['price']}"
            for r in matching_available
        ]
        body = f"Available for {CHECKIN} → {CHECKOUT}:\n\n" + "\n".join(lines)
        print("\nAVAILABLE — sending notifications")
        try:
            send_push("🎉 Zostel Gokarna available!", body)
        except Exception as e:
            print(f"ntfy push failed: {e}")
        try:
            open_alert_issue(body)
        except Exception as e:
            print(f"GitHub issue alert failed: {e}")
    else:
        print("\nNothing matching is available. No notification sent.")


if __name__ == "__main__":
    asyncio.run(main())
