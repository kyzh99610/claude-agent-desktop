[English](README.md) | **中文**

<p align="center"><img src="app/gui/icon.svg" width="84" alt=""></p>

<h1 align="center">Claude 助手</h1>

<p align="center">
在你自己的 Windows 电脑上干活的 AI 助手，不会编程也能用。<br>
它只在你选的文件夹里干活，每一轮花了多少钱都看得见，改错了能撤销。
</p>

<p align="center">
<a href="https://github.com/kyzh99610/claude-agent-desktop/releases/latest"><img src="https://img.shields.io/github/v/release/kyzh99610/claude-agent-desktop?label=%E6%9C%80%E6%96%B0%E7%89%88" alt="最新版"></a>
<a href="https://github.com/kyzh99610/claude-agent-desktop/actions/workflows/tests.yml"><img src="https://github.com/kyzh99610/claude-agent-desktop/actions/workflows/tests.yml/badge.svg" alt="自检"></a>
<img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4" alt="Windows 10 和 11">
<a href="LICENSE"><img src="https://img.shields.io/github/license/kyzh99610/claude-agent-desktop" alt="MIT 许可证"></a>
</p>

<p align="center">
<a href="https://github.com/kyzh99610/claude-agent-desktop/releases/latest/download/claude-agent-desktop.zip"><b>下载</b></a> ·
<a href="#安装">安装</a> ·
<a href="docs/guide.zh-CN.md">使用手册</a> ·
<a href="CHANGELOG.zh-CN.md">更新记录</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/demo/zh-dark.webp">
    <img src="docs/demo/zh-light.webp" width="860" alt="一个目标从头到尾：输入 /goal，Agent 写文件、在浏览器里测试、通过验收，最后写明花费，还能一键撤销">
  </picture>
</p>
<p align="center"><sub>一个目标从头做到尾。加快了速度，数据是演示用的。</sub></p>

Claude 助手用的是和 Claude Code 一样的 Agent（通过 Claude Agent SDK），装进了一个普通的聊天窗口。你用大白话说要做什么，它会读写文件、运行命令、上网查资料，杂活交给更便宜的模型。费用走你自己的 Claude API key，比如部分订阅每月附带的 API 额度。

这是独立的开源项目，不是 Anthropic 官方出的。

## 它能做什么

- **长任务能干到底。** 输入 `/goal` 加上你要的结果，它会一直干到验收通过，或者预算用完。可以排好几个目标，放着过夜跑。
- **断了能接着做。** 断网、服务器繁忙，或者到了每日上限，它等一会儿自动接上。电脑死机或停电了，下次打开会问你要不要接着做，目标、预算、排队的任务都还在。
- **花钱看得见。** 每一轮都写明花了多少、缓存命中多少。每个对话、每个目标、每天、每月都能设上限。
- **改错了能撤销。** 每一轮都自动存档，能看到具体改了哪些文件，最近一轮可以一键撤销。
- **key 不会漏给它。** 命令在 Windows 沙盒里跑，读不到你的 API key、浏览器密码和 SSH 密钥。清空硬盘这类命令一律拦下。
- **十种界面语言。** 简体中文、繁體中文、English、日本語、한국어、Español、Français、Deutsch、Русский、Português。

<p align="center">
  <img src="docs/screenshots/zh-chat-light.png" width="49%" alt="做完一件事：过程、回答和花费">
  <img src="docs/screenshots/zh-usage-dark.png" width="49%" alt="深色模式下的用量面板">
</p>
<p align="center"><sub>截图里是演示用的假数据。</sub></p>

## 安装

需要 Windows 10 或 11，大约 3 GB 空间。第一次安装大概 5 到 10 分钟，看网速。

1. **[下载最新版](https://github.com/kyzh99610/claude-agent-desktop/releases/latest/download/claude-agent-desktop.zip)**，解压到一个普通文件夹，比如 `C:\Claude助手`。不要放在 OneDrive 同步的文件夹里。
2. 双击 **`setup.bat`**。电脑上没有 Python 或 Git 的话，它会问你要不要帮你装上。
3. 打开 [platform.claude.com/keys/api-keys](https://platform.claude.com/keys/api-keys) 创建一个 API key：**Scope** 选 **Default**，创建后马上复制，它只显示这一次。
4. 双击桌面上的 **Claude 助手**，粘贴 key，点“验证并保存”。验证是免费的。

以后有新版本会自动装上：程序每天看一次 GitHub，只装带有本项目签名的更新。装不上或者打不开，看[详细安装步骤](docs/guide.zh-CN.md#安装约-5-分钟)和[常见问题](docs/guide.zh-CN.md#常见问题)。

## 要花多少钱

程序免费，Anthropic 按用量从你的 API key 里扣钱。默认的主模型 Opus 5.6 每百万 token 输入 4 美元、输出 20 美元；模型已经读过的内容，大约按输入价的二十分之一算。我们实测，仔细审一遍几百行代码，用 Opus 花 1.0 到 1.7 美元，用 Sonnet 花 0.14 到 0.52 美元。

默认一个对话花到 20 美元停，一个目标 10 美元，一天 20 美元。都能在设置里改。

## 适不适合你

**适合**：手里有 API 额度要用，想让长任务自己跑，又想看清楚花了多少。

**不太适合**：主要是聊天，或者边聊边写代码。用 Claude 桌面版或 Claude Code 更好，它们走订阅。另外，它只能在 Windows 上用。

## 更多

- [使用手册](docs/guide.zh-CN.md)：每个功能怎么用、怎么省钱、安全设计的细节
- [更新记录](CHANGELOG.zh-CN.md)：每个版本改了什么
- [安全说明](SECURITY.md)：保护了什么、保护不了什么、发现漏洞怎么报（英文，末尾有中文）
- [参与改进](CONTRIBUTING.md)：从源码运行、跑测试、改翻译（英文，末尾有中文）

发现问题，或者缺什么功能，[到这里说一声](https://github.com/kyzh99610/claude-agent-desktop/issues/new/choose)，中文英文都行。

## 许可证

[MIT](LICENSE)。用到的第三方组件列在[使用手册](docs/guide.zh-CN.md#第三方组件)里。Claude 是 Anthropic 的商标。
