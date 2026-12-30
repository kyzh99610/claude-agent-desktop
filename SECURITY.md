# Security

[中文在下面](#中文)

## Reporting a problem

Please don't open a public issue for a security hole. Use **[Report a vulnerability](https://github.com/kyzh99610/claude-agent-desktop/security/advisories/new)** on GitHub, which only the maintainer can see. If that page isn't available to you, open an ordinary issue that says only "I found a security problem", and we'll arrange a private way to talk.

Include the version (Settings → More settings → Updates), what you did and what happened. Leave out API keys, chat content and personal files.

Only the latest release gets fixes. The app updates itself unless you turned that off.

## What is protected

- **Your API key.** It lives in `.env` on your PC. Commands the agent runs can't read it, and the Claude program gets a stand-in token instead of the real key.
- **Your sign-ins.** With the sandbox on (the default), the agent can't read the folders where browsers, chat apps, VS Code and password managers keep cookies and passwords, or `~/.ssh`, `~/.aws` and the GitHub CLI login.
- **Your files outside the folder you chose.** Sandboxed commands can only change files in the workspace folder.
- **Your disk.** Commands that wipe drives, delete user or system folders, or download and run scripts are blocked in every mode, "Allow all" included.
- **Updates.** Releases are signed with a key that exists only on the maintainer's PC. The app refuses an update whose signature doesn't match, or that is older than the version you have.

## What is not protected

- **Windows Credential Manager.** Programs ask Windows for those passwords instead of reading files, so the sandbox can't block it.
- **Other files in your user folder.** The sandbox stops the agent from changing them, but it can read most ordinary documents.
- **What you send to Anthropic.** Anything the agent reads becomes part of a request to the Claude API.
- **With the sandbox turned off**, only the command rules remain. They catch common mistakes, not a determined attacker.

The [user guide](docs/guide.md#security-design) explains how each part works and how it was tested.

---

## 中文

**发现漏洞怎么报：** 请不要发公开的 issue。用 GitHub 的 **[Report a vulnerability](https://github.com/kyzh99610/claude-agent-desktop/security/advisories/new)**，只有维护者看得见。那个页面打不开的话，发一个普通 issue，只写“我发现一个安全问题”，我们再私下联系。写上版本号、你做了什么、出现了什么；不要贴 API key、对话内容和个人文件。只修最新版。

**保护了什么：** `.env` 里的 API key；浏览器、聊天软件、VS Code、密码管理器的登录信息，以及 SSH、AWS、GitHub 命令行的密钥（沙盒默认开着）；工作文件夹以外的文件不会被改；清空硬盘、删用户文件夹和系统文件夹、下载脚本直接运行，这些命令在任何模式下都拦；更新包要有签名才装。

**保护不了什么：** Windows 凭据管理器里存的密码；你用户文件夹里的普通文档，Agent 改不了，但大多能读到；Agent 读过的内容都会发给 Claude API；关掉沙盒以后，只剩命令规则，防得住失误，防不住存心攻击。

细节见[使用手册的“安全设计”](docs/guide.zh-CN.md#安全设计)。
