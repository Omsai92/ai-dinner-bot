# AI Dinner Bot 🍽

A Telegram bot that runs your family's dinners on a Git repo. No server. No database. $0/month.

- **Every evening at 5 PM** it messages you tonight's dinner, the ingredients, and a prep note.
- **Every Saturday morning** it sends the week's menu plus a consolidated grocery list.
- **You text it in plain English** ("change Monday to pasta", "remind me Fridays at 6pm to water the plants") and it edits the plan for you — by committing to this repo.

The "database" is two JSON files. The "server" is GitHub Actions plus one small Vercel function. If you delete the repo, the whole system is gone. That's the design.

```
                  ┌────────────────────────────┐
   you (Telegram) │  meal_plan.json            │  GitHub Actions cron
  ──── chat ────► │  grocery_list.json         │ ──── sends ────►  your phone
   Claude parses, │  reminders.json            │  (dinner, grocery,
   bot commits    │       (this repo)          │   custom reminders)
                  └────────────────────────────┘
```

## Repo layout

```
meal_plan.json        # 7-day menu, keyed by weekday — the file you'll edit most
grocery_list.json     # weekly grocery list, grouped by store section
reminders.json        # chat-created reminders (managed by the bot)
send_dinner.py        # sends tonight's dinner        (stdlib only)
send_grocery.py       # sends menu + grocery list     (stdlib only)
send_reminder.py      # sends chat-created reminders  (stdlib only)
api/telegram.py       # the chat bot: Vercel webhook + Claude tool use
vercel.json           # Vercel Cron schedule for the dinner message
.github/workflows/    # daily.yml, grocery.yml, reminder-dispatch.yml
```

The three `send_*.py` scripts use only the Python standard library. No pip install, no lockfile, nothing to break on a runner. The only dependency in the whole project (`anthropic`) lives on the Vercel side.

---

## Part 1 — Scheduled reminders (15 minutes, GitHub only)

This gets you the daily dinner message and the Saturday grocery list. No Vercel, no API keys, no cost.

### 1. Create your Telegram bot

1. In Telegram, open **@BotFather** and send `/newbot`.
2. Follow the prompts. Copy the **bot token** (looks like `123456789:AAF...`).

### 2. Get your chat ID

