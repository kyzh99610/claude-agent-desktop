"""请求明细（参考 OpenRouter 的 Activity 页）：从 Claude 程序自己保存的对话记录里，读出每一次发给模型的请求。

每次请求一条：什么时候、哪个对话、主对话还是帮手、用的模型和思考强度、上下文多大、缓存读了多少写了多少、
输出多少（其中思考多少）、联网搜索几次、等了多久、为什么停下、花了多少钱（按官方价格估算，缓存写按真实的
1 小时 / 5 分钟档位算）。网络或接口出错、自动重试的记录也列出来。

只读文件，不发任何请求。每个记录文件按“修改时间 + 大小”缓存，没变就不重新解析。
"""
from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path

from common import CLAUDE_HOME, cache_write_mult, model_price
from common import _t  # noqa: E402

PROJECTS = CLAUDE_HOME / "projects"
SEARCH_PRICE = 0.01          # 联网搜索：每 1000 次 10 美元（网页读取不另收费，只算 token）

_cache: dict[str, tuple] = {}
_lock = threading.Lock()


def _epoch(s) -> float | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _who(src: str | None, sidechain: bool) -> str:
    """main = 主对话；其他 = 帮手的名字（scout 等）。"""
    if src and src.startswith("agent:"):
        return src.rsplit(":", 1)[-1] or "agent"
    return "agent" if sidechain else "main"


def cost_parts(r: dict) -> dict | None:
    """一次请求各部分的花费（美元）。不认识的模型返回 None。"""
    p = model_price(r["model"], r["in"] + r["cr"] + r["cw"])
    if not p:
        return None
    w1h, w5m = r.get("w1h"), r.get("w5m")
    if w1h is None and w5m is None:          # 老记录没有细分：主对话按设置估，帮手是 5 分钟
        w1h, w5m = (r["cw"], 0) if r["who"] == "main" and cache_write_mult() == 2.0 else (0, r["cw"])
    w1h, w5m = int(w1h or 0), int(w5m or 0)
    rest = max(0, r["cw"] - w1h - w5m)       # 细分加起来不够总数时，剩下的按 5 分钟算
    return {"in": r["in"] * p[0] / 1e6, "w1h": w1h * 2.0 * p[0] / 1e6, "w5m": (w5m + rest) * 1.25 * p[0] / 1e6,
            "cr": r["cr"] * p[2] / 1e6, "out": r["out"] * p[1] / 1e6, "search": r["search"] * SEARCH_PRICE}


