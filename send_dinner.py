"""
Sends today's dinner from meal_plan.json to your Telegram chat.
No external libraries needed — uses only the Python standard library.

Requires two environment variables:
  TELEGRAM_BOT_TOKEN  - the token from @BotFather
  TELEGRAM_CHAT_ID    - your chat id
"""

import json
import os
import datetime
import urllib.request
import urllib.parse
import urllib.error
from zoneinfo import ZoneInfo

# 1. Load the weekly menu
with open("meal_plan.json", "r", encoding="utf-8") as f:
    plan = json.load(f)

# 2. Figure out what today is (Monday, Tuesday, ...) — in Pacific time.
# The GitHub runner's clock is UTC, where the date has already rolled over to
# tomorrow by 5 PM Pacific, so a naive now() would pick the wrong day's meal.
today = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%A")
meal = plan.get(today)

if not meal:
    print(f"No meal set for {today}. Nothing to send.")
    raise SystemExit(0)

# 3. Build a nice message
lines = [f"\U0001F37D Tonight's dinner ({today}): {meal['dish']}", ""]
lines.append("You'll need:")
for item in meal["ingredients"]:
    lines.append(f"  \u2022 {item}")
if meal.get("note"):
    lines.append("")
    lines.append(f"Note: {meal['note']}")
message = "\n".join(lines)

# 4. Send it to Telegram
token = os.environ["TELEGRAM_BOT_TOKEN"]
# Meal messages go to the dedicated meals chat if configured, otherwise fall
# back to the personal chat (so this keeps working before the group secret is set).
chat_id = os.environ.get("TELEGRAM_CHAT_ID_MEALS") or os.environ["TELEGRAM_CHAT_ID"]
url = f"https://api.telegram.org/bot{token}/sendMessage"
payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode()

try:
    with urllib.request.urlopen(url, data=payload) as resp:
        print("Telegram responded:", resp.status)
        print(resp.read().decode())
except urllib.error.HTTPError as e:
    # Telegram puts the real reason (e.g. "chat not found") in the response body,
    # so surface it instead of just the bare status code.
    body = e.read().decode()
    print(f"Telegram rejected the request: HTTP {e.code}")
    print(body)
    raise SystemExit(1)
