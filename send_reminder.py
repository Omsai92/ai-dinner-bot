"""
Sends chat-created reminders from reminders.json to Telegram.

Triggered by the "Reminder dispatch" workflow. GitHub passes the cron expression
that fired via the SCHEDULE env var (github.event.schedule); this script finds
every reminder whose cron list contains that expression and sends it to the
right chat (personal DM or the meals group).

No external libraries needed - uses only the Python standard library.

Env vars (injected by the workflow):
  TELEGRAM_BOT_TOKEN       - the token from @BotFather
  TELEGRAM_CHAT_ID         - your personal chat id
  TELEGRAM_CHAT_ID_MEALS   - the meals group chat id (optional; falls back to personal)
  SCHEDULE                 - the cron that fired (empty on a manual run)
"""

import json
import os
import urllib.request
import urllib.parse
import urllib.error


def send(token, chat_id, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    try:
        with urllib.request.urlopen(url, data=payload) as resp:
            print("Telegram responded:", resp.status)
            print(resp.read().decode())
    except urllib.error.HTTPError as e:
        print(f"Telegram rejected the request: HTTP {e.code}")
        print(e.read().decode())
        raise SystemExit(1)


def main():
    with open("reminders.json", "r", encoding="utf-8") as f:
        reminders = json.load(f).get("reminders", [])

    schedule = os.environ.get("SCHEDULE", "").strip()
    if not schedule:
        print("No SCHEDULE provided (manual run). Nothing to send.")
        return

    matched = [r for r in reminders if schedule in r.get("crons", [])]
    if not matched:
        print(f"No reminder matches cron '{schedule}'.")
        return

    token = os.environ["TELEGRAM_BOT_TOKEN"]
    personal = os.environ["TELEGRAM_CHAT_ID"]
    meals = os.environ.get("TELEGRAM_CHAT_ID_MEALS") or personal

    for r in matched:
        chat = meals if r.get("target") == "meals" else personal
        send(token, chat, r["message"])
        print(f"Sent '{r.get('description', '')}' to {r.get('target', 'personal')}")


if __name__ == "__main__":
    main()