def parse_file(path: Path) -> tuple[list[dict], list[dict], tuple[str, float] | None]:
    """一个记录文件里的（请求列表, 事件列表, 这个对话的累计花费）。
    同一条回复会分几行写（每个内容块一行），按消息 id 合并取最后一行。
    事件：出错重试（error）和压缩（compact）。压缩总结的请求 Claude 程序不写进记录，没法逐条列出花费，
    只能拿它自己记的累计花费（最后一条 cost-state）减去逐条列出的，算出“没逐条记录的”有多少。"""
    reqs: dict[str, dict] = {}
    first: dict[str, float | None] = {}
    last: dict[str, dict] = {}
    errors: list[dict] = []
    cost_state: tuple[str, float] | None = None
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return [], [], None
    # 只按真正的换行分行：splitlines 还会在 U+2028 这些字符处断开，那一行就解析失败、少算钱（2026-12-09 定时审查发现）
    for line in text.split("\n"):
        # 先按字符串粗筛，跳过占大头的请求原文等行，不用每行都解析 JSON
        if '"type":"assistant"' in line:
            kind = "assistant"
        elif '"type":"api-request"' in line:
            kind = "api-request"
        elif '"subtype":"api_error"' in line:
            kind = "api_error"
        elif '"subtype":"compact_boundary"' in line:
            kind = "compact"
        elif '"type":"cost-state"' in line:
            kind = "cost"
        else:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if kind == "api-request" and d.get("type") == "api-request" and d.get("id"):
            reqs[d["id"]] = d
        elif kind == "assistant" and d.get("type") == "assistant":
            m = d.get("message") or {}
            mid = m.get("id")
            if not mid or m.get("model") in (None, "<synthetic>") or not m.get("usage"):
                continue
            first.setdefault(mid, _epoch(d.get("timestamp")))
            last[mid] = d
        elif kind == "api_error" and d.get("type") == "system" and d.get("subtype") == "api_error":
            e = d.get("error") or {}
            errors.append({
                "kind": "error", "t": _epoch(d.get("timestamp")), "sid": d.get("sessionId") or "",
                "who": "agent" if d.get("isSidechain") else "main",
                "msg": str(e.get("formatted") or e.get("message") or _t("出错"))[:300],
                "status": _num(e.get("status")), "retry": _num(d.get("retryAttempt")),
                "max_retries": _num(d.get("maxRetries")), "retry_ms": _num(d.get("retryInMs")),
            })
        elif kind == "compact" and d.get("type") == "system" and d.get("subtype") == "compact_boundary":
            cm = d.get("compactMetadata") or d.get("compact_metadata") or {}
            errors.append({
                "kind": "compact", "t": _epoch(d.get("timestamp")), "sid": d.get("sessionId") or "",
                "who": "agent" if d.get("isSidechain") else "main", "trigger": cm.get("trigger") or "",
                "pre": _num(cm.get("preTokens") or cm.get("pre_tokens")),
                "post": _num(cm.get("postTokens") or cm.get("post_tokens")), "ms": _num(cm.get("durationMs")),
            })
        elif kind == "cost" and d.get("type") == "cost-state" and d.get("sessionId"):
            try:
                cost_state = (d["sessionId"], float(d.get("totalCostUSD") or 0))
            except (TypeError, ValueError):
                pass
    out = []
    for mid, d in last.items():
        m = d["message"]
        u = m.get("usage") or {}
        cc = u.get("cache_creation") or {}
        st = u.get("server_tool_use") or {}
        rq = reqs.get(d.get("requestRef") or "")
        t0 = _epoch(rq.get("timestamp")) if rq else None
        t_first, t_last = first.get(mid), _epoch(d.get("timestamp"))
        src = rq.get("querySource") if rq else None
        r = {
            "kind": "req", "id": mid, "rid": d.get("requestRef") or "", "sid": d.get("sessionId") or "",
            "who": _who(src, bool(d.get("isSidechain"))), "src": src,
            "model": m.get("model"), "requested": d.get("requestedModel") or "", "effort": d.get("effort") or "",
            "in": int(u.get("input_tokens") or 0), "cr": int(u.get("cache_read_input_tokens") or 0),
            "cw": int(u.get("cache_creation_input_tokens") or 0),
            "w1h": _num(cc.get("ephemeral_1h_input_tokens")) if cc else None,
            "w5m": _num(cc.get("ephemeral_5m_input_tokens")) if cc else None,
            "out": int(u.get("output_tokens") or 0),
            "think": int((u.get("output_tokens_details") or {}).get("thinking_tokens") or 0),
            "search": int(st.get("web_search_requests") or 0), "fetch": int(st.get("web_fetch_requests") or 0),
            "stop": m.get("stop_reason"), "tier": u.get("service_tier"), "geo": u.get("inference_geo"),
            "speed": u.get("speed"),
            "t": t0 or t_first or t_last,
            # 记录是每个内容块写完才落一行，所以“首段”是第一块内容写完的时间（比首字晚一点）
            "first": round(t_first - t0, 2) if t0 and t_first and t_first >= t0 else None,
            "latency": round(t_last - t0, 2) if t0 and t_last and t_last >= t0 else None,
        }
        r["ctx"] = r["in"] + r["cr"] + r["cw"]
        parts = cost_parts(r)
        r["parts"] = {k: round(v, 8) for k, v in parts.items()} if parts else None
        r["cost"] = round(sum(parts.values()), 8) if parts else 0.0
        p = model_price(r["model"], r["ctx"])
        r["price"] = list(p) if p else None
        r["saved"] = round(r["cr"] * (p[0] - p[2]) / 1e6, 8) if p else 0.0
        r["tps"] = round(r["out"] / r["latency"], 1) if r["latency"] else None
        out.append(r)
    return out, errors, cost_state


