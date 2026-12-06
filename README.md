# zostel-monitor

Watches Zostel stays for a sold-out room to open up, and alerts you when it does.
It runs on GitHub Actions, so nothing has to stay running on your machine.

A free [cron-job.org](https://cron-job.org) job starts the check every 10 minutes (setup below).
The workflow also has an hourly GitHub schedule as a backup, but GitHub throttles schedules on free
accounts: on its own it runs every 1–3 hours, which can miss a room that sells out again quickly.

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

## Every-10-minute trigger (cron-job.org)

cron-job.org calls GitHub's API to start the workflow. Setup takes about 5 minutes.

1. **Create a GitHub token** at [Settings → Developer settings → Fine-grained tokens](https://github.com/settings/personal-access-tokens/new):
   - Repository access: **Only select repositories** → `zostel-monitor`
   - Permissions → Repository permissions → **Actions: Read and write** (nothing else)
   - Pick an expiration, then **Generate token** and copy it.
2. **Create a cron job** at cron-job.org (free account) → *Create cronjob*:
   - URL: `https://api.github.com/repos/UmangSonthaliya/zostel-monitor/actions/workflows/zostel-monitor.yml/dispatches`
   - Execution schedule: **every 10 minutes**
   - *Advanced* tab → Request method **POST**, request body `{"ref":"main"}`, and these headers:

     | Header | Value |
     |---|---|
     | `Authorization` | `Bearer <your token>` |
     | `Accept` | `application/vnd.github+json` |
     | `Content-Type` | `application/json` |
     | `X-GitHub-Api-Version` | `2022-11-28` |

   - *Notifications*: turn on **notify on failure**, so you hear about it when the token expires.
3. **Test run** in cron-job.org should return **HTTP 204**, and a new run appears on the Actions tab.

If the token expires, generate a new one and replace the `Authorization` header value.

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
- **Runs only every hour or two:** the cron-job.org job has stopped. Check its history there; an
  HTTP 401 means the token expired or was revoked.
- **No scheduled runs:** GitHub pauses the hourly backup after 60 days without a commit to the repo
  (cron-job.org's runs keep going). Push a change, like your next trip in `watches.json`, or press
  **Enable workflow** on the Actions tab.

## How it works

Calling Zostel's availability API directly needs client credentials that the website supplies, so
the script opens the property page in headless Chromium and reads the page's own rooms-availability
response instead of scraping the rendered text.
