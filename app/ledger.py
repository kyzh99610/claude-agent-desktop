"""花费账本：把每一轮的花费记到 logs/usage.csv，并按账单周期汇总。

账单周期从每月 CYCLE_START_DAY 号开始（你的额度每月 2 号到账），
这里的数字是本机估算，实际以 Console 的 Cost 页面为准。
"""

from __future__ import annotations

import calendar
import contextlib
import csv
import datetime as dt
import math
import os
import threading
import time

from common import LOGS
from common import _t  # noqa: E402

USAGE_CSV = LOGS / "usage.csv"
PENDING_CSV = LOGS / "usage-pending.csv"   # usage.csv 被别的程序锁住时先记在这里，能写了自动并回去
_lock = threading.Lock()   # 账本可能被几个线程同时写
FIELDS = ["time", "tool", "session_id", "cost_usd", "input", "output", "cache_read", "cache_write", "models"]
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
# Excel 打开再保存会把时间改成本机的写法（还去掉秒）。2026-12-03 /audit 审旧版时实测：以前这些行整行丢掉，账本算成 $0
TIME_FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y")


def parse_time(s) -> dt.datetime:
    """账本里的时间：程序写的是 2026-12-03T09:48:00；Excel 存过的可能是 2026/12/3 9:48 或 12/3/2026 9:48。读不懂抛 ValueError"""
    s = str(s or "").strip()
    try:
        t = dt.datetime.fromisoformat(s)
        # 带时区的（别的程序写的 2026-12-03T09:48:00+08:00、…Z）：换成本机时间、去掉时区。
        # 以前和不带时区的时间比较时出错，这一行被悄悄跳过、少算钱（2026-12-05 审查发现）
        return t.astimezone().replace(tzinfo=None) if t.tzinfo else t
    except ValueError:
        pass
    for fmt in TIME_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(_t('读不懂的时间：{0}', s[:40]))


def parse_cost(v) -> float:
    """金额：空着算 0；nan、inf、读不懂的抛 ValueError（以前 nan 让合计变成 nan，上限永远不触发）"""
    x = float(str(v or 0).replace("$", "").replace(",", "").strip() or 0)
    if not math.isfinite(x):
        raise ValueError(_t('读不懂的金额：{0}', v))
    return x


def is_calibration(row: dict) -> bool:
    """按网页余额校准补记的那一笔。以前按“模型”一列写的“校准”两个字认：账本在 Excel 里存成 GBK 以后这两个字成了乱码，
    整笔校准差额被算进“今天”，每日上限被误拦（2026-12-03 /audit 审旧版时实测）。改按 tool=adjust、没有对话编号认"""
    return row.get("tool") == "adjust" and not (row.get("session_id") or "").strip()


@contextlib.contextmanager
def _file_lock(wait: float = 3.0):
    """跨程序的锁：界面、命令行版、批量处理可能同时记账。以前只有本程序里的线程锁，
    几个程序同时写时会丢行、出现重复的表头（2026-12-03 /audit 审旧版时实测，6 个程序各记 40 笔只剩 200 来笔）。
    等不到锁（另一个程序卡住了）就照常写：宁可有极小概率乱一行，也不让记账卡住"""
    try:
        import msvcrt
    except ImportError:          # 不是 Windows
        yield
        return
    f = None
    locked = False
    try:
        f = open(USAGE_CSV.with_name("usage.lock"), "a+b")     # 跟着账本放（几个程序同时记账时轮流来）
        deadline = time.monotonic() + wait
        while True:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
                break
            except OSError:
                if time.monotonic() > deadline:
                    break
                time.sleep(0.02)
    except OSError:
        pass
    try:
        yield
    finally:
        if f is not None:
            if locked:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            f.close()


def _cycle_day() -> int:
    """额度每月几号到账（1–31）。以前大于 28 一律当 28：30 号到账的，周期从 28 号就重新算了，
    旧周期最后两天的花费不算进旧上限。月份没那么多天时按月末算（见 cycle_start）"""
    try:
        return min(max(int(os.environ.get("CYCLE_START_DAY", "2")), 1), 31)
    except ValueError:
        return 2


def monthly_credit() -> float:
    try:
        v = float(os.environ.get("MONTHLY_CREDIT_USD", "200"))
        return v if 0 < v < float("inf") else 200.0      # 手改成 inf、nan、负数：按默认
    except ValueError:
        return 200.0