def _num(v):
    """记录文件里本该是数字的字段：不是数字就当没有（记录文件 Agent 写得到，以前原样交给页面，
    塞一段 HTML 进去，打开“请求明细”就会显示出来，2026-12-13 安全测试）"""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def load_all(root: Path | None = None, totals: dict | None = None) -> tuple[list[dict], list[dict]]:
    """所有记录文件里的请求和事件（包括帮手的记录 subagents/*.jsonl）。
    totals：传一个字典进来，会填上每个对话 Claude 程序自己记的累计花费。"""
    root = root or PROJECTS
    reqs, errors, seen = [], [], set()
    try:
        files = list(root.rglob("*.jsonl"))
    except OSError:
        files = []
    with _lock:
        alive = set()
        for f in files:
            key = str(f)
            alive.add(key)
            try:
                st = f.stat()
            except OSError:
                continue
            stamp = (st.st_mtime_ns, st.st_size)
            hit = _cache.get(key)
            if not hit or hit[0] != stamp:
                rs, es, cs = parse_file(f)
                hit = (stamp, rs, es, cs)
                _cache[key] = hit
            if totals is not None and hit[3]:
                totals[hit[3][0]] = max(totals.get(hit[3][0], 0.0), hit[3][1])
            for r in hit[1]:
                if r["id"] not in seen:      # 万一同一条回复出现在两个文件里（恢复对话时），只算一次
                    seen.add(r["id"])
                    reqs.append(r)
            errors.extend(hit[2])
        for k in list(_cache):
            if k not in alive:
                del _cache[k]
    return reqs, errors


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))], 2)


