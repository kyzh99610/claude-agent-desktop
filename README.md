**English** | [中文](README.zh-CN.md)

<p align="center"><img src="app/gui/icon.svg" width="84" alt=""></p>

<h1 align="center">Claude Helper</h1>

<p align="center">
An AI agent for your Windows PC that you can use without knowing how to program.<br>
It works in a folder you choose, shows what every turn costs, and lets you undo what it did.
</p>

<p align="center">
<a href="https://github.com/kyzh99610/claude-agent-desktop/releases/latest"><img src="https://img.shields.io/github/v/release/kyzh99610/claude-agent-desktop?label=release" alt="Latest release"></a>
<a href="https://github.com/kyzh99610/claude-agent-desktop/actions/workflows/tests.yml"><img src="https://github.com/kyzh99610/claude-agent-desktop/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
<img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4" alt="Windows 10 and 11">
<a href="LICENSE"><img src="https://img.shields.io/github/license/kyzh99610/claude-agent-desktop" alt="MIT license"></a>
</p>

<p align="center">
<a href="https://github.com/kyzh99610/claude-agent-desktop/releases/latest/download/claude-agent-desktop.zip"><b>Download</b></a> ·
<a href="#install">Install</a> ·
<a href="docs/guide.md">User guide</a> ·
<a href="CHANGELOG.md">What's new</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/demo/en-dark.webp">
    <img src="docs/demo/en-light.webp" width="860" alt="A goal from start to finish: you type /goal, the agent writes the files, tests them in a browser, passes the acceptance check, and shows the cost and an undo button">
  </picture>
</p>
<p align="center"><sub>One goal from start to finish, sped up, with made-up data.</sub></p>

Claude Helper runs the same agent as Claude Code (through the Claude Agent SDK) in an ordinary chat window. You ask in plain words. It reads and writes files, runs commands, looks things up on the web, and hands routine work to cheaper models. You pay with your own Claude API key, for example with the monthly API credits included in some Claude plans.

It is an independent open-source project, not made by Anthropic.

## What it does

- **Finishes long jobs.** Type `/goal` and what you want. It works until an acceptance check passes or the budget runs out. You can queue several goals and leave them overnight.
- **Picks up where it left off.** If the network drops, the servers are busy or your daily cap is reached, it waits and continues by itself. If the PC freezes or loses power, it asks whether to continue the next time you open it, with the goal, budget and queue intact.
- **Shows the money.** Every turn shows its cost and cache hit rate. You set limits per chat, per goal, per day and per month.
- **Lets you undo.** Each turn is snapshotted, so you can see exactly which files changed and take the last turn back with one click.
- **Keeps your key to itself.** Commands run in a Windows sandbox that can't read your API key, browser passwords or SSH keys. Wiping drives and similar commands are always blocked.
- **Speaks your language.** The app comes in English, 简体中文, 繁體中文, 日本語, 한국어, Español, Français, Deutsch, Русский and Português.

<p align="center">
  <img src="docs/screenshots/en-chat-light.png" width="49%" alt="A finished task: the steps, the answer and the cost">
  <img src="docs/screenshots/en-usage-dark.png" width="49%" alt="Usage dashboard in dark mode">
</p>
<p align="center"><sub>The screenshots use made-up data.</sub></p>

## Install

You need Windows 10 or 11 and about 3 GB of free space. The first install takes roughly 5 to 10 minutes, depending on your connection.

1. **[Download the latest version](https://github.com/kyzh99610/claude-agent-desktop/releases/latest/download/claude-agent-desktop.zip)** and unzip it into an ordinary folder such as `C:\ClaudeHelper`. Don't use a folder that OneDrive syncs.
2. Double-click **`setup.bat`**. If Python or Git is missing, it offers to install them for you.
3. Create an API key at [platform.claude.com/keys/api-keys](https://platform.claude.com/keys/api-keys). Set **Scope** to **Default** and copy the key; it is shown only once.
4. Double-click **Claude Helper** on your desktop, paste the key and click **Verify and save**. Checking the key is free.

New versions install themselves after that: the app checks GitHub once a day and accepts only updates that carry the project's signature. If something doesn't work, see the [detailed install steps](docs/guide.md#install-about-5-minutes) and the [FAQ](docs/guide.md#faq).

## What it costs

The app is free. Anthropic bills your API key for what you use. The default main model, Opus 5.6, costs $4 per million input tokens and $20 per million output tokens; text the model has already read costs about a twentieth of the input price. In our measurements, a thorough review of a few hundred lines of code cost $1.0 to $1.7 with Opus and $0.14 to $0.52 with Sonnet.

By default a chat stops at $20, a goal at $10 and a day at $20. All of these can be changed in Settings.

## Is this for you?

**Yes**, if you have API credits to use, want long tasks to run on their own, and want to see what they cost.

**Probably not**, if you mostly chat or write code interactively. The Claude desktop app and Claude Code are better for that and run on your subscription. Claude Helper also runs only on Windows.

## Learn more

- [User guide](docs/guide.md): every feature, how it saves money, the security design in detail
- [What's new](CHANGELOG.md): changes in each version
- [Security](SECURITY.md): what is protected, what isn't, and how to report a problem
- [Contributing](CONTRIBUTING.md): run it from source, run the tests, improve a translation

Found a bug or missing something? [Open an issue](https://github.com/kyzh99610/claude-agent-desktop/issues/new/choose). English and Chinese are both fine.

## License

[MIT](LICENSE). Third-party parts are listed in the [guide](docs/guide.md#third-party-components). Claude is a trademark of Anthropic.