def cycle_start(today: dt.date | None = None) -> dt.date:
    today = today or dt.date.today()
    day = _cycle_day()
    eff = min(day, calendar.monthrange(today.year, today.month)[1])   # 这个月没有 31 号：月末那天到账
    if today.day >= eff:
        return today.replace(day=eff)
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return dt.date(year, month, min(day, calendar.monthrange(year, month)[1]))


def record(tool: str, session_id: str, cost: float, usage: dict | None = None, models: str = "",
           when: dt.datetime | None = None) -> None:
    """when：这一笔记在哪个时间（默认现在）。批量处理隔天取回、退回多记的估价时记回提交那天：
    以前记在取回那天，负数把“今天已花”压成负的，每日上限能被放宽到约 2 倍（2026-12-11 定时审查发现）"""
    usage = usage or {}
    try:
        cost = float(cost)
    except (TypeError, ValueError):
        return
    if not math.isfinite(cost):      # nan / inf 记进去以后整本账的合计都成了 nan，上限再也不触发
        return
    with _lock, _file_lock():
        _append(tool, session_id, cost, usage, models, when)


def _write_rows(path, rows: list[dict]) -> None:
    """往账本末尾追加。2026-12-03 /audit 审旧版时实测的几种情况：
    文件被清空成 0 字节：以前不写表头，下一笔被当成表头，之后每一笔都读不出；
    最后一行没有换行（手改过）：以前下一笔粘在它后面，两行都坏了；
    被另存成 UTF-16：以前往里追加 UTF-8，越写越坏，现在当成写不进去，先记到暂存文件"""
    head, tail = b"", b"\n"
    try:
        with path.open("rb") as f:
            head = f.read(2)
            if head:
                f.seek(-1, os.SEEK_END)
                tail = f.read(1)
    except FileNotFoundError:
        pass
    if head.startswith(UTF16_BOMS):
        raise OSError(_t('{0} 存成了 UTF-16', path.name))
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if not head:
            w.writeheader()
        elif tail not in (b"\n", b"\r"):
            f.write("\r\n")
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())       # 断电也不丢这一笔（花费上限靠它算）


def _read(path) -> list[dict]:
    """读一份账本；没有或者读不了就当空的。
    utf-8-sig：在 Excel 里把账本另存为“CSV UTF-8”，开头会多一个看不见的 BOM 字符，第一列的列名跟着变样；
    以前每一行都读不出时间，整本账算成 $0，每月、每日上限全部失效（2026-12-01 助手审自己旧代码时提出，实测）。
    errors="replace"：存成别的编码时中文那几列会乱，时间和金额都是英文数字，照样读得出，不会整个出错"""
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def ledger_problem() -> str | None:
    """账本读不懂的地方，给人看的一句话（哪里不对 + 怎么恢复）；都好返回 None。"""
    p = _ledger_problem()
    return _t('{0}，为了不超支先按到了上限处理。{1}', p[0], p[1]) if p else None


def _ledger_problem() -> tuple[str, str] | None:
    """（哪里不对，怎么恢复），都好返回 None。读不懂时花费上限按“已经到了”处理：
    以前读不懂的行直接跳过、读不了的文件当空的，账本算成 $0，每月、每日上限静默失效
    （2026-12-03 /audit 审旧版时实测：清空成 0 字节、Excel 改了时间写法、另存成 UTF-16、被独占打开、手写 nan，都是这样）"""
    for path in (USAGE_CSV, PENDING_CSV):
        name = f"logs\\{path.name}"
        try:
            with path.open("rb") as f:
                head = f.read(4)
        except FileNotFoundError:
            continue
        except OSError:
            return _t('账本 {0} 读不了（可能正被别的程序独占打开着）', name), _t("把那个程序关掉就恢复。")
        if not head:
            continue
        if head.startswith(UTF16_BOMS):
            return _t('账本 {0} 被另存成了 UTF-16 格式，读不懂', name), _t("用 Excel 打开它，另存为“CSV UTF-8（逗号分隔）”就恢复。")
        try:
            with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
                reader = csv.DictReader(f)
                cols = reader.fieldnames or []
                if "time" not in cols or "cost_usd" not in cols:
                    return (_t('账本 {0} 的第一行不是表头（可能被清空过、或者改过格式），读不懂', name),
                            _t("用记事本打开，在最前面补一行：") + ",".join(FIELDS) + _t(" 就恢复。"))
                bad = []
                for row in reader:
                    if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                        continue                         # 空行
                    try:
                        parse_time(row.get("time"))
                        parse_cost(row.get("cost_usd"))
                    except ValueError:
                        bad.append(reader.line_num)
        except OSError:
            return _t('账本 {0} 读不了（可能正被别的程序独占打开着）', name), _t("把那个程序关掉就恢复。")
        if bad:
            where = "、".join(str(n) for n in bad[:5]) + ("…" if len(bad) > 5 else "")
            return (_t('账本 {0} 有 {1} 行读不懂（第 {2} 行：时间或金额的写法不对）', name, len(bad), where),
                    _t("用记事本打开，改好或删掉这几行就恢复。"))
    return None


