"""把 .env 里的 API key 交给 Claude 程序（apiKeyHelper）。

这样 key 不用放进环境变量：Agent 运行的命令（Python 脚本、PowerShell 等）都拿不到它。
只在 Claude 程序需要调用 API 时由它自己运行，只输出 key 本身。
"""

from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
print((dotenv_values(ENV_FILE, interpolate=False).get("ANTHROPIC_API_KEY") or "").strip(), end="")
