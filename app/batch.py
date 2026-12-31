"""批量处理（五折）：双击 batch.bat 运行。

用法（batch 文件夹第一次运行时自动建好）：
  1. 把要处理的文件放进 batch/input/（支持 txt、md、csv、json、html、代码文件、PDF、图片）
  2. 在 batch/prompt.txt 里写“对每个文件做什么”
  3. 双击 batch.bat，确认后提交。通常几分钟到 1 小时内完成，最长 24 小时。
  4. 结果在 batch/output/，每个输入文件对应一个 .md

提交后可以关掉窗口，下次双击 batch.bat 会接着等结果，不会重复提交、重复花钱。
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n_lite import _t  # 只用自带库：依赖包没装好时也要能提示

try:
    import ledger  # noqa: E402
    from common import (PRICES, ROOT, WORKSPACE_HELP, api_client, api_error_help, is_workspace_error, model_price,  # noqa: E402
                        load_settings, require_api_key)

    import anthropic  # noqa: E402
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming  # noqa: E402
    from anthropic.types.messages.batch_create_params import Request  # noqa: E402
except ModuleNotFoundError as _e:
    # 2026-12-02 审查发现：依赖包没装全（setup.bat 装到一半断网）时，以前这里直接甩出一大段英文报错
    if __name__ != "__main__":
        raise
    print(_t('[缺少依赖包 {0}] 上次安装没有完成。请双击 setup.bat 重新安装（要联网），装好后再运行。', _e.name))
    sys.exit(1)

BATCH_DIR = ROOT / "batch"
INPUT = BATCH_DIR / "input"
OUTPUT = BATCH_DIR / "output"
PROMPT_FILE = BATCH_DIR / "prompt.txt"
STATE_FILE = BATCH_DIR / "state.json"

TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".html", ".htm", ".xml", ".yaml", ".yml",
            ".py", ".js", ".ts", ".java", ".c", ".cpp", ".cs", ".go", ".rs", ".sql", ".log", ".srt", ".ini"}
IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
             ".webp": "image/webp"}
MAX_FILE_MB = 20
MAX_BATCH_MB = 250      # 官方：一批最多 256MB（整个提交请求），留一点余量


def collecting_file() -> Path:
    """取回结果、正在记账时 state.json 改成这个名字（另一个窗口就不会再记一次）"""
    return STATE_FILE.with_name("state-collecting.json")


def save_state(state: dict) -> None:
    """先写临时文件再改名：写到一半断电也不会留下半截的 state.json（2026-12-11 定时审查发现）"""
    tmp = STATE_FILE.with_name("state.json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def load_state() -> dict | None:
    """读进行中的批次。文件坏了（空文件、半截、缺字段）以前每次运行都甩英文报错，也交不了新的一批，
    现在用中文说清楚怎么办（2026-12-11 定时审查发现）"""
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(state, dict) and state.get("batch_id") and isinstance(state.get("files"), dict):
            state.setdefault("model", "")
            state.setdefault("created", "")
            return state
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    print(_t('{0} 坏了，读不出进行中的批次。\n  如果确实有一批还没取回：批次号在 logs/usage.csv 里 tool 是 batch 那一行的 session_id 一列，可以在 https://platform.claude.com 的 Batches 页面下载结果。\n  把这个 state.json 删掉，再双击 batch.bat 就能交新的一批。', STATE_FILE))
    return None


def read_text(p: Path) -> str:
    for enc in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return p.read_text(encoding="utf-8", errors="replace")


def build_content(p: Path) -> list | None:
    """把一个文件变成一条用户消息的内容；不支持的类型返回 None。"""
    ext = p.suffix.lower()
    header = {"type": "text", "text": f"文件名：{p.name}"}
    if ext in TEXT_EXT:
        return [header, {"type": "text", "text": f"<document>\n{read_text(p)}\n</document>"}]
    if ext == ".pdf":
        data = base64.standard_b64encode(p.read_bytes()).decode()
        return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}},
                header]
    if ext in IMAGE_EXT:
        data = base64.standard_b64encode(p.read_bytes()).decode()
        return [{"type": "image", "source": {"type": "base64", "media_type": IMAGE_EXT[ext], "data": data}},
                header]
    return None


def system_blocks(instructions: str) -> list:
    return [
        {"type": "text", "text": "你在批量处理用户的文件。严格按用户的要求处理每个文件，只输出结果本身，不要寒暄。"},
        # 所有请求共用这段说明；够长时会被缓存，更便宜
        {"type": "text", "text": f"用户的要求：\n{instructions}", "cache_control": {"type": "ephemeral"}},
    ]


def price_for(model: str, prompt_tokens: int = 0):
    """价格表里没有的模型（新出的、在 .env 里手填的）按最贵的那个算：宁可多记，不能不记。
    以前价格是空的，提交前估价 $0（上限拦不住），取回时每份也按 $0 记，这一批完全不进账本（2026-12-01 助手审自己旧代码时提出）"""
    return model_price(model, prompt_tokens) or max(PRICES.values(), key=lambda v: v[1])


def batch_price(model: str, usage) -> float:
    # 按这条请求的输入长度取价格：Haiku 一次输入超过 10 万 token 整条按高一档算（以前一律按低档，估少了）
    prompt = usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
    p = price_for(model, prompt)
    inp, out, cache_read = p
    cache_write = inp * 1.25
    cost = (usage.input_tokens * inp + usage.output_tokens * out
            + (usage.cache_read_input_tokens or 0) * cache_read
            + (usage.cache_creation_input_tokens or 0) * cache_write) / 1e6
    return cost * 0.5  # 批量处理五折


def cap_message(kind: str, s: dict, est: float) -> str:
    """这一批会超过每月 / 每日上限时的说明。2026-12-02 审查发现：以前直接用共用的那句“今天已经花了约 $30”，
    把这一批的估价也算成已经花的；这一批本身就比上限多时还让人“明天再提交”，哪天交都一样被拦下"""
    month = kind == "month"
    cap = s["monthly_cap"] if month else s["daily_cap"]
    # 每月 / 每日各写整句（以前把“每月”“这个月”拼进同一句，别的语言语序、词形接不上）
    if est >= cap:
        return (_t('这一批估计要 ${0:.2f}，比每月上限 ${1:g} 还多，等到下个月交也一样会被拦下，没有提交。可以把文件分几批交（每批少放一些），或者在图形界面的 设置 → 花费上限 里调高每月上限。', est, cap) if month
                else _t('这一批估计要 ${0:.2f}，比每日上限 ${1:g} 还多，明天交也一样会被拦下，没有提交。可以把文件分几批交（每批少放一些），或者在图形界面的 设置 → 花费上限 里调高每日上限。', est, cap))
    spent = ledger.spent_this_cycle() if month else ledger.spent_today()
    if spent >= cap:
        head = (_t('这个月已经花了约 ${0:.2f}，到了每月上限 ${1:g}', spent, cap) if month
                else _t('今天已经花了约 ${0:.2f}，到了每日上限 ${1:g}', spent, cap))
    else:
        head = (_t('这个月已经花了约 ${0:.2f}，再加上这一批估计的 ${1:.2f} 会超过每月上限 ${2:g}', spent, est, cap) if month
                else _t('今天已经花了约 ${0:.2f}，再加上这一批估计的 ${1:.2f} 会超过每日上限 ${2:g}', spent, est, cap))
    return head + _t("，没有提交。") + (_t("可以在图形界面的 设置 → 花费上限 里调高每月上限，或者等下个月额度到账。") if month
                                  else _t("明天再提交，或者在图形界面的 设置 → 花费上限 里调高每日上限。"))


def result_problem(res) -> str:
    """没处理成功的文件说清楚原因。2026-12-02 审查发现：以前只显示 errored 这类英文单词，看不出为什么、该怎么改"""
    if res.type == "errored":
        err = getattr(getattr(res, "error", None), "error", None)
        msg = (getattr(err, "message", "") or "").strip()
        why = (_t("这个文件本身的问题（比如太大、格式不对），改好再单独交") if getattr(err, "type", "") == "invalid_request_error"
               else _t("可能是服务器那边临时出错，可以把这个文件再交一次"))
        return _t('出错了，{0}', why) + (_t('。服务器的原话：{0}', msg) if msg else "")
    if res.type == "expired":
        return _t("过期了：24 小时内没处理完，可以把这个文件再交一次")
    if res.type == "canceled":
        return _t("被取消了")
    return res.type


# ---------------------------------------------------------------------------

def submit(client: anthropic.Anthropic, s: dict) -> bool:
    instructions = PROMPT_FILE.read_text(encoding="utf-8").strip() if PROMPT_FILE.exists() else ""
    if not instructions:
        print(_t("batch/prompt.txt 是空的。请先写上要对每个文件做什么，例如：\n  把这份文件总结成 5 条要点"))
        return False

    files = sorted(p for p in INPUT.iterdir() if p.is_file() and not p.name.startswith("."))
    jobs, skipped = [], []
    for p in files:
        if p.stat().st_size > MAX_FILE_MB * 1024 * 1024:
            skipped.append(_t('{0}（超过 {1}MB）', p.name, MAX_FILE_MB))
            continue
        content = build_content(p)
        if content is None:
            skipped.append(_t('{0}（不支持的格式，Word/Excel 可以在 chat 里让 agent 处理）', p.name))
            continue
        jobs.append((p, content))

    if skipped:
        print(_t("跳过：\n  ") + "\n  ".join(skipped))
    if not jobs:
        print(_t("batch/input/ 里没有可处理的文件。把文件放进去再运行。"))
        return False

    model, effort = s["batch_model"], s["batch_effort"]
    system = system_blocks(instructions)
    # 整批太大服务器直接拒收，以前打出一句英文“API 报错”（2026-12-02 审查发现）。按要发出去的内容估一下大小
    total_mb = sum(len(json.dumps([system, c], ensure_ascii=False).encode("utf-8")) for _, c in jobs) / 1024 / 1024
    if total_mb > MAX_BATCH_MB:
        print(_t('这一批约 {0:.0f}MB，超过了批量处理一批最多约 {1}MB 的限制，没有提交。把 batch/input/ 里的文件分成几批，一批一批交。', total_mb, MAX_BATCH_MB))
        return False

    # 估算输入花费（count_tokens 接口免费）
    print(_t('\n准备处理 {0} 个文件，模型 {1}（effort {2}），正在估算……', len(jobs), model, effort))
    samples = [p.name for p, _ in jobs if p.name.startswith("示例-")]
    if samples:     # 程序自带的示例文件：第一次用时容易忘了删，跟着一起处理（2026-12-02 审查发现）
        print(_t('（其中 {0} 是自带的示例文件，不想处理它就先删掉，再运行。）', '、'.join(samples)))
    in_tokens = 0
    for p, content in jobs[:50]:
        try:
            in_tokens += client.messages.count_tokens(
                model=model, system=system, messages=[{"role": "user", "content": content}]).input_tokens
        except anthropic.APIError:
            in_tokens += p.stat().st_size // 3
    if len(jobs) > 50:
        in_tokens = in_tokens * len(jobs) // 50
    avg_in = in_tokens // max(1, len(jobs))
    if not model_price(model):
        print(_t('价格表里没有 {0}，花费按最贵的模型估算和记账（实际以 Console 账单为准）。', model))
    price = price_for(model, avg_in)     # 按平均每份的长度取价格档
    est = worst = 0.0
    if price:
        # 输出也估进去：每份按输入长度估、至少 1000、至多 4000 token（输出价是输入的 5 倍，以前只估输入，预估常常只有实际的一两成）
        out_tokens = len(jobs) * min(4000, max(1000, avg_in))
        est = (in_tokens * price[0] + out_tokens * price[1]) / 1e6 * 0.5
        worst = (in_tokens * price[0] + len(jobs) * 16000 * price[1]) / 1e6 * 0.5
        print(_t('输入约 {0:,} token，输出估约 {1:,} token，合计约 ${2:.3f}（已按五折算）；每份都写到最长时最多约 ${3:.2f}', in_tokens, out_tokens, est, worst))
    print(_t('要求：{0}{1}', instructions[:120], '…' if len(instructions) > 120 else ''))
    # 每月、每日花费上限（和图形界面同一套设置）：这一批的估价也算进去（以前只看已经花的，剩 $1 也能交一批 $50 的）
    caps = load_settings()
    hit = ledger.spend_cap_hit(caps, extra=est)
    if hit:
        print(_t('{0}，没有提交。{1}', hit[1], hit[3]) if hit[0] == "ledger" else cap_message(hit[0], caps, est))
        return False
    if worst > est and ledger.spend_cap_hit(caps, extra=worst):
        # 2026-12-03 /audit 审旧版时提出：估价按输出跟输入一样长算，输出写得更长时，交上去的这一批取回后可能冲过上限
        print(_t('注意：按估价不会超过花费上限，但每份都写到最长（最多约 ${0:.2f}）时会超过。要稳妥的话少放几份，或者在图形界面的 设置 → 花费上限 里调高上限。', worst))
    if input(_t("确认提交吗？[y/N] ")).strip().lower() not in ("y", "yes", "是"):
        print(_t("已取消。"))
        return False

    mapping, requests = {}, []
    for i, (p, content) in enumerate(jobs):
        cid = f"file-{i:05d}"
        mapping[cid] = p.name
        requests.append(Request(
            custom_id=cid,
            params=MessageCreateParamsNonStreaming(
                model=model,
                max_tokens=16000,
                output_config={"effort": effort},
                system=system,
                messages=[{"role": "user", "content": content}],
            ),
        ))

    batch = client.messages.batches.create(requests=requests)
    print(_t('\n已提交（批次 {0}）。', batch.id))
    # 先存 state.json、再记账（2026-12-11 定时审查发现）：以前先记账，记账或写文件出错（杀毒软件锁着、磁盘满、
    # 正好按了 Ctrl+C）时 state.json 没写上，下次双击当成没有进行中的批次，重新交一遍、钱花两遍
    state = {
        "batch_id": batch.id, "model": model, "files": mapping, "est": est,
        "created": dt.datetime.now().isoformat(timespec="seconds"),
    }
    save_state(state)
    # 交上去就先按估价记一笔：图形界面、命令行版的每月每日上限马上算上它（以前要等取回结果才记，
    # 中间这段时间上限看不到这笔钱；再也不打开 batch.bat 的话就永远不记）。取回结果时按实际补差
    try:
        ledger.record("batch", batch.id, est, {}, model)
    except Exception as e:  # noqa: BLE001   记不上也不能让批次丢了：估价当 0，取回时按实际花费整笔记
        print(_t('（这笔估价没记进账本：{0}。取回结果时会按实际花费记上。）', e))
        state["est"] = 0.0
        try:
            save_state(state)
        except OSError:
            pass
    print(_t("可以关掉窗口，下次双击 batch.bat 会接着等结果。"))
    return True


def wait_and_collect(client: anthropic.Anthropic) -> None:
    state = load_state()
    if state is None:
        return
    batch_id, model, mapping = state["batch_id"], state["model"], state["files"]
    print(_t('等待批次 {0}（{1} 提交，{2} 个文件）。Ctrl+C 可以先退出，结果不会丢。', batch_id, state['created'], len(mapping)))

    while True:
        try:
            b = client.messages.batches.retrieve(batch_id)
        except anthropic.NotFoundError:
            # 换了 key / 工作区、或者超过 29 天：服务器上找不到了。以前每次打开都报同样的错，新的批次也交不了
            print(_t("服务器上找不到这个批次了（可能换了 API key、或者提交超过 29 天）。"))
            if input(_t("放弃这个批次、清掉记录吗？[y/N] ")).strip().lower() in ("y", "yes", "是"):
                STATE_FILE.unlink(missing_ok=True)
                print(_t("已清掉，可以交新的一批了（提交时按估价记的那笔花费保留着，实际扣没扣以网页上的账单为准）。"))
            return
        c = b.request_counts
        print(_t('  {0:%H:%M:%S} 状态 {1}：处理中 {2}，成功 {3}，失败 {4}', dt.datetime.now(), b.processing_status, c.processing, c.succeeded, c.errored))
        if b.processing_status == "ended":
            break
        time.sleep(30)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    total_cost, ok, problems = 0.0, 0, []
    usage_sum = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    for r in client.messages.batches.results(batch_id):
        name = mapping.get(r.custom_id, r.custom_id)
        if r.result.type == "succeeded":
            msg = r.result.message
            text = "\n".join(b.text for b in msg.content if b.type == "text").strip()
            reason = {"refusal": _t("模型拒绝处理这个文件"), "max_tokens": _t("输出太长被截断")}.get(msg.stop_reason, "")
            note = f"\n\n> [{reason}]" if reason else ""
            # 结果文件名保留原扩展名（a.pdf.md、a.txt.md），同名不同类型的文件不会互相覆盖
            (OUTPUT / f"{Path(name).name}.md").write_text(text + note, encoding="utf-8")
            cost = batch_price(model, msg.usage)
            total_cost += cost or 0
            u = msg.usage
            usage_sum["input"] += u.input_tokens
            usage_sum["output"] += u.output_tokens
            usage_sum["cache_read"] += u.cache_read_input_tokens or 0
            usage_sum["cache_write"] += u.cache_creation_input_tokens or 0
            ok += 1
            if reason:
                problems.append(f"{name}：{reason}")
        else:
            problems.append(f"{name}：{result_problem(r.result)}")

    # 同一批次在两个窗口里一起等结果（第一个窗口还开着，又双击了一次 batch.bat）：只让先拿到记录的那个记账。
    # 改名是原子的，另一个窗口再改就找不到文件了。以前两边都走到这里，这笔钱记两次（2026-12-01 助手审自己旧代码时提出）
    claimed = collecting_file()
    try:
        STATE_FILE.replace(claimed)
    except FileNotFoundError:
        print()
        print(_t('结果在 {0}。这一批已经由另一个 batch.bat 窗口取回并记过账了。', OUTPUT))
        return
    # 提交时已经按估价记过一笔：这里补上差额（实际比估价少就记负数），合起来就是实际花费
    diff = total_cost - float(state.get("est") or 0)
    if diff >= 0:
        ledger.record("batch", batch_id, diff, usage_sum, model)
    else:   # 估多了：用量照记，多记的钱单独记一行往回减（用量页把它当校准一类，不画成负的柱子）
        ledger.record("batch", batch_id, 0.0, usage_sum, model)
        # 退回的这笔记在提交那天（估价也是那天记的）。2026-12-11 定时审查发现：以前隔天取回时记在今天，
        # 把“今天已花”压成负数，每日上限被放宽；跨结算日取回也让新周期凭空多出额度
        try:
            when = dt.datetime.fromisoformat(state.get("created") or "")
        except ValueError:
            when = None
        ledger.record("adjust", batch_id, diff, {}, "批量处理估价多记", when=when)
    claimed.unlink(missing_ok=True)
    print(_t('\n完成：成功 {0} 个，结果在 {1}', ok, OUTPUT))
    print(_t('本批花费约 ${0:.4f}（五折后）。{1}', total_cost, ledger.cycle_summary()))
    if problems:
        print(_t("需要留意：\n  ") + "\n  ".join(problems))


def first_run() -> bool:
    """第一次用：建好 batch 文件夹和一份要求（按界面语言），打开给你放文件。这一次不提交、不花钱。
    以前这些放在安装包里：要求只有中文，自动更新还会把你改过的换回去（2026-12-31 发现）"""
    if INPUT.exists() or STATE_FILE.exists():
        return False
    INPUT.mkdir(parents=True)
    if not PROMPT_FILE.exists():
        PROMPT_FILE.write_text(_t("把这份文件总结成 3~5 条要点，每条一句话。最后用一句话说明这份文件适合谁看。") + "\n", encoding="utf-8")
    print(_t("第一次用，已经建好文件夹：{0}\n  1. 把要处理的文件放进 input\n  2. 在 prompt.txt 里写对每个文件做什么（现在写的是总结要点）\n  3. 再双击一次 batch.bat。提交前会先告诉你大约花多少钱", BATCH_DIR))
    if os.name == "nt":
        try:
            os.startfile(BATCH_DIR)
        except OSError:
            pass
    return True


def main() -> None:
    if first_run():
        return
    s = load_settings()
    require_api_key(s)
    for d in (INPUT, OUTPUT):
        d.mkdir(parents=True, exist_ok=True)
    client = api_client(s)
    if collecting_file().exists() and not STATE_FILE.exists():
        # 上次取回结果时中途断了（结果文件可能写好了，差额没记）。以前这个文件没人读，悄悄留着（2026-12-11 定时审查发现）
        print(_t('注意：上次取回结果时中途中断了，{0} 还留着。结果在 {1}；这一批的实际花费可能没补记，以网页上的账单为准。看完可以把这个文件删掉。\n', collecting_file().name, OUTPUT))
    try:
        if STATE_FILE.exists() or submit(client, s):
            wait_and_collect(client)
    except KeyboardInterrupt:
        # 还没交上去时按 Ctrl+C 以前也说“批次还在服务器上处理”（2026-12-11 定时审查发现）
        print(_t("\n先退出了。") + (_t("批次还在服务器上处理，下次双击 batch.bat 接着取结果。") if STATE_FILE.exists()
                             else _t("还没有提交，没有花钱。")))
    except anthropic.AuthenticationError:
        print(_t("API key 无效：在图形界面的 设置 里重新粘贴一下 key。"))
    except anthropic.APIConnectionError:
        print(_t("\n网络断了。") + (_t("批次还在服务器上处理，网络好了再双击 batch.bat 接着取结果。") if STATE_FILE.exists()
                             else _t("这一批还没有交上去，网络好了再双击 batch.bat。")))
    except anthropic.APIStatusError as e:
        if "credit balance" in str(e).lower():
            print(_t("API 额度不足：去 https://platform.claude.com/settings/billing 查看。"))
        elif is_workspace_error(str(e)):
            print(WORKSPACE_HELP)
        else:
            # 用和图形界面同一套中文说明（429 太忙、529 过载、模型名写错……），认不出的才显示原文（2026-12-11 定时审查发现）
            helped = api_error_help(str(e), getattr(e, "status_code", None))
            print(_t('API 报错：{0}', helped[0] if helped else e))


if __name__ == "__main__":
    os.system("")
    main()