def query(start: float | None = None, model: str = "", who: str = "", sid: str = "", kind: str = "",
          offset: int = 0, limit: int = 50, titles: dict | None = None, root: Path | None = None) -> dict:
    """筛选后的汇总 + 一页明细（新的在前）。
    start：只要这个时间（秒）之后的；who：main / agent / 帮手名字；kind：error = 只看出错。
    titles：{对话 id: {"title":…, "hidden":bool}}。"""
    titles = titles or {}
    totals: dict[str, float] = {}
    reqs, errors = load_all(root, totals)
    in_range = [r for r in reqs if r["t"] and (start is None or r["t"] >= start)]
    err_range = [e for e in errors if e["t"] and (start is None or e["t"] >= start)]

    def who_ok(w: str) -> bool:
        if not who:
            return True
        if who == "agent":                   # 所有帮手
            return w != "main"
        return w == who

    def keep(r):
        if model and r.get("model") != model:
            return False
        return who_ok(r["who"]) and (not sid or r["sid"] == sid)
    sel = [r for r in in_range if keep(r)]
    # 出错和压缩只分得出主对话 / 帮手，没有模型：按模型筛选时不列
    # 按某个帮手的名字筛选时也不列：记录里分不出是哪个帮手的
    sel_ev = [e for e in err_range if not model and who in ("", "main", "agent")
              and (not who or (who == "main") == (e["who"] == "main")) and (not sid or e["sid"] == sid)]
    sel_err = [e for e in sel_ev if e["kind"] == "error"]
    sel_cmp = [e for e in sel_ev if e["kind"] == "compact"]

    # 没逐条记录的花费（主要是压缩总结的请求）：Claude 程序自己记的对话累计花费 - 逐条列出的（这个对话所有时间的）。
    # 只能按对话算，所以按模型 / 帮手筛选时不算；按时间筛选时，算进“所选时间里有请求”的对话（约数）
    unitemized = 0.0
    if not model and not who:
        listed: dict[str, float] = {}
        for r in reqs:
            listed[r["sid"]] = listed.get(r["sid"], 0.0) + r["cost"]
        for s_id in {r["sid"] for r in sel} | {e["sid"] for e in sel_cmp}:
            gap = totals.get(s_id, 0.0) - listed.get(s_id, 0.0)
            if gap > 0.002:                          # 小于 0.2 美分的是四舍五入的差别
                unitemized += gap

    parts = {"in": 0.0, "w1h": 0.0, "w5m": 0.0, "cr": 0.0, "out": 0.0, "search": 0.0}
    for r in sel:
        for k, v in (r["parts"] or {}).items():
            parts[k] += v
    ctx = sum(r["ctx"] for r in sel)
    lat = [r["latency"] for r in sel if r["latency"] is not None]
    firsts = [r["first"] for r in sel if r["first"] is not None]
    lat_out = sum(r["out"] for r in sel if r["latency"])
    by_model: dict[str, dict] = {}
    for r in sel:
        b = by_model.setdefault(r["model"], {"model": r["model"], "count": 0, "cost": 0.0, "cr": 0, "ctx": 0, "out": 0,
                                             "lat": 0.0, "lat_n": 0})
        b["count"] += 1
        b["cost"] += r["cost"]
        b["cr"] += r["cr"]
        b["ctx"] += r["ctx"]
        b["out"] += r["out"]
        if r["latency"] is not None:
            b["lat"] += r["latency"]
            b["lat_n"] += 1
    models_out = []
    for b in sorted(by_model.values(), key=lambda x: -x["cost"]):
        models_out.append({"model": b["model"], "count": b["count"], "cost": round(b["cost"], 6),
                           "hit": round(b["cr"] / b["ctx"], 3) if b["ctx"] else None,
                           "ctx_avg": round(b["ctx"] / b["count"]), "out": b["out"],
                           "lat_avg": round(b["lat"] / b["lat_n"], 2) if b["lat_n"] else None})
    summary = {
        "count": len(sel), "errors": len(sel_err), "compacts": len(sel_cmp), "unitemized": round(unitemized, 6),
        "cost": round(sum(r["cost"] for r in sel), 6),
        "parts": {k: round(v, 6) for k, v in parts.items()}, "saved": round(sum(r["saved"] for r in sel), 6),
        "hit": round(sum(r["cr"] for r in sel) / ctx, 3) if ctx else None,
        "ctx_avg": round(ctx / len(sel)) if sel else 0, "ctx_max": max((r["ctx"] for r in sel), default=0),
        "out": sum(r["out"] for r in sel), "think": sum(r["think"] for r in sel),
        "search": sum(r["search"] for r in sel), "fetch": sum(r["fetch"] for r in sel),
        "lat_avg": round(sum(lat) / len(lat), 2) if lat else None, "lat_p50": _pct(lat, 0.5), "lat_p90": _pct(lat, 0.9),
        "first_p50": _pct(firsts, 0.5),
        "tps": round(lat_out / sum(lat), 1) if lat and sum(lat) else None,
        "by_model": models_out,
        "main": sum(1 for r in sel if r["who"] == "main"), "agent": sum(1 for r in sel if r["who"] != "main"),
    }

    # 筛选项：所选时间里出现过的模型、帮手、对话（对话按最近一次请求排）
    sessions: dict[str, dict] = {}
    for r in in_range:
        s = sessions.setdefault(r["sid"], {"id": r["sid"], "count": 0, "cost": 0.0, "last": 0.0})
        s["count"] += 1
        s["cost"] += r["cost"]
        s["last"] = max(s["last"], r["t"])
    for s in sessions.values():
        info = titles.get(s["id"]) or {}
        s["title"] = info.get("title") or ""
        s["hidden"] = bool(info.get("hidden"))
        s["cost"] = round(s["cost"], 6)
    facets = {
        "models": sorted({r["model"] for r in in_range}),
        "who": sorted({r["who"] for r in in_range if r["who"] != "main"}),
        "sessions": sorted(sessions.values(), key=lambda s: -s["last"])[:200],
    }

    rows = sel_err if kind == "error" else sel + sel_err + sel_cmp
    rows = sorted(rows, key=lambda r: -(r["t"] or 0))
    offset, limit = max(0, int(offset)), max(1, min(200, int(limit)))
    page = [{**r, "title": (titles.get(r["sid"]) or {}).get("title") or "",
             "hidden": bool((titles.get(r["sid"]) or {}).get("hidden"))} for r in rows[offset:offset + limit]]

    # 只看一个对话时：按时间顺序给出每次请求的花费，画“这个对话每次请求花多少”
    series = None
    if sid:
        chron = sorted(sel, key=lambda r: r["t"])[-400:]
        series = [{"t": r["t"], "model": r["model"], "who": r["who"], "cost": r["cost"], "ctx": r["ctx"],
                   "cr": r["cr"], "cw": r["cw"], "out": r["out"], "parts": r["parts"]} for r in chron]
    return {"summary": summary, "rows": page, "total": len(rows), "offset": offset, "facets": facets, "series": series}