def _row_key(row: dict) -> tuple:
    return tuple(row.get(k) for k in FIELDS)


def _all_raw() -> list[dict]:
    """账本的全部记录：usage.csv 加上它被锁住期间暂记的那些。
    一模一样的行只算一次：暂存的记录并回 usage.csv 以后，暂存文件删不掉也清不掉（它自己也被 Excel 开着），
    或者两个程序同时把它并回去，以前之后每记一笔都会把暂存的再算一遍（实测 $6 记成 $11、再记一笔成 $17）。
    每一行都有精确到秒的时间、对话编号、精确到百万分之一美元的金额，真正不同的两笔不会一模一样"""
    seen, out = set(), []
    for row in _read(USAGE_CSV) + _read(PENDING_CSV):
        key = _row_key(row)
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


def _append(tool: str, session_id: str, cost: float, usage: dict, models: str,
            when: dt.datetime | None = None) -> None:
    row = {
        "time": (when or dt.datetime.now()).isoformat(timespec="seconds"),
        "tool": tool,
        "session_id": session_id,
        "cost_usd": f"{cost:.6f}",
        "input": usage.get("input", 0),
        "output": usage.get("output", 0),
        "cache_read": usage.get("cache_read", 0),
        "cache_write": usage.get("cache_write", 0),
        "models": models,
    }
    # usage.csv 正被 Excel 之类的程序打开（Windows 上写不进去）时，先记到暂存文件，能写了再并回去。
    # 以前直接出错：这一笔没记上，花费上限少算，界面还可能一直卡在“正在干活”
    had_pending = PENDING_CSV.exists()
    pending = _read(PENDING_CSV) if had_pending else []
    if pending:      # 上次并回去以后暂存文件没删掉：已经在 usage.csv 里的不再并一次
        have = {_row_key(r) for r in _read(USAGE_CSV)}
        pending = [r for r in pending if _row_key(r) not in have]
    try:
        _write_rows(USAGE_CSV, pending + [row])
    except OSError:
        _write_rows(PENDING_CSV, [row])
        return
    if had_pending:
        try:
            PENDING_CSV.unlink()
        except OSError:
            try:
                PENDING_CSV.write_text(",".join(FIELDS) + "\n", encoding="utf-8")   # 删不掉就清空，免得下次重复并入
            except OSError:
                pass   # 也清不掉（它自己也被别的程序开着）：留着，读的时候一模一样的行只算一次。以前这里出错，这一轮收尾跟着出错


