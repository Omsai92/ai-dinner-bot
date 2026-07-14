"""
Telegram webhook (Vercel serverless function).

You chat with your bot in natural language ("change Monday to pasta",
"remind me every Friday at 6pm to call mom"); Claude interprets the message,
and this function commits the change to your GitHub repo via the GitHub API.
The existing scheduled workflows then pick up the new menu/reminders on their
next run.

Unlike the send_*.py scripts (stdlib-only, run on GitHub Actions), this runs on
Vercel where dependencies are normal — it uses the official `anthropic` SDK.

This function can also serve the daily dinner reminder via Vercel Cron (see
vercel.json): Vercel GETs this endpoint with "Authorization: Bearer $CRON_SECRET",
and the handler reads meal_plan.json from the repo and sends tonight's dinner.
(GitHub Actions' scheduler was chronically 1-2h late at this hour, so the
dinner schedule moved here; the Actions workflow remains for manual runs.)

Required Vercel environment variables:
  ANTHROPIC_API_KEY        - Anthropic API key (for parsing messages)
  ANTHROPIC_MODEL          - optional; defaults to claude-opus-4-8
  GITHUB_TOKEN             - GitHub PAT with `repo` + `workflow` scopes (to commit)
  GITHUB_REPO              - e.g. "yourname/ai-dinner-bot"
  TELEGRAM_BOT_TOKEN       - to send replies back to you
  TELEGRAM_SECRET_TOKEN    - shared secret set when registering the webhook
  AUTHORIZED_CHAT_ID       - your personal chat id; only this chat may command the bot
  TELEGRAM_CHAT_ID_MEALS   - optional; the meals group id (for reminders targeted there)
  CRON_SECRET              - random string; Vercel sends it on cron calls, and the
                             handler only sends the dinner reminder when it matches
"""

import base64
import json
import os
import uuid
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# Python weekday(): Mon=0..Sun=6  ->  cron day-of-week: Sun=0..Sat=6
PY_TO_CRON_DOW = {0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 0}

GH_API = "https://api.github.com"
DISPATCH_PATH = ".github/workflows/reminder-dispatch.yml"


# ---------------------------------------------------------------- Telegram ---

def tg_send(token, chat_id, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    try:
        urllib.request.urlopen(url, data=payload).read()
    except urllib.error.HTTPError as e:
        print("Telegram send failed:", e.code, e.read().decode())


# ------------------------------------------------------------------ GitHub ---

def _gh_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "ai-dinner-bot",
    }


def gh_get_file(repo, path, token):
    url = f"{GH_API}/repos/{repo}/contents/{urllib.parse.quote(path)}"
    req = urllib.request.Request(url, headers=_gh_headers(token))
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode())
    text = base64.b64decode(data["content"]).decode("utf-8")
    return text, data["sha"]


def gh_put_file(repo, path, token, text, sha, message):
    url = f"{GH_API}/repos/{repo}/contents/{urllib.parse.quote(path)}"
    body = json.dumps({
        "message": message,
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "sha": sha,
    }).encode()
    req = urllib.request.Request(url, data=body, method="PUT", headers=_gh_headers(token))
    urllib.request.urlopen(req).read()


# ------------------------------------------------------------- cron helpers ---

def pacific_to_cron(weekday_name, hhmm):
    """Convert a Pacific-time weekday + HH:MM into a UTC cron expression.

    Uses the current DST offset (same seasonal caveat as the rest of the repo).
    Change the timezone here if you're not on US Pacific time.
    """
    target = WEEKDAYS.index(weekday_name)  # Mon=0..Sun=6
    hh, mm = (int(x) for x in hhmm.split(":"))
    pacific = ZoneInfo("America/Los_Angeles")
    today = datetime.now(pacific).date()
    d = today + timedelta(days=(target - today.weekday()) % 7)
    local = datetime(d.year, d.month, d.day, hh, mm, tzinfo=pacific)
    utc = local.astimezone(ZoneInfo("UTC"))
    return f"{utc.minute} {utc.hour} * * {PY_TO_CRON_DOW[utc.weekday()]}"


