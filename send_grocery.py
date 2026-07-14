"""
Sends the weekly grocery list to your Telegram chat, led by the week's menu
(dish titles only) from meal_plan.json, then the grocery_list.json sections.
No external libraries needed - uses only the Python standard library.

Requires two environment variables (the same ones the dinner script uses):
  TELEGRAM_BOT_TOKEN  - the token from @BotFather
  TELEGRAM_CHAT_ID    - your chat id
"""

import json
import os
import urllib.request
import urllib.parse
import urllib.error

# 1. Load the weekly menu and the grocery list
with open("meal_plan.json", "r", encoding="utf-8") as f:
    plan = json.load(f)
with open("grocery_list.json", "r", encoding="utf-8") as f:
    groceries = json.load(f)

# 2. Build the message: the week's menu (titles only) first, then the grocery list
week_order = ["Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday", "Sunday"]

lines = ["\U0001F6D2 Grocery list for the week", ""]

lines.append("*This week's menu*")
for day in week_order:
    meal = plan.get(day)
    if meal:
        lines.append(f"{day}: {meal['dish']}")
lines.append("")

for section, items in groceries.items():
    lines.append(f"*{section}*")
    for item in items:
        lines.append(f"  \u2022 {item}")
    lines.append("")
message = "\n".join(lines).strip()

# 3. Send it to Telegram
token = os.environ["TELEGRAM_BOT_TOKEN"]
# Meal messages go to the dedicated meals chat if configured, otherwise fall
# back to the personal chat (so this keeps working before the group secret is set).
chat_id = os.environ.get("TELEGRAM_CHAT_ID_MEALS") or os.environ["TELEGRAM_CHAT_ID"]
url = f"https://api.telegram.org/bot{token}/sendMessage"
payload = urllib.parse.urlencode({
    "chat_id": chat_id,
    "text": message,
    "parse_mode": "Markdown",
}).encode()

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