1. Open **@userinfobot** in Telegram — it replies with your numeric ID.
2. Send any message to *your new bot* too (bots can't message you until you message them first).

### 3. Fork this repo

Click **Fork** (or **Use this template** if shown). A **private** fork is recommended: reminders you create by chat are committed as plain text, and you probably don't want "pick up the anniversary gift" indexed by search engines. Your tokens are safe either way — they live in GitHub Secrets, never in the code.

### 4. Add your secrets

In your fork: **Settings → Secrets and variables → Actions → New repository secret**

| Secret | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | the token from BotFather |
| `TELEGRAM_CHAT_ID` | your numeric chat ID |
| `TELEGRAM_CHAT_ID_MEALS` | *(optional)* a group chat ID, if meals should go to a family group — see below |

### 5. Set your menu and test

1. Edit `meal_plan.json` — each weekday has a `dish`, an `ingredients` array, and a `note`. Edit `grocery_list.json` to match.
2. Go to the **Actions** tab → **Dinner reminder** → **Run workflow**. You should get a Telegram message within a minute.

That's it. The crons in `.github/workflows/` take it from here.

> **Heads up about GitHub's scheduler:** scheduled workflows fire when GitHub has capacity, not at the exact minute. At quiet hours it's minutes late; at busy hours (like 5 PM Pacific) mine was regularly 1–2 hours late. Part 3 fixes this. If "roughly dinner time" is good enough, skip it.

---

## Part 2 — Chat-to-edit bot (optional, ~20 minutes)

Text the bot "change Wednesday dinner to rajma chawal" and it commits the change to your fork. Powered by Claude tool use on a free Vercel function.

### 1. Get an Anthropic API key

Create one at [console.anthropic.com](https://console.anthropic.com) → **API Keys**. Each chat message costs one small API call.

### 2. Create a GitHub Personal Access Token

GitHub → Settings → Developer settings → **Personal access tokens**. Either kind works:

- **Fine-grained** (recommended): scope it to your fork only, with **Contents: Read and write** and **Workflows: Read and write**.
- **Classic**: needs `repo` + `workflow` scopes.

`workflow` access is required because the bot rewrites `reminder-dispatch.yml` when you add or delete reminders.

### 3. Pick a webhook secret

Any random string: `openssl rand -hex 16`. Telegram will send it with every webhook call so nobody else can talk to your function.

### 4. Deploy to Vercel

1. Free account at [vercel.com](https://vercel.com) → **Import** your fork. Vercel detects the Python function via `pyproject.toml`.
2. In **Settings → Environment Variables**, add:

| Name | Value |
|---|---|
| `ANTHROPIC_API_KEY` | your Anthropic key |
| `GITHUB_TOKEN` | the PAT from step 2 |
| `GITHUB_REPO` | `yourname/your-fork` |
| `TELEGRAM_BOT_TOKEN` | your BotFather token |
| `TELEGRAM_SECRET_TOKEN` | the secret from step 3 |
| `AUTHORIZED_CHAT_ID` | your personal chat ID — **only this chat can command the bot** |
| `TELEGRAM_CHAT_ID_MEALS` | *(optional)* the meals group ID |
| `ANTHROPIC_MODEL` | *(optional)* defaults to `claude-opus-4-8`; set `claude-haiku-4-5` for the cheapest option |

3. **Deploy.** Your function lives at `https://<project>.vercel.app/api/telegram`.

### 5. Register the webhook with Telegram

Open this URL in a browser (fill in your values):

```
https://api.telegram.org/bot<BOT_TOKEN>/setWebhook?url=https://<project>.vercel.app/api/telegram&secret_token=<TELEGRAM_SECRET_TOKEN>
```

You should see `{"ok":true,"result":true,...}`. Now message your bot:

- "Change Monday dinner to paneer tikka masala"
- "Remind me every Friday at 6pm to call mom"
- "Show me the menu" · "List my reminders" · "Delete reminder abc123"

Every edit lands as a commit in your fork — `git log` is your audit trail.

---

## Part 3 — On-time dinner via Vercel Cron (optional, 5 minutes)

GitHub's scheduler is best-effort with no promised upper bound. Vercel Cron on the free Hobby plan guarantees the run lands within the hour of your schedule (in practice, mine lands within minutes). `vercel.json` already defines the cron; you just need to arm it:

1. Generate a secret: `openssl rand -hex 16`.
2. Add it in Vercel as env var `CRON_SECRET` (Production) and redeploy.
3. **Delete the `schedule:` block from `.github/workflows/daily.yml`** in your fork, or you'll get dinner twice.

Vercel calls `GET /api/telegram` with `Authorization: Bearer $CRON_SECRET`; the function reads `meal_plan.json` from your fork and sends tonight's dinner. Hobby-plan cron jobs run at most once per day each — fine for dinner. Grocery and custom reminders stay on GitHub Actions, where the morning slots run close to on time anyway.

---

## Sending to a family group

1. Add your bot to the group.
2. By default bots only see `/commands` in groups. To let it see the messages it sends confirmations for, disable privacy mode: BotFather → `/setprivacy` → **Disable**.
3. Get the group's chat ID (it's negative, like `-100123...`): add **@RawDataBot** to the group briefly, or check `https://api.telegram.org/bot<TOKEN>/getUpdates` after posting in the group.
4. Set it as `TELEGRAM_CHAT_ID_MEALS` (GitHub secret + Vercel env var). Dinner and grocery messages go to the group; everything else stays personal.

## Timezones and DST

Everything assumes **US Pacific**. Cron runs in UTC, so:

- Each workflow file carries its winter (PST) cron in a comment. Twice a year, swap them.
- Same for `vercel.json`: summer `45 23 * * *`, winter `45 0 * * *`.
- Not on Pacific time? Change `America/Los_Angeles` in `send_dinner.py` and `api/telegram.py`, and recompute the crons for your offset.

The scripts read the *weekday* in Pacific time on purpose: by dinner time, UTC has already rolled over to tomorrow, and a naive `datetime.now()` announces the wrong day's meal. Ask me how I know.

## Editing the JSON by hand

Totally fine — the bot and you share the same files. Just validate before committing; a trailing comma silently kills the next scheduled send:

```bash
python3 -c "import json; json.load(open('meal_plan.json')); print('ok')"
```

## What it costs

| Piece | Cost |
|---|---|
| GitHub Actions (private repo) | free tier is far more than enough (~1 min/day of runner time) |
| Vercel Hobby (webhook + cron) | $0 |
| Telegram Bot API | $0 |
| Claude API (only when you chat) | pennies per message; $0 if you skip Part 2 |

## Troubleshooting

- **"chat not found"** — you never messaged your bot, or the chat ID is wrong. Message the bot first, re-check the ID.
- **Dinner message shows the wrong day** — your fork changed the timezone but not the cron (or vice versa). Weekday math and cron must agree.
- **Scheduled run didn't fire after editing a workflow file** — GitHub often skips the first occurrence after a schedule change. Trigger it manually once from the Actions tab.
- **Bot replies "I only take commands from my owner"** — the message came from a chat that isn't `AUTHORIZED_CHAT_ID`. That's the allowlist doing its job.
- **Webhook silent** — call `https://api.telegram.org/bot<TOKEN>/getWebhookInfo` and look at `last_error_message`.

## License

MIT. Fork it, gut it, run your laundry schedule on it.