def render_dispatch_yaml(crons):
    lines = [
        "name: Reminder dispatch",
        "",
        "# Chat-created reminders. This file is rewritten by the Telegram bot",
        "# webhook when you add or remove reminders. Edit via the bot, not by hand.",
        "on:",
        "  workflow_dispatch:",
    ]
    if crons:
        lines.append("  schedule:")
        for c in sorted(set(crons)):
            lines.append(f'    - cron: "{c}"')
    lines += [
        "",
        "jobs:",
        "  send:",
        "    runs-on: ubuntu-latest",
        "    steps:",
        "      - uses: actions/checkout@v4",
        "      - uses: actions/setup-python@v5",
        "        with:",
        '          python-version: "3.12"',
        "      - name: Send due reminders",
        "        env:",
        "          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}",
        "          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}",
        "          TELEGRAM_CHAT_ID_MEALS: ${{ secrets.TELEGRAM_CHAT_ID_MEALS }}",
        "          SCHEDULE: ${{ github.event.schedule }}",
        "        run: python send_reminder.py",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------- Claude ------

TOOLS = [
    {
        "name": "update_menu",
        "description": "Change one day's dinner in the weekly meal plan. Call this when the user wants to set or replace what's for dinner on a given weekday.",
        "input_schema": {
            "type": "object",
            "properties": {
                "day": {"type": "string", "enum": WEEKDAYS},
                "dish": {"type": "string", "description": "The new dish/title for that day."},
                "ingredients": {"type": "array", "items": {"type": "string"}, "description": "Optional ingredient list; omit to keep the existing one."},
                "note": {"type": "string", "description": "Optional short note; omit to keep the existing one."},
            },
            "required": ["day", "dish"],
        },
    },
    {
        "name": "create_reminder",
        "description": "Create a recurring reminder. Call this when the user asks to be reminded to do something on given weekday(s) at a given time.",
        "input_schema": {
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "Short label for the reminder."},
                "message": {"type": "string", "description": "The full text to send when it fires."},
                "days": {"type": "array", "items": {"type": "string", "enum": WEEKDAYS}, "description": "Weekday(s) it should fire on."},
                "time": {"type": "string", "description": "Time of day in 24h Pacific time, HH:MM (e.g. 18:00)."},
                "target": {"type": "string", "enum": ["personal", "meals"], "description": "Send to your personal chat or the meals group. Default personal."},
            },
            "required": ["description", "message", "days", "time"],
        },
    },
    {
        "name": "delete_reminder",
        "description": "Delete a reminder by its id (get ids from list_reminders).",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    },
    {
        "name": "show_menu",
        "description": "Show the current weekly dinner menu.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_reminders",
        "description": "List all current chat-created reminders with their ids.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

SYSTEM = (
    "You are the assistant behind a Telegram bot that manages a weekly dinner "
    "menu and recurring reminders stored in a GitHub repo. Use the provided "
    "tools to carry out the user's request. Weekdays are Monday-Sunday; times "
    "are Pacific. If the user is just chatting or the request is unclear, reply "
    "briefly in text instead of calling a tool. Keep replies short."
)


# --------------------------------------------------------------- handlers ----

def apply_menu_updates(repo, token, updates):
    text, sha = gh_get_file(repo, "meal_plan.json", token)
    plan = json.loads(text)
    changed = []
    for u in updates:
        day = u["day"]
        entry = plan.get(day, {})
        entry["dish"] = u["dish"]
        if u.get("ingredients"):
            entry["ingredients"] = u["ingredients"]
        elif "ingredients" not in entry:
            entry["ingredients"] = []
        if u.get("note") is not None:
            entry["note"] = u["note"]
        elif "note" not in entry:
            entry["note"] = ""
        plan[day] = entry
        changed.append(f"{day}: {u['dish']}")
    new_text = json.dumps(plan, indent=2, ensure_ascii=False) + "\n"
    gh_put_file(repo, "meal_plan.json", token, new_text, sha,
                "Update menu via Telegram bot")
    return "✅ Menu updated —\n" + "\n".join(changed)


def apply_reminder_changes(repo, token, creates, delete_ids):
    text, sha = gh_get_file(repo, "reminders.json", token)
    data = json.loads(text)
    reminders = data.get("reminders", [])
    lines = []

    for did in delete_ids:
        before = len(reminders)
        removed = [r for r in reminders if r.get("id") == did]
        reminders = [r for r in reminders if r.get("id") != did]
        if len(reminders) < before:
            lines.append(f"🗑 Removed {removed[0].get('description', did)}")
        else:
            lines.append(f"⚠️ No reminder with id {did}")

    for c in creates:
        rid = uuid.uuid4().hex[:8]
        crons = [pacific_to_cron(day, c["time"]) for day in c["days"]]
        reminders.append({
            "id": rid,
            "description": c["description"],
            "message": c["message"],
            "target": c.get("target", "personal"),
            "days": c["days"],
            "time": c["time"],
            "crons": crons,
        })
        lines.append(
            f"✅ Reminder set [{rid}]: {c['description']} — "
            f"{', '.join(c['days'])} at {c['time']} Pacific → {c.get('target', 'personal')}"
        )

    data["reminders"] = reminders
    new_text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    gh_put_file(repo, "reminders.json", token, new_text, sha,
                "Update reminders via Telegram bot")

    # Rebuild the dispatch workflow's schedule from the union of all crons.
    all_crons = [c for r in reminders for c in r.get("crons", [])]
    d_text, d_sha = gh_get_file(repo, DISPATCH_PATH, token)
    gh_put_file(repo, DISPATCH_PATH, token, render_dispatch_yaml(all_crons), d_sha,
                "Sync reminder schedule via Telegram bot")
    return "\n".join(lines)


def show_menu(repo, token):
    text, _ = gh_get_file(repo, "meal_plan.json", token)
    plan = json.loads(text)
    out = ["🍽 This week's menu"]
    for day in WEEKDAYS:
        if day in plan:
            out.append(f"{day}: {plan[day].get('dish', '')}")
    return "\n".join(out)


def list_reminders(repo, token):
    text, _ = gh_get_file(repo, "reminders.json", token)
    reminders = json.loads(text).get("reminders", [])
    if not reminders:
        return "You have no chat-created reminders yet."
    out = ["⏰ Your reminders"]
    for r in reminders:
        out.append(
            f"[{r['id']}] {r.get('description', '')} — "
            f"{', '.join(r.get('days', []))} at {r.get('time', '')} → {r.get('target', 'personal')}"
        )
    return "\n".join(out)


def handle_message(text, repo, gh_token, model):
    import anthropic  # imported lazily so helper tests don't need the package
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    resp = client.messages.create(
        model=model,
        max_tokens=2048,
        system=SYSTEM,
        tools=TOOLS,
        messages=[{"role": "user", "content": text}],
    )

    menu_updates, reminder_creates, delete_ids = [], [], []
    text_reply, want_menu, want_list = [], False, False
    for block in resp.content:
        if block.type == "text" and block.text.strip():
            text_reply.append(block.text.strip())
        elif block.type == "tool_use":
            if block.name == "update_menu":
                menu_updates.append(block.input)
            elif block.name == "create_reminder":
                reminder_creates.append(block.input)
            elif block.name == "delete_reminder":
                delete_ids.append(block.input["id"])
            elif block.name == "show_menu":
                want_menu = True
            elif block.name == "list_reminders":
                want_list = True

    parts = []
    if menu_updates:
        parts.append(apply_menu_updates(repo, gh_token, menu_updates))
    if reminder_creates or delete_ids:
        parts.append(apply_reminder_changes(repo, gh_token, reminder_creates, delete_ids))
    if want_menu:
        parts.append(show_menu(repo, gh_token))
    if want_list:
        parts.append(list_reminders(repo, gh_token))
    if text_reply and not parts:
        parts.extend(text_reply)
    return "\n\n".join(parts) if parts else "Sorry, I didn't catch that. Try: 'change Monday dinner to pasta'."


# ----------------------------------------------------------- dinner cron -----

def send_dinner():
    """Send tonight's dinner from meal_plan.json (same format as send_dinner.py)."""
    repo = os.environ["GITHUB_REPO"]
    gh_token = os.environ["GITHUB_TOKEN"]
    text, _ = gh_get_file(repo, "meal_plan.json", gh_token)
    plan = json.loads(text)

    # Weekday in Pacific time — Vercel functions run in UTC, where the date has
    # already rolled over to tomorrow by 5 PM Pacific.
    today = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%A")
    meal = plan.get(today)
    if not meal:
        return f"No meal set for {today}. Nothing to send."

    lines = [f"\U0001F37D Tonight's dinner ({today}): {meal['dish']}", "", "You'll need:"]
    for item in meal.get("ingredients", []):
        lines.append(f"  • {item}")
    if meal.get("note"):
        lines += ["", f"Note: {meal['note']}"]

    chat_id = os.environ.get("TELEGRAM_CHAT_ID_MEALS") or os.environ["AUTHORIZED_CHAT_ID"]
    tg_send(os.environ["TELEGRAM_BOT_TOKEN"], chat_id, "\n".join(lines))
    return f"Sent {today}'s dinner."


# --------------------------------------------------------------- Vercel -------

class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        # Always ack Telegram with 200 so it doesn't retry; report errors in-chat.
        self.send_response(200)
        self.end_headers()

        secret = os.environ.get("TELEGRAM_SECRET_TOKEN")
        if secret and self.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
            return  # silently drop unauthenticated calls

        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            update = json.loads(self.rfile.read(length).decode())
        except Exception:
            return

        msg = update.get("message") or update.get("edited_message")
        if not msg or "text" not in msg:
            return

        chat_id = msg["chat"]["id"]
        bot_token = os.environ["TELEGRAM_BOT_TOKEN"]

        if str(chat_id) != str(os.environ.get("AUTHORIZED_CHAT_ID")):
            tg_send(bot_token, chat_id, "Sorry, I only take commands from my owner.")
            return

        try:
            reply = handle_message(
                msg["text"],
                os.environ["GITHUB_REPO"],
                os.environ["GITHUB_TOKEN"],
                os.environ.get("ANTHROPIC_MODEL", "claude-opus-4-8"),
            )
        except Exception as e:  # surface the reason instead of failing silently
            reply = f"Something went wrong: {e}"

        tg_send(bot_token, chat_id, reply)

    def do_GET(self):
        # Vercel Cron calls this endpoint with Authorization: Bearer $CRON_SECRET.
        cron_secret = os.environ.get("CRON_SECRET")
        if cron_secret and self.headers.get("Authorization") == f"Bearer {cron_secret}":
            try:
                result = send_dinner()
            except Exception as e:
                result = f"Dinner cron failed: {e}"
            print(result)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(result.encode())
            return

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ai-dinner-bot telegram webhook is running")