def restored_cost(session_id: str | None, projects=None) -> tuple[float, dict] | None:
    """Claude 程序接着一个旧对话（重新连接、换模型 / 思考强度 / 上下文大小、从历史里打开）时，会从对话记录里
    恢复这个对话的累计花费和按模型的累计用量（最后一条 cost-state），之后报告的累计数从这里接着往上加（实测）。
    以前当成从 0 开始，把之前的花费又记了一遍。返回（累计美元, 按模型的累计用量），没有就返回 None。"""
    import json
    import re
    if not session_id or not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id):
        return None
    if projects is None:
        from common import CLAUDE_HOME
        projects = CLAUDE_HOME / "projects"
    # 同一个对话在几个项目文件夹里都有时取最新的那份（以前取找到的第一份，可能是旧的，2026-12-03 /audit 审旧版时实测）
    found = []
    for f in projects.glob(f"*/{session_id}.jsonl"):
        try:
            found.append((f.stat().st_mtime, f))
        except OSError:
            continue
    for _, f in sorted(found, key=lambda x: x[0], reverse=True):
        last = None
        try:
            with f.open(encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if '"cost-state"' in line:          # 先粗筛，再确认真的是这种记录
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(d, dict) and d.get("type") == "cost-state":
                            last = d
            if last:
                # 对话记录在沙盒能写的地方：Agent 写一条 1e300、负数、inf 的假记录，以前照记进账本，
                # 每月上限从此一直是满的（2026-12-13 定时审查发现）。不是正常数字的当成 0
                try:
                    total = float(last.get("totalCostUSD") or 0)
                except (TypeError, ValueError):
                    total = 0.0
                if not math.isfinite(total) or total < 0:
                    total = 0.0
                usage = last.get("modelUsage")
                return total, dict(usage) if isinstance(usage, dict) else {}
        except (OSError, ValueError):
            continue
    return None


def backfill_missing(tool: str, session_id: str, restored: float, model: str = "", limit: float = 0.0) -> float:
    """接着旧对话时：对话记录里 Claude 程序算的累计花费比本机账本里这个对话记的还多，差额就是没记上的钱
    （命令行版按 Ctrl+C 停下、界面后台被强行结束、断电，那一轮的结算没等到）。补记一行，返回补了多少。
    账本里这个对话还包括起标题、验收这些 Claude 程序之外的花费，平时只会比它多，不会误补。"""
    missing = round(restored - session_cost(session_id), 6)
    # limit：单个对话的花费上限。Claude 程序到了上限就停，正常补记不会超过它；超过的是对话记录被改过，
    # 最多按上限补（2026-12-13 定时审查发现：以前 Agent 写一条假记录就能让每月上限一直满着）
    if limit > 0:
        missing = min(missing, round(limit, 6))
    if missing > 0.01:
        record(tool, session_id, missing, {}, model)
        return missing
    return 0.0


def session_cost(session_id: str) -> float:
    """某个对话一共花了多少（包括帮手、自动起标题、目标验收等）。"""
    if not session_id:
        return 0.0
    total = 0.0
    for row in _all_raw():
        if row.get("session_id") == session_id:
            try:
                total += parse_cost(row.get("cost_usd"))
            except ValueError:
                continue
    return total


CALIBRATION = "校准"            # 按网页余额校准的那一笔：补的是整个周期的差额，不算进“今天花了多少”


def _spent_since(start: dt.datetime, skip_calibration: bool = False) -> float:
    total = 0.0
    for row in _all_raw():
        try:
            if skip_calibration and is_calibration(row):
                continue
            if parse_time(row["time"]) >= start:
                total += parse_cost(row["cost_usd"])
        except (KeyError, ValueError, TypeError):
            continue
    return total


def spent_this_cycle() -> float:
    return _spent_since(dt.datetime.combine(cycle_start(), dt.time.min))


def stamp() -> tuple:
    """账本文件有没有变（修改时间、大小）：界面据此及时刷新左下角的花费（别的窗口、命令行版花的钱也算）。"""
    out = []
    for p in (USAGE_CSV, PENDING_CSV):
        try:
            st = p.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def calibrate(actual_spent: float) -> float:
    """按网页（Console）上的数字校准：本周期实际花了 actual_spent，账本差多少就补记一笔（可以是负数）。
    本机只能估算、也看不到别的程序用同一个 key 的花费，校准以后上限和显示都按真实花费算。返回补记了多少。"""
    diff = round(actual_spent - spent_this_cycle(), 6)
    if abs(diff) >= 0.005:
        record("adjust", "", diff, {}, CALIBRATION)
    return diff


def spent_today() -> float:
    """今天（本机时间，从零点算起）这套程序花了多少。
    不算“按网页余额校准”补记的那一笔：它补的是整个周期的差额（以前算进今天，校准一下可能就把每日上限顶满了）。"""
    return _spent_since(dt.datetime.combine(dt.date.today(), dt.time.min), skip_calibration=True)


def spend_cap_hit(s: dict, extra: float = 0.0) -> tuple[str, str, str] | None:
    """每月、每天的花费上限（图形界面、命令行、批量处理共用）。extra：这一轮还没记进账本的花费。
    到了就返回（哪个上限 month/day，给人看的说明，简短原因），没到返回 None。每日上限是 0 表示不限。
    账本读不懂时返回 ("ledger", 说明, 原因)：说明里已经写了怎么恢复（见 ledger_problem）。"""
    problem = _ledger_problem()
    if problem:
        return "ledger", _t('{0}，花费上限没法算，先按到了上限处理', problem[0]), _t("账本读不懂"), problem[1]
    month, cap = spent_this_cycle(), s["monthly_cap"]
    if month + extra >= cap:
        return "month", _t('这个月已经花了约 ${0:.2f}，到了每月上限 ${1:g}', month + extra, cap), _t('到了每月花费上限 ${0:g}', cap)
    daily = s.get("daily_cap") or 0
    if daily:
        today = spent_today()
        if today + extra >= daily:
            return "day", _t('今天已经花了约 ${0:.2f}，到了每日上限 ${1:g}', today + extra, daily), _t('到了每日花费上限 ${0:g}', daily)
    return None


def cap_tail(hit, month: str, day: str) -> str:
    """上限到了以后接在说明后面的那句“怎么办”：每月 / 每日各一句；账本读不懂时是怎么恢复账本"""
    return hit[3] if hit[0] == "ledger" else month if hit[0] == "month" else day


# ---- 目标记录：每个目标做完（或停下）花了多少。开工前按它估“剩的钱够不够做完一个目标” ----
GOALS_LOG = LOGS / "goals.jsonl"
GOALS_PROJECTS = None            # 对话记录在哪（补记以前的目标用）；None = .claude-home/projects
FORECAST_KEEP, FORECAST_MIN = 10, 3     # 看这个模型最近 10 个做完的目标；不到 3 个不估


def record_goal(rec: dict) -> None:
    """目标结束（完成或停下）时记一行。点“继续目标”以后再结束会再记一行，按 id 以最后一行为准。"""
    import json
    goal_rows()                      # 第一次记之前先把以前的目标补记进来（文件一建好就不会再补）
    try:
        # 跨程序的锁也加上：以前只有线程锁，几个程序同时记时会丢行、写坏（2026-12-05 审查实测约 12%）
        with _lock, _file_lock(), GOALS_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def goal_rows() -> list[dict]:
    """所有目标（同一个 id 取最后一行），按结束时间排。还没有记录文件时先从以前的对话记录里补一份。"""
    import json
    if not GOALS_LOG.exists():
        backfill_goals()
    rows: dict[str, dict] = {}
    try:
        text = GOALS_LOG.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    # 只按真正的换行分行：目标文字里带 U+2028 时 splitlines 会拆开，这个目标就从列表里消失（2026-12-09 定时审查发现）
    for line in text.split("\n"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("id"):
            try:      # 手改坏的行（t、cost 不是数字）跳过。以前排序时出错，开工前估钱和之后记目标都静默失效（2026-12-03 /audit 审旧版时实测）
                d["t"] = float(d.get("t") or 0)
                d["cost"] = parse_cost(d.get("cost"))
            except (TypeError, ValueError):
                continue
            rows.pop(d["id"], None)
            rows[d["id"]] = d
    return sorted(rows.values(), key=lambda d: d["t"])


def backfill_goals() -> int:
    """有这个功能之前做过的目标：从对话记录里找出来（第一句话是“目标：……”的对话），花费按账本里这个对话的总数。
    不知道当时做没做完，状态记成 unknown；对话里目标之后接着聊的花费也算在里面，所以只是大概。返回补了几个。"""
    import json
    projects = GOALS_PROJECTS
    if projects is None:
        from common import CLAUDE_HOME
        projects = CLAUDE_HOME / "projects"
    by_session: dict[str, float] = {}
    for row in _all_raw():
        sid = row.get("session_id") or ""
        try:
            by_session[sid] = by_session.get(sid, 0.0) + parse_cost(row.get("cost_usd"))
        except ValueError:
            continue
    found = []
    for f in projects.glob("*/*.jsonl"):
        first = model = None
        try:
            with f.open(encoding="utf-8", errors="ignore") as fh:
                for n, line in enumerate(fh):
                    if n > 200:
                        break
                    # 先粗筛（不假定 JSON 里有没有空格），再按解析出来的 type 确认
                    if first is None and '"user"' in line or model is None and '"assistant"' in line:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        msg = d.get("message") if isinstance(d, dict) else None
                        if not isinstance(msg, dict):
                            continue
                        if d.get("type") == "user" and first is None:
                            c = msg.get("content")
                            first = c if isinstance(c, str) else " ".join(
                                str(x.get("text") or "") for x in (c if isinstance(c, list) else []) if isinstance(x, dict))
                        elif d.get("type") == "assistant" and model is None and str(msg.get("model") or "").startswith("claude"):
                            model = msg["model"]
                    if first is not None and model:
                        break
            if first and first.startswith("目标：") and model and by_session.get(f.stem, 0) > 0:
                rec = {"id": f.stem, "t": round(f.stat().st_mtime), "model": model, "status": "unknown",
                       "cost": round(by_session[f.stem], 5), "text": first[3:83].split("\n")[0], "src": "backfill"}
                if "请分头审" in first[:400]:
                    # /audit 的提示也以“目标：”开头：认出来单独算（一次约 $10，以前混进一般目标的估钱样本）
                    rec["kind"] = "audit"
                found.append(rec)
        except Exception:  # noqa: BLE001   某个对话记录读不了、格式怪：跳过它，别让开工前的估算整个失败
            continue
    found.sort(key=lambda d: d["t"])
    try:
        with _lock, GOALS_LOG.open("a", encoding="utf-8") as fh:
            for d in found:
                fh.write(json.dumps(d, ensure_ascii=False) + "\n")
    except OSError:
        return 0
    return len(found)


def goal_forecast(model: str, kind: str = "") -> dict | None:
    """这个模型最近做完的目标一般花多少：中间值、最少、最多。停下没做完的不算（花费只是一部分）。
    kind："audit" 只看 /audit 分头审代码（贵得多），空着只看一般目标。"""
    import statistics
    costs = [float(d.get("cost") or 0) for d in goal_rows()
             if d.get("model") == model and d.get("status") in ("done", "unknown") and (d.get("kind") or "") == kind]
    costs = [c for c in costs if c > 0][-FORECAST_KEEP:]
    if len(costs) < FORECAST_MIN:
        return None
    return {"n": len(costs), "median": statistics.median(costs), "low": min(costs), "high": max(costs), "costs": costs}


def cycle_summary() -> str:
    spent, credit = spent_this_cycle(), monthly_credit()
    pct = spent / credit * 100 if credit else 0
    start = cycle_start()
    line = _t("本周期（{0}起）本机估算已用 ${1:.2f} / ${2:.0f}（{3:.0f}%）",
              _t("{0}月{1}日", f"{start:%m}", f"{start:%d}"), spent, credit, pct)
    if pct >= 80:
        line += _t("\n  [提醒] 额度快用完了：可以在图形界面的 设置 里把默认模型换成 Sonnet，花费大约减半。")
    return line


def sum_model_usage(model_usage: dict | None) -> dict:
    """把 SDK 返回的按模型用量加总成一个字典。"""
    out = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    for u in (model_usage or {}).values():
        out["input"] += int(u.get("inputTokens", 0) or 0)
        out["output"] += int(u.get("outputTokens", 0) or 0)
        out["cache_read"] += int(u.get("cacheReadInputTokens", 0) or 0)
        out["cache_write"] += int(u.get("cacheCreationInputTokens", 0) or 0)
    return out


def cache_hit_rate(u: dict) -> float | None:
    total_in = u["input"] + u["cache_read"] + u["cache_write"]
    return u["cache_read"] / total_in if total_in else None


# ---------------------------------------------------------------------------
# 按模型记账（主模型和帮手用的是不同模型，分开记才能看清钱花在哪）
# ---------------------------------------------------------------------------

USAGE_KEYS = ("input", "output", "cache_read", "cache_write", "cost", "web")


def model_deltas(prev: dict, model_usage: dict | None) -> dict:
    """SDK 报告的是本会话按模型的累计用量；换算成本轮每个模型的增量。prev 会被更新。"""
    out = {}
    for model, u in (model_usage or {}).items():
        cur = {
            "input": int(u.get("inputTokens", 0) or 0),
            "output": int(u.get("outputTokens", 0) or 0),
            "cache_read": int(u.get("cacheReadInputTokens", 0) or 0),
            "cache_write": int(u.get("cacheCreationInputTokens", 0) or 0),
            "cost": float(u.get("costUSD", 0) or 0),
            "web": int(u.get("webSearchRequests", 0) or 0),
        }
        p = prev.get(model)
        d = {k: (cur[k] - p[k]) if p and cur[k] >= p[k] else cur[k] for k in USAGE_KEYS}
        prev[model] = cur
        if any(d.values()):
            out[model] = d
    return out


def sum_deltas(deltas: dict) -> dict:
    out = {k: 0 for k in USAGE_KEYS}
    for d in deltas.values():
        for k in USAGE_KEYS:
            out[k] += d.get(k, 0)
    return out


def record_models(tool: str, session_id: str, deltas: dict, fallback_cost: float = 0.0) -> None:
    """每个模型记一行。SDK 没给出按模型花费时，退回按总额记一行。"""
    if deltas and sum(d["cost"] for d in deltas.values()) > 0:
        for model, d in deltas.items():
            record(tool, session_id, d["cost"], d, model)
        gap = round(fallback_cost - sum(d["cost"] for d in deltas.values()), 6)
        if gap > 0.001:      # 总价比按模型加起来多：差额也记上（以前只记明细，少记了，2026-12-03 /audit 审旧版时提出）
            record(tool, session_id, gap, {}, "")
    elif deltas:
        model = max(deltas, key=lambda m: deltas[m]["input"] + deltas[m]["output"])
        record(tool, session_id, fallback_cost, sum_deltas(deltas), model)
    elif fallback_cost:
        record(tool, session_id, fallback_cost, {}, "")


def _tok(v) -> int:
    """token 数读不出来（手改过账本，写成“1,234”之类）按 0 算：这一行的钱照样算上。
    以前整行被丢掉，用量页的“已用”就比左下角少（两边对同一行的处理不一样）"""
    try:
        return int(float(str(v or 0).replace(",", "")))
    except (ValueError, OverflowError):      # “inf” 转整数是 OverflowError
        return 0


def _rows() -> list[dict]:
    rows = []
    for r in _all_raw():
        try:
            rows.append({
                "time": parse_time(r["time"]),
                "tool": r.get("tool") or "",
                "session_id": r.get("session_id") or "",
                "cost": parse_cost(r.get("cost_usd")),
                "input": _tok(r.get("input")),
                "output": _tok(r.get("output")),
                "cache_read": _tok(r.get("cache_read")),
                "cache_write": _tok(r.get("cache_write")),
                "model": (r.get("models") or "").split(",")[0].strip() or "其他",
            })
        except (KeyError, ValueError, TypeError):
            continue
    return rows


def _next_cycle(start: dt.date) -> dt.date:
    year, month = (start.year, start.month + 1) if start.month < 12 else (start.year + 1, 1)
    return dt.date(year, month, min(_cycle_day(), calendar.monthrange(year, month)[1]))


def usage_report(days, titles: dict | None = None) -> dict:
    """给用量面板用的汇总。days: "cycle"（本账单周期）/ 整数天数 / None（全部）。"""
    from common import PRICES, cache_write_mult, model_key

    titles = titles or {}
    today = dt.date.today()
    if days == "cycle":
        start_date = cycle_start(today)
    elif days is None:
        start_date = None
    else:
        start_date = today - dt.timedelta(days=int(days) - 1)
    all_rows = _rows()
    rows = [r for r in all_rows if start_date is None or r["time"].date() >= start_date]

    def blank() -> dict:
        return {"cost": 0.0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "calls": 0}

    def add(acc: dict, r: dict) -> None:
        for k in ("cost", "input", "output", "cache_read", "cache_write"):
            acc[k] += r[k]
        acc["calls"] += 1

    totals, by_model, by_tool, daily = blank(), {}, {}, {}
    adjust = 0.0
    for r in rows:
        if r["tool"] == "adjust":
            # 按网页余额校准、重复记账修正：算进合计，不当成一个模型，也不画进每天的柱子
            # （以前大白话会写“钱主要花在 校准（58%）”；往回减的负数让柱状图画到图外）
            adjust += r["cost"]
            totals["cost"] += r["cost"]
            add(by_tool.setdefault(r["tool"], blank()), r)
            continue
        add(totals, r)
        add(by_model.setdefault(r["model"], blank()), r)
        add(by_tool.setdefault(r["tool"], blank()), r)
        day = daily.setdefault(r["time"].date().isoformat(), {})
        day[r["model"]] = day.get(r["model"], 0.0) + r["cost"]

    first = start_date or min((r["time"].date() for r in rows), default=today)
    chart_clipped = first < today - dt.timedelta(days=89)     # 图最多画 90 天：更早的算进合计、不在图上，页面上要说一声
    first = max(first, today - dt.timedelta(days=89))
    days_list = []
    d = first
    while d <= today:
        days_list.append({"date": d.isoformat(), "models": daily.get(d.isoformat(), {})})
        d += dt.timedelta(days=1)

    models = []
    saved_by_cache = 0.0
    model_sum = sum(u["cost"] for u in by_model.values())
    for m, u in sorted(by_model.items(), key=lambda kv: -kv[1]["cost"]):
        tokens = u["input"] + u["output"] + u["cache_read"] + u["cache_write"]
        p = PRICES.get(model_key(m) or "")   # 模型名可能带日期后缀；claude-sonnet-5-50 这种别的型号不算
        if p:
            saved_by_cache += u["cache_read"] * (p[0] - p[2]) / 1e6
        models.append({**u, "model": m, "tokens": tokens, "hit": cache_hit_rate(u),
                       "share": u["cost"] / model_sum if model_sum > 0 else 0,
                       "per_mtok": u["cost"] / tokens * 1e6 if tokens else None})

    prices = []
    for m, (p_in, p_out, p_cr) in PRICES.items():
        p_cw = p_in * cache_write_mult()
        what_if = (totals["input"] * p_in + totals["output"] * p_out + totals["cache_read"] * p_cr
                   + totals["cache_write"] * p_cw) / 1e6
        prices.append({"model": m, "input": p_in, "output": p_out, "cache_read": p_cr, "cache_write": p_cw,
                       "per_dollar": {"input": 1e6 / p_in, "output": 1e6 / p_out, "cache_read": 1e6 / p_cr},
                       "what_if": what_if})

    cs = cycle_start(today)
    nxt = _next_cycle(cs)
    elapsed = max((today - cs).days + 1, 1)
    length = (nxt - cs).days
    spent = sum(r["cost"] for r in all_rows if r["time"].date() >= cs)
    credit = monthly_credit()

    recent = [{
        "time": r["time"].isoformat(timespec="seconds"), "tool": r["tool"], "model": r["model"],
        "input": r["input"], "output": r["output"], "cache_read": r["cache_read"], "cache_write": r["cache_write"],
        "cost": r["cost"], "title": titles.get(r["session_id"], ""),
    } for r in sorted(rows, key=lambda r: r["time"], reverse=True)[:100]]

    return {
        "range_start": start_date.isoformat() if start_date else None,
        "problem": ledger_problem(),          # 账本有读不懂的地方：用量页上方说清楚（花费上限这时按到了处理）
        "totals": {**totals, "hit": cache_hit_rate(totals),
                   # 批量处理那几行记的是批次号，不是对话（以前算成“对话”）
                   "sessions": len({r["session_id"] for r in rows if r["session_id"] and r["tool"] not in ("batch", "adjust")}),
                   # “平均每笔”只按真实记的那几笔算：校准补的差额不算一笔（以前 2 笔共 $15、校准后显示平均每笔 $50）
                   "call_cost": totals["cost"] - adjust,
                   "saved_by_cache": saved_by_cache},
        "models": models,
        "adjust": round(adjust, 4),
        "tools": [{"tool": t, **u} for t, u in sorted(by_tool.items(), key=lambda kv: -kv[1]["cost"])],
        "daily": days_list,
        "chart_clipped": chart_clipped,
        "prices": prices,
        "recent": recent,
        "cycle": {"start": cs.isoformat(), "next": nxt.isoformat(), "spent": spent, "credit": credit,
                  "elapsed": elapsed, "length": length, "projected": spent / elapsed * length,
                  "remaining": max(credit - spent, 0.0)},
    }
