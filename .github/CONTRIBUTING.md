# Contributing

[中文在下面](#中文)

Bug reports, ideas, translation fixes and pull requests are welcome, in English or Chinese.

## Reporting a bug

[Open an issue](https://github.com/kyzh99610/farsail/issues/new/choose). Settings → More settings → **Copy diagnostic info** gives you the version, system, settings and recent log lines with keys, paths and your user name removed. Have a quick look before pasting it.

## Running from source

```powershell
git clone https://github.com/kyzh99610/farsail.git
cd farsail
.\setup.bat
.\gui.bat
```

Copies made with git don't update themselves; use `git pull`. Files in `app/gui/` are read from disk, so reload the window (Ctrl+R) after changing them. Changes to the Python files need the app closed and opened again.

## Tests

```powershell
.\dev\test.bat
```

The tests don't contact Anthropic, cost nothing, and use temporary folders instead of your chats and logs. GitHub runs them on Python 3.12, 3.13 and 3.14 for every push and pull request.

## Where things are

| Path | What it is |
|---|---|
| `app/gui.py` | The app's backend: chats, goals, queue, settings |
| `app/gui/` | The window: plain HTML, CSS and JavaScript, no build step |
| `app/common.py` | Settings, prompts, command rules, error explanations |
| `app/sandbox.py`, `app/keyproxy.py` | Windows sandbox, and the proxy that keeps the real key away from the agent |
| `app/snapshots.py`, `app/recovery.py` | Snapshots and undo; picking up unfinished work after a crash |
| `app/i18n/`, `app/gui/i18n/` | Translations of the backend and the window |
| `cli/` | Command-line chat, batch processing, environment check |
| `dev/`, `tests/` | Release script and test runner; the tests |

## Translations

Chinese is the source text. The other nine languages were translated by AI, so corrections from native speakers help a lot. Edit the value, keep the key, and keep placeholders such as `{0}` and any HTML tags. The tests check that nothing is missing or broken.

New text in the app needs all nine translations. If you can't write them all, say so in the pull request and we'll fill in the rest.

## Pull requests

- One change per pull request, with a line on why it's needed.
- Add a test when you fix a bug.
- Comments in the code are mostly Chinese; English is fine too.
- Don't include keys, chat content or personal paths.

---

## 中文

欢迎报问题、提想法、改翻译、发 PR，中文英文都行。

- **报问题：** [到这里选一个模板](https://github.com/kyzh99610/farsail/issues/new/choose)。设置 → 更多设置 → **复制诊断信息** 会把版本、系统、设置和最近的日志复制下来，key、路径和用户名已经去掉，贴之前扫一眼就行。
- **从源码运行：** 用上面的命令，克隆后双击 `setup.bat`，再双击 `gui.bat`。用 git 下载的副本不会自动更新，用 `git pull`。改 `app/gui/` 里的文件，在窗口里按 Ctrl+R 就生效；改 Python 文件要关掉再打开。
- **跑测试：** 双击 `dev/test.bat`。不联网、不花钱，也不碰你的对话和日志。
- **改翻译：** 中文是原文，其他九种语言是 AI 翻的，母语的人改一改帮助很大。只改值、不改键，`{0}` 和 HTML 标签要留着。
- **发 PR：** 一次只改一件事，写一句为什么；修问题时加一条测试；别把 key、对话内容、个人路径放进来。
