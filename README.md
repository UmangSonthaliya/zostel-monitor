# zostel-monitor

Watches Zostel stays for a sold-out room to open up, and alerts you when it does.
It runs on GitHub Actions, so nothing has to stay running on your machine.

The schedule asks for a check every 10 minutes, but GitHub throttles frequent schedules: in practice
runs land every 1–3 hours, and can pause for a while after the workflow is re-enabled. A room that
sells out again within the hour can be missed.

## Watching a stay

Edit [`watches.json`](watches.json) and push. Each entry is one stay:

```json
[
  {
    "name": "Zostel Gokarna",
    "url": "https://www.zostel.com/destination/gokarna/stay/gokarna-gkrh533",
    "checkin": "2026-12-17",
    "checkout": "2026-12-19",
    "rooms": ["mixed dorm"]
  }
]
```

| Field | What it is |
|---|---|
| `name` | Used in alerts. Optional; defaults to the property slug. |
| `url` | The property page from zostel.com. Paste it as-is; any `?checkin=…` part is ignored. |
| `checkin`, `checkout` | `YYYY-MM-DD`. |
| `rooms` | Alert only for rooms whose name contains one of these (case-insensitive). Leave it out or use `[]` for any room. |

You can list several stays. A stay whose check-in date has passed is skipped, so old entries
do no harm, but tidy them up when you add the next trip.

## Alerts

When a watched room can be booked:

- **Email.** The workflow opens a GitHub issue that @mentions you, and GitHub emails you about it.
  It opens **one issue per stay** and won't open another while that one is open, so you get one email,
  not one every 10 minutes. **Close the issue** once you've acted on it, to be emailed again next time.
  If no email arrives, turn on email for *Participating, @mentions* in your GitHub notification settings.
- **Push (optional).** If the repo secret `NTFY_TOPIC` is set, it also sends an urgent
  [ntfy](https://ntfy.sh) push **on every run** while the room is available. Remove the secret to turn it off.

## Running it by hand

Actions tab → **Zostel Monitor** → **Run workflow**. Tick **Dry run** to see what it would send
without sending anything: useful after changing `watches.json`.

To run locally (sends no email outside GitHub Actions):

```bash
pip install -r requirements.txt
playwright install chromium
DRY_RUN=1 python zostel_monitor.py
```

## When something's wrong

- **A red run** means the monitor couldn't read availability for some stay, and GitHub emails you
  about the failure. Usually the `url` is wrong, or Zostel changed its site. A green run always means
  it really checked.
- **No runs at all:** GitHub pauses scheduled workflows after 60 days without a commit to the repo.
  Pushing a change (like your next trip in `watches.json`) or **Enable workflow** on the Actions tab
  turns it back on.

## How it works

Calling Zostel's availability API directly needs client credentials that the website supplies, so
the script opens the property page in headless Chromium and reads the page's own rooms-availability
response instead of scraping the rendered text.
