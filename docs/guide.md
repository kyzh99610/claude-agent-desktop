[← Back to the front page](../README.md) · **English** | [中文](guide.zh-CN.md)

# Farsail: user guide

Everything the app does, in detail. Button names are in English with the Chinese label next to some of them.

**Contents:** [Install](#install-about-5-minutes) · [Daily use](#daily-use) · [When something interrupts it](#when-something-interrupts-it) · [Saving money](#how-this-setup-saves-money) · [Claude-specific details](#details-specific-to-claude-models-and-the-api) · [Security design](#security-design) · [FAQ](#faq) · [Folder layout](#folder-layout) · [Third-party components](#third-party-components)

> **Languages** (2026-12-12): 简体中文, 繁體中文, English, 日本語, 한국어, Español, Français, Deutsch, Русский and Português (Brasil). By default the app follows the Windows display language (Traditional Chinese for Taiwan, Hong Kong and Macau; English for languages it doesn't have). You can also pick one in Settings → Appearance → Language. The agent answers in the language you pick. Languages other than Chinese and English are AI-translated; if something reads oddly, please open an issue or fix it directly: every entry is one plain sentence (`app/gui/i18n/<code>.js` for the window, `app/i18n/<code>.json` for messages), and `tests/i18n_tidy.py` lists anything missing. The agent's built-in instructions stay in Chinese (the model reads them fine), and the Chinese README ([README.zh-CN.md](guide.zh-CN.md)) keeps the full measurement notes. Chinese labels are given in brackets below, for example Settings (设置).

---

## Install (about 5 minutes)

**You need:**
- Windows 10 or 11
- Python 3.12, 3.13 or 3.14 (3.14 recommended). The big default button on python.org now gives 3.15, which the pinned packages do not support yet (3.11 and older are not supported either). Two ways to get 3.14:
  - Open <https://www.python.org/downloads/windows/> and click "Download Windows installer (64-bit)" under Python 3.14. If the installer offers "Add python.exe to PATH", tick it (the new install manager has no such option).
  - If you already have the new Python install manager: open a terminal and run `py install 3.14`.
  - No need to uninstall 3.15: setup.bat prefers 3.14, then 3.13, then 3.12, and tells you how to install one if none is found.
- Recommended: Git for Windows (<https://git-scm.com/download/win>). Automatic snapshots and one-click undo need it.
- Optional: Node.js LTS (<https://nodejs.org>). Needed for the Word / PowerPoint generators, Office-to-PDF conversion and the browser tool.

**Steps:**
1. Download this project and unzip it into an ordinary folder (for example `C:\Farsail`). Do not put it inside a OneDrive-synced folder (Windows 11 syncs the Desktop by default): the key in `.env` and your chats would be uploaded, and OneDrive file locks often break the install.
2. Double-click `setup.bat`. It installs:
   - the app's own Python environment
   - libraries the agent uses in its scripts: Excel, Word, PowerPoint, PDF, charts, HTML parsing
   - Word / PowerPoint generators and `dsoffice`, which converts Office files to PDF or images and recalculates Excel formulas without LibreOffice
   - code-checking tools: ruff (lint, format) and pytest for Python; typescript, eslint and prettier for JavaScript
   - command-line tools: pandoc (document conversion; the Word skill needs it to read .docx) and ripgrep (`rg`, fast file search). Downloads are checked against the official checksums and skipped if they don't match
   - the browser tool (Playwright) and the headless Chromium it uses inside the security sandbox (about 290 MB)
   - Anthropic's official skills: Word, Excel, PowerPoint, PDF, web design, document co-authoring, poster design, themes, and making new skills
   - markitdown: turns Word / PowerPoint / Excel / PDF into plain text, so reading documents costs fewer tokens
3. Create an API key at <https://platform.claude.com/keys/api-keys>:
   - Pick the right organization at the top left: the one your credits belong to.
   - Click **Create key**. Set **Scope** to **Default** (the default workspace), **not Organization**. **Expires**: "Never" is easiest; if you choose 30 days, the app reminds you before it expires.
   - Copy the key right away. You can't see it again after closing the dialog.
4. Double-click **Farsail** on the desktop (setup creates this shortcut, named 远航 when the app is in Chinese; otherwise double-click `gui.bat`). The settings window opens the first time. Paste the key and click "Verify and save" (验证并保存). Verification is free.

To check that everything works, double-click `cli/check.bat`. The first 6 checks are free (check 6 looks at the extra tools); check 7 sends one real request for about 1 cent.

**Updating (automatic from v1.2.0)**: once a day the app checks GitHub for a new version. If there is one, it's downloaded in the background and installed the next time you open the app (about 10–20 seconds; the window opens by itself). When "New version … is ready" shows at the bottom left, you can also click "Update now" (现在更新) to install it right away. To turn automatic updates off, go to Settings → More settings → Updates, and click "Check now" (现在检查) when you want. v1.1.0 and earlier don't have this yet, so update those once by hand: close the app, copy the new files over the old ones, then double-click `setup.bat`. Copies downloaded with git don't update themselves; use `git pull`.

---

## Daily use

### Desktop app: double-click `gui.bat`

| Where | What it does |
|---|---|
| Left side | New chat (Ctrl+N); search and manage chat history (rename, delete; "Tidy" (整理) next to the search box selects several chats to archive or delete for good, "Older than 7 days" (选 7 天前的) selects old ones, archived chats are at the bottom under "Archived" (已归档)); this month's credit usage; API key expiry reminder; dark mode switch |
| Top right | Switch model: Opus is the smartest, Sonnet balanced, Haiku the cheapest. Click "Context" (上下文) to change the context size (100K–1M), open the context breakdown, compact now, hand off to a new chat, or toggle idle compaction |
| Input box | Enter sends. Drag files in or paste screenshots (thumbnails are shown). Type `/` for shortcuts (summarize, translate, polish… editable). **✨ Optimize** (优化) has Haiku rewrite your request more clearly (about 0.005 cents; you see it first and can revert). "Thinking: medium" (思考：中) changes the effort level. You can keep sending while the agent works: messages queue and go out when it's done. "Commands: smart" (命令：智能判断) below the box switches between the two approval modes (smart / allow all), effective immediately |
| In the chat | Tool calls and thinking fold into "Work · N steps" (工作过程 · N 步); click to see details. Before it acts, the agent often writes a sentence about what it found and what comes next; that is shown as text and stays visible when the steps are folded. In smart mode, risky actions show an approval card (allow / switch to allow-all / refuse with a reason). When it asks you something it offers option buttons. File paths in answers open with one click |
| End of each turn | Cost (hover for a per-model split), cache hit rate and time; the list of changed files (view the diff, open the file); one-click undo of this turn's file changes, or regenerate; a "Retry" (重试) button on errors |
| Top right "…" | Export to Markdown, rename, pin, delete the current chat |
| Files (文件) | Files the agent produced and files you uploaded; click to open |
| Usage (用量) | The usage dashboard, see below |
| Requests (明细) | Every model request in detail (like OpenRouter's Activity page); click a row for details |
| Workspace folder | Top left shows which folder the agent works in. Click it to switch to your own folder (Windows folder picker; recent folders are remembered). Each folder has its own chat history; "My preferences" and skills work everywhere. Switching restarts the app in about 2 seconds. The app's own folder, whole drives, your whole user folder and system folders can't be chosen. Very large folders (over 5000 files or 500 MB) get no automatic snapshots; the app tells you |
| Settings (设置) | Workspace folder, API key, default model, effort, approval mode, spending caps (per chat, per day, per month), external tools (MCP) switch, "My preferences", shortcuts, appearance (dark mode, font size, language). **More settings** (更多设置, collapsed by default): which models the checker and deep checker use, helper models, the fallback model, how long the prompt cache is kept, idle compaction, batch model and effort, monthly credit and the day it arrives, the security sandbox. No need to edit `.env` |

- **Plan checklist**: on long tasks the agent lists its steps; above the input box you see "Plan 2/5 · now: …" and steps get ticked off. Collapsed by default.
- **Live cost**: while it works, the top shows "Working · 1:23 · ~$0.04"; the window title shows it too, so you can see it from other apps.
- **Finished files**: at the end of each turn, new files in `output` are listed with "Open" and "Show in folder".
- **Ask with a screenshot**: click the camera under the input box and select an area of the screen; the screenshot is added to your message.
- **Model-switch warning**: switching models mid-chat first tells you the cache will be rebuilt and roughly how much more the next turn costs; you can start a new chat instead.
- **Drafts are saved**: unsent text is kept locally and survives a reload or an update.
- **Esc stops**: press Esc to stop the agent (closes an open dialog or menu first). Once a run is over a minute old, press it twice, so a stray key can't end hours of work.
- **Read other chats while it works**: click any chat in the sidebar to open it read-only; the running task is not affected.
- **Reopened chats keep their results**: your goal, each turn's cost, duration, finished files and Undo (last turn only) are still there after a restart.
- **Mid-task notes**: when it drifts or you want to add a requirement, no need to stop and start over. Type and press Ctrl + Enter, or click "Tell it now" on a queued message: it reads the note as soon as the current step is done. If it is already writing the final answer, the note goes out as the next message. Notes are marked in the chat, and /goal acceptance takes them into account. Plain Enter still queues; queued messages can be put back in the input box with "Edit".
- **A spending cap for one task**: click "Spending cap" below the message box. It covers only the next task (or the current one, if you click while it works). The agent is told how much it has, wraps up when little is left, and stops at the cap. "Continue with another $5" gives it the same amount again
- **A command that hangs**: after 5 minutes without any activity a bar offers "Stop this step" and "Keep waiting"; after 10 minutes the step stops by itself and the agent carries on. Commands that wait on purpose (`Start-Sleep`, `--watch`) are left alone
- **Up arrow recalls what you sent**: in an empty input box, ↑ brings back the previous message, ↓ goes forward again (stored on this PC only).
- **Search in Settings**: type at the top of the Settings window ("cache", "limit"…) to keep only the matching settings, including those under More settings; the tabs next to it jump to a group.
- **Always the latest model**: the default model, helpers and checkers can be set to "Latest Opus", "Latest Sonnet" or "Latest Haiku", which switch by themselves when Farsail adds support for a newer version (at that version's price). To stay on one version, pick it by number. The button under Settings → Default model changes everything at once. In `.env`, write `opus`, `sonnet` or `haiku`, or a full model name to pin it.
- **Cost of this chat**: "Spent $x" (已花) in the top bar is the total for this chat so far, also for reopened chats.
- Hover over buttons, numbers or small `?` icons for an explanation.
- When the window is in the background, a system notification appears when a task finishes or needs you.
- Closing the window while the agent works asks first. With nothing running, the background service exits by itself. **If it is still working or goals are queued, it finishes them first** (up to 12 hours) and keeps the PC from sleeping meanwhile (the screen can still turn off). Double-click the shortcut again to see progress.
- After a queue of goals is done, the last chat gets a summary: each goal done / stuck / stopped and what it cost.
- When you start typing, the app starts the agent in advance (free), so the first answer comes faster.

### /goal and slash commands

Type `/` in the input box for the command menu (like Claude Code), or type a command directly:

| Command | What it does |
|---|---|
| `/goal <goal>` | **Goal mode**: the agent keeps working until the goal is really done. See the details below the table |
| `/review` | **Check the deliverable**: sends a checker (another model, fresh context) to verify every claim of the report or document just written against the original code and sources. Wrong claims are fixed, uncertain ones marked doubtful, and a count is written at the top. Use it when automatic checking is off or for reports written in a normal chat. **`/review 深度`** (deep) uses the deep checker instead (Sonnet by default, high effort, follows every claim into all related code and recomputes every number) |
| `/audit <what to review>` (or `/审代码`) | **Split code review**: runs like `/goal` until accepted, but the main model first maps the code, splits it into 3–5 angles (at least one follows flows across files), sends several reviewers in parallel (Sonnet, high effort by default; Opus in More settings) who write small scripts to actually try things, then one more reviewer whose only job is to disprove every "checked, no problem" claim. Finally the main model opens every cited line itself, merges and de-duplicates. Own budget, "/audit budget", default $15 (Settings → spending caps), because one run costs about $10–11 |
| `/plan <task>` | **Plan first**: the agent only reads, changes nothing, and hands you a plan (steps, files it will touch, risks, how to verify). It starts only after you click "Approve and start" (批准并开始), then switches to goal mode; you can also send change requests or cancel |
| `/new` `/compact` `/handoff` | New chat / compact the context / hand off and start a new chat |
| `/model opus\|sonnet\|haiku` | Switch model |
| `/effort 低\|中\|高\|很高\|最高` | Effort: low / medium / high / very high / max |
| `/retry` `/undo` `/stop` | Regenerate / undo the last turn's file changes / stop |
| `/export` `/cost` `/files` `/settings` `/shortcuts` `/help` | Export / usage dashboard / files / settings / manage shortcuts / all commands |

Example: `/goal Merge the three sales sheets in uploads into one Excel file, summarize by month, add a bar chart, save it to output`

**How goal mode works**

- Every time the agent wants to stop, the cheapest model, Haiku, acts as the **judge** (about 0.05 cents each time). It only accepts evidence; "I'm done" without proof doesn't count. If something is missing, the agent is told what and continues. The goal card shows the judge's one-line note to you (for example "No report file yet, asking it to check"); the detailed reasons go only to the model.
- It stops after at most 10 continuations; at the goal budget (default $10, set in Settings: no new continuation at 90%, immediate stop at 100%); or after 3 stalls in a row on the same thing. Click "Continue goal" (继续目标) for another round of budget and continuations. If it needs information only you have, it asks and continues after your answer. The goal bar at the top shows progress and spend.
- **You can send /goal while it is busy**: goals queue up, and each one runs in a fresh chat (no leftover context, cheaper). At the daily cap nothing new starts: the queue is kept and goes on after midnight. At the monthly cap the rest is dropped and listed by name. So you can queue several before bed and read the results in the morning. To save money, let /goal use Sonnet in Settings: it switches at the start and switches back afterwards.
- **Automatic check after acceptance** (on by default): the main model sends checkers who get only the deliverable's path, not the reasoning behind it, and verify each claim against code, data and web pages. Every flagged item the main model first opens itself (checkers are wrong sometimes too), then fixes: wrong claims corrected or removed, half-right ones made precise, uncertain ones marked doubtful, with counts at the top.
  - **Default is the deep check** (one deep checker, Sonnet). Standard check = three parallel Haiku checkers (about $0.3 per report). In paired runs on 4 features (2026-11-20), after a deep check 12% of items still needed fixing (9 of 78) versus 30% after a standard check (21 of 69); deep was better in every pair. Sonnet and Opus as deep checker were about equal (15% vs 16%) and Sonnet costs less than half, so Sonnet is the default (a full check is about $0.7–1.3; Opus about $1.6–2.2).
  - If there isn't enough budget for a deep check (Sonnet needs $1.5 left, Opus $2.5), it falls back to the standard check; with less than that ($0.5 with Haiku checkers) it skips checking.
  - **Large code changes** (a new feature, new files, or three or more files changed) get a checker review of the change itself. Measured: on a big UI feature it still missed two serious bugs before this step existed; with the step, the deep checker found 12 issues and 7 were fixed (about a third of that goal's cost), and an independent review afterwards still found 2 medium issues. So checking helps a lot but is not a guarantee.
  - Tasks without factual claims (a table, a one-line code fix) skip checking by themselves.
  - Checking reduces errors; it does not make a report error-free. In one recheck, 43 of 119 already-checked items still needed partial correction. Check important conclusions yourself.
  - Checking cost counts toward the goal budget. A "Stop checking" button only stops the check. If checking was cut short, the goal still counts as done and the card offers "Finish the check" (补上核对) or, if the checkers already finished, "Continue fixing" (接着改), which doesn't pay for the checkers again.
- **Cost estimate before starting**: based on what this model's recent goals usually cost (median, needs at least 3), it asks "start anyway?" when today's or this month's remaining credit is lower. Queued goals nobody is watching wait until after midnight instead of stopping halfway. A goal stopped by a cap is labelled so and lists the files it already wrote.

**Why /audit splits the work**: on 2026-11-30 / 12-01 the assistant reviewed an old version of its own code alone and fully found only 6 of 21 known problems, though none of its 31 reported items was wrong: precise, but it misses things, mostly hidden in "checked, no problem" sections or in chains across files. In a scored test on 2026-12-03 (same two answer keys), /audit fully found 5 of 10 security problems (3 partly; one reviewer alone: 3 + 1) and 6 of 11 money problems (1 partly; alone: 5 + 1). None of its 50 items was false. It costs about $10 and half an hour per review, three times the money and twice the time of a single reviewer, and both missed 6, so don't rely on it alone for important code.

### Usage dashboard

- **A plain sentence at the top**: what this billing cycle cost, what's left, whether it lasts until the next credit arrives at the current pace (if not: about when it runs out and how to save), and which model the money goes to
- **This billing cycle**: spent, remaining, days until new credit, projected spend
- **Daily spend**: a bar chart coloured by model
- **By model**: calls, input / output / cache-read / cache-write tokens, hit rate, cost, share, real average price per million tokens
- **Prices**: each model's official price, how many tokens $1 buys, and "what the same usage would cost on this model"
- **Call log**: every call, one row per model
- **Saving tips** based on your usage
- **Per-turn request details** ("Request details" (请求明细) at the end of each turn): how many requests the turn made, main model or helper, which model, input / cache read / cache write / output, hit rate, time to first token, tokens per second, cost; where the money went and how much the cache saved. Cache writes are priced by their real tier (1-hour = 2× input price, 5-minute = 1.25×)

Numbers are estimated locally from official prices and only cover this app. Your [Console bill](https://platform.claude.com/spending/cost) is what counts. If they differ, click "Calibrate from the web balance" (按网页余额校准) in the dashboard and enter the remaining balance shown on the web; from then on the display and the caps use the real figure. The spend at the bottom left refreshes with the ledger (the command-line version and batch jobs count too).

> The Console home page's "spent this month / balance" is nearly real-time; the Cost page says "Data as of …" and lags an hour or two. Calibrate with the balance.

### Requests (明细, bottom left; modelled on OpenRouter's Activity page)

One row per model request, from all chats, main model and helpers alike. The data comes from the transcripts the Claude program saves (read-only):

- **Filters**: today / 7 days / 30 days / this billing cycle / all; by model, main chat or helper, which chat; errors and retries only
- **Totals**: request count, cost and cache savings, hit rate, average and largest context, median and 90th-percentile time, tokens per second
- **Where the money went**: cache read, cache write (1-hour and 5-minute separately), new input, output (incl. thinking), web search
- **For a single chat**: a bar chart of cost per request. Bars slowly growing = the chat gets longer and each request re-reads more; one sudden tall bar = the cache expired or the model changed and everything was rewritten
- **Click a row**: time, chat (opens directly), model and effort, why it stopped, first output and total time, each token type × unit price = cost, request ID (for support)
- **Compactions are listed too**: one row each (automatic / manual or idle, tokens before and after, duration). The Claude program doesn't write the summary request into the transcript, so it can't be itemized; the total at the top reads "itemized + about $x not itemized", estimated from the program's own cumulative cost per chat (matched the ledger in tests)

Goal judging, auto titles and prompt optimizing are direct calls outside the transcripts; they appear under Usage, not here.

### Context size and compaction

Click "Context 45K / 400K" (上下文) at the top right to switch (like Cursor):

| Size | Good for | Re-reading cost per request when full (Opus) |
|---|---|---|
| 100K compact | Cheapest, compacts often | about $0.02 |
| 200K standard | Everyday, a bit cheaper | about $0.04 |
| 400K large (default) | Same as Claude Code's current default; long tasks, big files | about $0.08 |
| 1M max | Whole codebases, whole books | about $0.20 |

Opus / Sonnet / Fable cost the same up to 1M tokens (official price page); Haiku charges 5× for a whole request over 100K tokens, and the menu says so. Near the limit the Claude program compacts automatically (like Codex's auto compact). It keeps about 33K for writing the summary, so compaction happens at the limit minus 33K (measured 2026-12-10: 367K at 400K, 167K at 200K, 67K at 100K); hover over "Context" to see the number. You can also compact manually at any time.

**Earlier messages stay visible after compaction** (2026-12-10): reopened compacted chats show everything from the start (before, only the part after the compaction was left). A dashed divider marks each compaction with automatic / manual / idle and the token counts before and after. "Summary written at compaction" (压缩时写的总结) opens what the model still remembers (before, this summary showed up as a long English message from you). An automatic compaction during a chat adds the same divider, and the summary is filled in at the end of the turn.

**Automatic compaction follows the same summary instructions** (2026-12-10): before, only manual compaction used the "goal / preferences / decisions / files / progress" structure; automatic compaction used the Claude program's default summary. Now the program's PreCompact hook supplies the same instructions (measured: the automatic summary used these sections and marked outdated conclusions "void" and unverified ones "unverified").

**Context breakdown** (上下文明细, 2026-12-10, like Claude Code's `/context`): "Context" → "Context breakdown" shows a bar scaled to the limit: how much is conversation, system prompt and tools, skills and preferences, and where automatic compaction will happen. Below: what the conversation consists of (tool results, agent answers, your messages, attachments), the tools taking the most space, the fixed part sent every time, and one suggestion (for example what to do when tool results are too big). The numbers come from the Claude program itself; it costs nothing.

**Idle compaction** (on by default): when a chat has been idle for almost an hour and the cache is about to expire, it compacts while the cache is still warm (re-reading at about 5% of the price). When you come back, the whole chat doesn't have to be written into the cache again at 2×. Works only while the window is open; chats under 50K tokens aren't compacted (rewriting them is cheap, compacting would cost more). Afterwards it tells you what it cost and roughly what you save. The Claude program's own idle compaction exists only in the terminal, VS Code and the Claude desktop app, not through the SDK, so this app has its own with the same rules (1-hour cache, about an hour away, compact before the cache expires).

**Keeping the cache longer than 1 hour** (off by default): the official maximum is 1 hour, but every read restarts the clock. Set Settings → More settings → "Prompt cache retention" to about 2 / 4 / 8 hours and Farsail re-reads the last request 57 minutes after it was sent (`max_tokens: 0`, no reply is generated), so the cache lasts another hour. Each renewal costs only a cache read, about $0.02 for a 100K-token chat; coming back after it expired means rewriting at 2×, about $0.80. Measured: a 5-minute cache renewed at minute 4 was still fully readable at minute 8, while one left alone had to be rewritten; renewing 21K tokens in this app cost $0.0043 with nothing rewritten. It never renews after the cache expired (PC asleep), after a model or effort change, after compaction, or at a spending cap. Only the open chat is renewed, with the app running and the security sandbox on. The cost shows as its own line, "Cache renewal", in the usage panel. Whether it pays off depends on your habits: it helps if you often return to the same chat after an hour or two; if you never come back, the renewals are wasted, so the default stays at 1 hour. The "Context" tooltip at the top right shows until when the cache lasts.

**Why "long chats are expensive" and "a high hit rate saves money" are both true**: every request resends the whole chat. The cache charges about 5% for the repeated part, but 5% of the whole length. A 150K-token chat costs about $0.03 per request just for re-reading (Opus); a 20K one costs $0.004. So: keep working on the same thing in the same chat; for something new, start a new chat.

### When something interrupts it

| What happened | What the app does |
|---|---|
| The network drops, or Anthropic's servers are overloaded | The Claude program retries 10 times. If that fails, the task pauses and a bar at the top counts down to the next try: 1 minute at first, up to 30 minutes when nothing gets through. A free request checks the connection first, so waiting costs nothing. "Try now" skips the wait and "No thanks" ends it. The goal budget and the daily cap still apply. It gives up after 10 tries in a row without progress, or 12 hours, and then waits for you |
| Your daily cap is reached | The task pauses, the queue is kept, and both go on after midnight. To go on now, click "Raise the cap" (调高上限) in the bar: it continues within seconds of saving a higher cap |
| A spend limit you set in the Console is reached | The bar shows when it resets and links to the page where you can raise it. If that is within a day, the task goes on by itself; otherwise it waits for you |
| The PC freezes, loses power, or the app is killed | While it works, the app saves every 10 seconds what it is doing, what it has spent and what is queued. The next time you open it, a bar offers "Continue" (接着做). It never starts by itself, so nothing is spent before you say so. The agent is told that the last steps may be half done and checks the files first |
| You switch to another chat while it is waiting | It stops counting down and waits for you to click "Continue" |
| You send a message in that chat | Your message goes first. A paused goal shows as stopped, and you can continue it |
| A power cut damaged the snapshots | They are repaired the next time the app opens or saves. At worst the last save is lost; your own files aren't touched |
| The app window says it isn't running | Double-click the desktop icon. The window you still have open reconnects by itself |

Turn automatic continuing off in Settings → More settings → "Outages, crashes and limits" (断网、死机、到了上限). A wrong key, no credit or the monthly cap doesn't count as an outage: those stop right away and say why.

### Disk space and problem reports

Settings → More settings shows how much space the snapshots take. In a project with large videos this can be gigabytes, because every change to a file stores another copy. You can set a size limit ("Skip snapshots of files larger than") and clean up old snapshots, which starts over from how things are now. "Copy diagnostic info" (复制诊断信息) collects the version, settings and recent log lines for a bug report.

### Other entry points

| File | What it does |
|---|---|
| `cli/chat.bat` / `cli/resume.bat` | Command-line chat (same settings as the app) / continue the last chat. Ctrl+C in the command-line version exits the whole program (it can't stop just one turn); double-click `resume.bat` to continue |
| `cli/batch.bat` | Batch processing at half price. The first run creates the `batch` folder and opens it: put files into `batch/input/`, write the instructions in `batch/prompt.txt`, then run it again. Results go to `batch/output/`. Failed files get a reason in the results |
| `cli/check.bat` | Check the environment |
| `dev/test.bat` | Self-test: hundreds of checks (security rules, spending caps, snapshots and undo, error messages, the app backend…). It doesn't contact Anthropic, costs nothing, and leaves nothing in your chat history or logs. Run it after changing code or updating |
| `setup.bat` | Install or repair (safe to rerun) |

---

## How this setup saves money

| Design | Effect |
|---|---|
| Division of labour: the main agent (Opus 5.6 by default) thinks and checks; reading lots of files goes to Haiku 5.5; research and execution to Sonnet 5.6 | Haiku is 40× cheaper than Opus |
| Helpers return short conclusions (150–300 characters), not their whole process | The main chat's context doesn't balloon |
| Context 400K by default (auto-compacts at about 367K; switch 100K–1M at the top right, with a breakdown); a reminder above 120K to start a new chat for a new topic; one-click manual compaction with a "goal / preferences / decisions / files / progress" summary (automatic compaction too) | Requests in long chats don't keep getting more expensive |
| Idle compaction: compact before the cache expires when a chat sits for almost an hour (tested; reports cost and savings) | Coming back later doesn't rewrite the whole chat into the cache at 2× |
| Stable system prompt and tool list; cache hit rate shown every turn | Repeated content is billed at about 5% |
| Claude Code's built-in coding skills, git commit instructions and auto memory are turned off | Measured: about 3,800 fewer tokens per request (−19%) |
| Only one shell tool (Bash): the PowerShell tool's description is 3,000 tokens, three times Bash's, and it was used less; PowerShell is called from Bash when needed | Measured: another ~3,100 fewer tokens per request (16,360 → 13,256, −19%); Chinese file names, Excel, PDF conversion and the Word skill still work |
| Prompt cache kept for 1 hour (default is 5 minutes) | You can read and think before replying and the cache is still there; new chats within the hour reuse it too |
| But queued goals that have another goal behind them keep the cache only 5 minutes | The next goal starts in a new chat anyway, so the cache wouldn't be reused; writes cost 1.25× instead of 2× (measured: $0.4–0.6 saved per automatic review). The last goal and your own messages keep 1 hour |
| One-off requests such as helpers and compaction summaries keep the cache 5 minutes | They aren't continued minutes later; writes cost 1.25× instead of 2× (measured) |
| External tools (browser, docs) load on demand | No tokens until used |
| Documents are converted with markitdown first | Much cheaper than reading Word / PDF directly |
| Command output is read back up to 15,000 characters | Huge logs don't fill the context |
| Helpers can't start helpers; at most 5 at once; forks that copy the whole chat are disabled | One question can't grow into an expensive agent tree |
| Per-chat spending cap (default $20, enforced by the Claude program itself, helper spend included, stops on the spot in tests); messages after the cap are refused without another request | A chat costs at most a little over $20 (for reference: one medium code review with Opus is about $1.7) |
| /goal budget (default $10, at most the per-chat cap): no continuation at 90%, immediate stop at 100%; at most 10 continuations, stop after 3 stalls in a row | Goals can't run forever |
| Monthly cap (defaults to the monthly credit): once the app has spent this much this month, no new messages; a reminder at 80% | Spending doesn't spill onto the bank card linked in the Console |
| Daily cap (default $20, 0 = no limit): at today's cap no new messages; the running goal and the queue pause and go on after midnight. Today's spend is shown at the bottom left | One day can't eat a big part of the month |
| Auto titles and environment checks use Haiku | Under 0.01 cents each |
| Message Batches API | Half price |
| A warning with the extra cost before changing effort (measured: on Opus it rewrites the conversation part of the cache once; on Haiku it doesn't) | No surprise costs; cheapest right after starting a new chat or compacting |
| Haiku inputs over 100K tokens are estimated at the higher tier | Live cost and goal budgets are more accurate |

## Details specific to Claude models and the API

Accounting pitfalls found by measurement and handled:

- **When a chat is resumed, the Claude program restores its cumulative cost** (on reconnects, model / effort / context changes, opening from history) and keeps counting from there. Treating it as starting from 0 would count earlier spend twice; the app now starts from the last cumulative value in the transcript and records only the increase.
- **The request interrupted by Stop is not in the Claude program's cumulative cost**, but the API still charges for what was processed. The app records it from live data: input and cache as reported at the start, output estimated from the streamed text.
- **Numbers in conclusions must be computed**: the main model's rules say to compute costs, probabilities and durations with a small script from the code or data, and to label estimated frequencies as estimates. Why: in 13 read-only reviews of a game project with every claim checked line by line (114 claims: 63 true, 41 partly true, 10 false), the errors were mostly mental arithmetic and untested "almost never happens" claims. The judge only sees the report and the file list and can't catch these, hence the automatic check after acceptance (checkers also recompute every number with a line of Python).
- **Goal costs are logged in `logs/goals.jsonl`**: one line per finished goal (model, result, cost, checked or not), used for the cost estimate before starting. On first use, past chats whose first message starts with "目标：" ("Goal:") are back-filled (outcome unknown; cost is the whole chat, so it's approximate).
- **Reconnecting doesn't lose the cache** (measured on Haiku and Opus: after a context-size change, earlier content is still read from cache). Only in the command-line version's "ask once, exit, /resume later" does the Claude program rebuild the environment info attached to the first message, so everything after it is written to the cache again.
- **Compaction summary requests aren't in the transcript**: the Requests page estimates them from the cumulative cost (see above). If old tool results were just cleared or the program just reconnected, compaction may miss the cache and re-read at full price.
- **Thinking summaries are visible**: from Opus 4.7 on, thinking content isn't returned by default (measured: 32 of 39 thinking blocks were empty), leaving only "thought for N seconds". The app requests the official thinking summaries, so you can open them and see what it was thinking. Summaries are often in English and cost nothing extra.
- **Fable 5.2 is available**: currently the strongest model, twice the price of Opus, for problems Opus can't solve; the default is Opus 5.6 (Opus 5.5 is still in the list, same price).
- **Server trouble is explained**: on overload (529), rate limits (429) or network drops the Claude program retries; the app shows "Server busy, retry N in X seconds" and "Recovered" afterwards, instead of just spinning.
- **Long tasks report progress** (from Anthropic's prompting guide for Opus 5.5): after 5 tool calls without a word to you, it is quietly reminded to say in a sentence or two where it is, at most 3 times per turn. Measured: no extra cost; Anthropic measured about half as many silent stretches.
- **Abnormal endings are explained**: stopped by the safety system (refusal), cut off for length, or context full — each gets a plain sentence and what to do next.
- **More reliable /goal judging**: the judge uses structured output (guaranteed valid JSON) and also sees the files the app found created or changed during the goal. Measured: 5/5 goals that delivered files judged done, 3/3 that only claimed to be done judged not done.

## Security design

- **Windows security sandbox (on by default, added 2026-12-02)**: the Claude program and every command the agent runs run at Windows "low integrity level" (the same mechanism browsers use for their sandbox; no admin rights needed):
  - `.env` and the app's token file carry a "low-integrity processes may not read" label, and the app's memory can't be opened either. **Whatever the spelling or program, Windows simply refuses** (measured: string-built paths, full paths, copying, reading memory, reading the token — all denied). Before, only the command text was checked, and new spellings always got through.
  - The Claude program doesn't get the real key either: the real key stays in the app backend; the Claude program gets a stand-in token, and requests go through a local proxy that swaps in the real key. The proxy only accepts the Claude program the app started; the agent using the stand-in itself is refused.
  - It can only change things in the workspace folder (and the Claude program's own transcript folder); the program folder and tool environments are read-only to it; Python packages have to go into the workspace.
  - Costs: commands use PowerShell (Git Bash can't start at low integrity); inside the sandbox the browser tool uses Playwright's headless Chromium (Edge can't start at low integrity) — it can open pages, click and take screenshots, there's just no visible window (since 2026-12-10; before, the sandbox had no browser). Switching to your own folder adds a "sandbox may write" label to it (affects only low-integrity programs).
  - **No start if it isn't ready** (2026-12-10): if the sandbox is on but not ready (for example the workspace is on a drive that doesn't support the labels), the agent doesn't start; the chat explains why, with "Open settings" (打开设置) and "Retry" (重试) buttons. The command-line version refuses too. Before, it silently ran without the sandbox and only showed a note. To use it anyway, turn the sandbox off in Settings → More settings (then it runs the old way: dangerous actions are blocked only by checking command text).
  - Other places on your PC that hold secrets get the same label: `~/.claude` (Claude Code's login and file backups), `~/.claude.json`, `~/.ssh`, `~/.aws`, PowerShell's command history, the GitHub CLI login, `~/.git-credentials` and `~/.docker` (skipped if missing; labelled on the next start if they appear later). Your own programs are unaffected; only sandboxed ones can't read them.
  - **Browser and chat-app data** (2026-12-13): the folders where Edge, Chrome, Brave, Vivaldi, Opera, Firefox, Thunderbird, Discord, Slack, Telegram, Signal, VS Code, Cursor, password managers and crypto wallets keep cookies, saved passwords and sign-ins get the same label. A security test showed the sandbox could read Chrome's and Edge's cookie database and the key file that decrypts it, which would be enough to use your signed-in websites. Measured after labelling: the sandbox can't read them; Edge and Chrome keep working and still save cookies. A browser's data has tens of thousands of files, so it's labelled once (a few seconds) and skipped on later starts. Store apps (`%LOCALAPPDATA%\Packages`) aren't touched. Can be turned off in Settings → More settings ("Protect browser and chat-app data"); turning it off removes the labels right away. Do that if a browser ever stops keeping you signed in (Chrome and Edge have prepared to run their cookie handling at low integrity, but as of 12-13 both still run it at normal level).
  - **Not covered: Windows Credential Manager.** Programs ask Windows for those passwords instead of reading files, and the labels don't apply to that (measured 12-13). Fully blocking it, along with every other file in your user folder, would need a separate Windows account for the agent. A restricted-token approach was tried and dropped: it breaks the agent's own tools (search, the browser tool), and allowing them again lets Credential Manager through too.
- **Auto-update installs only signed versions** (added 2026-12-17): every release is signed with a private key that exists only on the publisher's PC, and the app holds the matching public key. It won't install anything whose signature doesn't match, that isn't newer than the current version (so nobody can roll you back to an old version with known holes), that doesn't come from GitHub, or whose size or checksum is wrong. Even if the GitHub account were stolen or a download were swapped on the way, a fake update wouldn't install. If a single path in the package is wrong (`..`, an absolute path, a link) or touches your data (`.env`, chat history, the workspace, `.claude-private`…), the whole update is refused. Downloads wait in `.claude-private/update`, where the sandbox can't reach. Installing replaces only the app's own files: new libraries go in first (if that fails, nothing changes), files are backed up before being replaced, and everything is put back if something fails halfway. Results go to `logs/update.log`.
- **Billed only through the API key**: the app uses its own config directory `.claude-home`, can't see your Claude desktop / Claude Code login, and never uses your subscription.
- **Two approval modes** (like Claude Code's auto and bypass permissions): smart (default: safe actions go ahead, risky ones ask you) / allow all (never asks). Switch below the input box at any time, effective immediately. Both keep the baseline: dangerous commands, reading secrets and changing the app's own files are blocked in every form the checks recognize (see "Command rules" and "API key protection" below — these checks look at command text and can't stop programs the agent writes itself). Questions and plans still wait for you.
- **Smart mode is the Claude program's own** (the auto-mode classifier): reading files and editing inside the workspace go ahead; commands are judged by it. Measured: 0 false blocks in 24 everyday actions (making folders, installing libraries, deleting named files, downloading pages, bulk cleanup, running scripts); on the first-party API the server does this review, with no separate classifier charge. When it occasionally blocks a step, the app explains in plain words what was blocked and why, and for allowed cases offers "Allow this step and let it retry" (允许这一步，让它重试) (the official approach: naming the step yourself counts as explicit consent; red lines such as sending data out can't be allowed). Blocks are logged to `logs/blocked.log`.
- **Command rules** (inspired by Codex Rules, active in both modes):
  - Simple read-only commands are allowed automatically: listing files, viewing content, `git status`, version checks. Anything with `&`, `$`, brackets, wildcards, `..` or absolute paths doesn't count as simple.
  - Dangerous commands are always blocked: deleting whole drives / user folders / system folders / the app's own files, formatting, registry edits, startup tasks, downloading and running scripts, reading the API key.
- **API key protection**: the key is given only to the Claude program itself (through `app/key_helper.py`), not put into environment variables, so the agent's commands can't inherit it. The agent's read, write and search tools and its commands can't touch the app's own folder (`.env`, transcripts, logs) or secret folders like `.ssh`, and commands mentioning those places are blocked. To be clear: these checks look at paths and command text and can't stop a program the agent writes, so what really stops key reading is the sandbox above. With the sandbox off, programs the agent writes have your account's permissions and can read your files. Don't use "allow all" on untrusted web pages or files; preferably link the key only to credits, not a bank card, so a leak is limited; you can revoke it in the Console at any time.
- **Opening files**: documents, spreadsheets, images and web pages open directly; files that run when double-clicked (`.bat`, `.vbs`, `.py`, `.exe`…) are only selected in their folder, and you decide.
- **Protected snapshots**: the snapshot git repositories live in `.claude-home/snapshots`, which the sandboxed agent can neither read nor change. The app's own snapshot commands use only the app's git settings, run no hooks, and don't look into git repositories nested inside the workspace (found 2026-12-03: when snapshots lived in `workspace/.git`, the sandboxed agent could replace it with a repository containing a "filter" program that the app would then run outside the sandbox).
- **Different path spellings are recognized**: `~/…`, Git Bash `/c/…`, Windows short names (`CLAUDE~1`), `?` / `*` standing for characters, a leading space — reads, searches and commands aimed at the program folder or key files are blocked; searches can't cover the whole user folder or AppData (found in the 2026-11-26 full audit, all covered by tests).
- **Unescape the bash way first** (found in the 2026-12-02 review): commands run in Git Bash, where `.\.` is `..` and `.e\nv` is `.env`. Before checking, escapes, `$'..'`, simple variables, `$((arithmetic))` and `{a,b}` are expanded; relative paths with `..` are resolved; commands with escapes outside quotes are no longer allowed automatically.
- **Skills can't be a back door**: `` !`command` `` in skill or custom-command bodies is disabled (`disableSkillShellExecution`); skill files can't be written with `hooks` or `allowed-tools`, and commands can't write into `.claude/skills` or `.claude/commands` (none of these pass this app's checks). Ordinary skills (instructions + scripts) still work.
- **Folders with their own Claude settings or skills ask first**: switching to a folder containing `.claude/settings.json`, `.mcp.json`, or anything in `.claude/skills`, `commands` or `agents` warns you first (hooks and skill commands in there run directly, without this app's checks); it switches only after you confirm.
- **Local URLs open in the system browser**: links to 127.0.0.1 / localhost in answers (short forms like `127.1` or `2130706433` included) don't open inside the app window, so the window's token can't leak to a local service the agent started; the browser tool can't open local files via `file://`.
- **Automatic snapshots**: every turn takes a local git snapshot of the workspace — one-click undo, no tokens. Snapshots live in `.claude-home/snapshots`; nothing is put into your folder and its own git is left alone (old `workspace/.git` snapshots are moved there automatically on first start, and undo and history keep working).
- **Hardened local server**: listens only on 127.0.0.1, checks Host and Origin (for the API and the live connection), the API requires a token; the page has a Content Security Policy, and remote images in model answers don't load automatically.
- **Code reviews**: the backend and frontend were reviewed independently; dependencies were checked with pip-audit / npm audit with no known vulnerabilities. Further rounds: a full audit on 2026-11-26 (security, money and accounting, goal flow, UI, install docs: 58 unique findings, 54 fixed after verification); the assistant reviewing its current version on 2026-12-02; `/audit` reviews of an old version on 2026-12-03 and of the goal flow and UI on 2026-12-05 (63 items, 0 found wrong by checking), plus a scheduled review every other day. Everything still present was fixed. The review reports stayed on the author's machine and are not in this repository.

## Open-source projects that inspired it

| Source | What was borrowed |
|---|---|
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | Stable prefix for cache hits, context usage bar, changed files listed per turn, question cards with options, auto titles, local web UI |
| [dsh-superagent-prototype](https://github.com/deepseek-ai/dsh-superagent-prototype) | Interrupt as little as possible: plain-language status, quiet by default, alerts only when you must decide; short helper reports |
| [@deepseek-ai/libreoffice-kit](https://github.com/deepseek-harness/libreoffice-kit) | `dsoffice`: Office to PDF or images and formula recalculation without LibreOffice |
| Codex thinking summaries (`model_reasoning_summary`), Anthropic's Opus 5.5 prompting guide | Visible thinking summaries; progress updates during long tasks |
| Claude Code's `/goal` | Goal mode: built on the Agent SDK's Stop hook, with a cheap judge that sends it back to work |
| Codex, xAI Grok Build | Goal budget, stop when stuck, continue after stopping |
| Google Antigravity, Claude Cowork, Codex | Live plan checklist (collapsed by default, unlike Cowork's self-opening progress panel) |
| GitHub Copilot CLI, Grok Build, Antigravity, Doubao | `/plan`: plan first, act after approval |
| GitHub Copilot CLI, DeepSeek Harness, Cherry Studio | Live time and cost while running, status in the window title |
| Tencent WorkBuddy, DeepSeek Harness | Finished files listed per turn, open or show in folder |
| Kimi, Tencent WorkBuddy | Warning about cache rebuild cost before switching models |
| Doubao, Kimi | Ask with a screenshot |
| [OpenAI Codex](https://github.com/openai/codex) | Command rules, approval modes, long-term preferences file (AGENTS.md → `workspace/CLAUDE.md`), diffs, completion notifications, effort switch next to the input box |
| [OpenAI Agents SDK](https://github.com/openai/openai-agents-python) / Cookbook | Structured compaction summaries, usage per model, cheap rules before asking the user |
| [OpenRouter](https://openrouter.ai) Activity page | Usage dashboard: tokens, cache hits and cost per model |
| Aider / Cline / OpenCode / OpenHands | Automatic git snapshots and undo, PROGRESS.md handoff file, context length control |
| DeepSeek desktop clients (dsh-desktop etc.) | Single instance, background exits when the window closes, drag and drop |

### Deliberately left out

- **Many agents at once, agent swarms** (Kimi, Antigravity): a black box when things go wrong, and hard to keep costs under control.
- **Fully automatic with no baseline** (Antigravity "Always Proceed"): users have reported an agent wiping a whole drive. Here, even in "allow all", wiping drives, reading secrets and changing the app's files are always blocked, and every turn can be undone.
- **Usage as percentages or quota rings** (Claude Desktop, Kimi): you can't see what it cost. Here it's always dollars.
- **Skill / plugin marketplaces with thousands of skills** (WorkBuddy, community clients): too much choice for beginners, and a security risk. Only 9 official skills are installed.
- **Bundled installs, skins, desktop pets** (Doubao browser, community DeepSeek clients): pure baggage.
- **Dozens of slash commands** (Grok Build has about 40): only the dozen or so common ones, with descriptions when you type `/`.
- **Virtual desktop / mouse control, global selection toolbar, voice, scheduled tasks, personas, cloud execution**: not needed, so not built.

### Tried, didn't help (measured 2026-11-19/20, scored against reports with known answers)

- **Telling checkers to "trace every use of every variable"**: one report got better, one worse — no consistent gain.
- **Opus as a checker with the normal instructions**: no more accurate than Haiku, 20× the price. (Only with the "check every claim in depth" instructions and high effort did it get clearly better — that became the deep check.)
- **Haiku checkers at high effort**: about the same as normal, 1.5–2.5× the price.
- **Writing rules for the main model** (search the whole project before saying "always / only / never", open a document before citing it, look again before writing a line number): two features drafted twice each; with the rules 10 of 33 items needed fixing, without 11 of 34 — practically the same; the "too absolute" errors the rules targeted didn't drop, and drafting cost 60% more. First-draft accuracy doesn't move with another rule; checking afterwards is what helps.

---

## FAQ

**"Credit balance too low"**
Check at <https://platform.claude.com/settings/billing> whether the credits have arrived, and make sure the key was created in the organization the credits belong to.

**"API key invalid or expired"**
Paste a new key in Settings.

**"Key isn't bound to a workspace"**
The key was created with Scope "Organization". Create a new one with Scope "Default", or enter the workspace ID in Settings → More settings (the ID column at <https://platform.claude.com/settings/workspaces>).

**Creating a key spins forever and nothing appears**
Refresh the key list. If the new key is listed, it was created but not shown, and its full value can't be seen anymore: delete it and create another. If that doesn't help, try another browser or a private window and temporarily disable translation and ad-blocking extensions.

**Local spend differs from the Console**
The Console is right. The app only counts its own usage (the same key used elsewhere is invisible to it), and it estimates. Click "Calibrate from the web balance" in the dashboard and enter the remaining balance from the Console Billing page; the difference is recorded automatically (also downwards), and the monthly cap uses the real spend from then on. The correction covers the whole cycle and doesn't count toward "spent today", so it can't fill up the daily cap.

**Cheaper / smarter**
Switch models at the top right and the effort next to the input box; change the defaults in Settings.

One set of measurements for reference: read-only `/goal` reviews of a medium code module (a few hundred lines), every conclusion verified against the code:

| Setting | Cost per review | Result |
|---|---|---|
| Opus · medium (default) | $1.0–1.7 | Most thorough, most confirmed and doubtful findings; reads the code itself |
| Sonnet · medium | $0.14–0.52 | Just as accurate when verified, shorter reports; hands the reading to cheap helpers |
| Opus · low | about $0.27 | Uses helpers, one of the cheapest, but clearly shallower |

For demanding one-off work use Opus; for large or repeated runs Sonnet is better value.

**Is "✨ Optimize" worth using every time?**
No. It doesn't save money on your few words: every turn already carries tens of thousands of tokens of instructions and history, and your message is a tiny part. Its value is making vague requests clear so the agent gets it right the first time, with fewer detours and less rework — that's where the real saving is. Use it for long, casual requests with many requirements; send "what is 5 squared" directly.

**The window doesn't open**
Look at `logs/gui.log`, or run `cli/check.bat` first.

---

## Folder layout

```
setup.bat               Install or repair
gui.bat                 Open the app
cli/                    Command line: chat.bat, resume.bat (continue the last chat), batch.bat (half price), check.bat (check the environment)
dev/test.bat            Self-test (free): makes sure changes didn't break security rules and spending caps
tests/                  The self-tests
.env                    Your settings and API key (never share it; not committed to git)
app/                    Code: gui.py backend, gui/ frontend, common.py config, ledger.py accounting, snapshots.py snapshots
app/install_extras.py   Installs the extra tools (called by setup.bat)
app/updater.py          Auto-update: check, download, verify the signature, install
dev/release.py          Publish a new version (for maintainers: package, sign, upload)
app/i18n/ app/gui/i18n/  Dictionaries for each language (keys are the Chinese source sentences; untranslated lines show in English; check with tests/i18n_tidy.py)
.venv-tools/ .tools-node/ .tools-browser/ .tools-bin/   Extra tools: Python and Node libraries for the agent, the sandbox browser, command-line tools (installed by setup.bat, not committed)
workspace/              Where the agent works (created at first run, not committed)
  output/               Files the agent delivers
  uploads/              Files you upload in the app
  CLAUDE.md             My preferences (long-term memory)
  .claude/skills/       Skills
batch/                  Batch input, instructions and results
logs/usage.csv          Usage log of every call (opens in Excel; save as "CSV UTF-8" — if it gets damaged, the spending caps treat themselves as reached)
.claude-home/           The agent's own config and transcripts, fully separate from the Claude desktop app
.claude-private/        The window's password and browser profile; the sandboxed agent can't read or change it (not committed)
```

## Advanced

- **Teach it a new skill**: write instructions in `workspace/.claude/skills/<skill name>/SKILL.md`, or just tell it "make me a skill" and it uses skill-creator. Skills load only when used and take no context otherwise.
- **Add or change helpers**: edit `build_agents` in `app/common.py`.
- **Change the command rules**: edit `SAFE_COMMANDS` and `FORBIDDEN` in `app/common.py`.
- **Publish a new version** (maintainers): change `VERSION` in `app/updater.py`, commit, push and wait for the GitHub self-tests to pass, then run `python dev/release.py --notes notes.md`. It signs with `.claude-private/release-signing.pem` (kept only on the publisher's PC; if it's lost, installed copies won't accept new updates, so keep a backup elsewhere). Try `--dry-run <folder>` first; it doesn't upload anything.

## Third-party components

Installed by `setup.bat` at runtime, not included in this repository:

- [claude-agent-sdk](https://github.com/anthropics/claude-agent-sdk-python), [anthropic](https://github.com/anthropics/anthropic-sdk-python) (MIT; the Claude program `claude.exe` bundled with the SDK is provided under Anthropic's terms of use, not MIT)
- [aiohttp](https://github.com/aio-libs/aiohttp) (Apache-2.0), [markdown-it-py](https://github.com/executablebooks/markdown-it-py) (MIT), [python-dotenv](https://github.com/theskumar/python-dotenv) (BSD-3), [Pygments](https://pygments.org) (BSD-2), [Pillow](https://python-pillow.org) (MIT-CMU)
- 9 skills from [anthropics/skills](https://github.com/anthropics/skills): docx, xlsx, pptx, pdf, frontend-design, skill-creator, doc-coauthoring, canvas-design, theme-factory (licenses in each skill folder; installed into the workspace, not distributed with this repository)
- [@deepseek-ai/libreoffice-kit](https://www.npmjs.com/package/@deepseek-ai/libreoffice-kit) (MPL-2.0), [docx](https://www.npmjs.com/package/docx) (MIT), [pptxgenjs](https://www.npmjs.com/package/pptxgenjs) (MIT)
- For coding: [ruff](https://github.com/astral-sh/ruff) (MIT), [pytest](https://pytest.org) (MIT), [PyYAML](https://pyyaml.org) (MIT), [TypeScript](https://www.typescriptlang.org) (Apache-2.0), [ESLint](https://eslint.org) (MIT), [Prettier](https://prettier.io) (MIT)
- Command line: [pandoc](https://pandoc.org) (GPL-2.0-or-later; a separate program the agent calls), [ripgrep](https://github.com/BurntSushi/ripgrep) (MIT / Unlicense); Playwright's bundled [Chromium](https://www.chromium.org) (BSD and others, see its folder)
- MCP: [Context7](https://github.com/upstash/context7), [Microsoft Learn](https://learn.microsoft.com/training/support/mcp), [DeepWiki](https://deepwiki.com) (remote services, free, no key; your queries such as library names and questions are sent to them, not your files; can be turned off together in Settings), [Playwright MCP](https://github.com/microsoft/playwright-mcp) (Apache-2.0, optional; tools that run code, upload local files or read/write cookies are disabled)

## License

[MIT](../LICENSE): free to use, modify and distribute, including commercially; just keep the copyright notice. The third-party components above are used under their own licenses.
