(() => {
  'use strict';

  // ------------------------------------------------------------------ 基础
  const $ = (s, el = document) => el.querySelector(s);
  const TOKEN = $('meta[name="token"]').content;
  const VERSION = $('meta[name="version"]').content;

  // 界面语言（2026-12-12，多语言）：中文是原文；别的语言按 i18n/<语言>.js 查，这一句没翻的退回英文，再没有才显示中文。
  // T('中文')：普通文字；L`中文 ${x}`：带变量的文字，查表用的是把 ${…} 换成 {0}、{1}… 的那句
  const LANG = ($('meta[name="lang"]') || {}).content || 'zh';
  const I18N = window.I18N || {};
  const DICTS = LANG === 'zh' ? [] : LANG === 'en' ? [I18N.en || {}] : [I18N[LANG] || {}, I18N.en || {}];
  const EN_DICT = I18N.en || {};
  const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  // 译文里的标签只能是中文原文里有的（title、提示这些属性里的字可以翻）：对照表是别人也能改的文件（比如提交翻译修改），
  // 混进按钮、样式、跳转这类东西时不用这一句，退回下一种语言（2026-12-13 安全测试）
  const SHAPES = (s) => (s.match(/<[^<>]*>?/g) || []).map((t) => t.replace(/\b(title|placeholder|aria-label|alt|data-tip)="[^"]*"/g, '$1=""'));
  const FITS = DICTS.map(() => new Map());
  function fits(i, k) {
    const v = DICTS[i][k];
    if (typeof v !== 'string' || !v) return false;
    if (!v.includes('<')) return true;
    let ok = FITS[i].get(k);
    if (ok === undefined) {
      const have = SHAPES(k);
      ok = SHAPES(v).every((t) => { const j = have.indexOf(t); if (j < 0) return false; have.splice(j, 1); return true; });
      FITS[i].set(k, ok);
    }
    return ok;
  }
  const pick = (k) => { for (let i = 0; i < DICTS.length; i++) if (hasOwn(DICTS[i], k) && fits(i, k)) return DICTS[i]; return null; };
  // 同一个中文在别的语言里要不同说法时：按编号查（@xxx），中文界面和查不到时用 zh
  const TX = (id, zh) => { const d = pick(id); return d ? d[id] : zh; };
  // 日期、数字按各语言的习惯写（Intl）；中文界面还是原来的写法（万、亿、12月3日）
  const LOCALE = { zh: 'zh-CN', 'zh-TW': 'zh-TW', en: 'en-US', ja: 'ja-JP', ko: 'ko-KR', es: 'es-ES', fr: 'fr-FR', de: 'de-DE', ru: 'ru-RU', pt: 'pt-BR' }[LANG] || 'en-US';
  const COMPACT = new Intl.NumberFormat(LOCALE, { notation: 'compact', maximumFractionDigits: 1 });   // 12.3K、1.2万、4.5M
  // 英文的单复数：“1 steps” → “1 step”（只认这些词，$1、11 不算）
  const ONE_RE = /(^|[^\d.,$])1 (step|tool call|call|file|chat|item|time|request|record|day|hour|minute|second|turn|token|round|reviewer|checker|check|place|change|folder|skill|tool|message|line|error|session|goal|helper|problem|issue|finding|server|row|attempt|question|task|part|page|result|snapshot)s\b/g;
  const one = (s) => s.replace(ONE_RE, '$11 $2');
  // 别的有单复数的语言：对照表里的 "@one" 写着“复数=单数|……”（德语 Schritte=Schritt），数字是 1 时换成单数
  const ONE_LOCAL = (() => {
    const d = LANG !== 'en' && DICTS.length && hasOwn(DICTS[0], '@one') ? DICTS[0]['@one'] : '';
    if (!d) return null;
    const m = new Map(d.split('|').map((p) => p.split('=')).filter((p) => p.length === 2 && p[0] && p[1]));
    const alt = [...m.keys()].sort((a, b) => b.length - a.length).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
    return alt ? { m, re: new RegExp(`(^|[^\\d.,$])1 (${alt})(?![\\p{L}-])`, 'gu') } : null;
  })();
  const oneLocal = (s) => (ONE_LOCAL ? s.replace(ONE_LOCAL.re, (all, pre, w) => `${pre}1 ${ONE_LOCAL.m.get(w)}`) : s);
  const fill = (s, vals) => s.replace(/\{(\d+)\}/g, (m, i) => (+i < vals.length ? String(vals[+i]) : m));
  // 查一条：有译文就换（英文、别的语言各自处理单复数）；查不到就用中文原文
  function look(key, vals, attr) {
    const d = pick(key);
    if (!d) return fill(key, vals);
    const v = attr ? d[key].replace(/"/g, '&quot;') : d[key];
    const out = fill(v, vals);
    return d === EN_DICT ? one(out) : oneLocal(out);
  }
  // 带块级 HTML 的文字一块一块翻（切法见 i18n-split.js）：改布局、改样式不会让翻译对不上。切好的结果按原文缓存
  const PARTS = new Map();
  function tr(src, vals) {
    let parts = null;
    if (src.includes('<') && window.I18N_SPLIT) {
      parts = PARTS.get(src);
      if (parts === undefined) { parts = window.I18N_SPLIT.split(src); PARTS.set(src, parts); }
    }
    if (!parts) return look(src, vals, false);
    let out = '';
    for (const p of parts) out += p.key === undefined ? fill(p.lit, vals) : look(p.key, p.map.map((g) => vals[g]), p.attr);
    return out;
  }
  const T = (s) => (DICTS.length ? tr(s, []) : s);
  function L(strs, ...vals) {
    if (!DICTS.length) {
      let s = strs[0];
      for (let i = 0; i < vals.length; i++) s += String(vals[i]) + strs[i + 1];
      return s;
    }
    let key = strs[0];
    for (let i = 0; i < vals.length; i++) key += '{' + i + '}' + strs[i + 1];
    return tr(key, vals);
  }
  // 代码里拼句子用的标点、引号：按语言查（中文是全角）
  const PUNCT = { colon: T('：'), semi: T('；'), list: T('、'), comma: T('，') };
  const Q = (s) => TX('@quote.open', '“') + s + TX('@quote.close', '”');
  // index.html 里写死的中文（按钮、提示、占位文字）：别的语言时一次换掉
  function translateStatic(root) {
    if (!DICTS.length) return;
    document.documentElement.lang = LANG;
    document.title = T(document.title);
    const han = /[一-鿿]/;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const v = n.nodeValue;
      if (!han.test(v)) continue;
      const t = v.trim();
      const tr = T(t);
      if (tr !== t) n.nodeValue = v.replace(t, tr);
    }
    root.querySelectorAll('[title],[placeholder],[aria-label],[alt],[data-tip]').forEach((el) => {
      for (const a of ['title', 'placeholder', 'aria-label', 'alt', 'data-tip']) {
        const v = el.getAttribute(a);
        if (v && han.test(v)) el.setAttribute(a, T(v.trim()));
      }
    });
  }
  translateStatic(document.body);

  const ICONS = {
    plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
    panel: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    settings: '<path d="M4 21v-7"/><path d="M4 10V3"/><path d="M12 21v-9"/><path d="M12 8V3"/><path d="M20 21v-5"/><path d="M20 12V3"/><path d="M2 14h4"/><path d="M10 8h4"/><path d="M18 16h4"/>',
    clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    up: '<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/>',
    trash: '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
    pencil: '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
    undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
    file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M16 13H8"/><path d="M16 17H8"/><path d="M10 9H8"/>',
    globe: '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>',
    terminal: '<path d="m4 17 6-6-6-6"/><path d="M12 19h8"/>',
    bot: '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    spark: '<path d="M9.94 15.5A2 2 0 0 0 8.5 14.06l-6.14-1.58a.5.5 0 0 1 0-.96L8.5 9.94A2 2 0 0 0 9.94 8.5l1.58-6.14a.5.5 0 0 1 .96 0l1.58 6.14a2 2 0 0 0 1.44 1.44l6.14 1.58a.5.5 0 0 1 0 .96l-6.14 1.58a2 2 0 0 0-1.44 1.44l-1.58 6.14a.5.5 0 0 1-.96 0z"/>',
    open: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    alert: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
    help: '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
    key: '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/>',
    swap: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    code: '<path d="m16 18 6-6-6-6"/><path d="m8 6-6 6 6 6"/>',
    table: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M3 15h18"/><path d="M12 3v18"/>',
    layout: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M9 21V9"/>',
    dot: '<circle cx="12" cy="12" r="3"/>',
    plug: '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
    pin: '<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>',
    more: '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
    chart: '<path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
    chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    camera: '<path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"/><circle cx="12" cy="13" r="3"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    compress: '<path d="m15 15 6 6"/><path d="m15 9 6-6"/><path d="M21 16v5h-5"/><path d="M21 8V3h-5"/><path d="M3 16v5h5"/><path d="m3 21 6-6"/><path d="M3 8V3h5"/><path d="M9 9 3 3"/>',
  };
  const icon = (name, cls = '') =>
    `<svg class="ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.dot}</svg>`;
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const short = (s, n) => { s = String(s ?? ''); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
  // 数字显示：后台给了怪值（不是数字、无穷大）显示“—”，不再出现 $NaN、Infinity 亿、NaN MB；没有值（null）按 0
  const toNum = (v) => (v === null || v === undefined || v === '' ? 0 : Number(v));
  const money = (v, d = 2) => {
    const n = toNum(v);
    if (!Number.isFinite(n)) return '—';
    const s = Math.abs(n).toFixed(d);
    return (n < 0 && Number(s) !== 0 ? '-$' : '$') + s;       // 极小的负数以前显示成“$-0.00”
  };
  const fmtSize = (b) => {
    b = toNum(b);
    if (!Number.isFinite(b) || b < 0) return '—';
    if (b < 1024) return Math.round(b) + ' B';
    if (b < 1023.5 * 1024) return (b / 1024).toFixed(0) + ' KB';           // 按四舍五入后的大小换单位，不出现“1024 KB”
    if (b < 1023.95 * 1048576) return (b / 1048576).toFixed(1) + ' MB';
    return (b / 1073741824).toFixed(1) + ' GB';
  };
  function fmtTime(ms) {
    const d = new Date(ms), now = new Date();
    const sameDay = d.toDateString() === now.toDateString();
    const pad = (n) => String(n).padStart(2, '0');
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (LANG !== 'zh') return sameDay ? `${T('今天')} ${hm}` : `${d.toLocaleDateString(LOCALE, { month: 'short', day: 'numeric' })} ${hm}`;
    return sameDay ? `今天 ${hm}` : `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
  }
  // 多久：一分钟以内写秒数，再长写成“3小时22分钟”（以前跑一晚上的任务写着“12180 秒”）
  const clock = (s) => (s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, '0')}` : `${Math.floor(s / 60)}`) + `:${String(s % 60).padStart(2, '0')}`;
  const DURATION = Intl.DurationFormat ? new Intl.DurationFormat(LOCALE, { style: 'narrow' }) : null;
  function fmtDur(s) {
    if (s < 60) return L`${s} 秒`;
    if (!DURATION) return clock(s);
    return DURATION.format(s < 3600 ? { minutes: Math.floor(s / 60), seconds: s % 60 } : { hours: Math.floor(s / 3600), minutes: Math.floor(s / 60) % 60 });
  }
  // 只有 onclick 的元素（回答里的文件路径、文件行）：键盘也能 Tab 到，按 Enter / 空格触发
  function keyable(el, role = 'button') {
    el.tabIndex = 0;
    el.setAttribute('role', role);
    el.addEventListener('keydown', (e) => {
      if ((e.key === 'Enter' || e.key === ' ') && e.target === el && !e.isComposing) { e.preventDefault(); el.click(); }
    });
  }
  function fillIcons(root = document) {
    root.querySelectorAll('[data-icon]').forEach((el) => {
      el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon));
      el.removeAttribute('data-icon');
    });
  }
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 忽略 */ } },
  };
  const MODEL_NAMES = { 'claude-fable-5-2': 'Fable 5.2', 'claude-opus-5-6': 'Opus 5.6', 'claude-opus-5-5': 'Opus 5.5', 'claude-sonnet-5-6': 'Sonnet 5.6', 'claude-sonnet-5-5': 'Sonnet 5.5', 'claude-haiku-5-5': 'Haiku 5.5' };
  // 模型 id 可能带日期后缀或“[1m]”（比如 claude-sonnet-5-5-20261001）：按已知 id 的前缀认，长的先比（和后台按前缀认价格一样）。
  // 以前按完整 id 精确匹配：用量页把同一个模型拆成两行，换模型、换思考强度的多花钱提醒也不弹
  function baseModel(id) {
    const s = String(id || '');
    const known = [...new Set([...Object.keys(MODEL_NAMES), ...models.map((m) => m && m.id).filter(Boolean)])].sort((a, b) => b.length - a.length);
    // 后面只能接日期、[1m] 这类后缀（-、[、@ 开头）：claude-sonnet-5-50 这种别的型号不算成 Sonnet 5.5
    return known.find((k) => s === k || (s.startsWith(k) && '-[@'.includes(s[k.length]))) || s;
  }
  const modelName = (id) => { const b = baseModel(id); return MODEL_NAMES[b] || (models.find((m) => m && m.id === b) || {}).name || (id === '其他' ? T('其他') : id) || T('其他'); };
  // 颜色跟着模型走（不跟排名走）：Opus 5.5 蓝、Opus 5.6 粉、Sonnet 橙、Haiku 绿、Fable 紫，其他灰
  const MODEL_SLOT = { 'claude-opus-5-5': 1, 'claude-sonnet-5-5': 2, 'claude-haiku-5-5': 3, 'claude-fable-5-2': 4, 'claude-opus-5-6': 5, 'claude-sonnet-5-6': 6 };
  const modelSlot = (id) => MODEL_SLOT[baseModel(id)];
  const modelColor = (id) => `var(--series-${modelSlot(id) || 0})`;
  function fmtTok(n) {
    n = toNum(n);
    if (!Number.isFinite(n)) return '—';
    if (LANG !== 'zh') return n < 10000 ? n.toLocaleString(LOCALE) : COMPACT.format(n);
    if (n < 10000) return n.toLocaleString('zh-CN');
    // 按四舍五入后的大小选位数：99950 以前显示成“10.0 万”，9999.9 万显示成“10000 万”
    if (n < 99995000) { const w = (n / 1e4).toFixed(1); return (Number(w) >= 10 ? (n / 1e4).toFixed(0) : w) + ' 万'; }
    return (n / 1e8).toFixed(2) + ' 亿';
  }
  const fmtMoney = (v) => {
    v = toNum(v);
    if (!Number.isFinite(v)) return '—';
    if (v < 0) return v > -0.0001 ? '$0' : '-' + fmtMoney(-v);    // 算账的零头（极小的负数）当 0
    if (v > 0 && v < 0.0001) return '<$0.0001';
    // 9.9996 以前显示成“$10.000”（三位小数）：按四舍五入后的大小选位数
    return '$' + (v === 0 ? '0' : v < 0.00995 ? v.toFixed(4) : v < 9.9995 ? v.toFixed(3) : v.toFixed(2));
  };

  // 图表纵轴的刻度：去掉多余的 0（$4.000 → $4、$0.250 → $0.25；“$4.000”在德语、法语里像四千）
  const axisMoney = (v) => (v > 0 && v < 0.0001 ? fmtMoney(v) : '$' + String(+toNum(v).toFixed(4)));

  // 主题：跟随系统 / 浅色 / 深色（黑底白字）
  function systemDark() { return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches; }
  function applyTheme(t) {
    if (t === 'dark' || t === 'light') document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
    store.set('theme', t);
    const dark = t === 'dark' || (t !== 'light' && systemDark());
    const b = document.getElementById('theme-btn');
    if (b) { b.innerHTML = icon(dark ? 'sun' : 'moon'); b.title = dark ? T('切换到浅色') : T('切换到深色（黑底白字）'); b.setAttribute('aria-label', b.title); }
  }

  async function api(path, opts = {}) {
    const headers = { 'X-Token': TOKEN };
    if (opts.body && !(opts.body instanceof FormData)) headers['Content-Type'] = 'application/json';
    let r;
    try { r = await fetch(path, { ...opts, headers }); } catch { throw Object.assign(new Error(T('连不上后台服务，可能已经关闭了。重新双击 gui.bat 打开。')), { offline: true }); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) throw new Error(data.error || L`请求失败（${r.status}）`);
    return data;
  }
  const post = (path, body) => api(path, { method: 'POST', body: body instanceof FormData ? body : JSON.stringify(body || {}) });

  function toast(text, level = 'info', ms) {
    // 出错的提示多停一会儿（以前一律 3.2 秒，长一点的报错来不及看完）；读屏软件也能读到
    ms = ms || (level === 'error' ? 6500 : 3200);
    const el = h(`<div class="toast ${level}" role="${level === 'error' ? 'alert' : 'status'}">${esc(text)}</div>`);
    $('#toasts').appendChild(el);
    placeToasts();
    setTimeout(() => el.remove(), ms);
  }
  // 提示条放在输入框（连同排队、计划）的上方：以前固定离底部 110px，连着 3 条会盖住正在打的第一行字
  function placeToasts() {
    const box = $('#toasts'), wrap = $('#composer-wrap');
    if (!box.children.length) return;
    if (!wrap || wrap.hidden || !wrap.getClientRects().length) { box.style.bottom = ''; return; }
    box.style.bottom = Math.max(16, window.innerHeight - wrap.getBoundingClientRect().top + 8) / zoomLevel() + 'px';
  }
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); toast(T('已复制'), 'ok', 1400); } catch { toast(T('复制失败'), 'error'); }
  }


  // ------------------------------------------------------------------ 悬停说明
  // 鼠标停在带 data-tip 的东西上，就显示一段大白话解释。data-tip 可以是下面的键名，也可以直接写文字。
  const TIPS = {
    goal_check: T('目标验收：Agent 每次想停下来时，会让最便宜的 Haiku 当验收员，检查目标是不是真的完成了（每次约 0.05 美分）。\n只认证据：没有验证结果的“做完了”不算。没完成就告诉它还差什么、让它继续；最多继续 10 次，也受单个对话花费上限保护。'),
    shot: T('截图提问：点一下会打开 Windows 截图，框选要问的地方（比如报错窗口），截好的图会自动加到消息里。\n也可以自己按 Win+Shift+S 截图，再在输入框里 Ctrl+V 粘贴。'),
    live: T('实时花费：边干边按官方价格估算（包括帮手模型），每秒更新；这一轮结束后以实际结算为准。'),
    plan: T('Agent 的计划清单：干长任务时，它会先把要做的事列成几步，做到哪一步就打勾。\n✓ 已完成　● 正在做　○ 还没开始。点这一行可以收起或展开。'),
    goal_bar: T('目标模式（/goal）：Agent 会一直干到验收通过。随时可以点“停止目标”，或者按输入框右边的停止按钮立刻打断。'),
    optimize: T('优化提示词：用最便宜的 Haiku 把你写的话改得更清楚、去掉废话（每次不到 0.01 美分）。\n改好后放回输入框给你看，不会自动发送；不满意可以点“还原”。\n主要好处是让 Agent 一次做对、少走弯路；对简单的话没必要用。'),
    effort: T('思考强度：越高越聪明，也越慢、越贵。\n换档后，下一句话会带着新强度接着这个对话，之前的记忆都在。\n要注意缓存：Opus、Sonnet、Fable 换档后，对话内容的缓存要重写一次（实测），对话越长这一次越贵；开头或者刚压缩完换档最便宜。Haiku 不受影响。\n默认值在“设置”里改。'),
    model: T('换模型马上生效，只影响这次打开期间的对话；新对话的默认模型在“设置”里改。\nFable：最强，价格是 Opus 的两倍，留给 Opus 搞不定的难题\nOpus：日常最聪明（推荐）\nSonnet：均衡，价格约一半\nHaiku：最便宜最快，适合简单的活\n读文件、查资料这些杂活本来就交给便宜的帮手，所以主模型用 Opus 也不会贵太多。'),
    cap: T('给下一件事单独定个花费上限，只管这一件。\nAgent 知道自己有多少钱：快用完时会先收尾、告诉你做到哪了，到了就停下，做好的文件都留着。\n正在干活时也能点，改的是手上这件事。'),
    approval: T('点这里切换命令审批的两档，马上生效，也会记成以后的默认：\n· 智能判断（推荐）：安全的直接做，有风险的弹卡片问你\n· 全部放行：命令和文件操作都不再问你，适合你在旁边看着、想让它一口气干完的时候\n\n两档都保留的底线：\n· 危险命令一律拦下：删整个磁盘或用户目录、格式化、改注册表、读 .env、碰 API key 等\n· 不能改这套程序自己的文件，也读不到 .ssh 这类存密码的地方\n· 它向你提问、提交 /plan 方案时，照样等你回答\n· 每一轮都自动存档，做错了可以撤销'),
    workspace: T('Agent 干活的文件夹：它在这里读写文件，做好的东西放在里面的 output 子文件夹。\n点这里可以换成你自己的文件夹（比如一个项目文件夹）。\n每个文件夹有自己的历史对话；“我的偏好”和技能在哪个文件夹都能用。\n自动存档放在程序自己的地方，不往你的文件夹里放东西，也不碰它原来的 git。'),
    think: T('点开看它这一步在想什么。\n这是 Anthropic 自动生成的思考摘要，不是完整的思考过程；模型常用英文思考，所以摘要可能是英文。\n按实际思考的量计费，看摘要不额外收钱。'),
    bypass_btn:T('允许这一条，并把命令审批改成“全部放行”：之后不再弹卡片问你。\n危险命令照样会被拦下；随时可以在输入框下方的“命令”改回“智能判断”。'),
    session_cost: T('这个对话到目前为止一共花了多少钱（主模型、帮手、自动起标题、目标验收都算在内，本机估算）。'),
    attach: T('添加文件：文件会复制到 workspace/uploads，Agent 就能读到。\n也可以直接把文件拖进窗口，或者在输入框里粘贴截图。单个文件最大 50MB。'),
    newchat: T('开一个新对话（Ctrl+N）。\n最省钱的习惯：同一件事接着做，留在原对话（缓存热着，重复内容只收约 5%）；换一件事，开新对话。\n因为每次请求都要把这个对话前面的全部内容再发一遍：缓存只是打折，内容越长，折后也越贵；离开超过 1 小时缓存过期，还要按 2 倍价重写一遍。'),
    credit: T('本月额度用了多少（本机按官方价格估算，只统计这套程序的用量；实际扣费以 Console 账单为准）。\n和网页对不上时，在用量页面点“按网页余额校准”。额度每月到账一次，到期清零不累积。'),
    status: T('工作中：Agent 正在思考或运行工具。\n等你确认：它在等你批准一个操作，往下看审批卡片。'),
    cache: T('缓存命中率：发给模型的内容里，有多少是之前发过、直接从缓存读的。\n缓存读取只收约 5% 的价格，所以越高越省钱。同一件事在一个对话里连续做完，命中率就高；每个对话的第一轮通常比较低。\n注意：命中率高 ≠ 便宜。缓存读也按长度收钱，对话很长时，命中率 95% 每次请求照样不便宜。'),
    undo: T('把这一轮 Agent 在 workspace 里新建、修改、删除的文件全部恢复原样（用本地 git 存档，不花钱）。\n对话内容不受影响。只能撤销最近一轮；如果之后你自己又改过文件，为了不丢你的改动，会拒绝撤销。'),
    changes: T('这一轮 Agent 动过的文件。点“查看改动”能看到具体改了哪几行：绿色是新增，红色是删除。'),
    tokens: T('token 是模型计费的单位：大约 1 个汉字 ≈ 1~2 个 token，1 个英文单词 ≈ 1.3 个 token。\n输入 = 你的话 + 文件内容 + 历史对话 + 系统说明；输出 = 模型写出来的内容，单价是输入的 5 倍。'),
    hit: T('缓存命中率 = 缓存读 ÷（输入 + 缓存读 + 缓存写）。\n“缓存帮你省了”是：这些缓存读的 token 如果按正常输入价格算，要多花的钱。'),
    cache_read: T('缓存读：之前已经发过、这次直接从缓存取的内容，只收输入价格的约 5%。'),
    cache_write: T('缓存写：第一次把内容放进缓存时多收一点：保留 1 小时（本程序默认，适合你隔一会儿再回复）是输入价的 2 倍，保留 5 分钟是 1.25 倍。之后再用就按缓存读的便宜价格算。'),
    per_mtok: T('实际均价 = 这个模型的总花费 ÷ 总 token 数（包括缓存）。缓存命中越高，实际均价越低于官方价格。'),
    what_if: T('假设所选时间里的全部 token 都用这个模型，大概要花多少。用来比较换模型能省多少（实际效果还要看任务难度）。'),
    projected: T('按本周期到今天为止的平均每天花费，估算到下次额度到账时总共会花多少。'),
    limits: T('四道闸，哪道先到就先停：\n· 每月：整个程序这个账单周期最多花多少（本机按官方价格估算）。到了就不再发新消息，免得额度用完以后刷到 Console 里绑定的银行卡\n· 每天：本机时间零点起算。到了就不再发新消息，正在做的目标也停下，排队的目标不再开始；第二天自动恢复\n· 一个对话：一个对话花到这个数就停，防止 Agent 陷入循环把额度烧光；开新对话重新算\n· 一个目标（/goal）：花到 90% 不再继续，到 100% 立刻停下；觉得值得可以点“继续目标”再给一份。不能超过“一个对话”'),
    verify: T('目标验收通过后，主模型另派核对员（全新的上下文，不知道原来是怎么想的）对照原始代码、数据和网页逐条核对。核对员标出来的条目，主模型先自己打开原文看一眼再改（核对员也会说错）：错的改正，只对一半的改准，拿不准的标“存疑”，成品开头写明各几条。\n· 深度核对（默认）：Sonnet 高思考档逐条细查，一份约 $0.7–1.3\n· 标准核对：三个 Haiku 各自核对全部条目，一份约 $0.3\n实测（核对完再请别的模型盲审复查）：深度核对后约 15% 的条目还要部分更正，标准核对约 30%。核对能减少错误，但不保证全对，重要的结论还是要自己看一眼。\n做表格、改代码这类不需要核对的会自己跳过；剩的钱不够深度核对时自动改用标准核对；核对的钱算在目标预算里。也可以随时发 /review 手动核对，/review 深度 用深度核对。核对员、深度核对员用哪个模型，在“更多设置”里改。'),
    budget: T('单个对话最多花多少钱，到了自动停下，防止 Agent 陷入循环把额度烧光。开新对话就重新计算。'),
    mcp: T('MCP 是给 Agent 外接的工具。这里的工具都是“按需加载”：平时只占几百 token 的简短说明，Agent 真要用时才把完整说明调出来（像 Claude Desktop 一样）。'),
  };
  const helpIcon = (key) => `<i class="help" data-tip="${key}">?</i>`;
  const tipEl = document.createElement('div');
  tipEl.id = 'hovertip';
  document.body.appendChild(tipEl);
  let tipTimer = null;
  let tipFor = null;
  function hideTip() { clearTimeout(tipTimer); tipEl.classList.remove('show'); tipFor = null; }
  function showTip(el) {
    const raw = el.dataset.tip;
    if (!raw) return;
    tipEl.textContent = TIPS[raw] || raw;
    tipEl.style.left = '0px';
    tipEl.style.top = '0px';
    tipEl.classList.add('show');
    const r = el.getBoundingClientRect();
    const z = zoomLevel();
    const W = window.innerWidth, H = window.innerHeight;
    // 说明太长、上下都放不下：放宽一些，变矮
    tipEl.style.maxWidth = '';
    if (tipEl.offsetHeight * z > Math.max(r.top, H - r.bottom) - 16) tipEl.style.maxWidth = Math.min(760, W / z - 16) + 'px';
    const w = tipEl.offsetWidth, hgt = tipEl.offsetHeight;
    if (!el.isConnected) { hideTip(); return; }
    let left = Math.min(Math.max(8, r.left + r.width / 2 - (w * z) / 2), W - w * z - 8);
    let top = r.bottom + 8;
    if (top + hgt * z > H - 8) top = r.top - hgt * z - 8;
    const menu = el.closest('.pop');            // 菜单里的一项：说明放在菜单旁边，不盖住下一项
    if (menu) {
      const m = menu.getBoundingClientRect(), tw = w * z;
      const side = W - m.right > tw + 16 ? m.right + 8 : m.left > tw + 16 ? m.left - tw - 8 : null;
      if (side !== null) { left = side; top = Math.min(r.top, H - hgt * z - 8); }
    }
    tipEl.style.left = left / z + 'px';
    tipEl.style.top = Math.max(8, top) / z + 'px';
    tipFor = el;
  }
  document.addEventListener('mouseover', (e) => {
    const el = e.target.closest && e.target.closest('[data-tip]');
    if (!el || el === tipFor) return;
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => showTip(el), 250);
  });
  document.addEventListener('mouseout', (e) => {
    const el = e.target.closest && e.target.closest('[data-tip]');
    if (el && !el.contains(e.relatedTarget)) hideTip();
  });
  document.addEventListener('mousedown', hideTip, true);
  document.addEventListener('scroll', hideTip, true);

  // ------------------------------------------------------------------ 状态
  let items = [];
  let nodes = [];
  let meta = { busy: false, cycle: {} };
  let sessions = [];
  let activeSessions = [];   // 平时的（没归档的）对话：侧栏切到“已归档”时，顶栏“…”、请求明细照样从这里认当前对话
  let sessSeq = 0;           // 只认最后一次读列表的结果（快速点“已归档 · 查看”再点“返回”时，先发的请求可能后回来）
  let attachments = [];
  let models = [   // 启动后会换成后端 gui.py MODELS 里的那份
    { id: 'claude-fable-5-2', name: 'Fable 5.2', note: T('最强，Opus 的两倍价，留给最难的活'), price: '$8 / $40' },
    { id: 'claude-opus-5-6', name: 'Opus 5.6', note: T('日常最聪明（推荐）'), price: '$4 / $20' },
    { id: 'claude-opus-5-5', name: 'Opus 5.5', note: T('上一代 Opus，价格一样'), price: '$4 / $20' },
    { id: 'claude-sonnet-5-6', name: 'Sonnet 5.6', note: T('均衡，约一半价格'), price: '$2 / $10' },
    { id: 'claude-sonnet-5-5', name: 'Sonnet 5.5', note: T('上一代 Sonnet，价格一样'), price: '$2 / $10' },
    { id: 'claude-haiku-5-5', name: 'Haiku 5.5', note: T('最快最省'), price: '$0.10 / $0.50' },
  ];
  const EXAMPLES = [
    { icon: 'check', title: T('交给它一个目标'), power: true, note: T('输入 /goal 加目标：它会一直做到验收通过，花到预算就停'),
      text: T('/goal 把 uploads 里的销售表汇总成一份带柱状图的 Excel 报告，按月份统计，存到 output') },
    { icon: 'layout', title: T('先看方案再动手'), power: true, note: T('输入 /plan：它先只读、出方案，你批准后才动手，做完自动验收'),
      text: T('/plan 把 uploads 里的几份合同整理成一张对比表（甲乙方、金额、期限、违约条款）') },
    { icon: 'table', title: T('整理表格'), text: T('帮我把 uploads 里的 Excel 表格汇总一下，按月份统计，做一张图表，结果存到 output。') },
    { icon: 'globe', title: T('查资料做对比'), text: T('上网查一下最近评价最好的 3 款降噪耳机，整理成对比表（价格、续航、优缺点），存成 markdown。') },
    { icon: 'file', title: T('读文档写总结'), text: T('读一下我上传的 PDF，用 5 条要点总结，再列出里面提到的所有日期和金额。') },
    { icon: 'code', title: T('做个小工具'), text: T('帮我做一个简单好看的记账网页：能添加收支、自动算余额、数据保存在浏览器里。做好后告诉我怎么打开。') },
  ];

  const messagesEl = $('#messages');
  const scrollEl = $('#scroll');
  const input = $('#input');
  const sendBtn = $('#send');

  // ------------------------------------------------------------------ 连接
  let ws = null;
  let reloading = false;
  let retry = 0;
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(TOKEN)}`);
    ws.onopen = () => { retry = 0; $('#conn').hidden = true; $('#conn').textContent = T('连接断开，正在重新连接…'); };
    ws.onmessage = (e) => onOp(JSON.parse(e.data));
    ws.onclose = () => {
      $('#conn').hidden = false;
      // 试了好几次（十几秒）还连不上：后台多半已经不在了，说清楚怎么办（以前一直写“正在重新连接”，等多久都不会好）
      if (retry >= 5) $('#conn').textContent = T('后台没有在运行。双击桌面图标（或 gui.bat）重新打开，这个窗口会自动接上。');
      setTimeout(connect, Math.min(5000, 400 * 2 ** retry++));
    };
  }
  function send(obj) {
    if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; }
    toast(T('还没连上后台，稍等一下再试'), 'error');
    return false;
  }
  setInterval(() => { if (ws && ws.readyState === 1) ws.send('{"type":"ping"}'); }, 20000);

  function onOp(m) {
    switch (m.op) {
      case 'reset':
        if (m.meta && m.meta.version && m.meta.version !== VERSION) { reloading = true; location.reload(); return; }  // 程序更新过：刷新成新版
        warmed = false;
        if (m.meta && m.meta.session_id !== meta.session_id) {
          // 换了对话（新对话、打开历史）：上一个对话的“还原”原文、还没发的附件不带过来
          // （以前 60 秒内点“还原”会把上一个对话的原文盖进来；附件会跟着发到别的对话里）。断线重连是同一个对话，不清
          $('#restore-btn').hidden = true;
          if (attachments.length) { attachments = []; renderAttachments(); }
        }
        items = m.items; setMeta(m.meta); renderAll(); loadSessions();
        if (document.activeElement === input) warmUp();
        break;
      case 'add':
        items[m.idx] = m.item; appendNode(m.idx); afterChange();
        if ((m.item.kind === 'approval' || m.item.kind === 'question') && m.item.status === 'pending') notify(T('Agent 在等你确认一个操作'));
        if (m.item.kind === 'plan_review' && m.item.status === 'pending') notify(T('方案写好了，等你批准'));
        break;
      case 'update':
        if (items[m.idx]) { Object.assign(items[m.idx], m.patch); replaceNode(m.idx); afterChange(); }
        break;
      case 'delta': {
        const it = items[m.idx];
        if (!it) break;
        it.text += m.text;
        const target = nodes[m.idx] && nodes[m.idx].querySelector('[data-stream]');
        if (target) target.textContent = it.text;
        afterChange();
        break;
      }
      case 'meta': setMeta(m.meta); break;
      case 'live': meta.live_cost = m.cost; if (m.ctx && m.ctx !== meta.context_tokens) { meta.context_tokens = m.ctx; renderCtx(meta); } updateLive(); renderCredit(meta.cycle || {}); if (meta.goal) renderGoal(); break;
      case 'unsent': {
        // 后台没收下这句话（正在切换对话、换文件夹、停止还没做完）：说明原因；输入框空着就把原话和附件放回去，不用重打
        toast(m.why || T('这句话没有发出去'), 'error', 8000);
        if (input.value.trim()) break;
        if (m.text) setInput(String(m.text));     // 后台退回的是你打的样子（/goal、/plan、/review 带着命令）
        const files = (Array.isArray(m.files) ? m.files : []).filter((p) => typeof p === 'string' && p);
        if (files.length && !attachments.length) {
          attachments = files.map((p) => ({ name: p.split(/[\\/]/).pop(), path: p }));
          renderAttachments();
        }
        break;
      }
      case 'sessions_changed': loadSessions(); break;
      case 'toast': toast(m.text, m.level); break;
      case 'goal_confirm':     // 剩的钱估计不够做完这个目标：问一句再开始
        confirmBox(T('钱可能不够做完这个目标'), m.warn + T('。也可以明天再做。'), T('仍然开始'))
          .then((yes) => { if (yes) send({ type: 'goal', text: m.text, force: true, cap: m.cap }); });
        break;
    }
  }

  // ------------------------------------------------------------------ 渲染消息
  function renderAll() {
    messagesEl.innerHTML = '';
    nodes = [];
    items.forEach((_, i) => appendNode(i));
    messagesEl.querySelectorAll('.steps').forEach((g) => { if (stepCount(g) >= 3) g.open = false; updateGroup(g); });
    stick = true;
    afterChange();
  }
  // 工具调用和思考归进一个可折叠的“工作过程”，聊天区更清爽。进展说明不归进去：折叠以后也要看得到
  const isStep = (it) => it && !it.hidden && (it.kind === 'tool' || (it.kind === 'thinking' && !it.note) || (it.kind === 'approval' && it.status !== 'pending'));
  const stepCount = (g) => g.querySelectorAll('.steps-body > :not(.step-note)').length;      // 里面偶尔有进展说明，不算一步
  function lastGroup() {
    let el = messagesEl.lastElementChild;
    while (el && el.hidden) el = el.previousElementSibling;
    return el && el.classList.contains('steps') ? el : null;
  }
  function updateGroup(g) {
    if (!g) return;
    const body = g.querySelector('.steps-body');
    const running = !!body.querySelector('.tool.running, .think.streaming, .step-note.streaming');
    const tools = body.querySelectorAll('.tool:not(.think-line)').length;
    g.querySelector('summary').innerHTML = L`${running ? '<span class="spin"></span>' : icon('check', 'ok')}工作过程 · ${stepCount(g)} 步${tools ? L`（${tools} 次工具调用）` : ''}${running ? T('，进行中') : ''}${icon('down', 'chev')}`;
  }
  function appendNode(i) {
    const it = items[i];
    const el = renderItem(it, i);
    nodes[i] = el;
    if (isStep(it)) {
      let g = lastGroup();
      if (!g) { g = h('<details class="steps" open><summary></summary><div class="steps-body"></div></details>'); messagesEl.appendChild(g); }
      g.querySelector('.steps-body').appendChild(el);
      updateGroup(g);
      return;
    }
    if (!el.hidden) {
      const g = lastGroup();
      if (g && stepCount(g) >= 3 && !g.dataset.touched) g.open = false;
    }
    messagesEl.appendChild(el);
  }
  messagesEl.addEventListener('click', (e) => { const s = e.target.closest('.steps > summary'); if (s) s.parentElement.dataset.touched = '1'; });
  // 只看一个对话，不切过去：Agent 干活时也能翻以前的对话（以前只弹一句“等它做完”，长任务一跑就是几个小时）
  let reading = null, readSeq = 0;
  async function openReader(s) {
    const my = ++readSeq;
    let r;
    try { r = await api(`/api/sessions/${encodeURIComponent(s.id)}/read`); } catch (e) { toast(e.message, 'error'); return loadSessions(); }
    if (my !== readSeq) return;
    reading = { id: r.id, title: r.title };
    const box = $('#read-body');
    box.innerHTML = '';
    let g = null;
    r.items.forEach((it, i) => {
      const el = renderItem({ ...it, past: true, can_undo: false, action: null }, i);
      if (isStep(it)) {
        if (!g) { g = h('<details class="steps" open><summary></summary><div class="steps-body"></div></details>'); box.appendChild(g); }
        g.querySelector('.steps-body').appendChild(el);
        return;
      }
      if (el.hidden) return;
      g = null;
      box.appendChild(el);
    });
    box.querySelectorAll('.steps').forEach((x) => { if (stepCount(x) >= 3) x.open = false; updateGroup(x); });
    $('#read-title').textContent = r.title;
    showView('read');
    renderReader();
    $('#read-view').scrollTop = $('#read-view').scrollHeight;      // 先看最后的结果，和平时打开对话一样
    $('#read-back').focus({ preventScroll: true });
  }
  function renderReader() {
    if (!reading) return;
    $('#read-note').textContent = meta.busy ? L`只能看：${Q(meta.title || T('新对话'))}还在干活，做完就能接着聊这个对话` : '';
    $('#read-open').hidden = !!meta.busy;
  }
  $('#read-back').onclick = () => { showView(null); input.focus(); };
  $('#read-open').onclick = () => {
    const id = reading && reading.id;
    if (!id || meta.busy) return;
    showView(null);
    if (id !== meta.session_id) send({ type: 'open', id });
  };
  function replaceNode(i) {
    const old = nodes[i];
    const el = renderItem(items[i], i);
    nodes[i] = el;
    if (old && old.parentNode) old.replaceWith(el); else messagesEl.appendChild(el);
    updateGroup(el.closest && el.closest('.steps'));
  }

  const TOOL_ICONS = { Read: 'file', Write: 'pencil', Edit: 'pencil', NotebookEdit: 'pencil', Glob: 'search', Grep: 'search', WebSearch: 'globe', WebFetch: 'globe', Bash: 'terminal', PowerShell: 'terminal', Agent: 'bot', Skill: 'spark' };
  const toolIcon = (name) => TOOL_ICONS[name] || (String(name).startsWith('mcp__') ? 'plug' : 'dot');

  function renderItem(it, i) {
    if (!it || it.hidden) return h('<div hidden></div>');
    switch (it.kind) {
      case 'user': {
        const files = (it.files || []).map((f) => `<span class="file-chip">${icon('clip')}${esc(f)}</span>`).join('');
        const el = h(L`<div class="msg user">${it.steer ? T('<div class="steer-tag" data-tip="它干活途中你说的：做完当时手上那一步就读到了">插话</div>') : ''}${files ? `<div class="file-chips">${files}</div>` : ''}<div class="bubble">${esc(it.text)}</div>
          <div class="msg-actions"><button class="mini" data-a="copy">${icon('copy')}复制</button><button class="mini" data-a="edit" data-tip="把这段话放回输入框，改一改再发">${icon('pencil')}编辑</button></div></div>`);
        $('[data-a=copy]', el).onclick = () => copyText(it.text);
        $('[data-a=edit]', el).onclick = () => { showView(null); setInput(it.text); input.focus(); toast(T('改好后按 Enter 重新发送'), 'info', 2500); };
        return el;
      }
      case 'assistant': {
        const el = h(L`<div class="msg assistant"><div class="avatar">${icon('spark')}</div><div class="body"><div class="md" data-stream></div>
          <div class="msg-actions"><button class="mini" data-a="copy">${icon('copy')}复制</button></div></div></div>`);
        const md = $('.md', el);
        if (it.streaming) { md.classList.add('streaming'); md.textContent = it.text; $('.msg-actions', el).remove(); }
        else { md.innerHTML = it.html; enhanceMarkdown(md); $('[data-a=copy]', el).onclick = () => copyText(it.text); }
        return el;
      }
      case 'plan_review': return renderPlanReview(it);
      case 'goal': {
        const ic = { checking: '<span class="spin"></span>', continue: icon('swap'), done: icon('check', 'ok'), needs_user: icon('help'), stopped: icon('alert') }[it.status] || icon('info');
        return h(L`<div class="goal-line ${esc(it.status)}" data-tip="goal_check">${ic}<b>目标验收</b><span>${esc(it.text)}</span></div>`);
      }
      case 'thinking': {
        // 动手前写给你看的一句“刚发现什么、接下来做什么”：它也放在思考里传回来，以前标成又一个“思考了 N 秒”、还折叠着。
        // 一般排在工作过程外面；事后才认出来的（思考用量是 0）留在原来的位置
        if (it.note) return h(`<div class="step-note ${it.streaming ? 'streaming' : ''}" ${it.streaming || (it.text || '').trim() ? '' : 'hidden'}>${it.streaming ? `<span class="wait"><span class="spin"></span>${T('正在写进展…')}</span>` : ''}<span data-stream>${esc((it.text || '').trim())}</span></div>`);
        const label = it.streaming ? T('思考中…') : it.seconds ? L`思考了 ${it.seconds} 秒` : T('思考过程');
        if (!it.streaming && !(it.text || '').trim()) return h(`<div class="tool think-line">${icon('spark')}<span class="tool-text">${label}</span></div>`);
        return h(`<details class="think ${it.streaming ? 'streaming' : ''}"><summary data-tip="think">${it.streaming ? '<span class="spin"></span>' : icon('spark')}${label}</summary><div class="think-text" data-stream>${esc(it.text)}</div></details>`);
      }
      case 'tool': {
        const st = it.status === 'running' ? '<span class="spin"></span>' : it.status === 'error' ? icon('x', 'bad') : icon('check', 'ok');
        const ran = it.status === 'running' && it.t0 ? `<span class="tool-time" data-t0="${Number(it.t0)}"></span>` : '';     // 跑了一会儿的命令写出跑了多久
        return h(`<div class="tool ${it.nested ? 'nested' : ''} ${esc(it.status)}" title="${esc(it.detail || it.desc)}">${icon(toolIcon(it.name))}<span class="tool-text">${esc(it.desc)}</span>${ran}${st}</div>`);
      }
      case 'compacted': {
        // “这里压缩过一次”：之前的内容照样留在页面上给你看，但模型之后只记得总结里的要点和最近用过的文件
        const how = { manual: T('手动压缩'), idle: T('闲置压缩') }[it.trigger] || T('自动压缩');
        const sizes = it.pre && it.post ? ` · ${fmtTok(it.pre)} → ${fmtTok(it.post)} token` : '';
        const el = h(L`<div class="compact-line"><div class="compact-rule" data-tip="上面的内容还在页面上，但从这里开始，模型只记得压缩时写的总结和最近用过的文件。"><span>${icon('compress')}${how}${sizes}</span></div>
          ${it.summary ? T('<details class="compact-sum"><summary>压缩时写的总结（之后模型记得的就是这些）</summary><div class="md"></div></details>') : ''}</div>`);
        if (it.summary) { const md = $('.md', el); md.innerHTML = it.html; enhanceMarkdown(md); }
        return el;
      }
      case 'approval': return renderApproval(it);
      case 'question': return renderQuestion(it);
      case 'turn': {
        // 重新打开的对话：当时的上限没有记，不写；什么时候做完的写出来（跑了一晚上回来看）
        const parts = [L`本轮 ${money(it.cost, 4)}`, it.past ? L`本次对话 ${money(it.total, 3)}` : L`本次对话 ${money(it.total, 3)}（上限 $${it.budget}）`];
        if (it.cache_hit !== null && it.cache_hit !== undefined) parts.push(L`缓存命中 ${Math.round(it.cache_hit * 100)}%`);
        if (it.seconds) parts.push(fmtDur(it.seconds));
        if (it.at) parts.push(fmtTime(it.at));
        const byModel = Object.entries(it.models || {}).map(([m, c]) => `${modelName(m)} ${money(c, 4)}`).join('\n');
        const tok = it.tokens ? L`\n输入 ${fmtTok(it.tokens.input)} · 输出 ${fmtTok(it.tokens.output)} · 缓存读 ${fmtTok(it.tokens.cache_read)} · 缓存写 ${fmtTok(it.tokens.cache_write)}` : '';
        const costTip = L`这一轮各模型的花费：\n${byModel || T('（没有记录）')}${tok}`;
        const partHtml = parts.map((p) => p.startsWith(T('缓存命中')) ? `<span data-tip="cache">${p}</span>`
          : p.startsWith(T('本轮')) ? `<span data-tip="${esc(costTip)}">${p}</span>` : `<span>${p}</span>`).join(' · ');
        const wrap = h(L`<div><div class="turn-foot"><span>${partHtml}</span>
          ${it.can_undo ? L`<button class="link" data-a="undo" data-tip="undo">${icon('undo')}撤销本轮的文件改动</button>` : ''}
          ${it.undone ? T('<span class="undone">已撤销本轮的文件改动</span>') : ''}
          ${it.reqs && it.reqs.count ? L`<button class="link" data-a="reqs" data-tip="这一轮每一次模型请求的明细：哪个模型、读写了多少缓存、多久出第一个字、速度、花了多少（像 OpenRouter 的 Activity）">请求明细（${it.reqs.count}）</button>` : ''}
          ${it.past ? '' : L`<button class="link" data-a="retry" data-tip="把最近一句话重新发一次，让它再做一遍（会再花一次钱）">${icon('swap')}重新生成</button>`}</div></div>`);
        const rb = $('[data-a=reqs]', wrap);
        if (rb) rb.onclick = () => {
          const open = $('.req-panel', wrap);
          if (open) { open.remove(); return; }
          $('.turn-foot', wrap).after(reqPanel(it));
        };
        if (!it.past) $('[data-a=retry]', wrap).onclick = () => {
          const lastTurn = items.map((x, k) => (x && x.kind === 'turn' ? k : -1)).filter((k) => k >= 0).pop();
          if (lastTurn !== i) return toast(T('只能重新生成最近一轮'), 'error');
          if (meta.busy) return toast(T('等它做完再重新生成'), 'error');
          send({ type: 'retry' });
        };
        const b = $('[data-a=undo]', wrap);
        if (b) b.onclick = async () => {
          if (await confirmBox(T('撤销这一轮的文件改动？'), T('Agent 这一轮在 workspace 里新建、修改、删除的文件都会恢复原样。对话内容不受影响。'), T('撤销'))) send({ type: 'undo', idx: i });
        };
        if (it.files && it.files.length) wrap.appendChild(renderChanges(it));
        return wrap;
      }
      case 'notice': {
        const ic = it.level === 'error' || it.level === 'warn' ? 'alert' : it.level === 'tip' ? 'help' : 'info';
        const actions = { handoff: T('交接并开新对话'), settings: T('打开设置'), new: T('开始新对话'), allow_blocked: T('允许这一步，让它重试'),
          fix_again: T('接着改'), review: T('补上核对'), more: L`再给 ${capMoney(it.cap || 0)} 接着做` };
        const retryBtn = it.level === 'error' ? T('<button class="btn small" data-a="retry">重试</button>') : '';
        // 被拦下的命令原样完整显示：点“允许”时你同意的就是你看到的全部内容
        const cmdBox = it.block_cmd ? `<pre class="cmd notice-cmd">${esc(it.block_cmd)}</pre>` : '';
        const actLabel = it.used ? (it.action === 'allow_blocked' ? T('已让它重试') : T('已发出')) : actions[it.action];
        const text = esc(it.text).replace(/https:\/\/(platform\.claude\.com|status\.claude\.com)(\/[\w/-]*)?/g,
          (u) => `<a href="${u}" target="_blank" rel="noopener">${u}</a>`);     // 只认官方网址：别的来路的字不变成链接
        const el = h(`<div class="notice ${esc(it.level)}">${icon(ic)}<div>${text}${cmdBox}${(it.action && actions[it.action]) || retryBtn ? `<div class="row" style="margin-top:8px">${it.action && actions[it.action] ? `<button class="btn small" data-a="act" ${it.used ? 'disabled' : ''}>${actLabel}</button>` : ''}${retryBtn}</div>` : ''}</div></div>`);
        const rb = $('[data-a=retry]', el);
        // 带上这条提示的位置：后台只重试出这个错的那一轮（以前点旧提示条上的“重试”，重发的是最近一轮）
        if (rb) rb.onclick = () => meta.busy ? toast(T('等它做完再重试'), 'error')
          : !meta.can_retry ? toast(T('没有可以重试的内容（这是之前的对话，直接再说一遍就好）'), 'error') : send({ type: 'retry', idx: i });
        const b = $('[data-a=act]', el);
        if (b) b.onclick = () => {
          if (it.action === 'handoff') send({ type: 'handoff' });
          else if (it.action === 'settings') openSettings();
          else if (it.action === 'new') newChat();
          else if ((['fix_again', 'more'].includes(it.action) && it.send_text) || (it.action === 'review' && it.send_cmd)) {
            // 替你发那句话 / 执行那条命令：不用自己打字。正在干活时先等它做完
            if (meta.busy) return toast(T('等它做完这一轮再点'), 'error');
            const ok = it.send_text ? send({ type: 'send', text: it.send_text, files: [], cap: it.cap }) : runCommand(it.send_cmd);
            if (ok) { b.disabled = true; b.textContent = T('已发出'); stick = true; }
          }
          else if (it.action === 'allow_blocked' && it.retry_text) {
            // 用户亲口点名这一步，算明确同意（官方推荐的重试方式）；Agent 正忙时会排队，做完自动发
            if (send({ type: 'send', text: it.retry_text, files: [] })) { b.disabled = true; b.textContent = meta.busy ? T('已排队，做完这一轮就重试') : T('已让它重试'); }
          }
        };
        return el;
      }
    }
    return h('<div hidden></div>');
  }

  const STATUS_LABEL = { A: TX('@file.new', '新建'), M: TX('@file.modified', '修改'), D: TX('@file.deleted', '删除') };
  // 能直接打开的文件类型；.bat/.vbs/.py/.exe 这类双击会运行的，只在文件夹里显示（服务器那边也同样把关）
  // 和后台 gui.py 的 SAFE_OPEN 一样：旧版 Office（doc xls ppt）、rtf 后台只在文件夹里选中，这里以前写着“打开”（2026-12-03 /audit 提出）
  const SAFE_OPEN_EXT = new Set(['txt', 'md', 'csv', 'tsv', 'json', 'log', 'xml', 'yaml', 'yml', 'ini', 'pdf', 'docx', 'xlsx', 'pptx', 'odt', 'ods', 'odp', 'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'ico', 'tif', 'tiff', 'html', 'htm', 'mp3', 'wav', 'm4a', 'mp4', 'mov', 'avi', 'mkv', 'zip', '7z']);
  const safeToOpen = (p) => SAFE_OPEN_EXT.has((String(p).split('.').pop() || '').toLowerCase());
  // 做好的图片直接看到：点一下放大。页面口令放在请求头里，所以先取回来再显示；滚到看得见时才取，最多留 24 张
  const PICTURE = /\.(png|jpe?g|webp|gif|bmp)$/i;
  const pictures = new Map();
  async function pictureUrl(path, key) {
    if (!pictures.has(key)) {
      const r = await fetch('/api/picture?path=' + encodeURIComponent(path), { headers: { 'X-Token': TOKEN } });
      if (!r.ok) throw new Error('picture');
      pictures.set(key, URL.createObjectURL(await r.blob()));
      if (pictures.size > 24) { const old = pictures.keys().next().value; URL.revokeObjectURL(pictures.get(old)); pictures.delete(old); }
    }
    return pictures.get(key);
  }
  function renderPictures(files) {
    const el = h('<div class="out-pics"></div>');
    const seen = new IntersectionObserver((list) => list.forEach((e) => {
      if (!e.isIntersecting) return;
      seen.unobserve(e.target);
      e.target.load();
    }), { rootMargin: '300px' });
    for (const f of files) {
      const name = f.path.split('/').pop();
      const b = h(`<button type="button" class="out-pic" title="${esc(f.path)}"><img alt="${esc(name)}"></button>`);
      const key = f.path + '|' + (f.at || messagesEl.children.length);
      b.load = async () => {
        try { $('img', b).src = await pictureUrl(f.path, key); } catch { b.remove(); if (!el.children.length) el.remove(); }
      };
      b.onclick = async () => {
        let src;
        try { src = await pictureUrl(f.path, key); } catch { return toast(T('打不开这张图片'), 'error'); }
        const m = modal(L`<div class="modal-head"><h2>${esc(name)}</h2><button class="icon-btn" data-close title="关闭" aria-label="关闭">${icon('x')}</button></div>
          <div class="modal-body pic-big"><img src="${src}" alt="${esc(name)}"></div>
          <div class="modal-foot"><button class="btn" data-a="reveal">在文件夹中显示</button><button class="btn primary" data-a="open">打开</button></div>`, 'wide');
        $('[data-a=open]', m).onclick = () => openPath(f.path);
        $('[data-a=reveal]', m).onclick = () => openPath(f.path, true);
      };
      el.appendChild(b);
      seen.observe(b);
    }
    return el;
  }
  // 这一轮做好的文件（output 里新建或修改的）：直接展开，打开 / 在文件夹中显示（借鉴 WorkBuddy、DeepSeek Harness）
  function renderOutputs(files, total) {
    const el = h(L`<div class="outputs"><div class="outputs-head">${icon('folder')}这一轮做好的文件</div></div>`);
    const show = files.slice(0, files.length > 8 ? 6 : 8), more = Math.max(total || 0, files.length) - show.length;
    const pics = files.filter((f) => PICTURE.test(f.path)).slice(0, 4);
    if (pics.length) el.appendChild(renderPictures(pics));
    for (const f of show) {
      const row = h(L`<div class="out-row">${icon('file')}<span class="out-name" title="${esc(f.path)}">${esc(f.path.replace(/^output\//, ''))}</span>
        <span class="badge ${esc(f.status)}">${STATUS_LABEL[f.status] || T('修改')}</span>
        ${safeToOpen(f.path) ? T('<button class="btn small primary" data-a="open">打开</button>') : ''}<button class="btn small" data-a="reveal">在文件夹中显示</button></div>`);
      const ob = $('[data-a=open]', row);
      if (ob) ob.onclick = () => openPath(f.path);
      $('[data-a=reveal]', row).onclick = () => openPath(f.path, true);
      el.appendChild(row);
    }
    if (more > 0) {        // 一轮做出几百个文件：只列最要紧的几个，其余去文件夹里看
      // 打开它们共同的上级文件夹
      const dirs = files.map((f) => f.path.split('/').slice(0, -1));
      let n = 0;
      while (dirs.every((d) => d.length > n && d[n] === dirs[0][n])) n++;
      const b = h(L`<button class="link out-more">还有 ${more} 个，打开文件夹看</button>`);
      b.onclick = () => openPath(dirs[0].slice(0, n).join('/') || 'output');
      el.appendChild(b);
    }
    return el;
  }
  // 这一轮每次模型请求的明细（像 OpenRouter 的 Activity）：谁发的、哪个模型、各类 token、缓存命中、首字延迟、速度、花费
  function reqPanel(it) {
    const R = it.reqs;
    const pc = R.parts, tot = pc.in + pc.cw + pc.cr + pc.out;
    const pct = (v) => (tot ? ` ${Math.round((v / tot) * 100)}%` : '');
    const avg = (a) => (a.length ? a.reduce((s, v) => s + v, 0) / a.length : null);
    const ttft = R.ttft_avg !== undefined ? R.ttft_avg : avg(R.rows.map((r) => r.ttft).filter((v) => v !== null));
    const tps = R.tps_avg !== undefined ? R.tps_avg : avg(R.rows.map((r) => r.tps).filter((v) => v !== null));
    const nHelp = R.helpers !== undefined ? R.helpers : R.rows.filter((r) => r.who === 'helper').length;
    const sec = (v) => (v === null || v === undefined ? '—' : L`${v.toFixed(1)} 秒`);
    const rows = R.rows.map((r, k) => `<tr><td>${R.count - R.rows.length + k + 1}</td><td>${r.who === 'helper' ? T('帮手') : T('主模型')}</td>
      <td><span class="sw" style="background:${modelColor(r.model)}"></span>${esc(modelName(r.model))}</td>
      <td>${fmtTok(r.in)}</td><td>${fmtTok(r.cr)}</td><td title="${r.w1h !== null && r.w1h !== undefined ? esc(L`其中保留 1 小时的 ${fmtTok(r.w1h)}`) : ''}">${fmtTok(r.cw)}</td>
      <td>${fmtTok(r.out)}</td><td>${r.hit === null ? '—' : Math.round(r.hit * 100) + '%'}</td><td>${sec(r.ttft)}</td>
      <td>${r.tps === null ? '—' : Math.round(r.tps)}</td><td><b>${money(r.cost, 4)}</b></td></tr>`).join('');
    const el = h(L`<div class="req-panel">
      <div>共 ${R.count} 次请求（主模型 ${R.count - nHelp}，帮手 ${nHelp}${R.count > R.rows.length ? L`；下表只列最后 ${R.rows.length} 次` : ''}）· 平均首字 ${sec(ttft)} · 平均速度 ${tps === null ? '—' : Math.round(tps) + T(' token/秒')} · 缓存帮你省了约 ${money(R.saved, 4)}</div>
      <div>钱花在哪（按价格表估算）：输入 ${money(pc.in, 4)}${pct(pc.in)} · 缓存写 ${money(pc.cw, 4)}${pct(pc.cw)} · 缓存读 ${money(pc.cr, 4)}${pct(pc.cr)} · 输出 ${money(pc.out, 4)}${pct(pc.out)}</div>
      ${R.count > R.rows.length ? L`<div>只列出最近 ${R.rows.length} 次</div>` : ''}
      <div class="table-scroll"><table class="u-table"><thead><tr><th>#</th><th>谁</th><th>模型</th><th>输入</th><th>缓存读</th><th>缓存写</th><th>输出</th><th>命中</th><th>首字</th><th>token/秒</th><th>花费</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${meta.session_id ? T('<div><button class="link" data-a="act">在“请求明细”里看这个对话的全部请求 →</button></div>') : ''}
    </div>`);
    const b = $('[data-a=act]', el);
    if (b) b.onclick = () => openActivity({ range: 'all', sid: meta.session_id });
    return el;
  }

  function renderChanges(it) {
    const outs = it.files.filter((f) => f.status !== 'D' && /^output\//.test(f.path));
    if (!outs.length) return renderChangeList(it);
    const wrap = h('<div></div>');
    wrap.appendChild(renderOutputs(outs, it.outs_total));
    wrap.appendChild(renderChangeList(it));
    return wrap;
  }
  function renderChangeList(it) {
    const add = it.add_total ?? it.files.reduce((s, f) => s + (f.add || 0), 0);
    const del = it.del_total ?? it.files.reduce((s, f) => s + (f.del || 0), 0);
    const el = h(L`<details class="changes"><summary data-tip="changes">${icon('file')}这一轮改了 ${it.files_total || it.files.length} 个文件
      <span class="plus">+${add}</span> <span class="minus">−${del}</span>${icon('down')}</summary><div class="ch-list"></div></details>`);
    if (!it.commit) el.classList.add('plain');      // 没存档的文件夹：只知道改了哪些，不知道加减了几行
    const list = $('.ch-list', el);
    for (const f of it.files) {
      const row = h(`<div class="ch-row"><span class="badge ${esc(f.status)}">${STATUS_LABEL[f.status] || T('修改')}</span>
        <span class="ch-path" title="${esc(f.path)}">${esc(f.path)}</span>
        ${f.add === null ? (it.commit ? T('<span class="f-meta">二进制</span>') : '') : `<span class="plus">+${f.add}</span><span class="minus">−${f.del}</span>`}
        ${f.add === null ? '' : T('<button class="btn small" data-a="diff">查看改动</button>')}
        ${f.status === 'D' ? '' : T('<button class="btn small" data-a="open">打开</button>')}</div>`);
      const d = $('[data-a=diff]', row);
      if (d) d.onclick = () => showDiff(it.commit, f.path);
      const o = $('[data-a=open]', row);
      if (o) o.onclick = () => openPath(f.path);
      list.appendChild(row);
    }
    return el;
  }
  async function showDiff(commit, path) {
    let res;
    try { res = await api(`/api/diff?commit=${encodeURIComponent(commit)}&path=${encodeURIComponent(path)}`); } catch (e) { return toast(e.message, 'error'); }
    const lines = res.diff.split('\n').map((l) => {
      const cls = l.startsWith('+++') || l.startsWith('---') || l.startsWith('diff ') || l.startsWith('index ') || l.startsWith('new file') || l.startsWith('deleted file') ? 'meta'
        : l.startsWith('@@') ? 'hunk' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : '';
      return `<span class="${cls}">${esc(l) || ' '}</span>`;
    }).join('');
    modal(L`<div class="modal-head"><h2>${esc(path)}</h2><button class="icon-btn" data-close title="关闭" aria-label="关闭">${icon('x')}</button></div>
      <div class="modal-body"><p class="u-sub">绿色是新增的内容，红色是删掉的内容。${res.truncated ? T('（太长了，只显示前面一部分）') : ''}</p><pre class="diff">${lines}</pre></div>
      <div class="modal-foot"><button class="btn" data-close>关闭</button></div>`, 'wide');
  }

  // 回答里像文件路径的 `代码`，点一下就打开
  function looksLikePath(t) {
    if (!t || t.length > 200 || /[<>|*?"]/.test(t) || /^https?:/i.test(t)) return false;
    if (/^(\.\/)?(workspace[\\/])?(output|uploads)([\\/].*)?$/i.test(t)) return true;
    return /\.[A-Za-z0-9]{1,8}$/.test(t) && !/\s{2}|\(|\)|=|;/.test(t);
  }
  function normPath(t) {
    let p = t.trim().replace(/\\/g, '/');
    const i = p.toLowerCase().lastIndexOf('/workspace/');
    if (i >= 0) p = p.slice(i + 11);
    return p.replace(/^\.\//, '').replace(/^workspace\//i, '');
  }
  function enhanceMarkdown(md) {
    md.querySelectorAll('img').forEach((img) => {
      const src = img.getAttribute('src') || '';
      if (/^(data:|blob:)/i.test(src)) return;
      const a = document.createElement('a');
      a.href = src; a.textContent = L`🖼 图片：${img.getAttribute('alt') || src}`;
      img.replaceWith(a);
    });
    md.querySelectorAll('code').forEach((c) => {
      if (c.closest('pre') || !looksLikePath(c.textContent.trim())) return;
      c.classList.add('path-link');
      c.dataset.tip = T('点击打开（在 workspace 里找这个文件或文件夹）');
      c.onclick = () => openPath(normPath(c.textContent));
      keyable(c, 'link');
    });
    md.querySelectorAll('a').forEach((a) => {
      const href = a.getAttribute('href') || '';
      // 先按浏览器的规矩把网址规范一下再判断：127.1、2130706433、0x7f000001 浏览器都当成 127.0.0.1，
      // 以前只认四段写法，这些写法会在助手窗口里打开，口令 cookie 跟着带过去（2026-12-02 审查实测）
      let local = '';
      try {
        const u = new URL(href);
        if (/^https?:$/.test(u.protocol) && /^(127\.\d+\.\d+\.\d+|localhost|\[::1\]|0\.0\.0\.0)$/i.test(u.hostname)) local = u.href;
      } catch (e) { /* 不是完整网址：下面按相对链接处理 */ }
      if (local) {
        // 本机网址（Agent 起的预览服务）：用系统浏览器打开。助手窗口里的口令 cookie 不分端口，在这里打开会被带过去
        a.title = T('用系统浏览器打开（本机网址）');
        a.onclick = (e) => { e.preventDefault(); post('/api/open-url', { url: local }).catch((err) => toast(err.message, 'error')); };
        return;
      }
      if (/^(https?:|mailto:)/i.test(href)) { a.target = '_blank'; a.rel = 'noopener noreferrer'; return; }
      if (!href || href.startsWith('#')) return;
      // //主机/共享、\\主机\共享：网络共享，不当成文件打开（点了会去连那台机器，可能带上 Windows 登录凭据）
      if (/^[\\/]{2}/.test(href)) { a.removeAttribute('href'); a.title = T('网络共享链接，不能直接打开'); return; }
      // 回答里的相对链接（比如 output/报告.xlsx）：在电脑上打开这个文件，而不是打开一个空白的 404 网页
      a.removeAttribute('href');
      a.classList.add('file-link');
      a.title = T('在电脑上打开这个文件');
      a.onclick = (e) => { e.preventDefault(); let p = href; try { p = decodeURIComponent(href); } catch (_) {} openPath(p.replace(/^\.\//, '')); };
      keyable(a, 'link');     // 去掉 href 后 Tab 走不到了：补上
    });
    md.querySelectorAll('pre').forEach((pre) => {
      const b = h(`<button class="copy-code">${T('复制')}</button>`);
      // 复制时先去掉按钮自己的字（按钮是加在代码后面的，按实际显示的字去掉，中英文都对）
      b.onclick = () => { const t = pre.innerText, w = b.textContent; copyText((t.endsWith(w) ? t.slice(0, -w.length) : t).trimEnd()); };
      pre.appendChild(b);
    });
  }

  // 确认卡片上显示命令：看不见的字（改文字方向、零宽、控制字符）换成看得见的 ⟨U+202E⟩，一长串空行缩成一行说明。
  // 只改显示，运行的还是原命令。以前塞几十个空行或反向字符，危险的后半截就不出现在卡片上（2026-12-13 安全测试）
  const INVIS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]/g;
  function showCmd(s) {
    const mark = (t) => `<mark class="invis">${t}</mark>`;
    return esc(s)
      .replace(INVIS, (c) => mark(`⟨U+${c.codePointAt(0).toString(16).toUpperCase().padStart(4, '0')}⟩`))
      .replace(/\r?\n(?:[ \t\r]*\n){3,}/g, (m) => `\n${mark(L`（中间空了 ${m.split('\n').length - 2} 行）`)}\n`);
  }

  function renderApproval(it) {
    if (it.status !== 'pending') {
      const no = it.status === 'denied';
      const txt = no ? L`已拒绝${it.reason ? PUNCT.colon + esc(it.reason) : ''}` : it.status === 'allowed_bypass' ? T('已允许，命令审批改成了“全部放行”') : it.status === 'allowed_all' ? T('已允许（这次对话后面的命令不再询问）') : T('已允许');
      return h(`<div class="decided ${no ? 'no' : 'yes'}">${icon(no ? 'x' : 'check')}<span>${it.is_cmd ? T('命令') : esc(it.tool)}</span><code>${showCmd(short(it.command || it.target, 100))}</code><span>${txt}</span></div>`);
    }
    const el = h(L`<div class="card approval">
      <div class="card-head">${icon('shield')}${it.is_cmd ? T('Agent 想运行一条命令，需要你同意') : L`Agent 想使用 ${esc(it.tool)}，需要你同意`}</div>
      ${it.purpose ? L`<div class="purpose">用途：${esc(it.purpose)}</div>` : ''}
      ${String((it.is_cmd ? it.command : it.target) || '').split('\n').length > 12 ? L`<div class="card-tip">这条命令有 ${String((it.is_cmd ? it.command : it.target) || '').split('\n').length} 行，往下滚动看完再决定。</div>` : ''}
      <pre class="cmd">${showCmd(it.is_cmd ? it.command : it.target)}</pre>
      <div class="card-actions">
        <button class="btn primary" data-c="yes">${icon('check')}允许</button>
        <button class="btn" data-c="bypass" data-tip="bypass_btn">改成全部放行</button>
        <button class="btn ghost" data-c="no">拒绝</button>
      </div>
      <div class="deny-row" hidden><input class="input" placeholder="（可选）告诉它为什么拒绝，或者应该怎么做"><button class="btn danger" data-c="no2">确认拒绝</button></div>
      <div class="card-tip">看不懂这条命令？可以点“拒绝”，写上“先解释一下这条命令是干什么的”。</div>
    </div>`);
    const decide = (choice, reason = '') => send({ type: 'approve', id: it.id, choice, reason });
    // 只认卡片自己按钮行里的按钮（:scope >）：卡片标题等地方就算混进了带 data-c 的东西，也接不到“允许”（2026-12-13 安全测试）
    $(':scope > .card-actions > [data-c=yes]', el).onclick = () => decide('yes');
    $(':scope > .card-actions > [data-c=bypass]', el).onclick = () => decide('bypass');
    $(':scope > .card-actions > [data-c=no]', el).onclick = () => { $('.deny-row', el).hidden = false; $('.deny-row input', el).focus(); };
    $(':scope > .deny-row > [data-c=no2]', el).onclick = () => decide('no', $('.deny-row input', el).value);
    $('.deny-row input', el).onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) decide('no', e.target.value); };
    return el;
  }

  // /plan 的方案卡片：批准后才开始改文件、运行命令
  function renderPlanReview(it) {
    if (it.status !== 'pending') {
      const t = { approved: T('已批准方案，开始动手'), revise: L`已要求修改方案：${it.reason || ''}`, cancelled: T('已取消这个方案') }[it.status] || it.status;
      const el = h(L`<details class="plan-done ${esc(it.status)}"><summary>${icon(it.status === 'approved' ? 'check' : it.status === 'revise' ? 'pencil' : 'x')}${esc(t)}<span class="f-meta">（点开看方案）</span></summary><div class="md"></div></details>`);
      $('.md', el).innerHTML = it.html; enhanceMarkdown($('.md', el));
      return el;
    }
    const el = h(L`<div class="card plan-card">
      <div class="card-head">${icon('layout')}Agent 的方案：看看行不行，批准后才开始动手</div>
      <div class="md plan-md"></div>
      ${(Array.isArray(it.notes) ? it.notes : []).map((n) => `<div class="plan-warn">${icon('alert')}<span>${esc(n)}</span></div>`).join('')}
      <div class="card-actions">
        <button class="btn primary" data-c="approve">${icon('check')}批准并开始</button>
        <button class="btn" data-c="revise">${icon('pencil')}我要修改</button>
        <button class="btn ghost" data-c="cancel">取消</button>
      </div>
      <div class="deny-row" hidden><input class="input" placeholder="想怎么改？比如：不要动原文件，结果另存一份"><button class="btn primary" data-c="revise2">发送修改意见</button></div>
      <div class="card-tip">出方案这一步只读文件、不改任何东西，花费很少。批准后会自动进入目标模式：做完由验收员检查，没做完会接着干。方向不对就点“我要修改”。</div>
    </div>`);
    $('.plan-md', el).innerHTML = it.html;
    enhanceMarkdown($('.plan-md', el));
    const decide = (choice, reason = '') => send({ type: 'approve', id: it.id, choice, reason });
    $(':scope > .card-actions > [data-c=approve]', el).onclick = () => decide('approve');
    $(':scope > .card-actions > [data-c=cancel]', el).onclick = () => decide('cancel');
    $(':scope > .card-actions > [data-c=revise]', el).onclick = () => { $('.deny-row', el).hidden = false; $('.deny-row input', el).focus(); };
    const sendRevise = () => { const v = $('.deny-row input', el).value.trim(); if (!v) return toast(T('写一下想怎么改'), 'error'); decide('revise', v); };
    $(':scope > .deny-row > [data-c=revise2]', el).onclick = sendRevise;
    $('.deny-row input', el).onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) sendRevise(); };
    return el;
  }

  function renderQuestion(it) {
    if (it.status !== 'pending') {
      const ans = it.status === 'skipped' ? T('已跳过，让它自己决定') : T('已回答：') + Object.values(it.answers || {}).join(PUNCT.semi);
      return h(`<div class="decided yes">${icon('help')}<span>${esc(ans)}</span></div>`);
    }
    const qs = it.questions || [];
    // 整句分开写（以前“Agent 想先问你”+“一个问题”拼起来，德语、法语读出来是“想问你一个问题 3 个问题”）
    const askHead = qs.length > 1 ? L`Agent 想先问你 ${qs.length} 个问题` : T('Agent 想先问你一个问题');
    const el = h(L`<div class="card question"><div class="card-head">${icon('help')}${askHead}</div><div class="qs"></div>
      <div class="card-actions"><button class="btn primary" data-a="submit">提交回答</button><button class="btn ghost" data-a="skip">跳过，让它自己决定</button></div></div>`);
    const picked = qs.map(() => new Set());
    qs.forEach((q, qi) => {
      const block = h(L`<div class="q-block"><div class="q-title">${esc(q.question)}${q.multiSelect ? T('（可多选）') : ''}</div><div class="q-opts"></div>
        <input class="input q-other" placeholder="其他想法？直接写在这里"></div>`);
      (q.options || []).forEach((o) => {
        const b = h(`<button class="q-opt"><b>${esc(o.label)}</b>${o.description ? `<span>${esc(o.description)}</span>` : ''}</button>`);
        b.onclick = () => {
          if (!q.multiSelect) { picked[qi].clear(); block.querySelectorAll('.q-opt').forEach((x) => x.classList.remove('on')); }
          if (picked[qi].has(o.label)) { picked[qi].delete(o.label); b.classList.remove('on'); } else { picked[qi].add(o.label); b.classList.add('on'); }
        };
        $('.q-opts', block).appendChild(b);
      });
      $('.qs', el).appendChild(block);
    });
    $(':scope > .card-actions > [data-a=submit]', el).onclick = () => {
      const answers = {};
      let missing = false;
      qs.forEach((q, qi) => {
        const other = el.querySelectorAll('.q-other')[qi].value.trim();
        const parts = [...picked[qi]];
        if (other) parts.push(other);
        if (!parts.length) missing = true;
        answers[q.question] = parts.join(', ');
      });
      if (missing) { toast(T('还有问题没回答，或者点“跳过”'), 'error'); return; }
      send({ type: 'answer', id: it.id, answers });
    };
    $(':scope > .card-actions > [data-a=skip]', el).onclick = () => send({ type: 'answer', id: it.id, answers: null });
    return el;
  }

  // 自动滚动：只有你停在底部附近时才跟着滚
  let stick = true;
  // 上面冒出一条提示（上次没做完、这一步没动静）时，能看到的高度变小了：本来在最底下的，还留在最底下
  new ResizeObserver(() => { if (stick && hasContent()) scrollEl.scrollTop = scrollEl.scrollHeight; }).observe(scrollEl);
  const hasContent = () => items.some((x) => x && !x.hidden);
  scrollEl.addEventListener('scroll', () => {
    stick = !hasContent() || scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 120;
    $('#to-bottom').hidden = stick;
  });
  function afterChange() {
    const any = hasContent();
    $('#welcome').hidden = any;
    updateTyping();
    // 新对话从头看起：窗口矮的时候，滚到底会把标题和前几张卡片滚没了
    if (stick) requestAnimationFrame(() => { scrollEl.scrollTop = any ? scrollEl.scrollHeight : 0; });
  }
  function updateTyping() {
    const last = [...items].reverse().find((x) => x && !x.hidden);
    const waitingUser = items.some((x) => x && (x.kind === 'approval' || x.kind === 'question' || x.kind === 'plan_review') && x.status === 'pending');
    const streaming = last && last.kind === 'assistant' && last.streaming && last.text;
    const show = meta.busy && !waitingUser && !streaming;
    $('#typing').hidden = !show;
    if (show) {
      const running = last && last.kind === 'tool' && last.status === 'running';
      const quiet = meta.quiet_since ? Math.round(Date.now() / 1000 - meta.quiet_since) : 0;
      $('#typing-text').textContent = meta.saving ? T('说完了，正在存档（撤销用）') : running ? T('正在干活') : !quiet ? T('思考中')
        : L`思考中 · 服务器 ${quiet} 秒没有回应了，可能是网络断了。满 5 分钟它会自己重试；等不及就点停止，再发一次`;
    }
    const st = $('#status');
    st.hidden = !meta.busy;
    st.classList.toggle('wait', !!waitingUser);
    st.dataset.state = waitingUser ? 'wait' : meta.planning ? 'plan' : 'work';
    updateLive();
  }

  // 任务做完、或者需要你确认时，如果窗口不在前台就弹系统通知
  let notifyAsked = false;
  function askNotifyPermission() {
    if (notifyAsked || !('Notification' in window) || Notification.permission !== 'default') return;
    notifyAsked = true;
    Notification.requestPermission().catch(() => {});
  }
  let baseTitle = T('远航');
  // 运行中：状态条和窗口标题显示已用时间和实时花费（借鉴 Copilot / Grok / DeepSeek Harness）
  function elapsed() {
    if (!meta.turn_started) return '';
    const s = Math.max(0, Math.round(Date.now() / 1000 - meta.turn_started));
    return clock(s);
  }
  // 窗口标题每变一次，Edge 都会把任务栏图标换回它放大的小图标（发糊，2026-12-31 发现）。
  // 所以标题里的时间和花费一分钟才更新一次，内容没变就不写；状态条照样每秒走
  function setTitle(t) { if (document.title !== t) document.title = t; }
  let workTitle = { key: '', text: '' };
  function liveTitle(state, cost) {
    const s = meta.turn_started ? Math.max(0, Math.round(Date.now() / 1000 - meta.turn_started)) : 0;
    const min = Math.floor(s / 60), key = [state === 'wait', min, baseTitle].join('|');
    const time = state === 'wait' ? T('等你确认') : min ? fmtDur(min * 60) : '';
    if (key !== workTitle.key) workTitle = { key, text: '⏳ ' + (time ? time + cost + ' · ' : '') + baseTitle };
    return workTitle.text;
  }
  function updateLive() {
    const st = $('#status');
    if (!meta.busy) { if (document.title.startsWith('⏳')) setTitle(baseTitle); return; }
    const state = st.dataset.state;
    const label = state === 'wait' ? L`${icon('shield')}等你确认` : `<span class="spin"></span>${state === 'plan' ? T('出方案中（只读）') : T('工作中')}`;
    const cost = meta.live_cost ? L` · 约 ${fmtMoney(meta.live_cost)}` + (meta.turn_cap ? ` / ${capMoney(meta.turn_cap)}` : '') : '';
    st.innerHTML = `${label} · ${elapsed()}${cost}`;
    st.dataset.tip = 'live';
    if (!document.hasFocus()) setTitle(liveTitle(state, cost));
  }
  setInterval(() => { if (meta.busy) { (meta.quiet_since ? updateTyping : updateLive)(); updateRunning(); } }, 1000);
  function updateRunning() {
    messagesEl.querySelectorAll('.tool-time').forEach((el) => {
      const s = Math.round((Date.now() - el.dataset.t0) / 1000);
      el.textContent = s >= 20 ? fmtDur(s) : '';
    });
    if (meta.stuck) renderStuck();
  }
  // 一条命令半天没动静：可以只停这一步，整件事接着做
  function renderStuck() {
    const s = meta.busy && meta.stuck, bar = $('#stuck-bar');
    if (!s) { bar.hidden = true; bar.innerHTML = ''; return; }
    const mins = Math.max(1, Math.floor((Date.now() - s.since) / 60000)), left = s.until ? Math.max(0, Math.ceil((s.until - Date.now()) / 60000)) : 0;
    const key = [s.desc, mins, left, s.keep].join('|');
    if (bar.dataset.key === key && !bar.hidden) return;
    bar.dataset.key = key;
    bar.innerHTML = L`${icon('alert')}<div class="stuck-text"><b>这一步 ${mins} 分钟没有动静，可能卡住了</b><span title="${esc(s.desc)}">${esc(s.desc)}</span>
      <span>${s.keep ? T('好，继续等它。') : left ? L`没人管的话，${left} 分钟后自动停掉这一步，Agent 会接着做。` : T('正在停掉这一步…')}</span></div>
      ${s.keep ? '' : T('<button class="btn small" data-a="keep">继续等</button>')}${T('<button class="btn small primary" data-a="stop">停掉这一步</button>')}`;
    bar.querySelectorAll('[data-a]').forEach((b) => b.onclick = () => {
      if (!send({ type: b.dataset.a === 'stop' ? 'stop_step' : 'keep_waiting' })) return;
      if (b.dataset.a === 'stop') { bar.hidden = true; toast(T('正在停掉这一步，Agent 会接着做'), 'ok'); }
    });
    bar.hidden = false;
  }
  function lastSentence() {
    const a = [...items].reverse().find((x) => x && x.kind === 'assistant' && !x.hidden && (x.text || '').trim());
    if (!a) return '';
    const parts = a.text.replace(/[#*`>|-]/g, ' ').split(/(?<=[。！？!?\n])/).map((x) => x.trim()).filter(Boolean);
    return short(parts[parts.length - 1] || '', 80);
  }
  // 一轮停下时电脑弹的通知：以前不管结果都写“做完了”，花到上限、出错、在等你回答也是（2026-12-30 发现）
  let goalInTurn = false;
  function endNote(m) {
    const name = short(m.title || T('对话'), 30);
    const last = [...items].reverse().find((x) => x && (x.kind === 'user' || (x.kind === 'notice' && x.level === 'error')));
    const err = last && last.kind === 'notice' ? last.text : '';
    const g = goalInTurn && m.goal;
    const why = short(err || (g && g.reason) || '', 120), tail = why ? PUNCT.colon + why : '';
    if (g && g.status === 'waiting') return L`「${name}」在等你回答${tail}`;
    if (m.resume && m.resume.kind === 'auto') return L`「${name}」暂停了：${m.resume.why}。恢复后会自动接着做`;
    if (err || (g && ['stopped', 'budget', 'stalled'].includes(g.status))) return L`「${name}」没做完就停下了${tail}`;
    return L`「${name}」做完了${lastSentence() ? PUNCT.colon + lastSentence() : ''}`;
  }
  function notify(body) {
    if (document.hasFocus()) return;
    setTitle('● ' + baseTitle);
    if ('Notification' in window && Notification.permission === 'granted') {
      try {
        const n = new Notification(T('远航'), { body, icon: '/static/icon.svg', tag: 'claude-assistant' });
        n.onclick = () => { window.focus(); n.close(); };
      } catch { /* 忽略 */ }
    }
  }
  window.addEventListener('focus', () => setTitle(baseTitle));

  // ------------------------------------------------------------------ 顶栏、侧栏状态
  /** 顶栏的“上下文”：整页状态变了画一次，干活时跟着实时花费更新。 */
  function renderCtx(m) {
    const ctx = $('#ctx');
    const k = Math.round((m.context_tokens || 0) / 1000);
    ctx.hidden = false;                 // 一直显示：没开始聊也能先选上下文大小
    const cap = ctxLabel(m.compact_at || 400000);
    // 真正开始压缩的位置：Claude 程序报的数（比上限少约 33K，留给写总结）；还没问到时按上限减 33K 估
    const point = ctxLabel(m.compact_point || Math.max(0, (m.compact_at || 400000) - 33000));
    ctx.textContent = k ? L`上下文 ${k}K / ${cap}` : L`上下文 ${cap}`;
    ctx.classList.toggle('warn', (m.context_tokens || 0) > (m.nudge_at || 120000));
    const hhmm = (ms) => new Date(ms).toTimeString().slice(0, 5);
    const cacheTxt = m.cache_until > Date.now() ? (m.cache_keep > 1 ? L`\n缓存留到约 ${hhmm(m.cache_until)}（快过期时自动续）：这之前接着聊，前面的内容按约 5% 的价重读。`
      : L`\n缓存留到约 ${hhmm(m.cache_until)}：这之前接着聊，前面的内容按约 5% 的价重读。`) : '';
    const idleTxt = cacheTxt + (m.idle_at ? L`\n放着不动到 ${new Date(m.idle_at).toTimeString().slice(0, 5)} 会自动做“闲置压缩”（缓存快过期前先压缩，回来时省钱）。` : '');
    ctx.dataset.tip = L`上下文：这个对话目前约 ${k}K token。每次请求都要把它们重读一遍：缓存打折（约 5% 价），但越长越贵。\n到 ${point} 附近会自动压缩（上限 ${cap}，留一点余量写总结）${(m.nudge_at || 120000) < (m.compact_at || 400000) ? L`；超过 ${Math.round((m.nudge_at || 120000) / 1000)}K 会提醒你换件事时开新对话` : ''}。${idleTxt}\n点这里切换上下文大小、手动压缩或交接。`;
  }

  function setMeta(m) {
    const prev = meta;
    meta = m;
    if (m.busy && m.goal && m.goal.status === 'active') goalInTurn = true;
    if (prev.busy && !m.busy) { notify(endNote(m)); goalInTurn = false; }
    if (prev.busy && !m.busy && !$('#usage-view').hidden) loadUsage();   // 开着用量页时一轮做完：这一轮刚记进账本，重新读一次
    // 验收通过、核对也做完了才算完成（核对还在做时先不提醒）
    const finished = (g) => g && g.status === 'done' && g.verify !== 'running';
    if (prev.goal && !finished(prev.goal) && finished(m.goal)) {
      const half = m.goal.verify === 'unfinished';
      notify(half ? T('目标完成了，但核对没做完') : T('目标完成了！')); toast(half ? T('🎯 目标达成（核对没做完）') : T('🎯 目标达成'), 'ok', 4000);
    }
    $('#title').textContent = m.title || T('新对话');
    baseTitle = (m.title ? m.title + ' - ' : '') + T('远航');
    if (document.hasFocus() || !/^(●|⏳)/.test(document.title) || (!m.busy && document.title.startsWith('⏳'))) setTitle(baseTitle);
    const mod = models.find((x) => x.id === m.model) || models.find((x) => x.id === baseModel(m.model)) || { name: m.model, note: '' };
    const btn = $('#model-btn');
    btn.innerHTML = `${esc(mod.name)} <small>${esc(mod.note)}</small>${icon('down')}`;
    btn.disabled = !!m.busy;
    renderCtx(m);
    const sc = $('#session-cost');
    sc.hidden = !(m.session_cost > 0);
    sc.textContent = L`已花 ${fmtMoney(m.session_cost)}`;
    renderCredit(m.cycle || {});
    renderUpdate(m.update);
    renderEffort();
    renderQueue();
    renderGoal();
    renderPlan();
    const chip = $('#approval-chip');
    chip.textContent = m.approval_mode === 'bypass' ? T('命令：全部放行') : T('命令：智能判断');
    chip.classList.toggle('on', m.approval_mode === 'bypass');
    renderCap();
    renderStuck();
    renderWorkspace(m.workspace);
    setBusy(!!m.busy);
    // 新对话第一轮刚开始时还不在列表里：有了编号就刷新一次（以前要等做完才出现，长任务几个小时都看不到它）
    if (m.session_id && m.session_id !== listedFor && !sessions.some((x) => x.id === m.session_id)) {
      listedFor = m.session_id;
      setTimeout(loadSessions, 1500);      // 记录文件要等 Claude 程序写下第一句
    }
    markActiveSession();
    renderReader();
    updateTyping();
    if (m.has_key === false && !keyPrompted) { keyPrompted = true; openSettings(true); }
  }
  let keyPrompted = false;
  let listedFor = '';

  // key 还剩几天到期：按日历天算，到期那天是 0，过了是负数。
  // 以前按“到期那天 23:59:59”减现在再 Math.ceil：过期一天算出 -0，显示“还有 0 天过期”；到期当天显示“还有 1 天”
  function keyDaysLeft(dateStr, now = new Date()) {
    const today0 = new Date(now); today0.setHours(0, 0, 0, 0);
    return Math.round((new Date(dateStr + 'T00:00:00') - today0) / 86400000);
  }
  function renderCredit(c) {
    // 正在干活：这一轮的钱一轮结束才记账，先把实时估算加上（后台判断上限时也算了它）。
    // 以前看着离上限还远，后台却已经因为“到每日上限”把目标停了
    const live = meta.busy && Number(meta.live_cost) > 0 ? Number(meta.live_cost) : 0;
    const spent = toNum(c.spent) + live, today = toNum(c.today) + live;
    const pct = c.credit ? Math.min(100, (spent / c.credit) * 100) : 0;
    let keyLine = '';
    if (c.key_expires) {
      const days = keyDaysLeft(c.key_expires);
      if (Number.isNaN(days)) keyLine = '';
      else if (days < 0) keyLine = T('<div class="key-bad">API key 已过期，去设置里换一个</div>');
      else if (days === 0) keyLine = T('<div class="key-bad">API key 今天到期，记得换新的</div>');
      else if (days <= 5) keyLine = L`<div class="key-bad">API key 还有 ${days} 天过期，记得换新的</div>`;
      else if (days <= 10) keyLine = L`<div class="key-warn">API key 还有 ${days} 天过期</div>`;
      else keyLine = LANG !== 'zh'
        ? `<div>${L`API key ${new Date(c.key_expires.slice(0, 10) + 'T00:00').toLocaleDateString(LOCALE, { month: 'short', day: 'numeric' })} 到期`}</div>`
        : `<div>API key ${c.key_expires.slice(5).replace('-', '月')}日到期</div>`;
    }
    // 每日上限：用到八成变黄、到了变红（到了就不再发新消息，明天自动恢复）
    const dayPct = c.daily_cap ? today / c.daily_cap * 100 : 0;
    const dayLine = c.daily_cap ? L`<div class="${dayPct >= 100 ? 'key-bad' : dayPct >= 80 ? 'key-warn' : ''}">今天已用 ${fmtMoney(today)} / $${(+c.daily_cap).toFixed(2).replace(/\.00$/, '')}${dayPct >= 100 ? T('（到上限了，明天恢复）') : ''}</div>` : '';
    const liveLine = live ? L`<div class="credit-live">含进行中约 ${fmtMoney(live)}</div>` : '';
    $('#credit').innerHTML = L`<div class="row"><span>本月额度已用</span><span>${money(spent)} / $${c.credit || 200}</span></div>
      <div class="meter ${pct >= 90 ? 'bad' : pct >= 80 ? 'warn' : ''}"><i style="width:${Math.max(pct, 0.5)}%"></i></div>${dayLine}${liveLine}${keyLine}`;
  }

  // 自动更新：左下角说一声（有新版本可以装 / 刚更新过 / 没装上）
  function renderUpdate(u) {
    const box = $('#update-note');
    box.hidden = !u;
    box.classList.toggle('warn', !!u && u.state === 'failed');
    if (!u) { box.innerHTML = ''; return; }
    if (u.state === 'ready') {
      box.innerHTML = L`<span>新版本 v${esc(u.version)} 已经准备好</span><button class="btn small" id="update-now">现在更新</button>`;
      $('#update-now').onclick = async () => {
        try {
          await post('/api/update/apply');
          toast(T('正在更新：装好后窗口会自动刷新（一般十几秒，要装新的库时会久一点）'), 'ok', 15000);
        } catch (e) { toast(e.message, 'error', 6000); }
      };
    } else if (u.state === 'updated') {
      box.innerHTML = L`<span>已经更新到 v${esc(u.version)}</span>`;
      if (store.get('updated-shown', '') !== u.version) {
        store.set('updated-shown', u.version);
        const [a, b] = String(u.from || '').split('.').map(Number);
        if (a === 1 && b < 4) toast(T('Claude 助手从这一版起改名叫“远航”。设置和对话都没变，桌面图标也换成了新名字'), 'ok', 15000);
        else toast(L`已经更新到 v${u.version}`, 'ok', 6000);
      }
    } else if (u.state === 'failed') {
      box.innerHTML = T('<span>更新没装上，程序还是原来的版本。详情在 设置 → 更多设置</span>');
    } else { box.hidden = true; }
  }

  let busySince = 0;
  function setBusy(busy) {
    if (busy && !sendBtn.classList.contains('stop')) busySince = Date.now();
    sendBtn.classList.toggle('stop', busy);
    sendBtn.title = busy ? T('停止（输入框里有字时是排队发送）') : T('发送');
    sendBtn.setAttribute('aria-label', busy ? T('停止') : T('发送'));
    sendBtn.innerHTML = icon(busy ? 'stop' : 'up');
    updateSendEnabled();
  }
  function updateSendEnabled() {
    sendBtn.disabled = !meta.busy && !input.value.trim() && !attachments.length;
  }

  // 换模型前提醒：对话做到一半换模型，缓存要重新建立，下一轮反而更贵（借鉴 Kimi、WorkBuddy）
  const MODEL_PRICE = { 'claude-fable-5-2': [8, 40, 0.2], 'claude-opus-5-6': [4, 20, 0.2], 'claude-opus-5-5': [4, 20, 0.2], 'claude-sonnet-5-6': [2, 10, 0.1], 'claude-sonnet-5-5': [2, 10, 0.1], 'claude-haiku-5-5': [0.1, 0.5, 0.01] };
  // ---- 工作文件夹：侧栏上显示当前文件夹，点开可以换（最近用过的、选择其他文件夹…）----
  function renderWorkspace(ws) {
    if (!ws) return;
    $('#ws-name').textContent = ws.name;
    $('#ws-btn').title = ws.path;
    // 整句一起翻（以前粗体前后两半分开翻，日文、德文语序接不上）
    $('#welcome-main').innerHTML = L`我能读写 ${`<b id="welcome-ws">${esc(ws.custom ? ws.name : 'workspace')}</b>`} 文件夹里的文件、上网查资料、写代码和运行程序。`;
    $('#welcome-safety').textContent = ws.snap ? T('危险操作一律拦下，每一轮都能撤销。')
      : T('危险操作一律拦下。这个文件夹比较大，没开自动存档，改动不能一键撤销。');
    $('#foot-hint').textContent = T('AI 也会出错，重要内容请自己核对。') + (ws.snap ? T('每轮自动存档，改坏了可以撤销。') : T('这个文件夹没开自动存档，改动不能一键撤销。'));
  }
  async function switchWorkspace(target) {
    if (meta.busy) return toast(T('Agent 正在干活，等它做完再换文件夹'), 'error');
    const name = target.home ? T('workspace（默认）') : target.path.split(/[\\/]/).filter(Boolean).pop();
    const back = h(L`<div class="modal-back"><div class="modal small"><div class="modal-head"><h2>换到“${esc(name)}”？</h2></div>
      <div class="modal-body"><p>之后 Agent 就在这个文件夹里读写文件。${target.home ? '' : `<span class="ws-path">${esc(target.path)}</span>`}</p>
      <p class="u-sub">每个文件夹有自己的历史对话，当前对话会留在原来的文件夹里，切回去就能看到。“我的偏好”和技能在哪个文件夹都能用。程序会自动重启，几秒钟。${target.home ? '' : T('开着安全沙盒时，会给这个文件夹加一个“沙盒里的 Agent 可以写”的权限标记（只影响低级别的程序，你平时用不受影响）；第一次换过去要多等一会儿。')}</p></div>
      <div class="modal-foot"><button class="btn" data-a="cancel">取消</button><button class="btn primary" data-a="go">换过去</button></div></div></div>`);
    const choice = await askChoice(back);
    if (choice !== 'go') return;
    try {
      let r = await post('/api/workspace', target);
      if (r.needs_confirm) {
        const yes = await confirmBox(T('这个文件夹自带 Claude 的设置'),
          L`里面有 ${r.files.join(PUNCT.list)}。这些设置、技能会直接生效，其中的“钩子”和技能里写的命令能自己运行，不经过本程序的安全检查和审批。` +
          T('自己的项目可以放心；从网上下载的项目，先用记事本打开看看里面写了什么。'), T('我看过了，换过去'));
        if (!yes) return;
        r = await post('/api/workspace', { ...target, confirm_settings: true });
      }
      // 切换期间锁住输入框：这时发的消息会落在旧文件夹里、又被重启打断
      input.disabled = true; sendBtn.disabled = true;
      input.placeholder = T('正在切换工作文件夹，几秒后自动刷新…');
      toast(r.snap ? L`正在换到“${r.name}”，几秒后自动刷新…` : L`正在换到“${r.name}”。这个文件夹比较大，没开自动存档（改动不能一键撤销）。`, 'ok', 6000);
    } catch (e) { toast(e.message, 'error', 6000); }
  }
  async function pickWorkspace() {
    toast(T('正在打开“选择文件夹”窗口…'), 'info', 2000);
    let r;
    try { r = await post('/api/workspace/pick'); } catch (e) {
      if (e.offline) return toast(e.message, 'error', 6000);      // 后台关了（按标记认，不按中文字认：英文界面也对）
      // 弹不出选择文件夹的窗口：让你直接粘贴路径（以前提示“可以直接粘贴文件夹路径”，界面上却没有地方粘贴）
      const path = await promptBox(T('粘贴文件夹路径'), '', { ok: T('下一步'), maxlength: 1000, placeholder: T('比如 D:\\我的项目'),
        note: L`${e.message.replace(/[。.]$/, '')}。在资源管理器里打开要用的文件夹，点一下地址栏就能复制路径。` });
      if (path) switchWorkspace({ path: path.replace(/^"(.*)"$/, '$1') });   // 后面和选好文件夹以后一样：先确认，再换
      return;
    }
    if (!r.path) return;
    if (r.problem) return toast(r.problem, 'error', 6000);
    switchWorkspace({ path: r.path });
  }
  async function openWorkspaceMenu(anchor) {
    let ws;
    try { ws = await api('/api/workspaces'); } catch (e) { return toast(e.message, 'error'); }
    const entries = [{ label: ws.name, note: ws.path + (ws.snap ? '' : T('（没开自动存档）')), on: true, run: () => {} }];
    if (ws.custom) entries.push({ label: T('workspace（默认）'), note: T('程序自带的文件夹'), run: () => switchWorkspace({ home: true }) });
    for (const r of ws.recent.filter((x) => !x.current).slice(0, 5)) {
      entries.push({ label: r.name, note: r.ok ? r.path : L`${r.path}（现在找不到了）`, run: () => r.ok ? switchWorkspace({ path: r.path }) : toast(T('这个文件夹现在找不到了'), 'error') });
    }
    entries.push({ label: T('选择其他文件夹…'), note: T('弹出 Windows 的选择文件夹窗口'), run: pickWorkspace });
    entries.push({ label: T('在资源管理器里打开'), note: T('看看当前文件夹里有什么'), run: () => post('/api/open', { path: '.' }).catch((e) => toast(e.message, 'error')) });
    popMenu(anchor, entries);
  }
  $('#ws-btn').onclick = (e) => { e.stopPropagation(); openWorkspaceMenu(e.currentTarget); };

  // 换思考强度前提醒：Opus / Sonnet / Fable 换档会让对话部分的缓存重写一次（实测 Opus：系统提示和工具约 17K 的缓存保住，后面的对话重写）；Haiku 实测不受影响
  const SYSTEM_PREFIX_TOKENS = 17000;
  async function switchEffort(v, label) {
    const p = MODEL_PRICE[baseModel(meta.model)];
    const conv = Math.max(0, (meta.context_tokens || 0) - SYSTEM_PREFIX_TOKENS);
    const extra = p && baseModel(meta.model) !== 'claude-haiku-5-5' ?conv * (p[0] * (meta.cache_write_mult || 1.25) - p[2]) / 1e6 : 0;
    if (meta.session_id && extra >= 0.05) {
      const back = h(L`<div class="modal-back"><div class="modal small"><div class="modal-head"><h2>思考强度换成“${esc(label)}”？</h2></div>
        <div class="modal-body"><p>这个对话已经有约 ${Math.round(conv / 1000)}K token 的内容。换档后这部分缓存要重写一次，<b>下一轮大约多花 ${fmtMoney(extra)}</b>，之后恢复正常。</p>
        <p class="u-sub">最省钱的换档时机：对话刚开始，或者刚用 /compact 压缩完。</p></div>
        <div class="modal-foot"><button class="btn" data-a="cancel">取消</button><button class="btn primary" data-a="go">直接换</button></div></div></div>`);
      const choice = await askChoice(back);
      if (choice !== 'go') return;
    }
    if (send({ type: 'effort', effort: v })) toast(L`思考强度：${label}（从下一句话开始）`, 'ok');
  }
  async function switchModel(id) {
    const ctx = meta.context_tokens || 0;
    const bid = baseModel(id);
    if (meta.session_id && ctx > 20000 && MODEL_PRICE[bid]) {
      // Haiku 一次输入超过 10 万 token 整次按高一档（和后台价格表一样；以前按低档，少估 5 倍）
      const p = bid === 'claude-haiku-5-5' && ctx > 100000 ? [0.50, 2.50, 0.05] : MODEL_PRICE[bid];
      const extra = ctx * (p[0] * (meta.cache_write_mult || 1.25) - p[2]) / 1e6;
      const back = h(L`<div class="modal-back"><div class="modal small"><div class="modal-head"><h2>换成 ${esc(modelName(id))}？</h2></div>
        <div class="modal-body"><p>这个对话已经有约 ${Math.round(ctx / 1000)}K token 的上下文。换模型后缓存要重新建立，<b>下一轮大约多花 ${fmtMoney(extra)}</b>，之后恢复正常。</p>
        <p class="u-sub">如果接下来要做的是另一件事，开新对话再换更省钱。</p></div>
        <div class="modal-foot"><button class="btn" data-a="cancel">取消</button><button class="btn" data-a="new">开新对话再换</button><button class="btn primary" data-a="go">直接换</button></div></div></div>`);
      const choice = await askChoice(back);
      if (choice === 'cancel') return;
      if (choice === 'new') { if (meta.busy) return toast(T('Agent 正在干活，等它做完'), 'error'); if (!send({ type: 'new' })) return; }
    }
    if (send({ type: 'model', model: id })) toast(L`已换成 ${modelName(id)}`, 'ok');   // 没连上时别再弹“已换成”
  }

  // 菜单里上下方向键换项（模型菜单、“…”这类小菜单）
  function menuArrows(e) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const list = [...e.currentTarget.querySelectorAll('.menu-item')];
    if (!list.length) return;
    e.preventDefault();
    const i = list.indexOf(document.activeElement), down = e.key === 'ArrowDown';
    list[i < 0 ? (down ? 0 : list.length - 1) : (i + (down ? 1 : list.length - 1)) % list.length].focus();
  }
  // 模型选择：打开后焦点进菜单（停在当前模型上），Esc 或选好以后关掉、焦点回到按钮（以前 Esc 关不掉，焦点也不进菜单）
  function closeModelMenu(refocus) {
    const menu = $('#model-menu');
    if (menu.hidden) return;
    menu.hidden = true;
    if (refocus) $('#model-btn').focus();
  }
  $('#model-btn').onclick = (e) => {
    e.stopPropagation();
    const menu = $('#model-menu');
    if (!menu.hidden) { closeModelMenu(true); return; }
    menu.innerHTML = models.map((m) => `<button class="menu-item ${m.id === meta.model || m.id === baseModel(meta.model) ? 'on' : ''}" data-id="${esc(m.id)}">
      <span class="mi-main"><b>${esc(m.name)}</b><span>${esc(m.note)}${m.price ? T(' · 每百万 token ') + esc(m.price) : ''}</span></span>${icon('check')}</button>`).join('');
    menu.querySelectorAll('.menu-item').forEach((b) => b.onclick = () => {
      closeModelMenu(true);
      if (b.dataset.id === meta.model) return;
      if (meta.busy) return toast(T('Agent 正在干活，等它做完再换模型'), 'error');
      switchModel(b.dataset.id);
    });
    menu.hidden = false;
    const first = menu.querySelector('.menu-item.on') || menu.querySelector('.menu-item');
    if (first) first.focus();
  };
  $('#model-menu').addEventListener('keydown', menuArrows);
  // Tab 离开菜单就收起（不然菜单一直开着挡在那里）
  $('#model-picker').addEventListener('focusout', (e) => { if (!e.currentTarget.contains(e.relatedTarget)) $('#model-menu').hidden = true; });
  document.addEventListener('click', () => { $('#model-menu').hidden = true; });

  // ------------------------------------------------------------------ 历史对话
  // 整理对话：tidy 是选中的对话 id（null = 平时）；showArchived = 正在看“已归档”的（归档的不在列表里，能恢复）
  let tidy = null, showArchived = false, archivedN = 0;
  async function loadSessions() {
    const my = ++sessSeq;
    try {
      const arch = showArchived;
      const r = await api('/api/sessions' + (arch ? '?archived=1' : ''));
      if (my !== sessSeq) return;
      sessions = r.sessions; archivedN = r.archived_n || 0;
      if (!arch) activeSessions = r.sessions;
      if (tidy) tidy = new Set([...tidy].filter((id) => sessions.some((s) => s.id === id)));
      renderSessions();
    } catch { /* 后台还没就绪 */ }
  }
  function groupLabel(ms) {
    const d = new Date(ms), now = new Date();
    const day = 86400000;
    const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (ms >= startToday) return T('今天');
    if (ms >= startToday - day) return T('昨天');
    if (ms >= startToday - 7 * day) return T('7 天内');
    if (ms >= startToday - 30 * day) return T('30 天内');
    return LANG === 'zh' ? `${d.getFullYear()}年${d.getMonth() + 1}月` : d.toLocaleDateString(LOCALE, { year: 'numeric', month: 'long' });
  }
  function renderSessions() {
    const q = $('#session-search').value.trim().toLowerCase();
    const list = sessions.filter((s) => !q || s.title.toLowerCase().includes(q)).sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0));
    const nav = $('#sessions');
    nav.innerHTML = '';
    renderBulkBar(list);
    if (showArchived) {
      const head = h(L`<div class="sess-group arch-head">已归档的对话${tidy ? '' : T('（点一个就恢复并打开）')}<button class="link">返回</button></div>`);
      $('button', head).onclick = () => { showArchived = false; tidy = null; loadSessions(); };
      nav.appendChild(head);
    }
    if (!list.length) { nav.appendChild(h(`<div class="empty-side">${q ? T('没有找到') : showArchived ? T('没有归档的对话') : meta.workspace && meta.workspace.custom ? T('这个文件夹还没有对话记录') : T('还没有对话记录')}</div>`)); return; }
    let last = '';
    for (const s of list) {
      const g = s.pinned ? TX('@group.pinned', '置顶') : groupLabel(s.updated);
      if (g !== last) { nav.appendChild(h(`<div class="sess-group">${g}</div>`)); last = g; }
      // tabindex + 回车 / 空格：键盘也能打开旧对话（以前对话行只能用鼠标点，Tab 走不到）
      const el = h(`<div class="sess ${tidy && tidy.has(s.id) ? 'picked' : ''}" data-id="${esc(s.id)}" title="${esc(s.title)}\n${esc(fmtTime(s.updated))}" tabindex="0" role="button">${tidy ? `<input type="checkbox" class="sess-check" ${tidy.has(s.id) ? 'checked' : ''} tabindex="-1">` : ''}<span class="sess-title">${esc(s.title)}</span>
        ${tidy || showArchived ? '' : L`<span class="sess-acts"><button data-a="pin" title="${esc(s.pinned ? T('取消置顶') : T('置顶'))}" aria-label="${esc(s.pinned ? T('取消置顶') : T('置顶'))}">${icon('pin')}</button><button data-a="rename" title="重命名" aria-label="重命名">${icon('pencil')}</button><button data-a="delete" title="删除" aria-label="删除">${icon('trash')}</button></span>`}</div>`);
      el.onclick = async (e) => {
        if (tidy) {                       // 整理时点一行 = 选中 / 取消
          if (tidy.has(s.id)) tidy.delete(s.id); else tidy.add(s.id);
          return renderSessions();
        }
        if (showArchived) {               // 归档里点一个：恢复并打开
          if (meta.busy) return toast(T('Agent 正在干活，等它做完或先点停止'), 'error');
          try { await post('/api/sessions-bulk', { action: 'restore', ids: [s.id] }); } catch (err) { return toast(err.message, 'error'); }
          showArchived = false; loadSessions();
          showUsage(false);                         // 和打开普通对话一样：关掉用量页、窄窗口下收起侧栏
          send({ type: 'open', id: s.id });
          $('#app').classList.remove('side-open');
          return;
        }
        const a = e.target.closest('button') && e.target.closest('button').dataset.a;
        if (a === 'pin') return pinSession(s);
        if (a === 'rename') return renameSession(s);
        if (a === 'delete') return deleteSession(s);
        showUsage(false);
        // 上一次点的还没打开完就又点了别的（包括点回原来那个）：以最后一次点的为准（以前点回去会被忽略，停在另一个对话）
        if (s.id === (opening || meta.session_id)) return;
        if (meta.busy) { app.classList.remove('side-open'); return openReader(s); }
        if (send({ type: 'open', id: s.id })) {
          opening = s.id;
          markActiveSession();                             // 一点就高亮，不用等打开完
          clearTimeout(openTimer);
          openTimer = setTimeout(() => { opening = ''; markActiveSession(); }, 8000);     // 没打开成（比如已经被删掉）：退回去
        }
        $('#app').classList.remove('side-open');
      };
      el.onkeydown = (e) => {
        if ((e.key === 'Enter' || e.key === ' ') && e.target === el) { e.preventDefault(); el.onclick(e); }
      };
      nav.appendChild(el);
    }
    if (!showArchived && archivedN && !q) {
      const link = h(L`<button class="link arch-link">已归档 ${archivedN} 个对话 · 查看</button>`);
      link.onclick = () => { showArchived = true; tidy = null; loadSessions(); };
      nav.appendChild(link);
    }
    markActiveSession();
  }
  // 整理时侧栏底部的一排按钮：选了几个、快速选、归档（能找回）/ 恢复、永久删除、完成
  function renderBulkBar(list) {
    const bar = $('#sess-bulk');
    $('#sess-tidy').classList.toggle('on', !!tidy);
    $('#sess-tidy').textContent = tidy ? T('完成') : T('整理');
    bar.hidden = !tidy;
    if (!tidy) return;
    // 只算看得见的（搜索过滤后列表里的）：以前选了 A、B 再搜出 C、D，“全选”按总数比较，点了反而把看不见的 A、B 清掉；
    // “永久删除 2 个”删的也是看不见的那两个
    const n = list.filter((s) => tidy.has(s.id)).length;
    const weekAgo = new Date(new Date().setHours(0, 0, 0, 0)).getTime() - 7 * 86400000;
    const old = list.filter((s) => !s.pinned && s.updated < weekAgo);
    bar.innerHTML = L`<div class="bulk-n">${n ? L`已选 ${n} 个` : T('点对话来选')}</div>
      <div class="bulk-row">
        <button class="btn small" data-b="all">${n && n === list.length ? T('全不选') : T('全选')}</button>
        ${showArchived ? '' : L`<button class="btn small" data-b="old" ${old.length ? '' : 'disabled'} title="一周没动过、没置顶的">选 7 天前的（${old.length}）</button>`}
      </div>
      <div class="bulk-row">
        <button class="btn small primary" data-b="${showArchived ? 'restore' : 'archive'}" ${n ? '' : 'disabled'}>${showArchived ? T('恢复') : T('归档')}</button>
        <button class="btn small danger" data-b="delete" ${n ? '' : 'disabled'}>永久删除</button>
      </div>`;
    bar.querySelectorAll('button').forEach((b) => b.onclick = () => bulkAction(b.dataset.b, list, old));
  }
  async function bulkAction(what, list, old) {
    const visible = list.filter((s) => tidy.has(s.id));
    if (what === 'all') { tidy = visible.length === list.length ? new Set() : new Set(list.map((s) => s.id)); return renderSessions(); }
    if (what === 'old') { tidy = new Set(old.map((s) => s.id)); return renderSessions(); }
    const ids = visible.map((s) => s.id);
    if (!ids.length) return;
    const names = visible.slice(0, 5).map((s) => Q(s.title)).join(PUNCT.list) + (visible.length > 5 ? L` 等 ${visible.length} 个` : '');
    if (what === 'delete' && !(await confirmBox(L`永久删除 ${ids.length} 个对话？`,
      L`${names}的聊天记录会被永久删除，无法恢复（它们做出来的文件不受影响）。想以后还能找回，用“归档”。`, T('永久删除'), true))) return;
    try {
      const r = await post('/api/sessions-bulk', { action: what, ids });
      // 整句分开写（以前是“已”+动词拼起来，别的语言没法翻）
      const done = { archive: L`已归档 ${r.done} 个对话`, restore: L`已恢复 ${r.done} 个对话`, delete: L`已删除 ${r.done} 个对话` }[what];
      toast(done + (what === 'archive' ? T('，列表最下面的“已归档”里能找回') : '')
        + (r.skipped ? L`；${r.skipped} 个没动（正在进行的对话要先停下）` : ''), 'ok', 5000);
    } catch (e) { return toast(e.message, 'error'); }
    tidy = new Set();
    if (what === 'restore' && archivedN <= ids.length) showArchived = false;
    loadSessions();
  }
  $('#sess-tidy').onclick = () => { tidy = tidy ? null : new Set(); renderSessions(); };
  let opening = '', openTimer = 0;       // 刚点了、还没打开完的对话
  function markActiveSession() {
    if (opening && opening === meta.session_id) opening = '';
    const now = reading ? reading.id : opening || meta.session_id;
    document.querySelectorAll('.sess').forEach((el) => {
      el.classList.toggle('active', el.dataset.id === now);
      el.classList.toggle('running', !!meta.busy && el.dataset.id === meta.session_id);     // 哪个对话正在干活：名字前面有个点
    });
  }
  $('#session-search').oninput = renderSessions;

  async function renameSession(s) {
    const title = await promptBox(T('重命名对话'), s.title);
    if (!title) return;
    try { await post(`/api/sessions/${s.id}/rename`, { title }); loadSessions(); } catch (e) { toast(e.message, 'error'); loadSessions(); }
  }
  async function deleteSession(s) {
    if (!(await confirmBox(T('删除这个对话？'), L`“${short(s.title, 40)}”的聊天记录会被永久删除，无法恢复。（它做出来的文件不受影响）`, T('删除'), true))) return;
    try { await post(`/api/sessions/${s.id}/delete`); loadSessions(); toast(T('已删除'), 'ok'); } catch (e) { toast(e.message, 'error'); loadSessions(); }
  }

  function newChat() {
    if (meta.busy) return toast(T('Agent 正在干活，等它做完或先点停止'), 'error');
    showUsage(false);
    send({ type: 'new' });
    input.focus();
  }
  $('#new-chat').onclick = newChat;

  // 侧栏收起
  const app = $('#app');
  if (store.get('sideHidden', false)) app.classList.add('no-side');
  $('#hide-sidebar').onclick = () => {
    if (window.innerWidth <= 860) { app.classList.remove('side-open'); return; }
    app.classList.add('no-side'); store.set('sideHidden', true);
  };
  $('#show-sidebar').onclick = () => {
    if (window.innerWidth <= 860) { app.classList.add('side-open'); return; }
    app.classList.remove('no-side'); store.set('sideHidden', false);
  };
  $('#scrim').onclick = () => app.classList.remove('side-open');

  // ------------------------------------------------------------------ 输入和发送
  function autosize() {
    input.style.height = 'auto';
    if (input.value) input.style.height = Math.min(input.scrollHeight, 220) + 'px';
    updateSendEnabled();
    placeToasts();          // 输入框长高了：提示条跟着往上挪，不盖住字
  }
  input.addEventListener('input', autosize);
  function setInput(v) {
    input.value = v;
    autosize();
    store.set('draft', v);
  }
  // 草稿自动保存：程序更新时窗口会自动刷新，正在打的字不会丢
  let draftTimer = null;
  input.addEventListener('input', () => { clearTimeout(draftTimer); draftTimer = setTimeout(() => store.set('draft', input.value), 300); });
  const savedDraft = store.get('draft', '');
  if (savedDraft && !input.value) input.value = savedDraft;
  window.addEventListener('resize', autosize);
  input.addEventListener('keydown', (e) => {
    if (handleSlashKey(e)) return;
    if (recallSent(e)) return;
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      submit((e.ctrlKey || e.metaKey) && !!meta.busy);
    }
  });
  // 输入框空着时按 ↑ 找回之前发过的话（再按接着往前，↓ 往后），改改再发；像终端一样。只存在本机这个浏览器里
  let recallAt = -1;
  function rememberSent(text) {
    if (!text || text.length > 4000 || text.includes('sk-ant-')) return;
    store.set('sent', [text, ...store.get('sent', []).filter((x) => x !== text)].slice(0, 50));
  }
  function recallSent(e) {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || e.shiftKey || e.ctrlKey || e.altKey || e.metaKey || e.isComposing) return false;
    const sent = store.get('sent', []);
    if (recallAt >= 0 && input.value !== sent[recallAt]) recallAt = -1;      // 改过了：上下键照常移动光标
    if (recallAt < 0 && (input.value || e.key === 'ArrowDown')) return false;
    // 找回来的话有好几行：光标到了最前面 / 最后面才换下一条
    if (recallAt >= 0 && input.selectionStart !== (e.key === 'ArrowUp' ? 0 : input.value.length) && input.value.includes('\n')) return false;
    const next = recallAt + (e.key === 'ArrowUp' ? 1 : -1);
    if (next >= sent.length) { e.preventDefault(); return true; }
    e.preventDefault();
    recallAt = next;
    setInput(next < 0 ? '' : sent[next]);
    const pos = e.key === 'ArrowUp' ? 0 : input.value.length;
    input.setSelectionRange(pos, pos);
    return true;
  }
  sendBtn.onclick = () => {
    if (!meta.busy) return submit();
    if (input.value.trim() || attachments.length) return submit();      // 忙的时候输入框里有字：排队发送，而不是停止
    if (Date.now() - busySince < 800) return;                         // 双击“发送”的第二下：别把刚开始的任务停掉
    send({ type: 'stop' });
  };

  // steer：插话（Agent 正在干活时按 Ctrl+Enter）。/ 开头的命令没有插话这一说，照常执行
  function submit(steer = false) {
    const text = input.value.trim();
    // 开头是 / 但不像命令的（/home/me 这样的路径、// 注释）：当普通的话发（以前一律说“不认识”，发不出去）
    if (/^\/[^\s/*]+(\s|$)/.test(text)) {
      // 带着附件的命令也照常执行：以前带了附件就当成普通的话发出去，/goal 的预算和验收全没生效（2026-12-29 实际遇到）
      if (attachments.some((a) => a.loading)) return toast(T('文件还在上传，稍等一下'), 'error');
      const done = runCommand(text, attachments.map((a) => a.path));
      if (done) { rememberSent(text); setInput(''); }
      if (done === 'files') { attachments = []; renderAttachments(); }     // 命令用上了附件；/cost 这类用不上的留着
      $('#slash').hidden = true;
      return;
    }
    if (attachments.some((a) => a.loading)) return toast(T('文件还在上传，稍等一下'), 'error');
    if (!text && !attachments.length) return;
    if (!send({ type: steer ? 'steer' : 'send', text, files: attachments.map((a) => a.path), cap: meta.busy ? null : nextCap })) return;
    takeCap();
    rememberSent(text);
    askNotifyPermission();
    input.value = '';
    store.set('draft', '');
    $('#restore-btn').hidden = true;      // 发出去以后再点“还原”会把原文塞回输入框，容易重复发送
    attachments = [];
    renderAttachments();
    autosize();
    stick = true;
  }

  // 例子
  // 用真按钮：键盘 Tab 得到、回车空格能点（以前是只有 onclick 的 div，Tab 40 次一次也落不到卡片上）
  $('#examples').innerHTML = EXAMPLES.map((x, i) => `<button type="button" class="example ${x.power ? 'power' : ''}" data-i="${i}"><b>${icon(x.icon)}${esc(x.title)}</b>`
    + `<span>${esc(x.note || short(x.text, 46))}</span></button>`).join('');
  $('#examples').onclick = (e) => {
    const card = e.target.closest('.example');
    if (!card) return;
    setInput(EXAMPLES[card.dataset.i].text);
    autosize();
    input.focus();
  };

  // ------------------------------------------------------------------ 附件
  function renderAttachments() {
    $('#attachments').innerHTML = attachments.map((a, i) =>
      L`<span class="att ${a.loading ? 'loading' : ''}">${a.preview ? `<img src="${a.preview}" alt="">` : icon('file')}<span title="${esc(a.name)}">${esc(a.name)}${a.loading ? T('（上传中）') : ''}</span><button data-i="${i}" title="移除" aria-label="移除 ${esc(a.name)}">${icon('x')}</button></span>`).join('');
    updateSendEnabled();
    placeToasts();
  }
  $('#attachments').onclick = (e) => {
    const b = e.target.closest('button');
    if (b) { attachments.splice(Number(b.dataset.i), 1); renderAttachments(); }
  };
  async function uploadFiles(fileList) {
    const files = [...fileList];
    if (!files.length) return;
    const placeholders = files.map((f) => ({ name: f.name || T('粘贴的图片.png'), loading: true }));
    attachments.push(...placeholders);
    renderAttachments();
    const fd = new FormData();
    files.forEach((f, i) => fd.append('file', f, f.name || L`粘贴的图片-${Date.now()}-${i}.png`));
    try {
      const res = await post('/api/upload', fd);
      const kept = placeholders.map((p) => attachments.includes(p));
      attachments = attachments.filter((a) => !placeholders.includes(a)).concat(res.files
        .map((f, k) => ({ f, k }))
        .filter(({ k }) => kept[k] !== false)
        .map(({ f, k }) => ({ name: f.name, path: f.path,
          preview: files[k] && (files[k].type || '').startsWith('image/') ? URL.createObjectURL(files[k]) : null })));
      toast(L`已添加 ${res.files.length} 个文件，存到了 workspace/uploads`, 'ok');
    } catch (e) {
      attachments = attachments.filter((a) => !placeholders.includes(a));
      toast(e.message, 'error', 5000);
    }
    renderAttachments();
    input.focus();
  }
  $('#attach').onclick = () => $('#file-input').click();
  $('#file-input').onchange = (e) => { uploadFiles(e.target.files); e.target.value = ''; };
  input.addEventListener('paste', (e) => {
    const cd = e.clipboardData;
    if (!cd || !cd.files.length) return;
    if ((cd.getData('text/plain') || '').trim()) return;   // Excel / Word 复制的内容同时带了文字和图片：粘文字
    e.preventDefault();
    uploadFiles(cd.files);
  });
  let dragDepth = 0;
  window.addEventListener('dragenter', (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) { dragDepth++; $('#drop').hidden = false; } });
  window.addEventListener('dragleave', () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $('#drop').hidden = true; });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    e.preventDefault(); dragDepth = 0; $('#drop').hidden = true;
    if (e.dataTransfer && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
  });

  // ------------------------------------------------------------------ 文件面板
  async function openFiles() {
    $('#files-panel').hidden = false;
    $('#app').classList.remove('side-open');   // 窄窗口下在侧栏里点“文件”：以前面板被侧栏和遮罩盖住，看不见也点不到
    const body = $('#files-body');
    body.innerHTML = T('<div class="f-empty">读取中…</div>');
    try {
      const { groups } = await api('/api/files');
      body.innerHTML = '';
      for (const g of groups) {
        const head = h(L`<div class="f-group">${esc(g.label)}<button class="btn small" title="在资源管理器中打开">${icon('folder')}打开</button></div>`);
        $('button', head).onclick = () => openPath(g.dir);
        body.appendChild(head);
        if (!g.files.length) body.appendChild(h(`<div class="f-empty">${g.dir === 'output' ? T('还没有。让 Agent 做的东西会出现在这里。') : T('还没有。可以点输入框左下角的回形针，或直接把文件拖进窗口。')}</div>`));
        for (const f of g.files) {
          // tabindex + 回车 / 空格：键盘也能打开文件（以前文件行 Tab 不进去）
          const row = h(L`<div class="f-row" title="点击打开" tabindex="0" role="button">${icon('file')}<div class="f-info"><div class="f-name">${esc(f.name)}</div><div class="f-meta">${fmtSize(f.size)} · ${fmtTime(f.mtime)}</div></div>
            <div class="f-acts"><button data-a="attach" title="在对话里引用这个文件" aria-label="在对话里引用这个文件">${icon('clip')}</button><button data-a="reveal" title="在文件夹中显示" aria-label="在文件夹中显示">${icon('folder')}</button></div></div>`);
          row.onkeydown = (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === row) { e.preventDefault(); openPath(f.path); } };
          row.onclick = (e) => {
            const a = e.target.closest('button') && e.target.closest('button').dataset.a;
            if (a === 'attach') {
              if (!attachments.some((x) => x.path === f.path)) attachments.push({ name: f.name, path: f.path });
              renderAttachments(); toast(T('已加到输入框，发送时会告诉 Agent'), 'ok'); return;
            }
            openPath(f.path, a === 'reveal');
          };
          body.appendChild(row);
        }
      }
    } catch (e) { body.innerHTML = `<div class="f-empty">${esc(e.message)}</div>`; }
  }
  async function openPath(path, reveal = false) {
    try { const r = await post('/api/open', { path, reveal }); if (r.note) toast(r.note, 'info', 5000); } catch (e) { toast(e.message, 'error'); }
  }
  $('#open-files').onclick = openFiles;
  $('#close-files').onclick = () => { $('#files-panel').hidden = true; };
  $('#open-workspace').onclick = () => openPath('.');

  // ------------------------------------------------------------------ 弹窗
  // 弹窗开着时按 Tab 只在弹窗里转（以前会跑到后面的页面上）；从弹窗里打开的小菜单不管，让它自己处理
  function trapTab(back, e) {
    const a = document.activeElement;
    if (a && a.closest && a.closest('.pop')) return;
    const list = [...back.querySelectorAll('a[href], button, input, select, textarea, summary, [tabindex]')]
      .filter((el) => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
    if (!list.length) { e.preventDefault(); return; }
    const first = list[0], last = list[list.length - 1];
    if (!back.contains(a)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
    else if (e.shiftKey && (a === first || a === $('.modal', back))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && a === last) { e.preventDefault(); first.focus(); }
  }
  // 关掉弹窗后焦点回到打开它的那个按钮（以前焦点丢了，键盘用户每次都要从头 Tab）
  function returnFocus(el) {
    if (el && el !== document.body && el.isConnected && typeof el.focus === 'function') el.focus();
  }
  function modal(html, cls = '') {
    const opener = document.activeElement;
    const back = h(`<div class="modal-back"><div class="modal ${cls}" role="dialog" aria-modal="true" tabindex="-1">${html}</div></div>`);
    const close = () => { back.remove(); document.removeEventListener('keydown', onKey); returnFocus(opener); };
    const onKey = (e) => {
      if ($('#modal-root').lastElementChild !== back) return;   // 只管最上面那个
      if (e.key === 'Tab') { trapTab(back, e); return; }
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      close(); back.dispatchEvent(new Event('closed'));
    };
    back.addEventListener('mousedown', (e) => { if (e.target === back) { close(); back.dispatchEvent(new Event('closed')); } });
    document.addEventListener('keydown', onKey);
    back.querySelectorAll('[data-close]').forEach((b) => b.onclick = () => { close(); back.dispatchEvent(new Event('closed')); });
    $('#modal-root').appendChild(back);
    back.close = close;
    // 焦点移进窗口：用 /settings 打开时光标以前还留在后面的聊天框里，按回车就把框里的字发给了 Agent（2026-12-02 审查实测）
    setTimeout(() => {
      if (back.isConnected && !back.contains(document.activeElement)) {
        (back.querySelector('input:not([type=hidden]), select, textarea') || back.querySelector('.modal-foot button, button') || $('.modal', back)).focus();
      }
    }, 0);
    return back;
  }
  // 自己拼的确认框（换文件夹、换思考强度、换模型）：Esc、点背景都算取消，打开时焦点放在“取消”上
  // （以前这三个没走 modal()，Esc 和点背景都关不掉，焦点也不在框里）
  function askChoice(back) {
    const opener = document.activeElement;
    back.querySelector('.modal').setAttribute('role', 'dialog');
    back.querySelector('.modal').setAttribute('aria-modal', 'true');
    $('#modal-root').appendChild(back);
    return new Promise((res) => {
      const done = (v) => { document.removeEventListener('keydown', onKey); back.remove(); returnFocus(opener); res(v); };
      const onKey = (e) => {
        if ($('#modal-root').lastElementChild !== back) return;
        if (e.key === 'Tab') trapTab(back, e);
        else if (e.key === 'Escape') { e.stopPropagation(); done('cancel'); }
      };
      document.addEventListener('keydown', onKey);
      back.addEventListener('mousedown', (e) => { if (e.target === back) done('cancel'); });
      back.querySelectorAll('[data-a]').forEach((b) => { b.onclick = () => done(b.dataset.a); });
      ($('[data-a=cancel]', back) || $('[data-a]', back)).focus();
    });
  }
  function confirmBox(title, text, okLabel = T('确定'), danger = false) {
    return new Promise((resolve) => {
      const m = modal(L`<div class="modal-head"><h2>${esc(title)}</h2></div><div class="modal-body"><p>${esc(text)}</p></div>
        <div class="modal-foot"><button class="btn" data-close>取消</button><button class="btn ${danger ? 'danger' : 'primary'}" data-ok>${esc(okLabel)}</button></div>`, 'small');
      m.addEventListener('closed', () => resolve(false));
      $('[data-ok]', m).onclick = () => { m.close(); resolve(true); };
      $(danger ? '[data-close]' : '[data-ok]', m).focus();
    });
  }
  function promptBox(title, value = '', opts = {}) {
    return new Promise((resolve) => {
      const m = modal(L`<div class="modal-head"><h2>${esc(title)}</h2></div><div class="modal-body">${opts.note ? `<p class="u-sub">${esc(opts.note)}</p>` : ''}<div class="row"><input class="input" maxlength="${opts.maxlength || 80}" placeholder="${esc(opts.placeholder || '')}" aria-label="${esc(title)}"></div></div>
        <div class="modal-foot"><button class="btn" data-close>取消</button><button class="btn primary" data-ok>${esc(opts.ok || T('保存'))}</button></div>`, 'small');
      const inp = $('input', m);
      inp.value = value;
      m.addEventListener('closed', () => resolve(null));
      const done = () => { m.close(); resolve(inp.value.trim() || null); };
      $('[data-ok]', m).onclick = done;
      inp.onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) done(); };
      inp.focus(); inp.select();
    });
  }

  // ------------------------------------------------------------------ 设置
  const EFFORT_LABELS = { low: T('低'), medium: T('中'), high: T('高'), xhigh: T('很高'), max: T('最高') };
  async function openSettings(keyFirst = false, field = '') {
    let s;
    try { s = (await api('/api/settings')).settings; } catch (e) { return toast(e.message, 'error'); }
    if (s.models) models = s.models;
    const keyInfo = s.key_masked
      ? L`当前 key：<code>${esc(s.key_masked)}</code>${s.key_expires ? L`，${esc(s.key_expires)} 到期` : ''}`
      : T('<b>还没有设置 API key。</b>粘贴之后就能开始用了。');
    // “更多设置”里的模型下拉框：不给 opts 就列出全部模型；.env 里手填了列表外的值，也照样显示出来
    const moreSel = (key, opts) => {
      const cur = s.more[key] || '';
      const list = opts || s.choices.map((x) => [x.id, `${x.name} · ${x.price}`]);
      const all = !cur || list.some(([v]) => v === cur) ? list : [[cur, modelName(cur)], ...list];
      return `<select id="more-${key}" class="input">${all.map(([v, t]) => `<option value="${esc(v)}" ${v === cur ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>`;
    };
    const m = modal(L`
      <div class="modal-head"><h2>设置</h2><button class="icon-btn" data-close title="关闭" aria-label="关闭">${icon('x')}</button></div>
      <div class="set-nav"><input id="set-find" class="input" type="search" placeholder="找设置，比如：缓存、上限、语言" aria-label="找设置" autocomplete="off"><div class="set-tabs"></div></div>
      <div class="modal-body set-body">
        <div class="set-group">基本</div>
        <div class="set-sec ${keyFirst || !s.key_masked ? 'highlight' : ''}">
          <h3>${icon('key')} API key</h3>
          <p>在 <a href="https://platform.claude.com/keys/api-keys" target="_blank" rel="noopener">platform.claude.com/keys/api-keys</a> 创建。Scope 选 Default，创建后马上复制。</p>
          <div class="key-now">${keyInfo}</div>
          <div class="row"><input id="k-key" class="input" type="password" placeholder="粘贴新的 key（sk-ant- 开头）" autocomplete="off">
            <select id="k-days" class="input" title="创建 key 时选的有效期，用来提前提醒你">
              <option value="30" ${s.key_masked && !s.key_expires ? '' : 'selected'}>30 天有效</option><option value="7">7 天有效</option><option value="90">90 天有效</option><option value="365">1 年有效</option><option value="" ${s.key_masked && !s.key_expires ? 'selected' : ''}>永不过期</option>
            </select></div>
          <div class="row" style="margin-top:8px"><button id="k-save" class="btn primary">验证并保存</button><span class="card-tip">会先免费验证一次，不对的话不会保存。</span></div>
          <div id="k-msg" class="form-msg"></div>
        </div>
        <div class="set-sec">
          <h3>${icon('folder')} 工作文件夹${helpIcon('workspace')}</h3><p>Agent 在这个文件夹里读写文件。可以换成你自己的项目文件夹。</p>
          <div class="row"><code class="ws-path" style="flex:1">${esc(s.workspace)}</code><button id="ws-change" class="btn">更换…</button></div>
        </div>
        <div class="set-sec">
          <h3>默认模型</h3><p>新对话默认用哪个。每个对话里也可以在右上角临时切换。价格是每百万 token 的输入 / 输出。</p>
          <div class="choices">${s.choices.map((x) => `<label class="choice"><input type="radio" name="model" value="${esc(x.id)}" ${x.id === s.main_model ? 'checked' : ''}><div><b>${esc(x.name)} · ${esc(x.note)}</b><span>${esc(x.price)}</span></div></label>`).join('')}</div>
          <p class="model-latest">选“最新”的，以后远航支持新一代时自动换过去，价格按新一代的算；想一直用某一代，就选具体型号。</p>
          ${[s.main_model, s.goal_model, ...Object.values(s.more)].some((v) => /^claude-/.test(v)) ? L`<button id="all-latest" class="btn small">帮手也一起，全部用最新</button>` : ''}
        </div>
        <div class="set-sec">
          <h3>思考深度${helpIcon('effort')}</h3><p>越高越聪明，也越慢越贵。日常用“中”就很好。</p>
          <div class="seg" id="effort">${s.efforts.map((e) => `<button data-v="${e}" class="${e === s.main_effort ? 'on' : ''}">${EFFORT_LABELS[e] || e}</button>`).join('')}</div>
        </div>
        <div class="set-sec">
          <h3>运行命令前</h3>
          <div class="choices">
            <label class="choice"><input type="radio" name="approval" value="auto" ${s.approval_mode !== 'bypass' ? 'checked' : ''}><div><b>智能判断（推荐）</b><span>安全的直接做，有风险的才来问你。危险操作一律拦下，每轮自动存档可撤销。</span></div></label>
            <label class="choice"><input type="radio" name="approval" value="bypass" ${s.approval_mode === 'bypass' ? 'checked' : ''}><div><b>全部放行</b><span>不再弹卡片问你，一口气干完。危险命令、读密钥、改程序文件依然会被拦下，每轮照样能撤销。</span></div></label>
          </div>
        </div>
        <div class="set-group">花钱和目标</div>
        <div class="set-sec">
          <h3>花费上限${helpIcon('limits')}</h3><p>四道闸从大到小：每月 ≥ 每天 ≥ 一个对话 ≥ 一个目标，哪道先到就先停下，防止意外烧钱。</p>
          <div class="more-row"><span>每月</span><span class="unit">$</span><input id="monthly-cap" class="input" type="number" min="1" max="10000" step="10" value="${s.monthly_cap}" style="max-width:110px"><span class="card-tip">整个程序，按账单周期算</span></div>
          <div class="more-row"><span>每天</span><span class="unit">$</span><input id="daily-cap" class="input" type="number" min="0" max="10000" step="1" value="${s.daily_cap}" style="max-width:110px"><span class="card-tip">零点起算，第二天自动恢复；填 0 不限</span></div>
          <div class="more-row"><span>一个对话</span><span class="unit">$</span><input id="budget" class="input" type="number" min="0.5" max="200" step="0.5" value="${s.budget}" style="max-width:110px"><span class="card-tip">开新对话重新算</span></div>
          <div class="more-row"><span>一个目标（/goal）</span><span class="unit">$</span><input id="goal-budget" class="input" type="number" min="0.1" max="100" step="0.5" value="${s.goal_budget}" style="max-width:110px"><span class="card-tip">到了可点“继续目标”再给一份</span></div>
          <div class="more-row"><span>一次分头审（/audit）</span><span class="unit">$</span><input id="audit-budget" class="input" type="number" min="0.1" max="100" step="0.5" value="${esc(s.audit_budget ?? '')}" style="max-width:110px"><span class="card-tip">实测一次约 $10–11，默认 $15</span></div>
        </div>
        <div class="set-sec">
          <h3>目标模式（/goal）</h3><p>发 /goal 加目标，它会一直做到验收通过。</p>
          <div class="more-row"><span>用哪个模型</span><select id="goal-model" class="input"><option value="">跟当前选的模型一样（默认）</option>${s.choices.map((x) => `<option value="${esc(x.id)}" ${x.id === s.goal_model ? 'selected' : ''}>${esc(x.name)} · ${esc(x.price)}</option>`).join('')}</select></div>
          <p class="card-tip" style="margin:0 0 10px">目标开始时换过去、做完换回来。实测只读审查代码：Sonnet 和 Opus 差不多准，花费不到一半。</p>
          <label class="switch"><input id="verify-goals" type="checkbox" ${s.verify_goals ? 'checked' : ''}><span>做完后自动核对结论（推荐）：另派核对员对照原始代码和资料逐条核对，错的改掉再交给你${helpIcon('verify')}</span></label>
          <div class="more-row" style="margin-top:10px"><span>核对方式</span><select id="verify-mode" class="input">
            <option value="deep" ${s.verify_mode !== 'standard' ? 'selected' : ''}>深度（推荐）：更准，一份约 $0.7–1.3</option>
            <option value="standard" ${s.verify_mode === 'standard' ? 'selected' : ''}>标准（省钱）：一份约 $0.3</option>
          </select></div>
        </div>
        <div class="set-group">其他</div>
        <div class="set-sec">
          <h3>外接工具（MCP）${helpIcon('mcp')}</h3><p>按需自动加载：平时不占 token，Agent 用到时才调出来。一般都开着就好。</p>
          <label class="switch"><input id="docs" type="checkbox" ${s.docs_mcp ? 'checked' : ''}>查文档（免费，不用 key）：Context7（各种编程库的最新文档）、微软文档（Windows、PowerShell、Office、.NET）、DeepWiki（GitHub 开源项目问答）。查询内容（库名、问题）会发给这几个服务，不发你的文件</label>
          <label class="switch" style="margin-top:8px"><input id="browser" type="checkbox" ${s.browser ? 'checked' : ''}>网页操作（Playwright）：让 Agent 打开网页、点按钮、填表、截图。平时用 Edge，看得到窗口；安全沙盒里用没有窗口的 Chromium，要看就让它截图。能执行代码、上传本地文件、读 cookie 的工具已禁用</label>
          <p class="card-tip" style="margin:10px 0 0">另外 Agent 还能直接用这些（setup.bat 装的，不用开关）：Python 的表格、Word、PPT、PDF、画图库，ruff（查错、排版）、pytest（跑测试）；JavaScript 的 typescript（类型检查）、eslint（查错）、prettier（排版）；命令行的 pandoc（文档格式转换）、rg（快速搜文件内容）。</p>
        </div>
        <div class="set-sec">
          <h3>我的偏好（长期记忆）</h3><p>Agent 每次开新对话都会先读这里，换到哪个工作文件夹都生效。写你希望它一直遵守的规则，一行一条。这段文字每次都会发送，越短越省钱。</p>
          <textarea id="memory" class="input memory-box" spellcheck="false">${esc(s.memory)}</textarea>
          <div class="row" style="margin-top:8px"><button id="m-save" class="btn small">保存偏好</button><span id="m-msg" class="card-tip"></span></div>
        </div>
        <div class="set-sec">
          <h3>外观</h3>
          <div class="seg" id="theme-seg">
            <button data-v="system">跟随系统</button><button data-v="light">浅色</button><button data-v="dark">深色（黑底白字）</button>
          </div>
          <div class="row" style="margin-top:10px"><span style="font-size:13.5px">字体大小</span>
            <div class="seg" id="zoom-seg"><button data-v="0.9">小</button><button data-v="1">${TX('@zoom.normal', '标准')}</button><button data-v="1.1">大</button><button data-v="1.25">特大</button></div></div>
        </div>
        <div class="set-sec">
          <h3>快捷指令</h3><p>在输入框里打 / 就能选常用指令（总结、翻译、润色……），可以改成你自己的。</p>
          <button id="sc-open" class="btn small">管理快捷指令</button>
        </div>
        <div class="set-sec">
          <details class="more-set"><summary><b>更多设置</b><span>一般不用改，默认就是实测下来最划算的</span></summary>
            <h4>核对员</h4>
            <div class="more-row"><span>标准核对用</span>${moreSel('checker_model', [['haiku', T('Haiku 三个（推荐）：一份约 $0.3')], ['sonnet', T('Sonnet 一个：贵约十倍，抓错不比三个 Haiku 多')]])}</div>
            <div class="more-row"><span>深度核对用</span>${moreSel('deep_checker_model', [['sonnet', T('Sonnet（推荐）：一份约 $0.7–1.3')], ['opus', T('Opus：一份约 $1.6–2.2，实测差不多准')]])}</div>
            <h4>分头审代码（/audit）</h4>
            <div class="more-row" data-tip="2026-12-03 实测（Sonnet 审查员）：两道有标准答案的题，完整找到的问题比一个人审多（11 对 8，共 21 个），报出的 50 条没有一条是错的；一道题约 $10、半小时，是一个人审的 3 倍"><span>审查员用</span>${moreSel('reviewer_model', [['sonnet', T('Sonnet（默认）：同时派几个，高思考档')], ['opus', T('Opus：单价贵一倍')]])}</div>
            <h4>帮手用的模型</h4>
            <div class="more-row"><span>读文件、找东西</span>${moreSel('scout_model')}</div>
            <div class="more-row"><span>上网查资料</span>${moreSel('researcher_model')}</div>
            <div class="more-row"><span>执行明确的活儿</span>${moreSel('worker_model')}</div>
            <div class="more-row"><span>主模型出错、繁忙时换用</span>${moreSel('fallback_model')}</div>
            <h4>省钱</h4>
            <div class="more-row"><span>提示缓存保留</span><select id="more-cache_hours" class="input">${[
    [1, T('1 小时（默认）：适合看一看、想一想再回复')], [2, T('约 2 小时：快过期时自动续 1 次')], [4, T('约 4 小时：最多续 3 次')],
    [8, T('约 8 小时：最多续 7 次')], [0, T('5 分钟：写缓存便宜些，但隔久了回复要重写缓存')],
  ].map(([v, t]) => `<option value="${v}" ${v === s.more.cache_hours ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>
            <div class="card-tip" style="margin:0 0 10px">官方最久 1 小时。选更久的，远航会在快过期时把上一次请求再读一遍来续上（不生成回答），10 万 token 的对话每次约 $0.02；一直没回来，这些钱就白花了。只续当前打开的对话，要开着程序和安全沙盒。</div>
            <label class="switch" style="margin-bottom:8px;font-size:13.5px"><input id="more-idle_compact" type="checkbox" ${s.more.idle_compact ? 'checked' : ''}><span>闲置压缩：对话放着快 1 小时（缓存快过期）就先压缩，回来时不用按 2 倍价重写缓存</span></label>
            <h4>安全</h4>
            <label class="switch" style="margin-bottom:4px;font-size:13.5px"><input id="more-sandbox" type="checkbox" ${s.more.sandbox ? 'checked' : ''}><span>Windows 安全沙盒（推荐）：Agent 的命令在低级别沙盒里跑，读不到 API key；命令改用 PowerShell，浏览器工具改用无窗口的 Chromium</span></label>
            <label class="switch" style="margin-bottom:4px;font-size:13.5px"><input id="more-protect_app_data" type="checkbox" ${s.more.protect_app_data ? 'checked' : ''}><span>保护浏览器和聊天软件的数据（推荐）：沙盒里的 Agent 读不到 Edge、Chrome 等浏览器存的 cookie 和密码，也读不到聊天软件、VS Code、密码管理器的登录信息。你自己用这些软件不受影响；万一哪个浏览器存不住登录状态了，关掉这个试试</span></label>
            <div class="card-tip" style="margin:0 0 10px">现在：${esc(s.sandbox_status || '')}</div>
            <h4>断网、死机、到了上限</h4>
            <label class="switch" style="margin-bottom:10px;font-size:13.5px"><input id="more-auto_resume" type="checkbox" ${s.more.auto_resume ? 'checked' : ''}><span>断网、服务器繁忙停下后，自动接着做（推荐）：隔一会儿看一次，连上了就从断的地方继续。到了每日上限的，过了零点接着做，排着的也都留着；到了 Console 的消费上限、一天以内会恢复的，恢复后接着做。目标预算和每日上限照样管着。电脑死机或断电的，重新打开时会问你要不要接着做</span></label>
            <h4>更新</h4>
            <label class="switch" style="margin-bottom:4px;font-size:13.5px"><input id="more-auto_update" type="checkbox" ${s.more.auto_update ? 'checked' : ''}><span>自动更新（推荐）：每天看一次 GitHub 上有没有新版本，有就在后台下载、核对签名，下次打开程序时装上。只换程序自己的文件，你的 key、对话和工作文件夹不动</span></label>
            <div class="card-tip" style="margin:0 0 10px"><span id="update-status">现在：${esc(s.update_status || '')}</span> <button id="update-check" class="btn small">现在检查</button></div>
            <h4>自动存档占的硬盘</h4>
            <div class="more-row"><span>单个文件超过多大就不存档</span><select id="more-snapshot_max_mb" class="input">${[0, 50, 100, 200, 500].map((v) => `<option value="${v}" ${v === s.more.snapshot_max_mb ? 'selected' : ''}>${v ? `${v} MB` : T('不限（默认）')}</option>`).join('')}</select></div>
            <div class="card-tip" style="margin:0 0 6px">大视频、安装包每改一次就多存一份，最占地方。不存档的文件照样会列在“做好的文件”里，只是不能一键撤销。</div>
            <div class="card-tip" style="margin:0 0 10px"><span id="storage-info">正在算占了多少…</span> <button id="storage-clean" class="btn small" hidden>清理旧存档</button></div>
            <h4>出问题时</h4>
            <div class="card-tip" style="margin:0 0 10px">诊断信息里有版本、系统、设置和最近的日志，没有 key、对话内容和文件路径。 <button id="diag-copy" class="btn small">复制诊断信息</button> <a class="btn small" href="https://github.com/kyzh99610/farsail/issues/new/choose" target="_blank" rel="noopener">${T('去 GitHub 反馈')}</a></div>
            <h4>批量处理（cli/batch.bat，五折）</h4>
            <div class="more-row"><span>模型</span>${moreSel('batch_model')}</div>
            <div class="more-row"><span>思考深度</span><select id="more-batch_effort" class="input">${s.efforts.map((e) => `<option value="${e}" ${e === s.more.batch_effort ? 'selected' : ''}>${EFFORT_LABELS[e] || e}</option>`).join('')}</select></div>
            <h4>额度</h4>
            <div class="more-row"><span>每月额度</span><span class="unit">$</span><input id="more-monthly_credit" class="input" type="number" min="1" max="10000" step="10" value="${s.more.monthly_credit}" style="max-width:110px"></div>
            <div class="more-row"><span>每月几号到账</span><input id="more-cycle_day" class="input" type="number" min="1" max="31" step="1" value="${s.more.cycle_day}" style="max-width:80px"><span class="card-tip">用来算“本周期已用多少”（月份没那么多天时按月末算）。改了以后本周期从新的日子算起，已用和每月上限都按新周期重算，别填错</span></div>
            <h4>API key</h4>
            <div class="more-row"><span>工作区 ID</span><input id="more-workspace_id" class="input" placeholder="一般留空" value="${esc(s.more.workspace_id || '')}" style="width:240px;max-width:100%"><span class="card-tip">只有 key 创建时 Scope 选了 Organization、报“没有绑定工作区”时才填（wrkspc_ 开头，在 Console 的 Workspaces 页能看到）</span></div>
          </details>
        </div>
      </div>
      <div class="modal-foot"><button class="btn" data-close>取消</button><button id="s-save" class="btn primary">保存设置</button></div>`);
    m.querySelectorAll('#effort button').forEach((b) => b.onclick = () => {
      m.querySelectorAll('#effort button').forEach((x) => x.classList.remove('on')); b.classList.add('on');
    });
    settingsNav(m);
    if (keyFirst || !s.key_masked) setTimeout(() => $('#k-key', m).focus(), 50);
    else if (field) setTimeout(() => { const f = $(field, m); f.scrollIntoView({ block: 'center' }); f.focus(); f.select(); }, 50);
    const zoomNow = String(store.get('zoom', 1));
    m.querySelectorAll('#zoom-seg button').forEach((b) => {
      b.classList.toggle('on', b.dataset.v === zoomNow);
      b.onclick = () => { m.querySelectorAll('#zoom-seg button').forEach((x) => x.classList.toggle('on', x === b)); applyZoom(Number(b.dataset.v)); };
    });
    $('#sc-open', m).onclick = () => { m.close(); openShortcutEditor(); };
    $('#update-check', m).onclick = async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      $('#update-status', m).textContent = T('正在检查有没有新版本…');
      try {
        const r = await post('/api/update/check');
        $('#update-status', m).textContent = L`现在：${r.status}`;
      } catch (err) { $('#update-status', m).textContent = err.message; }
      b.disabled = false;
    };
    // 自动存档占了多少：打开设置才去数（大项目要数一两秒），数好了再填上
    const showStorage = async () => {
      try {
        const r = await api('/api/storage');
        if (!r.on) { $('#storage-info', m).textContent = T('这个文件夹没有开自动存档。'); return; }
        $('#storage-info', m).textContent = L`这个文件夹：${fmtSize(r.mine)}（存了 ${r.saves} 次）`
          + (r.other > 1e6 ? L`，别的文件夹：${fmtSize(r.other)}` : '') + L`；对话记录 ${fmtSize(r.chats)}`;
        $('#storage-clean', m).hidden = r.saves < 2;
        $('#storage-clean', m).onclick = async (e) => {
          const b = e.currentTarget;
          if (!await confirmBox(T('清理旧存档？'), T('从现在的样子重新开始存档，以前存的都从硬盘上删掉。你文件夹里的文件不动，但以前那些改动不能再撤销，也看不到具体改了什么。'), T('清理'))) return;
          b.disabled = true;
          $('#storage-info', m).textContent = T('正在清理，存档多的话要几分钟…');
          try {
            const c = await post('/api/storage/clean');
            toast(L`清理好了，腾出 ${fmtSize(c.freed)}`, 'ok', 4000);
          } catch (err) { toast(err.message, 'error', 5000); }
          b.disabled = false;
          showStorage();
        };
      } catch (err) { $('#storage-info', m).textContent = err.message; }
    };
    showStorage();
    $('#diag-copy', m).onclick = async () => {
      try { copyText((await api('/api/diagnostics')).text); } catch (err) { toast(err.message, 'error', 5000); }
    };
    // 语言：下拉框里每种语言用它自己的文字写（像 Steam 安装包选语言）；第一项“跟随系统”跟着 Windows 的显示语言走
    const langs = s.languages || [{ code: 'zh', name: '简体中文' }, { code: 'en', name: 'English' }];
    const sysName = (langs.find((x) => x.code === s.system_language) || {}).name || '';
    const langLabel = LANG === 'zh' ? '语言 / Language' : LANG === 'en' ? 'Language' : `${T('语言')} / Language`;
    $('#zoom-seg', m).closest('.row').insertAdjacentHTML('afterend', `<div class="row" style="margin-top:10px">
      <span style="font-size:13.5px">${esc(langLabel)}</span>
      <select id="lang-sel" class="input" style="width:auto;min-width:190px" aria-label="${esc(langLabel)}">
        <option value="auto">${esc(T('跟随系统'))}${sysName ? ` (${esc(sysName)})` : ''}</option>
        ${langs.map((x) => `<option value="${esc(x.code)}" lang="${esc(x.code)}">${esc(x.name)}</option>`).join('')}
      </select></div>`);
    $('#lang-sel', m).value = s.language_setting || 'auto';
    const themeNow = store.get('theme', 'system');
    m.querySelectorAll('#theme-seg button').forEach((b) => {
      b.classList.toggle('on', b.dataset.v === themeNow);
      b.onclick = () => { m.querySelectorAll('#theme-seg button').forEach((x) => x.classList.toggle('on', x === b)); applyTheme(b.dataset.v); };
    });
    $('#m-save', m).onclick = async () => {
      try { const r = await post('/api/memory', { text: $('#memory', m).value }); $('#m-msg', m).textContent = r.note; }
      catch (e) { $('#m-msg', m).textContent = e.message; }
    };
    $('#ws-change', m).onclick = (e) => { e.stopPropagation(); openWorkspaceMenu(e.currentTarget); };
    $('#k-save', m).onclick = async () => {
      const msg = $('#k-msg', m);
      const key = $('#k-key', m).value.trim();
      if (!key) { msg.className = 'form-msg bad'; msg.textContent = T('先把 key 粘贴进输入框'); return; }
      $('#k-save', m).disabled = true;
      msg.className = 'form-msg'; msg.textContent = T('正在验证…');
      try {
        const r = await post('/api/key', { key, days: $('#k-days', m).value ? Number($('#k-days', m).value) : null });
        msg.className = 'form-msg ok';
        msg.textContent = L`已保存 ${r.masked}${r.expires ? L`，${r.expires} 到期，到时左下角会提醒你` : ''}。`;
        $('.key-now', m).innerHTML = L`当前 key：<code>${esc(r.masked)}</code>${r.expires ? L`，${esc(r.expires)} 到期` : ''}`;
        $('#k-key', m).value = '';
        toast(T('API key 已更新'), 'ok');
      } catch (e) { msg.className = 'form-msg bad'; msg.textContent = e.message; }
      $('#k-save', m).disabled = false;
    };
    // 一次把默认模型、帮手、核对员都改成“最新”：只改表单，点保存才生效
    if ($('#all-latest', m)) $('#all-latest', m).onclick = () => {
      const fam = (v) => (/^claude-([a-z]+)-/.exec(v) || [])[1];
      const on = m.querySelector('input[name=model]:checked');
      const to = on && fam(on.value) && m.querySelector(`input[name=model][value="${fam(on.value)}"]`);
      if (to) to.checked = true;
      m.querySelectorAll('#goal-model, select[id^=more-]').forEach((el) => {
        const f = fam(el.value);
        if (f && [...el.options].some((o) => o.value === f)) el.value = f;
      });
      toast(T('都改成最新了，点“保存设置”生效'), 'ok');
    };
    const memoryBefore = s.memory;
    // 主表单也只交改过的项：两个窗口都开着设置时，以前保存会把另一个窗口刚改的审批方式、花费上限悄悄改回去（后台没收到的项保持原样）
    const mainVals = () => ({
      main_model: (m.querySelector('input[name=model]:checked') || {}).value,
      main_effort: (m.querySelector('#effort .on') || { dataset: {} }).dataset.v,
      language: ($('#lang-sel', m) || {}).value,
      approval_mode: (m.querySelector('input[name=approval]:checked') || {}).value,
      budget: Number($('#budget', m).value),
      goal_budget: Number($('#goal-budget', m).value),
      audit_budget: Number($('#audit-budget', m).value),
      monthly_cap: Number($('#monthly-cap', m).value),
      daily_cap: $('#daily-cap', m).value.trim() === '' ? null : Number($('#daily-cap', m).value),   // 留空交给后台提示，不当成 0（不限）
      goal_model: $('#goal-model', m).value,
      verify_goals: $('#verify-goals', m).checked,
      verify_mode: $('#verify-mode', m).value,
      browser: $('#browser', m).checked,
      docs_mcp: $('#docs', m).checked,
    });
    const mainBefore = mainVals();
    $('#s-save', m).onclick = async () => {
      if ($('#k-key', m).value.trim()) {          // 粘了 key 却直接点了保存：先验证保存 key
        await $('#k-save', m).onclick();
        if ($('#k-key', m).value.trim()) return;  // key 没保存成功（错误信息已显示），先别关窗口
      }
      if ($('#memory', m).value !== memoryBefore) {
        try { await post('/api/memory', { text: $('#memory', m).value }); } catch (e) { return toast(e.message, 'error', 5000); }
      }
      // 更多设置：只交改过的项（.env 里手填的怪值没动就不去校验它，免得挡住别的设置）
      const more = {};
      Object.keys(s.more).forEach((k) => {
        const el = $(`#more-${k}`, m);
        if (!el) return;
        let v = el.type === 'checkbox' ? el.checked : el.value;
        if (k === 'cache_hours' || k === 'snapshot_max_mb') v = Number(v);
        if (k === 'monthly_credit' || k === 'cycle_day') v = el.value.trim() === '' ? null : Number(v);
        if (v !== s.more[k]) more[k] = v;
      });
      const body = { more };
      Object.entries(mainVals()).forEach(([k, v]) => { if (!Object.is(v, mainBefore[k])) body[k] = v; });
      try {
        const r = await post('/api/settings', body);
        m.close();
        // 换了语言：后台会重启，重连后页面自动刷新成新语言
        if (r.restart) return toast(T('正在切换语言，几秒后页面自动刷新…'), 'ok', 8000);
        toast(r.note, 'ok', 4500);
      } catch (e) { toast(e.message, 'error', 5000); }
    };
  }
  // 设置窗口上面的一排：点一下跳到那一组；打字就只留下对得上的设置（“更多设置”里的也会找出来）
  function settingsNav(m) {
    const body = $('.set-body', m), tabs = $('.set-tabs', m), find = $('#set-find', m), more = $('.more-set', m);
    const groups = [...body.querySelectorAll('.set-group')];
    const targets = [...groups.map((g) => [g.textContent, g]), [$('summary b', more).textContent, more]];
    tabs.innerHTML = targets.map(([t], i) => `<button type="button" data-i="${i}">${esc(t)}</button>`).join('');
    const topOf = (el) => el.getBoundingClientRect().top - body.getBoundingClientRect().top;
    const mark = () => {
      const atEnd = body.scrollTop + body.clientHeight >= body.scrollHeight - 4;
      let on = 0;
      targets.forEach(([, el], i) => { if (topOf(el) < 60 * zoomLevel()) on = i; });
      if (atEnd && body.scrollTop > 0) on = targets.length - 1;
      tabs.querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', i === on));
    };
    tabs.onclick = (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (find.value) { find.value = ''; filter(); }
      const el = targets[Number(b.dataset.i)][1];
      if (el === more) more.open = true;
      body.scrollTop += topOf(el) / zoomLevel() - 8;
      mark();
    };
    body.addEventListener('scroll', mark, { passive: true });
    const moreWasOpen = () => more.dataset.was === '1';
    function filter() {
      const q = find.value.trim().toLowerCase();
      if (q && !m.dataset.finding) { m.dataset.finding = '1'; more.dataset.was = more.open ? '1' : ''; }
      const hit = (el) => !q || el.textContent.toLowerCase().includes(q);
      const wrap = more.closest('.set-sec');
      let any = false;
      body.querySelectorAll('.set-sec').forEach((sec) => {
        if (sec === wrap) return;
        sec.hidden = !hit(sec); any = any || !sec.hidden;
      });
      groups.forEach((g) => {               // 这一组一条都没有：标题也收起来
        let el = g.nextElementSibling, some = false;
        while (el && !el.classList.contains('set-group')) { some = some || (el !== wrap && !el.hidden); el = el.nextElementSibling; }
        g.hidden = !some;
      });
      let head = null, headHit = false, prev = null, moreAny = false;      // “更多设置”：按小标题一段一段看
      [...more.children].forEach((el) => {
        if (el.tagName === 'SUMMARY') return;
        if (el.tagName === 'H4') { head = el; headHit = hit(el); el.hidden = !!q; prev = null; return; }
        // 一条设置下面的小字说明跟着那条走
        const tip = el.classList.contains('card-tip');
        const show = headHit || hit(el) || (tip && !!prev && !prev.hidden);
        el.hidden = !show;
        if (show && tip && prev) prev.hidden = false;
        if (!tip) prev = el;
        if (show) { moreAny = true; if (head) head.hidden = false; }
      });
      wrap.hidden = !!q && !moreAny;
      if (q) more.open = moreAny;
      else if (m.dataset.finding) { delete m.dataset.finding; more.open = moreWasOpen(); }
      let none = $('.set-none', body);
      if (!none) { none = h(L`<p class="set-none" hidden>没有对得上的设置，换个词试试。</p>`); body.prepend(none); }
      none.hidden = !q || any || moreAny;
      body.scrollTop = 0;
      mark();
    }
    find.addEventListener('input', filter);
    find.addEventListener('keydown', (e) => { if (e.key === 'Escape' && find.value) { e.stopPropagation(); find.value = ''; filter(); } });
    mark();
  }
  $('#open-settings').onclick = () => openSettings();

  // ------------------------------------------------------------------ 小菜单：上下文、命令审批、主题
  function popMenu(anchor, entries, cls = '') {
    document.querySelectorAll('.pop').forEach((p) => p.remove());
    const pop = h(`<div class="pop ${cls}">${entries.map((e, i) => `<button class="menu-item ${e.on ? 'on' : ''}" data-i="${i}"${e.tip ? ` data-tip="${esc(e.tip)}"` : ''}>
      <span class="mi-main"><b>${esc(e.label)}</b>${e.note ? `<span>${esc(e.note)}</span>` : ''}</span>${icon('check')}</button>`).join('')}</div>`);
    document.body.appendChild(pop);
    const r = anchor.getBoundingClientRect();
    const z = zoomLevel();
    const pw = pop.offsetWidth * z, ph = pop.offsetHeight * z;
    // 往空间大的一边开，放不下就在菜单里滚动，任何时候都不伸出窗口。以前下面放不下就翻到按钮上方，
    // 不管上面够不够：“上下文”菜单英文时高 899，1320×880 的窗口里下面只有 792，大半跑到窗口外面点不到（2026-12-27 你发现的）
    const H = window.innerHeight, below = H - r.bottom - 14, above = r.top - 14;
    const up = ph > below && above > below;
    const tall = Math.min(ph, Math.max(up ? above : below, Math.min(160, H - 16)));
    const left = Math.max(8, Math.min(r.right - pw, window.innerWidth - pw - 8));
    const top = Math.max(8, Math.min(up ? r.top - tall - 6 : r.bottom + 6, H - tall - 8));
    if (tall < ph) pop.style.maxHeight = tall / z + 'px';
    pop.style.left = left / z + 'px';
    pop.style.top = top / z + 'px';
    pop.anchor = anchor;
    // 选好一项：焦点先回到打开菜单的按钮，接着弹出的确认框关掉后也能回到这里
    pop.querySelectorAll('.menu-item').forEach((b) => b.onclick = (e) => { e.stopPropagation(); pop.remove(); if (anchor.isConnected) anchor.focus(); entries[b.dataset.i].run(); });
    pop.addEventListener('keydown', menuArrows);
    // 焦点在按钮上（键盘打开，或鼠标点的）：移进菜单，上下方向键挑、回车选、Esc 关（弹窗里按 Tab 也走不到后面的菜单）
    if (document.activeElement === anchor) { const first = pop.querySelector('.menu-item.on') || pop.querySelector('.menu-item'); if (first) first.focus(); }
    setTimeout(() => document.addEventListener('click', () => pop.remove(), { once: true }), 0);
  }
  // 上下文大小（像 Cursor 那样切换）+ 自动压缩的上限 + 闲置压缩开关
  function ctxLabel(v) { return v >= 1e6 ? (v / 1e6) + 'M' : Math.round(v / 1000) + 'K'; }
  const CTX_INFO = {
    100000: [T('精简'), T('最省：压缩得勤，早先的细节忘得快')],
    200000: [T('标准'), T('日常够用，更省一点')],
    400000: [T('大（推荐）'), T('和 Claude Code 现在的默认一样，长任务、大文件也装得下')],
    1000000: [T('最大'), T('整个代码库、整本书一次看完；一轮几十次请求就是几美元')],
  };
  $('#ctx').onclick = (e) => {
    e.stopPropagation();
    const p = MODEL_PRICE[baseModel(meta.model)] || MODEL_PRICE['claude-opus-5-6'];
    const haiku = baseModel(meta.model) === 'claude-haiku-5-5';
    const k = Math.round((meta.context_tokens || 0) / 1000);
    const sizes = (meta.context_sizes || [100000, 200000, 400000, 1000000]).map((v) => {
      const [name, note] = CTX_INFO[v] || ['', ''];
      const cr = haiku && v > 100000 ? 0.05 : p[2];        // Haiku 超过 10 万整次按 5 倍价
      const reread = (v * cr) / 1e6;
      return {
        label: `${ctxLabel(v)} · ${name}`, on: meta.compact_at === v,
        note, tip: L`${note}。用满时每次请求光重读就要约 ${fmtMoney(reread)}${haiku && v > 100000 ? T('（Haiku 超过 100K 按 5 倍价）') : ''}`,
        run: () => {
          if (!send({ type: 'context_size', value: v })) return;
          toast(k * 1000 > v ? L`上下文上限 ${ctxLabel(v)}：现在已经 ${k}K，超过了，接下来会自动压缩；也可以马上点“压缩上下文”` : L`上下文上限 ${ctxLabel(v)}（从下一句话开始）`, 'ok', 5000);
        },
      };
    });
    const idleNote = !meta.idle_possible ? T('缓存设成了只保留 5 分钟，闲置压缩不起作用')
      : L`对话放着快 1 小时（缓存快过期）就先压缩，回来时不用按 2 倍价重写；对话内容超过 ${Math.round((meta.idle_min || 50000) / 1000)}K 才压，只在窗口开着时`;
    popMenu(e.currentTarget, [
      { label: T('上下文明细'), note: T('看看上下文里都装了什么、什么最占地方、离自动压缩还有多远（不花钱）'), run: openContextDetail },
      ...sizes,
      { label: T('压缩上下文'), note: T('现在就把前面的内容总结成要点，后面每次请求更便宜'), run: () => meta.busy ? toast(T('等它做完再压缩'), 'error') : send({ type: 'compact' }) },
      { label: T('交接后开新对话'), note: T('先把进度写进 PROGRESS.md，新对话接着干'), run: () => meta.busy ? toast(T('等它做完再交接'), 'error') : send({ type: 'handoff' }) },
      { label: L`闲置压缩：${meta.idle_compact ? T('开') : T('关')}`, on: !!meta.idle_compact, note: idleNote + T('。点一下切换'),
        run: () => { if (send({ type: 'idle_compact', on: !meta.idle_compact })) toast(meta.idle_compact ? T('闲置压缩已关') : T('闲置压缩已开'), 'ok'); } },
    ], 'wide');
  };
  // 上下文明细（像 Claude Code 的 /context）：Claude 程序自己报的各部分各占多少
  const CTX_GROUP = {
    conversation: [T('对话内容'), 'var(--series-1)', T('你和 Agent 的往来、工具结果；越聊越多，压缩就是压这一块')],
    system: [T('系统提示和工具'), 'var(--series-2)', T('每次请求都带着，压缩不掉')],
    prefs: [T('技能和偏好'), 'var(--series-3)', T('技能包目录、你的长期偏好；每次都带着')],
  };
  async function openContextDetail() {
    let data;
    try { data = await api('/api/context'); } catch (err) { return toast(err.message, 'error'); }
    const d = data.context;
    if (!d) return toast(data.reason || T('现在看不了明细'), 'error');
    const max = d.max || meta.compact_at || 400000;
    const kTok = (v) => (v >= 1000 ? `${Math.round(v / 1000)}K` : String(v));   // 和右上角“上下文 30K / 400K”同一种写法
    const pct = (v) => `${Math.max(0, Math.min(100, (v / max) * 100)).toFixed(2)}%`;
    const share = (v) => (d.total ? `${Math.round((v / d.total) * 100)}%` : '');
    const segs = ['conversation', 'system', 'prefs'].filter((g) => d.groups[g] > 0).map((g) => {
      const [name, color] = CTX_GROUP[g];
      return `<span class="ctx-seg" style="width:${pct(d.groups[g])};background:${color}" data-tip="${esc(L`${name}：${fmtTok(d.groups[g])} token（占已用的 ${share(d.groups[g])}）`)}"></span>`;
    }).join('');
    const marker = d.point ? L`<span class="ctx-mark" style="left:${pct(d.point)}" data-tip="${esc(L`到 ${kTok(d.point)} 会自动压缩（上限 ${ctxLabel(max)}，留一点余量写总结）`)}"><i>自动压缩</i></span>` : '';
    const legend = ['conversation', 'system', 'prefs'].map((g) => {
      const [name, color, note] = CTX_GROUP[g];
      return `<div class="ctx-leg" data-tip="${esc(note)}"><span class="sw" style="background:${color}"></span><span>${name}</span><b>${fmtTok(d.groups[g] || 0)}</b></div>`;
    }).join('');
    const rows = (list, total, fmt) => {
      const top = Math.max(1, ...list.map((x) => x.tokens));
      return list.map((x) => `<div class="ctx-row"><span>${esc(x.name)}</span><span class="ctx-track"><span style="width:${((x.tokens / top) * 100).toFixed(1)}%"></span></span><b>${fmtTok(x.tokens)}</b><em>${total ? `${Math.round((x.tokens / total) * 100)}%` : ''}</em></div>`).join('');
    };
    const conv = d.groups.conversation || 0;
    const partsTotal = d.parts.reduce((a, p) => a + p.tokens, 0);
    const biggest = d.parts.slice().sort((a, b) => b.tokens - a.tokens)[0];
    const tips = [];
    if (d.point && d.total > d.point * 0.75) tips.push(L`离自动压缩只差 ${kTok(Math.max(0, d.point - d.total))} 了。接着做同一件事没关系；要换一件事，先交接再开新对话更省钱。`);
    if (biggest && partsTotal && biggest.tokens / partsTotal > 0.4) {
      if (biggest.id === 'toolResultTokens') tips.push(T('工具返回的结果最占地方：读大文件、命令输出很长都会把上下文撑大。让它只打印摘要、只读需要的那几行，或者做完一段就压缩。'));
      else if (biggest.id === 'attachmentTokens') tips.push(T('附加信息最占地方：这是 Claude 程序自己带上的（系统提示快照、干活时排进来的消息、读过的文件等），压缩时会一起清掉。'));
    }
    if (!tips.length) tips.push(T('上下文还很宽裕，不用管它。'));
    const toolRows = d.tools.map((t) => L`<div class="ctx-row"><span>${esc(t.name)}</span><span class="ctx-track"><span style="width:${((t.call + t.result) / Math.max(1, d.tools[0].call + d.tools[0].result) * 100).toFixed(1)}%"></span></span><b>${fmtTok(t.call + t.result)}</b><em data-tip="调用 ${fmtTok(t.call)} + 结果 ${fmtTok(t.result)}">调用+结果</em></div>`).join('');
    const back = modal(L`<div class="modal-head"><h2>上下文明细</h2><button class="icon-btn" data-close aria-label="关闭">${icon('x')}</button></div>
      <div class="modal-body viz ctx-detail">
        <p class="ctx-sum">现在约 <b>${kTok(d.total)}</b> token，上限 ${ctxLabel(max)}${d.point ? L`，到 <b>${kTok(d.point)}</b> 会自动压缩（还差 ${kTok(Math.max(0, d.point - d.total))}）` : ''}。每次请求都要把这些重读一遍（缓存价约 5%）。</p>
        <div class="ctx-bar" role="img" aria-label="${esc(L`已用 ${fmtTok(d.total)}，上限 ${ctxLabel(max)}`)}">${segs}${marker}</div>
        <div class="ctx-legend">${legend}<div class="ctx-leg"><span class="sw free"></span><span>还空着</span><b>${kTok(Math.max(0, max - d.total))}</b></div></div>
        <div class="ctx-tip">${icon('help')}<div>${tips.map(esc).join('<br>')}</div></div>
        ${conv ? L`<h3>对话内容由什么组成（共 ${fmtTok(conv)}）</h3>${rows(d.parts, partsTotal)}` : T('<h3>对话内容</h3><p class="u-sub">还没开始聊。</p>')}
        ${toolRows ? L`<h3>最占地方的工具</h3>${toolRows}` : ''}
        ${d.attachments.length ? L`<h3>附加信息里最大的几项</h3>${rows(d.attachments, d.parts.find((p) => p.id === 'attachmentTokens')?.tokens || 0)}` : ''}
        <h3>每次都带着的固定部分（共 ${fmtTok((d.groups.system || 0) + (d.groups.prefs || 0))}）</h3>${rows(d.fixed, d.total)}
        <p class="u-sub">技能包 ${d.skills.count} 个，平时只带目录（${fmtTok(d.skills.tokens)}），用到才读全文。${d.deferred ? L`另有约 ${fmtTok(d.deferred)} 的工具说明按需加载，用到时才调出来，不占上下文。` : ''}${d.mcp.length ? L` 外接工具：${d.mcp.map((s) => L`${esc(s.name)} ${s.tools} 个（已调出 ${s.loaded} 个）`).join('、')}。` : ''}</p>
      </div>
      <div class="modal-foot"><button class="btn" data-close>关闭</button><button class="btn primary" data-a="compact">现在压缩</button></div>`, 'wide');
    $('[data-a=compact]', back).onclick = () => {
      if (meta.busy) return toast(T('等它做完再压缩'), 'error');
      if (send({ type: 'compact' })) back.close();
    };
  }
  const capMoney = (v) => '$' + (Number.isInteger(v) ? v : Number(v).toFixed(2));      // 你定的数照你写的显示：$5，不是 $5.000
  // 这件事最多花多少：空闲时定的是下一件，发出去就用掉；干活时改的是手上这件（目标就是改目标预算）
  let nextCap = null;
  const goalNow = () => meta.busy && meta.goal && meta.goal.status === 'active' ? meta.goal : null;
  const capNow = () => (meta.busy ? (goalNow() ? goalNow().cap : meta.turn_cap) : nextCap) || null;
  function renderCap() {
    const b = $('#cap-btn'), v = capNow();
    b.textContent = v ? L`最多 ${capMoney(v)}` : T('花费上限');
    b.classList.toggle('set', !!v);
    b.disabled = !!(meta.busy && meta.goal && meta.goal.status === 'done' && meta.goal.verify === 'running');
  }
  function takeCap() { const v = nextCap; if (!meta.busy) { nextCap = null; setTimeout(renderCap, 0); } return meta.busy ? null : v; }
  $('#cap-btn').onclick = (e) => {
    e.stopPropagation();
    const cur = capNow(), set = (v) => {
      if (meta.busy) { send({ type: 'cap', cap: v }); return; }
      nextCap = v; renderCap(); input.focus();
    };
    const usual = meta.busy && goalNow() ? T('照设置里的目标预算') : L`只受这个对话的 ${capMoney(meta.budget || 0)} 和每天、每月的上限管`;
    const picks = [1, 3, 5, 10, 20];
    popMenu(e.currentTarget, [
      { label: T('不单独定'), note: usual, on: !cur, run: () => set(null) },
      ...picks.map((v) => ({ label: L`最多 ${capMoney(v)}`, on: cur === v, run: () => set(v) })),
      { label: T('自己填…'), note: cur && !picks.includes(cur) ? capMoney(cur) : '', on: !!cur && !picks.includes(cur), run: async () => {
        const t = await promptBox(T('这件事最多花多少美元？'), cur ? String(cur) : '', { ok: T('就这么定') });
        if (t === null || t === undefined || !String(t).trim()) return;
        const v = Number(String(t).replace(/[$\s]/g, '').replace(',', '.'));
        if (!(v >= 0.1 && v <= 10000)) return toast(T('填 0.1 到 10000 之间的数'), 'error');
        set(Math.round(v * 100) / 100);
      } },
    ]);
  };
  $('#approval-chip').onclick = (e) => {
    e.stopPropagation();
    const cur = meta.approval_mode === 'bypass' ? 'bypass' : 'auto';
    const pick = (mode, msg) => () => { if (send({ type: 'approval', mode })) toast(msg, 'ok'); };
    popMenu(e.currentTarget, [
      { label: T('智能判断（推荐）'), note: T('安全的直接做，有风险的才来问你'), on: cur === 'auto', run: pick('auto', T('命令审批：智能判断')) },
      { label: T('全部放行'), note: T('不再问你，一口气干完；危险命令照样拦下'), on: cur === 'bypass', run: pick('bypass', T('命令审批：全部放行（危险命令照样会拦下）')) },
    ]);
  };
  // 思考强度（像 Codex 桌面版那样放在输入框旁边）：只影响当前对话
  const EFFORT_INFO = [
    { v: 'low', label: T('低'), note: T('最快最省：简单问答、改个错别字') },
    { v: 'medium', label: T('中'), note: T('日常任务（推荐）') },
    { v: 'high', label: T('高'), note: T('复杂任务、写代码、需要多想一步') },
    { v: 'xhigh', label: T('很高'), note: T('难题，明显更慢更贵') },
    { v: 'max', label: T('最高'), note: T('最难的问题，最慢最贵') },
  ];
  function renderEffort() {
    const i = Math.max(0, EFFORT_INFO.findIndex((e) => e.v === meta.effort));
    const b = $('#effort-btn');
    b.innerHTML = L`<span class="bars">${EFFORT_INFO.map((_, k) => `<i class="${k <= i ? 'on' : ''}" style="height:${4 + k * 2}px"></i>`).join('')}</span><span class="label">思考：${EFFORT_INFO[i].label}</span>`;
    b.setAttribute('aria-label', L`思考强度：${EFFORT_INFO[i].label}`);    // 窄窗口只剩图标时读屏也知道是什么
    b.disabled = !!meta.busy;
  }
  $('#effort-btn').onclick = (e) => {
    e.stopPropagation();
    popMenu(e.currentTarget, EFFORT_INFO.map((x) => ({
      label: `${x.label}`, note: x.note, on: x.v === meta.effort,
      run: () => {
        if (x.v === meta.effort) return;
        if (meta.busy) return toast(T('Agent 正在干活，等它做完再换'), 'error');
        switchEffort(x.v, x.label);
      },
    })));
  };
  $('#theme-btn').onclick = () => {
    const dark = document.documentElement.dataset.theme === 'dark' || (document.documentElement.dataset.theme !== 'light' && systemDark());
    applyTheme(dark ? 'light' : 'dark');
  };
  if (window.matchMedia) window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(store.get('theme', 'system')));

  // ------------------------------------------------------------------ 用量面板（参考 OpenRouter 的 Activity 页）
  const TOOL_NAMES = { gui: T('界面对话'), chat: T('命令行对话'), batch: T('批量处理（五折）'), check: T('环境检查'), title: T('自动起标题（Haiku）'), keep: T('续缓存'), goal: T('目标验收（Haiku）'), rewrite: T('优化提示词（Haiku）'), adjust: T('校准 / 修正') };
  let usageRange = 'cycle';
  // 主区域显示哪一页：null = 对话，'usage' = 用量统计，'activity' = 请求明细
  function showView(v) {
    $('#usage-view').hidden = v !== 'usage';
    $('#activity-view').hidden = v !== 'activity';
    $('#read-view').hidden = v !== 'read';
    readSeq++;                                  // 还没读完就点了别的：不要再跳回来
    if (v !== 'read') { reading = null; $('#read-body').innerHTML = ''; }
    markActiveSession();
    const chat = !v;
    $('#scroll').hidden = !chat;
    $('#composer-wrap').hidden = !chat;
    $('#topbar').hidden = !chat;
    $('#conn').classList.toggle('in-usage', !chat);
    if (v !== 'activity') closeActDrawer();
    if (v === 'usage') loadUsage();
    if (v === 'activity') loadActivity(true);
  }
  function showUsage(on) { showView(on ? 'usage' : null); }
  $('#open-usage').onclick = () => { showUsage(true); app.classList.remove('side-open'); };
  $('#usage-back').onclick = () => { showUsage(false); input.focus(); };
  $('#usage-refresh').onclick = () => loadUsage();
  $('#usage-range').onclick = (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    usageRange = b.dataset.r;
    $('#usage-range').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
    loadUsage();
  };

  let usageSeq = 0;
  async function loadUsage() {
    const body = $('#usage-body');
    let u;
    // 只用最后一次的结果：连着点“全部”“本周期”，慢的那次后回来，以前会把按钮是“本周期”、数字是“全部”的页面画出来
    const seq = ++usageSeq;
    try { u = (await api(`/api/usage?range=${usageRange}`)).usage; } catch (e) { if (seq === usageSeq) body.innerHTML = `<div class="u-empty">${esc(e.message)}</div>`; return; }
    if (seq !== usageSeq) return;
    mergeUsageModels(u);
    const t = u.totals, c = u.cycle;
    const pct = c.credit ? Math.min(100, (c.spent / c.credit) * 100) : 0;
    // 按日历天数：以前拿“现在”算再四舍五入，到账前一天中午以后就显示“0 天后到账”（其实是明天）
    const today0 = new Date(); today0.setHours(0, 0, 0, 0);
    const daysLeft = Math.max(0, Math.round((new Date(c.next + 'T00:00:00') - today0) / 86400000));
    const tokensAll = t.input + t.output + t.cache_read + t.cache_write;
    body.innerHTML = L`${plainSummary(u, daysLeft)}
      <div class="tiles">
        <div class="tile"><div class="t-label">本周期已用（${c.start.slice(5).replace('-', '/')} 起）${helpIcon('credit')}</div>
          <div class="t-num">${fmtMoney(c.spent)}</div>
          <div class="meter ${pct >= 90 ? 'bad' : pct >= 80 ? 'warn' : ''}"><i style="width:${Math.max(pct, 0.5)}%"></i></div>
          <div class="t-sub">额度 $${c.credit} · 剩 ${fmtMoney(c.remaining)} · ${daysLeft} 天后到账新额度</div>
          <button class="btn ghost" id="calibrate" style="margin-top:6px" data-tip="本机只能估算。网页（Console）上的剩余额度和这里对不上时，把网页上的数字填进来，以后显示和花费上限都按真实的算">按网页余额校准</button></div>
        <div class="tile"><div class="t-label">花费（所选时间）</div><div class="t-num">${fmtMoney(t.cost)}</div>
          <div class="t-sub">${t.calls} 笔记账 · ${t.sessions} 个对话${t.calls ? L` · 平均每笔 ${fmtMoney((t.call_cost ?? t.cost) / t.calls)}` : ''}</div></div>
        <div class="tile"><div class="t-label">总 token${helpIcon('tokens')}</div><div class="t-num">${fmtTok(tokensAll)}</div>
          <div class="t-sub">输入 ${fmtTok(t.input + t.cache_read + t.cache_write)} · 输出 ${fmtTok(t.output)}</div></div>
        <div class="tile"><div class="t-label">缓存命中率${helpIcon('hit')}</div><div class="t-num">${t.hit === null ? '—' : Math.round(t.hit * 100) + '%'}</div>
          <div class="t-sub">缓存帮你省了约 ${fmtMoney(t.saved_by_cache)}</div></div>
      </div>
      <div class="u-card viz"><h2>每天花费</h2><p class="u-sub">按模型分颜色堆叠。把鼠标放到柱子上看明细。${u.chart_clipped ? T('图上只画最近 90 天，更早的算在上面的合计里。') : ''}按这个速度，本周期预计花 ${fmtMoney(c.projected)}${helpIcon('projected')}。</p>
        <div class="legend">${legendHtml(u)}</div><div class="chart" id="daily-chart"></div></div>
      <div class="u-card viz"><h2>按模型</h2><p class="u-sub">主 agent 用 Opus 动脑子，读文件交给 Haiku，查资料和干活交给 Sonnet。“实际均价”是总花费 ÷ 总 token，缓存命中越高越便宜。</p>
        <div class="table-scroll">${modelTable(u)}</div></div>
      <div class="u-card viz"><h2>价格和换算</h2><p class="u-sub">官方价格，单位是每百万 token。下面是 1 美元能买多少 token，以及“如果所选时间里的用量全用这个模型”大概要花多少。</p>
        <div class="price-grid">${priceCards(u)}</div></div>
      <div class="two-col">
        <div class="u-card"><h2>按用途</h2><p class="u-sub">钱花在哪类操作上</p>${toolTable(u)}</div>
        <div class="u-card"><h2>省钱小贴士</h2><p class="u-sub">根据你的用量</p>${tips(u)}</div>
      </div>
      <div class="u-card viz"><h2>调用记录</h2><p class="u-sub">${L`最近 100 条，每轮对话每个模型一行。想看<b>每一次</b>请求的缓存、用时和花费构成，点 ${`<button class="link" id="to-activity">${T('请求明细')}</button>`}。`}</p><div class="table-scroll">${recentTable(u)}</div></div>
      <div class="u-note">这些数字由本机记录、按官方价格估算，只统计这套程序的用量。实际扣费以 <a href="https://platform.claude.com/spending/cost" target="_blank" rel="noopener">Console 账单</a> 为准；对不上时点上面的“按网页余额校准”。</div>`;
    drawDaily($('#daily-chart'), u);
    $('#to-activity').onclick = () => openActivity({ range: usageRange === 'all' ? 'all' : usageRange });
    $('#calibrate').onclick = async () => {
      const v = window.prompt(L`网页（Console 的 Billing 页面）上显示的剩余额度是多少美元？\n本机现在估算：已用 ${fmtMoney(c.spent)}，剩 ${fmtMoney(c.remaining)}`, '');
      if (v === null || !v.trim()) return;
      // 只收数字（可以带 $ 和千位逗号）。以前只填“$”会当成 0，本周期一下变成用完、整个月被拦；“1,79”当成 179（2026-12-03 /audit 审旧版时提出）
      let num = v.replace(/[$\s]/g, '');
      if (/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(num)) num = num.replace(/,/g, '');
      if (!/^\d+(\.\d+)?$/.test(num)) { toast(L`“${v.trim()}” 不是数字。填网页上的剩余额度，比如 123.45`, 'error', 6000); return; }
      try {
        const r = await post('/api/calibrate', { remaining: Number(num) });
        toast(r.note || (Math.abs(r.diff) < 0.005 ? T('和网页一致，不用校准') : L`已校准：本周期实际已用 ${fmtMoney(r.spent)}（补记 ${r.diff > 0 ? '+' : ''}${fmtMoney(r.diff)}）`), 'ok', r.note ? 8000 : 5000);
        loadUsage();
      } catch (e) { toast(e.message, 'error', 5000); }
    };
  }

  // 同一个模型的不同写法（带日期后缀、[1m]）合成一行、一种颜色：以前后台按原样分组，用量页拆成两行
  function mergeUsageModels(u) {
    const by = new Map();
    for (const m of u.models || []) {
      const id = baseModel(m.model), a = by.get(id);
      if (!a) { by.set(id, { ...m, model: id }); continue; }
      for (const k of ['calls', 'input', 'output', 'cache_read', 'cache_write', 'cost', 'share']) a[k] = toNum(a[k]) + toNum(m[k]);
    }
    u.models = [...by.values()].map((a) => {
      const tin = toNum(a.input) + toNum(a.cache_read) + toNum(a.cache_write), tok = tin + toNum(a.output);
      return { ...a, tokens: tok, hit: tin ? a.cache_read / tin : null, per_mtok: tok ? a.cost / tok * 1e6 : null };
    }).sort((x, y) => y.cost - x.cost);
    (u.daily || []).forEach((d) => {
      const o = {};
      Object.entries(d.models || {}).forEach(([k, v]) => { const id = baseModel(k); o[id] = toNum(o[id]) + toNum(v); });
      d.models = o;
    });
    return u;
  }
  function modelsInView(u) {
    const ids = new Set(u.models.map((m) => m.model));
    u.daily.forEach((d) => Object.keys(d.models).forEach((m) => ids.add(m)));
    return [...ids].sort((a, b) => (modelSlot(a) || 9) - (modelSlot(b) || 9));
  }
  function legendHtml(u) {
    const ids = modelsInView(u);
    return ids.length ? ids.map((m) => `<span><i style="background:${modelColor(m)}"></i>${esc(modelName(m))}</span>`).join('') : '';
  }
  function niceMax(v) {
    if (v <= 0) return 0.01;
    const p = Math.pow(10, Math.floor(Math.log10(v / 4)));
    for (const k of [1, 2, 2.5, 5, 10]) if (k * p * 4 >= v) return k * p * 4;
    return v;
  }
  function drawDaily(el, u) {
    const ids = modelsInView(u);
    const days = u.daily;
    if (!days.length || !days.some((d) => Object.values(d.models).some((v) => v > 0))) { el.innerHTML = T('<div class="u-empty">这段时间还没有花费</div>'); return; }
    const W = 960, H = 240, PAD_L = 52, PAD_R = 8, PAD_T = 10, PAD_B = 28;
    const totals = days.map((d) => Object.values(d.models).reduce((s, v) => s + v, 0));
    const max = niceMax(Math.max(...totals));
    const slot = (W - PAD_L - PAD_R) / days.length;
    const bw = Math.max(3, Math.min(30, slot * 0.66));
    const y = (v) => PAD_T + (H - PAD_T - PAD_B) * (1 - v / max);
    let svg = L`<svg viewBox="0 0 ${W} ${H}" role="group" aria-label="每天花费，按模型堆叠（左右方向键换一天）">`;
    for (let i = 0; i <= 4; i++) {
      const v = (max / 4) * i, yy = y(v);
      svg += `<line class="gridline" x1="${PAD_L}" x2="${W - PAD_R}" y1="${yy}" y2="${yy}"/><text class="axis" x="${PAD_L - 8}" y="${yy + 4}" text-anchor="end">${v === 0 ? '$0' : axisMoney(v)}</text>`;
    }
    const every = Math.max(1, Math.ceil(days.length / 10));
    days.forEach((d, i) => {
      const x = PAD_L + slot * i + (slot - bw) / 2;
      let acc = 0;
      const segs = ids.filter((m) => (d.models[m] || 0) > 0);
      segs.forEach((m, si) => {
        const v = d.models[m];
        const y0 = y(acc), y1 = y(acc + v);
        acc += v;
        const top = si === segs.length - 1;
        const gap = si > 0 ? 2 : 0;                     // 段与段之间留 2px 缝
        const hgt = Math.max(1, y0 - y1 - gap);
        const yTop = y0 - gap - hgt;
        const r = top ? Math.min(4, bw / 2, hgt) : 0;   // 只有最上面一段圆角（数据端），底部贴着基线
        svg += r
          ? `<path d="M${x},${yTop + hgt} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + bw - r} Q${x + bw},${yTop} ${x + bw},${yTop + r} V${yTop + hgt} Z" fill="${modelColor(m)}"/>`
          : `<rect x="${x}" y="${yTop}" width="${bw}" height="${hgt}" fill="${modelColor(m)}"/>`;
      });
      if (i % every === 0 || i === days.length - 1) svg += `<text class="axis" x="${x + bw / 2}" y="${H - 8}" text-anchor="middle">${d.date.slice(5).replace('-', '/')}</text>`;
      svg += `<rect class="hit" data-i="${i}" x="${PAD_L + slot * i}" y="${PAD_T}" width="${slot}" height="${H - PAD_T - PAD_B}" rx="4" aria-label="${esc(d.date)}：${esc(fmtMoney(totals[i]))}"/>`;
    });
    svg += '</svg>';
    el.innerHTML = svg + '<div class="chart-tip" hidden></div>';
    chartKeys(el);
    const tip = $('.chart-tip', el);
    el.querySelectorAll('.hit').forEach((hit) => {
      hit.addEventListener('mouseenter', () => {
        const d = days[hit.dataset.i];
        const rows = ids.filter((m) => d.models[m]).map((m) => `<div class="tr"><span><i style="background:${modelColor(m)}"></i>${esc(modelName(m))}</span><span>${fmtMoney(d.models[m])}</span></div>`).join('');
        tip.innerHTML = `<b>${d.date}</b>${rows || T('<div class="tr"><span>没有花费</span></div>')}${rows ? L`<div class="tr" style="margin-top:4px;font-weight:600"><span>合计</span><span>${fmtMoney(totals[hit.dataset.i])}</span></div>` : ''}`;
        tip.hidden = false;
        const box = el.getBoundingClientRect(), hb = hit.getBoundingClientRect();
        const z = zoomLevel();
        let left = (hb.left - box.left + hb.width / 2) / z + 10;
        if (left + 190 > box.width / z) left = (hb.left - box.left) / z - 190;
        tip.style.left = Math.max(0, left) + 'px';
        tip.style.top = '6px';
      });
      hit.addEventListener('mouseleave', () => { tip.hidden = true; });
    });
  }
  // 图上的柱子也能用键盘看：Tab 停在一根上，左右方向键换柱子，停在哪根就显示哪根的明细；能点的按回车 / 空格
  function chartKeys(el) {
    const hits = [...el.querySelectorAll('.hit')];
    hits.forEach((hit, i) => {
      hit.setAttribute('tabindex', i === 0 ? '0' : '-1');
      hit.addEventListener('focus', () => hit.dispatchEvent(new Event('mouseenter')));
      hit.addEventListener('blur', () => hit.dispatchEvent(new Event('mouseleave')));
      hit.addEventListener('keydown', (e) => {
        const step = { ArrowRight: 1, ArrowLeft: -1, Home: -hits.length, End: hits.length }[e.key];
        if (step) {
          e.preventDefault();
          const next = hits[Math.min(hits.length - 1, Math.max(0, i + step))];
          hits.forEach((x) => x.setAttribute('tabindex', x === next ? '0' : '-1'));
          next.focus();
        } else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); hit.dispatchEvent(new MouseEvent('click', { bubbles: true })); }
      });
    });
  }
  // 用量页最上面的一句大白话：花了多少、还剩多少、照这个速度够不够、钱主要花在哪（下面的数字和表格是给想细看的人的）
  function plainSummary(u, daysLeft) {
    const c = u.cycle;
    const perDay = c.elapsed > 0 ? c.spent / c.elapsed : 0;
    const start = c.start.slice(5).replace('-', '/');
    let line;
    if (c.spent <= 0) line = L`这个账单周期（${start} 起）还没花钱，额度 $${c.credit}，${daysLeft} 天后到账新额度。`;
    else if (c.spent > c.credit) {
      // 已经超出额度：以前写“额度还剩 $0……大约 0 天后额度就用完了，比到账早 6 天”
      line = L`这个账单周期（${start} 起）花了 <b>${fmtMoney(c.spent)}</b>，<b class="bad">已经超出额度 ${fmtMoney(c.spent - c.credit)}</b>（超出的部分从 Console 绑定的卡里扣）。${daysLeft} 天后到账新额度；在那之前想不再多花，把设置里的每月上限调到不高于额度。`;
    } else {
      line = L`这个账单周期（${start} 起）花了 <b>${fmtMoney(c.spent)}</b>，额度还剩 <b>${fmtMoney(c.remaining)}</b>，${daysLeft} 天后到账新额度。`;
      if (c.projected <= c.credit) line += L`照现在每天约 $${perDay.toFixed(2)} 的速度，到那天大约花 ${fmtMoney(c.projected)}，<b class="ok">够用</b>。`;
      else {
        const runOut = perDay > 0 ? Math.floor(c.remaining / perDay) : 0;
        line += L`照现在每天约 $${perDay.toFixed(2)} 的速度，大约 ${runOut} 天后额度就用完了，比到账早 ${Math.max(1, daysLeft - runOut)} 天，<b class="bad">不太够</b>。想省钱可以在设置里让 /goal 用 Sonnet，或者调低每天的上限。`;
      }
    }
    const top = u.models[0], total = u.totals.cost;
    // 两种说法各写整句（以前把“这段时间”拼到句首，德语、西语、日语接不上）
    if (top && total > 0) line += usageRange === 'cycle' ? L` 这段时间钱主要花在 ${esc(modelName(top.model))}（${Math.round(top.share * 100)}%）。`
      : L` 所选时间里钱主要花在 ${esc(modelName(top.model))}（${Math.round(top.share * 100)}%）。`;
    // 补记 / 减去各写整句（以前把动词拼进去，别的语言接不上）
    if (u.adjust && Math.abs(u.adjust) >= 0.01) line += u.adjust > 0 ? L`（另有按网页余额校准补记的 ${fmtMoney(u.adjust)}，不分模型。）`
      : L`（另有按网页余额校准减去的 ${fmtMoney(-u.adjust)}，不分模型。）`;
    const warn = u.problem ? `<div class="u-plain"><b class="bad">${esc(u.problem)}</b></div>` : '';
    return `${warn}<div class="u-plain">${line}</div>`;
  }
  function modelTable(u) {
    if (!u.models.length) return T('<div class="u-empty">这段时间还没有用量</div>');
    return L`<table class="u-table"><thead><tr><th>模型</th><th>调用</th><th>输入</th><th>输出</th><th>缓存读${helpIcon('cache_read')}</th><th>缓存写${helpIcon('cache_write')}</th><th>命中率${helpIcon('cache')}</th><th>花费</th><th>占比</th><th>实际均价 /百万${helpIcon('per_mtok')}</th></tr></thead><tbody>
      ${u.models.map((m) => `<tr><td><span class="sw" style="background:${modelColor(m.model)}"></span>${esc(modelName(m.model))}</td>
        <td>${m.calls}</td><td>${fmtTok(m.input)}</td><td>${fmtTok(m.output)}</td><td>${fmtTok(m.cache_read)}</td><td>${fmtTok(m.cache_write)}</td>
        <td>${m.hit === null ? '—' : Math.round(m.hit * 100) + '%'}</td><td><b>${fmtMoney(m.cost)}</b></td>
        <td>${Math.round(m.share * 100)}%<span class="share"><i style="width:${m.share * 100}%;background:${modelColor(m.model)}"></i></span></td>
        <td>${m.per_mtok === null ? '—' : fmtMoney(m.per_mtok)}</td></tr>`).join('')}</tbody></table>`;
  }
  function priceCards(u) {
    const per = (n) => (LANG !== 'zh' ? COMPACT.format(n)
      : n >= 1e8 ? +(n / 1e8).toFixed(1) + ' 亿' : +(n / 1e4).toFixed(0) + ' 万');
    return u.prices.map((p) => L`<div class="price"><h3><i style="background:${modelColor(p.model)}"></i>${esc(modelName(p.model))}</h3>
      <div class="pl"><span>输入 $${p.input}</span><span>$1 ≈ ${per(p.per_dollar.input)} token</span></div>
      <div class="pl"><span>输出 $${p.output}</span><span>$1 ≈ ${per(p.per_dollar.output)} token</span></div>
      <div class="pl"><span>缓存读 $${p.cache_read}</span><span>$1 ≈ ${per(p.per_dollar.cache_read)} token</span></div>
      <div class="pl"><span>缓存写 $${p.cache_write}</span><span>首次写入缓存时</span></div>
      <div class="whatif">全用它：约 <b>${fmtMoney(p.what_if)}</b>${helpIcon('what_if')}</div></div>`).join('');
  }
  function toolTable(u) {
    if (!u.tools.length) return T('<div class="u-empty">还没有用量</div>');
    return `<table class="u-table"><tbody>${u.tools.map((x) => `<tr><td>${esc(TOOL_NAMES[x.tool] || x.tool)}</td><td>${L`调用 ${x.calls} 次`}</td><td><b>${fmtMoney(x.cost)}</b></td></tr>`).join('')}</tbody></table>`;
  }
  function tips(u) {
    const out = [];
    const t = u.totals;
    const opus = u.models.filter((m) => /^claude-opus-/.test(m.model)).reduce((a, m) => a + m.share, 0);   // 两代 Opus 一起算
    const sonnet = u.prices.find((p) => p.model === 'claude-sonnet-5-6');
    if (t.cost > 0 && opus > 0.8 && sonnet) out.push(L`大部分花费在 Opus 上。日常简单任务在右上角换成 Sonnet，同样的用量大约只要 ${fmtMoney(sonnet.what_if)}。`);
    if (t.hit !== null && t.hit < 0.6 && t.calls > 3) out.push(T('缓存命中率偏低：同一件事尽量在一个对话里连续做完，不要频繁开新对话再重复说明背景。'));
    if (t.hit !== null && t.hit >= 0.8) out.push(T('缓存命中率很高，重复内容只按约 5% 的价格计费，保持这个习惯。'));
    out.push(T('同一件事接着做留在原对话（缓存热着最省）；换一件事就点“新对话”。命中率再高，长对话每次请求也要把全部内容按约 5% 的价重读一遍。'));
    out.push(T('一大堆文件做同样的事（总结、翻译、提取），用 cli/batch.bat 批量处理，打五折。'));
    return `<ul style="margin:0;padding-left:1.2em;font-size:13.5px;line-height:1.8">${out.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`;
  }
  function recentTable(u) {
    if (!u.recent.length) return T('<div class="u-empty">还没有记录</div>');
    const time = (s) => { const d = new Date(s); return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; };
    return L`<table class="u-table"><thead><tr><th>时间</th><th>用途</th><th>模型</th><th>输入</th><th>输出</th><th>缓存读</th><th>缓存写</th><th>花费</th><th style="text-align:left">对话</th></tr></thead><tbody>
      ${u.recent.map((r) => `<tr><td>${time(r.time)}</td><td>${esc(TOOL_NAMES[r.tool] || r.tool)}</td>
        <td><span class="sw" style="background:${modelColor(r.model)}"></span>${esc(modelName(r.model))}</td>
        <td>${fmtTok(r.input)}</td><td>${fmtTok(r.output)}</td><td>${fmtTok(r.cache_read)}</td><td>${fmtTok(r.cache_write)}</td>
        <td><b>${fmtMoney(r.cost)}</b></td><td class="title-cell" title="${esc(r.title)}">${esc(r.title || '—')}</td></tr>`).join('')}</tbody></table>`;
  }

  // ------------------------------------------------------------------ 请求明细（参考 OpenRouter 的 Activity：每次请求一行，点开看详情）
  const act = { range: store.get('act_range', 'cycle'), model: '', who: '', sid: '', err: false, rows: [], total: 0, data: null, sel: -1, seq: 0, keys: new Set() };
  const actKey = (r) => `${r.kind}|${r.id || ''}|${r.t}|${r.sid}`;
  const STOP_CN = { tool_use: T('要调用工具，等结果回来再继续'), end_turn: T('回答完了'), max_tokens: T('输出到上限，被截断了'), stop_sequence: T('遇到停止标记'), refusal: T('模型拒绝回答'), pause_turn: T('服务端暂停，稍后接着做'), model_context_window_exceeded: T('上下文满了') };
  const EFFORT_CN = { low: T('低'), medium: T('中'), high: T('高'), xhigh: T('很高'), max: T('最高') };
  const whoName = (w) => (w === 'main' ? T('主对话') : T('帮手'));
  const secs = (v) => (v === null || v === undefined ? '—' : L`${v < 10 ? v.toFixed(1) : Math.round(v)} 秒`);
  const pctTxt = (v) => (v === null || v === undefined ? '—' : Math.round(v * 100) + '%');
  function actTime(t, full) {
    const d = new Date(t * 1000), pad = (n) => String(n).padStart(2, '0');
    const hms = `${pad(d.getHours())}:${pad(d.getMinutes())}${full ? ':' + pad(d.getSeconds()) : ''}`;
    if (full && LANG !== 'zh') return `${d.toLocaleDateString(LOCALE, { year: 'numeric', month: 'short', day: 'numeric' })} ${hms}`;
    if (full) return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${hms}`;
    return d.toDateString() === new Date().toDateString() ? hms : `${d.getMonth() + 1}/${d.getDate()} ${hms}`;
  }
  const actTitle = (r) => r.title || (r.hidden ? T('后台对话（程序自己开的）') : L`对话 ${String(r.sid || r.id || '').slice(0, 8)}`);

  function openActivity(opts = {}) {
    act.range = opts.range || store.get('act_range', 'cycle');   // 侧栏按钮：回到你上次选的范围、所有对话
    act.sid = opts.sid || '';
    act.model = opts.model || ''; act.who = opts.who || ''; act.err = false;
    showView('activity');
    app.classList.remove('side-open');
  }
  $('#open-activity').onclick = () => openActivity();
  $('#act-back').onclick = () => { showView(null); input.focus(); };
  $('#act-refresh').onclick = () => loadActivity(true);
  $('#act-range').onclick = (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    act.range = b.dataset.r;
    store.set('act_range', act.range);
    loadActivity(true);
  };
  $('#act-model').onchange = (e) => { act.model = e.target.value; loadActivity(true); };
  $('#act-who').onchange = (e) => { act.who = e.target.value; loadActivity(true); };
  $('#act-sid').onchange = (e) => { act.sid = e.target.value; loadActivity(true); };
  $('#act-err').onchange = (e) => { act.err = e.target.checked; loadActivity(true); };
  $('#act-d-close').onclick = () => closeActDrawer();
  function closeActDrawer() {
    $('#act-drawer').hidden = true;
    act.sel = -1;
    document.querySelectorAll('.act-table tr.on').forEach((x) => x.classList.remove('on'));
  }

  async function loadActivity(reset) {
    const body = $('#act-body');
    $('#act-range').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x.dataset.r === act.range));
    const qs = new URLSearchParams({ range: act.range, model: act.model, who: act.who, sid: act.sid, kind: act.err ? 'error' : '', offset: reset ? 0 : act.rows.length, limit: 60 });
    let d;
    const seq = ++act.seq;          // 只认最后一次请求的结果：先发的慢、后发的快时，旧结果不能盖掉新的
    try { d = await api(`/api/activity?${qs}`); } catch (e) {
      // “再显示”失败（比如后台刚好重启）：只提示，已经翻出来的表格留着（以前整张表被换成一行报错）
      if (seq === act.seq) { if (reset) body.innerHTML = `<div class="u-empty">${esc(e.message)}</div>`; else toast(e.message, 'error'); }
      return;
    }
    if (seq !== act.seq) return;
    if (!reset) {           // “加载更多”：只往表格后面接；中间有新请求进来、列表整体往后挪了，跳过已经显示过的
      const fresh = d.rows.filter((r) => !act.keys.has(actKey(r)));
      fresh.forEach((r) => act.keys.add(actKey(r)));
      const start = act.rows.length;
      act.rows = act.rows.concat(fresh);
      act.total = d.total;
      const tb = $('#act-tbody');
      if (tb) tb.insertAdjacentHTML('beforeend', fresh.map((r, k) => actRow(r, start + k)).join(''));
      actMoreBtn();
      return;
    }
    act.data = d; act.rows = d.rows; act.total = d.total;
    act.keys = new Set(d.rows.map(actKey));
    closeActDrawer();
    fillActFilters(d);
    renderActivity(d);
  }

  function fillActFilters(d) {
    const f = d.facets;
    const opt = (v, label, cur) => `<option value="${esc(v)}"${v === cur ? ' selected' : ''}>${esc(label)}</option>`;
    // 当前选中的即使不在这段时间里，也留在下拉框里（不然会悄悄变回“全部”）
    const models = f.models.includes(act.model) || !act.model ? f.models : f.models.concat([act.model]);
    $('#act-model').innerHTML = opt('', T('所有模型'), act.model) + models.map((m) => opt(m, modelName(m), act.model)).join('');
    $('#act-who').value = act.who;
    const ss = f.sessions.slice();
    if (act.sid && !ss.some((s) => s.id === act.sid)) ss.unshift({ id: act.sid, title: '', count: 0, cost: 0 });
    $('#act-sid').innerHTML = opt('', T('所有对话'), act.sid) + ss.map((s) => opt(s.id, L`${short(actTitle({ ...s, sid: s.id }), 34)}（${s.count} 次 · ${fmtMoney(s.cost)}）${s.id === d.current ? T(' · 当前') : ''}`, act.sid)).join('');
    $('#act-err').checked = act.err;
  }

  function renderActivity(d) {
    const s = d.summary, body = $('#act-body');
    const rangeName = { today: T('今天'), '7d': T('近 7 天'), '30d': T('近 30 天'), cycle: T('本账单周期'), all: T('全部') }[act.range];
    if (!s.count && !s.errors) {
      // 范围和“还没有记录”之间用冒号隔开（以前直接拼在一起，德语、法语读出来是“HeuteNoch keine…”）
      const scope = rangeName + (act.model || act.who || act.sid ? T('、按这些条件') : '');
      body.innerHTML = `<div class="u-card"><div class="u-empty">${L`${scope}：还没有请求记录。${act.range === 'today' ? T('换成“近 7 天”看看。') : ''}`}</div></div>`;
      return;
    }
    const p = s.parts, tot = Object.values(p).reduce((a, v) => a + v, 0) || 1;
    const partRows = [
      [T('缓存读（重读之前的内容，约 5% 价）'), p.cr, 'cache_read'], [T('缓存写 · 保留 1 小时（2 倍价）'), p.w1h, 'cache_write'], [T('缓存写 · 保留 5 分钟（1.25 倍价）'), p.w5m, 'cache_write'],
      [T('新输入（没进缓存的）'), p.in, ''], [L`输出（其中思考 ${fmtTok(s.think)} token）`, p.out, ''], [L`联网搜索 ${s.search} 次`, p.search, ''],
    ].filter((x) => x[1] > 0);
    body.innerHTML = L`
      <div class="tiles">
        <div class="tile"><div class="t-label">请求次数</div><div class="t-num">${s.count}</div>
          <div class="t-sub">主对话 ${s.main} · 帮手 ${s.agent}${s.compacts ? L` · 压缩 ${s.compacts}` : ''}${s.errors ? L` · <span class="key-bad">出错重试 ${s.errors}</span>` : ''}</div></div>
        <div class="tile"><div class="t-label">花费（按官方价格估算）</div><div class="t-num">${fmtMoney(s.cost + (s.unitemized || 0))}</div>
          <div class="t-sub">${s.unitemized ? L`逐条列出的 ${fmtMoney(s.cost)} + <span data-tip="压缩总结这类请求 Claude 程序不写进对话记录，没法逐条列出。这部分是按它自己记的每个对话累计花费，减去逐条列出的推算出来的（约数）">没逐条记录的约 ${fmtMoney(s.unitemized)}</span> · ` : ''}缓存帮你省了约 ${fmtMoney(s.saved)}${s.count ? L` · 平均每次 ${fmtMoney(s.cost / s.count)}` : ''}</div></div>
        <div class="tile"><div class="t-label">缓存命中率${helpIcon('cache')}</div><div class="t-num">${pctTxt(s.hit)}</div>
          <div class="t-sub">平均上下文 ${fmtTok(s.ctx_avg)} · 最大 ${fmtTok(s.ctx_max)} token</div></div>
        <div class="tile"><div class="t-label">用时（一半请求在这之内）</div><div class="t-num">${secs(s.lat_p50)}</div>
          <div class="t-sub">90% 在 ${secs(s.lat_p90)} 内 · 平均 ${s.tps === null ? '—' : Math.round(s.tps)} token/秒</div></div>
      </div>
      ${d.series && d.series.length > 1 ? L`<div class="u-card viz"><h2>这个对话每次请求花多少</h2>
        <p class="u-sub">从左到右按时间排。柱子慢慢变高 = 对话变长，每次都要重读更多内容（缓存打折也是按长度收）；突然很高的一根 = 缓存过期或换了模型 / 思考强度，整段内容按 2 倍价重新写了一遍。</p>
        <div class="legend">${[...new Set(d.series.map((x) => baseModel(x.model)))].sort((a, b) => (modelSlot(a) || 9) - (modelSlot(b) || 9)).map((m) => `<span><i style="background:${modelColor(m)}"></i>${esc(modelName(m))}</span>`).join('')}</div>
        <div class="chart" id="act-chart"></div></div>` : ''}
      <div class="two-col">
        <div class="u-card"><h2>钱花在哪</h2><p class="u-sub">${rangeName}所选请求的花费构成</p>
          <table class="u-table parts-table"><tbody>${partRows.map(([k, v, tip]) => `<tr><td>${esc(k)}${tip ? helpIcon(tip) : ''}</td><td><b>${fmtMoney(v)}</b></td><td>${Math.round((v / tot) * 100)}%<span class="share"><i style="width:${(v / tot) * 100}%"></i></span></td></tr>`).join('')}</tbody></table></div>
        <div class="u-card viz"><h2>按模型</h2><p class="u-sub">命中率越高越省；上下文越大每次越贵</p>
          <div class="table-scroll"><table class="u-table"><thead><tr><th>模型</th><th>次数</th><th>花费</th><th>命中</th><th>平均上下文</th><th>平均用时</th></tr></thead><tbody>
          ${s.by_model.map((m) => `<tr><td><span class="sw" style="background:${modelColor(m.model)}"></span>${esc(modelName(m.model))}</td><td>${m.count}</td><td><b>${fmtMoney(m.cost)}</b></td><td>${pctTxt(m.hit)}</td><td>${fmtTok(m.ctx_avg)}</td><td>${secs(m.lat_avg)}</td></tr>`).join('') || '<tr><td colspan="6">—</td></tr>'}</tbody></table></div></div>
      </div>
      <div class="u-card viz"><h2>每次请求</h2><p class="u-sub">共 ${d.total} 条，新的在前。点一行看详情。“上下文”是这次发给模型的全部内容（新输入 + 缓存读 + 缓存写）。</p>
        <div class="table-scroll"><table class="u-table act-table"><thead><tr><th>时间</th><th style="text-align:left">对话</th><th>谁</th><th>模型</th><th>上下文</th><th>输出</th><th>命中</th><th>用时</th><th>花费</th></tr></thead>
          <tbody id="act-tbody">${act.rows.map((r, k) => actRow(r, k)).join('')}</tbody></table></div>
        <div class="act-more" id="act-more"></div></div>
      <div class="u-note">数据来自 Claude 程序自己保存的对话记录，按官方价格估算，只读不改。目标验收、自动起标题、优化提示词这些直接调用不经过对话记录，不在这里（在“用量”里）。实际扣费以 Console 余额为准。</div>`;
    $('#act-tbody').onclick = (e) => {
      const tr = e.target.closest('tr[data-k]');
      if (tr) openActDrawer(Number(tr.dataset.k));
    };
    // 键盘：Tab 到一行，按回车 / 空格看详情（以前只能用鼠标点）
    $('#act-tbody').onkeydown = (e) => {
      const tr = e.target.closest && e.target.closest('tr[data-k]');
      if (tr && e.target === tr && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openActDrawer(Number(tr.dataset.k)); }
    };
    actMoreBtn();
    if (d.series && d.series.length > 1) drawActChart($('#act-chart'), d.series);
  }

  const COMPACT_CN = { auto: T('自动压缩（到了上下文上限）'), manual: T('手动或闲置压缩') };
  function actRow(r, k) {
    const title = esc(actTitle(r));
    if (r.kind === 'compact') {
      return L`<tr class="cmp" data-k="${k}" tabindex="0"><td>${actTime(r.t)}</td><td class="title-cell" title="${title}">${title}</td><td>${whoName(r.who)}</td>
        <td class="err-msg" colspan="6">${icon('compress')} ${esc(COMPACT_CN[r.trigger] || T('压缩'))}：${r.pre ? fmtTok(r.pre) : '?'} → ${r.post ? fmtTok(r.post) : '?'} token${r.ms ? ` · ${secs(r.ms / 1000)}` : ''} · 花费没逐条记录</td></tr>`;
    }
    if (r.kind === 'error') {
      return `<tr class="err" data-k="${k}" tabindex="0"><td>${actTime(r.t)}</td><td class="title-cell" title="${title}">${title}</td><td>${whoName(r.who)}</td>
        <td class="err-msg" colspan="6">${icon('alert')} ${esc(short(r.msg, 90))}${r.retry ? L`（第 ${esc(r.retry)}${r.max_retries ? '/' + esc(r.max_retries) : ''} 次自动重试）` : ''}</td></tr>`;
    }
    return `<tr data-k="${k}" tabindex="0"><td>${actTime(r.t)}</td><td class="title-cell" title="${title}">${title}</td><td>${whoName(r.who)}</td>
      <td><span class="sw" style="background:${modelColor(r.model)}"></span>${esc(modelName(r.model))}</td>
      <td>${fmtTok(r.ctx)}</td><td>${fmtTok(r.out)}</td><td>${pctTxt(r.ctx ? r.cr / r.ctx : null)}</td><td>${secs(r.latency)}</td><td><b>${fmtMoney(r.cost)}</b></td></tr>`;
  }
  function actMoreBtn() {
    const el = $('#act-more');
    if (!el) return;
    const left = act.total - act.rows.length;
    el.innerHTML = left > 0 ? L`<button class="btn small">再显示 ${Math.min(60, left)} 条（还有 ${left} 条）</button>` : '';
    const b = $('button', el);
    if (b) b.onclick = () => { b.disabled = true; loadActivity(false); };
  }

  function openActDrawer(k) {
    const r = act.rows[k];
    if (!r) return;
    act.sel = k;
    document.querySelectorAll('.act-table tr').forEach((x) => x.classList.toggle('on', x.dataset.k === String(k)));
    const inList = activeSessions.some((s) => s.id === r.sid);
    const convo = `<span>${esc(actTitle(r))}${inList && r.sid !== meta.session_id ? T(' <button class="link" data-a="open-s">打开这个对话</button>') : r.sid === meta.session_id ? T('（当前对话）') : ''}
      ${act.sid !== r.sid ? T(' <button class="link" data-a="only-s">只看这个对话</button>') : ''}</span>`;
    let html;
    if (r.kind === 'compact') {
      $('#act-d-title').textContent = T('压缩记录');
      html = L`<div class="kv"><span>时间</span><span>${actTime(r.t, true)}</span><span>对话</span>${convo}<span>谁</span><span>${whoName(r.who)}</span>
        <span>类型</span><span>${esc(COMPACT_CN[r.trigger] || r.trigger || T('压缩'))}</span>
        <span>大小</span><span>${r.pre ? fmtTok(r.pre) : '?'} → ${r.post ? fmtTok(r.post) : '?'} token</span>
        <span>用时</span><span>${r.ms ? secs(r.ms / 1000) : '—'}</span></div>
        <p class="d-note">压缩时 Claude 程序把前面的内容交给模型总结成要点，之后每次请求只带上总结。
        这次总结的请求 Claude 程序不写进对话记录，所以没法逐条列出花费；“请求明细”顶上的“没逐条记录”就是按它自己记的累计花费推算出来的。</p>
        <p class="d-note">缓存还热着时压缩最便宜（重读按约 5% 价）。如果压缩前刚重新连接过、或者刚自动清理过旧的工具结果，缓存可能接不上，要按全价重读一遍。</p>`;
    } else if (r.kind === 'error') {
      $('#act-d-title').textContent = T('出错记录');
      html = L`<div class="kv"><span>时间</span><span>${actTime(r.t, true)}</span><span>对话</span>${convo}<span>谁</span><span>${whoName(r.who)}</span>
        <span>错误</span><span>${esc(r.msg)}</span>${r.status ? L`<span>状态码</span><span>${esc(r.status)}</span>` : ''}
        <span>${TX('@kv.retry', '重试')}</span><span>${r.retry ? L`第 ${esc(r.retry)} 次${r.max_retries ? L`（最多 ${esc(r.max_retries)} 次）` : ''}，${r.retry_ms ? L`等 ${(r.retry_ms / 1000).toFixed(1)} 秒后` : ''}自动重试` : '—'}</span></div>
        <p class="d-note">Claude 程序遇到网络断开、服务繁忙这类问题会自己重试。重试成功就不影响结果，也不收钱；连续失败才会在对话里报错。</p>`;
    } else {
      $('#act-d-title').textContent = T('请求详情');
      const pr = r.price || [0, 0, 0], P = r.parts || {};
      const w1h = r.w1h ?? null, w5m = r.w5m ?? null;
      const unit = (v) => (v ? `$${+v.toFixed(3)}` : '—');
      const line = (name, tok, price, cost, note = '') => `<tr><td>${name}${note ? `<div class="d-note" style="margin:0">${note}</div>` : ''}</td><td>${tok}</td><td>${price}</td><td><b>${fmtMoney(cost)}</b></td></tr>`;
      const changed = r.requested && r.requested !== r.model;
      html = L`<div class="kv">
          <span>时间</span><span>${actTime(r.t, true)}</span>
          <span>对话</span>${convo}
          <span>谁</span><span>${whoName(r.who)}${r.who !== 'main' && r.who !== 'agent' ? `（${esc(r.who)}）` : ''}</span>
          <span>模型</span><span><span class="sw" style="background:${modelColor(r.model)};display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px"></span>${esc(modelName(r.model))}${changed ? L`（要的是 ${esc(modelName(r.requested))}，服务端换成了这个）` : ''}</span>
          <span>思考强度</span><span>${esc(EFFORT_CN[r.effort] || r.effort || '—')}</span>
          <span>为什么停下</span><span>${esc(STOP_CN[r.stop] || r.stop || '—')}</span>
          <span>服务档位</span><span>${esc([r.tier, r.speed && r.speed !== 'standard' ? r.speed : '', r.geo].filter(Boolean).join(' · ') || '—')}</span>
        </div>
        <div class="d-sec">用时</div>
        <div class="kv">
          <span>总用时</span><span>${secs(r.latency)}（从发出请求到回答写完）</span>
          <span>速度</span><span>${r.tps === null ? '—' : L`约 ${Math.round(r.tps)} token/秒（输出 ÷ 总用时，含等待）`}</span>
        </div>
        <div class="d-sec">token 和花费</div>
        <table class="u-table viz"><thead><tr><th>类型</th><th>token</th><th>单价 /百万</th><th>花费</th></tr></thead><tbody>
          ${line(T('缓存读'), fmtTok(r.cr), unit(pr[2]), P.cr || 0, T('之前发过、直接从缓存读的'))}
          ${w1h !== null || w5m !== null
            ? (w1h ? line(T('缓存写 · 1 小时'), fmtTok(w1h), unit(pr[0] * 2), P.w1h || 0, T('新内容写进缓存，保留 1 小时')) : '') + (w5m ? line(T('缓存写 · 5 分钟'), fmtTok(w5m), unit(pr[0] * 1.25), P.w5m || 0, T('帮手的缓存只保留 5 分钟')) : '')
            : (r.cw ? line(T('缓存写'), fmtTok(r.cw), '—', (P.w1h || 0) + (P.w5m || 0)) : '')}
          ${line(T('新输入'), fmtTok(r.in), unit(pr[0]), P.in || 0)}
          ${line(T('输出'), fmtTok(r.out), unit(pr[1]), P.out || 0, r.think ? L`其中思考 ${fmtTok(r.think)} token` : '')}
          ${r.search ? line(T('联网搜索'), L`${r.search} 次`, T('$10 / 千次'), P.search || 0) : ''}
          <tr><td><b>合计</b></td><td>${fmtTok(r.ctx + r.out)}</td><td></td><td><b>${fmtMoney(r.cost)}</b></td></tr>
        </tbody></table>
        <p class="d-note">上下文 ${fmtTok(r.ctx)} token，其中 ${pctTxt(r.ctx ? r.cr / r.ctx : null)} 从缓存读，帮你省了约 ${fmtMoney(r.saved)}。${r.fetch ? L`这次还读了 ${r.fetch} 个网页（只按 token 收费）。` : ''}${!r.parts ? T('这个模型不在价格表里，花费没法估算。') : ''}</p>
        <div class="d-sec">编号（找客服时用）</div>
        <div class="d-ids">消息 ${esc(r.id)}<button class="link" data-copy="${esc(r.id)}">复制</button>${r.rid ? L`<br>请求 ${esc(r.rid)}<button class="link" data-copy="${esc(r.rid)}">复制</button>` : ''}</div>`;
    }
    const b = $('#act-d-body');
    b.innerHTML = html;
    b.querySelectorAll('[data-copy]').forEach((x) => { x.onclick = () => copyText(x.dataset.copy); });
    const os = $('[data-a=open-s]', b);
    if (os) os.onclick = () => {
      if (meta.busy) return toast(T('Agent 正在干活，等它做完或先点停止'), 'error');
      showView(null);
      send({ type: 'open', id: r.sid });
    };
    const only = $('[data-a=only-s]', b);
    if (only) only.onclick = () => { act.sid = r.sid; loadActivity(true); };
    $('#act-drawer').hidden = false;
  }

  // 一个对话里每次请求的花费：柱子按模型上色（和用量页一致），悬停看构成
  function drawActChart(el, series) {
    const W = 960, H = 220, PAD_L = 56, PAD_R = 8, PAD_T = 10, PAD_B = 26;
    const max = niceMax(Math.max(...series.map((x) => x.cost)));
    const slot = (W - PAD_L - PAD_R) / series.length;
    const bw = Math.max(1.5, Math.min(18, slot - 2));
    const y = (v) => PAD_T + (H - PAD_T - PAD_B) * (1 - v / max);
    let svg = L`<svg viewBox="0 0 ${W} ${H}" role="group" aria-label="这个对话每次请求的花费（左右方向键换一次，回车看详情）">`;
    for (let i = 0; i <= 4; i++) {
      const v = (max / 4) * i, yy = y(v);
      svg += `<line class="gridline" x1="${PAD_L}" x2="${W - PAD_R}" y1="${yy}" y2="${yy}"/><text class="axis" x="${PAD_L - 8}" y="${yy + 4}" text-anchor="end">${v === 0 ? '$0' : axisMoney(v)}</text>`;
    }
    const every = Math.max(1, Math.ceil(series.length / 8));
    series.forEach((d, i) => {
      const x = PAD_L + slot * i + (slot - bw) / 2;
      const hgt = Math.max(1, y(0) - y(d.cost));
      const r = Math.min(4, bw / 2, hgt);
      const yTop = y(0) - hgt;
      svg += r >= 1
        ? `<path d="M${x},${yTop + hgt} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + bw - r} Q${x + bw},${yTop} ${x + bw},${yTop + r} V${yTop + hgt} Z" fill="${modelColor(d.model)}"/>`
        : `<rect x="${x}" y="${yTop}" width="${bw}" height="${hgt}" fill="${modelColor(d.model)}"/>`;
      if (i % every === 0 || i === series.length - 1) svg += L`<text class="axis" x="${x + bw / 2}" y="${H - 8}" text-anchor="middle">第 ${i + 1} 次</text>`;
      svg += L`<rect class="hit" data-i="${i}" x="${PAD_L + slot * i}" y="${PAD_T}" width="${slot}" height="${H - PAD_T - PAD_B}" aria-label="第 ${i + 1} 次：${esc(fmtMoney(d.cost))}"/>`;
    });
    el.innerHTML = svg + '</svg><div class="chart-tip" hidden></div>';
    chartKeys(el);
    const tip = $('.chart-tip', el);
    el.querySelectorAll('.hit').forEach((hit) => {
      hit.addEventListener('mouseenter', () => {
        const d = series[hit.dataset.i], P = d.parts || {};
        const row = (k, v) => `<div class="tr"><span>${k}</span><span>${v}</span></div>`;
        // 只把文字交给翻译（色块、表格行不放进翻译条目）
        tip.innerHTML = `<b><i style="display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:6px;background:${modelColor(d.model)}"></i>${L`第 ${Number(hit.dataset.i) + 1} 次`} · ${esc(modelName(d.model))} · ${whoName(d.who)}</b>
          ${row(T('时间'), actTime(d.t, false))}${row(T('上下文'), fmtTok(d.ctx) + ' token')}
          ${row(T('缓存读'), fmtMoney(P.cr))}${row(T('缓存写'), fmtMoney((P.w1h || 0) + (P.w5m || 0)))}${row(T('新输入'), fmtMoney(P.in))}${row(T('输出'), fmtMoney(P.out))}
          <div class="tr" style="margin-top:4px;font-weight:600"><span>${T('合计')}</span><span>${fmtMoney(d.cost)}</span></div>`;
        tip.hidden = false;
        const box = el.getBoundingClientRect(), hb = hit.getBoundingClientRect();
        const z = zoomLevel();
        let left = (hb.left - box.left + hb.width / 2) / z + 10;
        if (left + 200 > box.width / z) left = (hb.left - box.left) / z - 200;
        tip.style.left = Math.max(0, left) + 'px';
        tip.style.top = '6px';
      });
      hit.addEventListener('mouseleave', () => { tip.hidden = true; });
      hit.addEventListener('click', () => {
        // 点柱子 = 打开这次请求的详情（表格里按时间倒序，要找到同一条）
        const d = series[hit.dataset.i];
        const k = act.rows.findIndex((r) => r.kind === 'req' && r.t === d.t && r.model === d.model);
        if (k >= 0) openActDrawer(k);
      });
    });
  }


  // ------------------------------------------------------------------ 排队、快捷指令、优化提示词、更多操作
  function renderQueue() {
    const items = meta.queue_items || [];
    let n = 0;
    $('#queue').innerHTML = (meta.steering || []).map((t) => L`<span class="qchip steer"><b>插话</b><span>${esc(t)}</span><em>已交给它，马上读到</em></span>`).join('')
      + items.map((q, i) => {
        const x = L`<button data-act="drop" data-i="${i}" data-tip="取消这条排队的消息" aria-label="取消这条排队的消息">${icon('x')}</button>`;
        if (q.steer) return L`<span class="qchip steer"><b>插话</b><span title="${esc(q.label)}">${esc(q.label)}</span><em>等它做完手上这一步就告诉它</em>${x}</span>`;
        n += 1;
        return L`<span class="qchip"><b>排队 ${n}</b><span title="${esc(q.label)}">${esc(q.label)}</span>`
          + (meta.busy && !q.goal ? L`<button class="qact" data-act="steer" data-i="${i}" data-tip="不等整件事做完：它做完手上这一步就读到这句话。想改方向、补一句要求时用">现在就说</button>` : '')
          + (q.text ? L`<button class="qact" data-act="edit" data-i="${i}" data-tip="放回输入框里改">改</button>` : '') + x + '</span>';
      }).join('');
    placeToasts();
    input.placeholder = meta.busy ? T('Agent 正在干活…按 Enter 排队，做完自动发送；按 Ctrl + Enter 插话，它做完手上这一步就读到') : T('给 Claude 发消息（Enter 发送，Shift + Enter 换行，输入 / 用快捷指令，可以直接拖文件进来）');
  }
  // 带上显示的文字：排在前面的那条刚好被发出去时，后台按内容找，不会弄错
  $('#queue').onclick = (e) => {
    const b = e.target.closest('button'); if (!b) return;
    const q = (meta.queue_items || [])[Number(b.dataset.i)]; if (!q) return;
    const at = { idx: Number(b.dataset.i), text: q.label };
    if (b.dataset.act === 'steer') return send({ type: 'steer_queued', ...at });
    if (b.dataset.act === 'edit' && input.value.trim()) return toast(T('输入框里还有字，先发出去或清空再改这条'), 'error');
    if (!send({ type: 'unqueue', ...at })) return;
    if (b.dataset.act === 'edit') { setInput(q.text); input.focus(); }
  };

  // 你开始打字时，提前把 Agent 程序启动好（不花钱），第一句回得更快
  let warmed = false;
  function warmUp() {
    if (warmed || meta.busy || meta.has_key === false || !(ws && ws.readyState === 1)) return;
    warmed = true;
    ws.send(JSON.stringify({ type: 'warm' }));
  }
  input.addEventListener('focus', warmUp);

  // 输入 / 弹出快捷指令
  let shortcuts = null;
  let slashSel = 0;
  async function loadShortcuts() {
    try { shortcuts = (await api('/api/shortcuts')).items; } catch { shortcuts = []; }
    return shortcuts;
  }
  // 斜杠命令（和 Claude Code 一样）：在输入框打 / 选择，或者直接输入 /goal 目标
  const COMMANDS = [
    { cmd: '/goal', args: T('目标'), desc: T('给一个目标，Agent 会一直干到验收通过（最多继续 10 次）。正在干活时也能发：排队，做完一个在新对话里接着下一个。/goal 停止 可以退出') },
    { cmd: '/plan', args: T('任务'), desc: T('先出方案：Agent 只读文件、想清楚步骤，你批准后才动手。大任务先看方案，方向不对不白花钱') },
    { cmd: '/review', desc: T('核对刚才的成品：派核对员（另一个模型）对照原始代码和资料逐条核对，错的改正、拿不准的标成存疑；/review 深度 高思考档逐条细查（约 $0.7–1.3，抓到的错多一倍）') },
    { cmd: '/audit', args: T('要审什么'), desc: T('分头审代码（也可以打 /审代码）：先分成几个角度，同时派几个审查员各审一块、写小脚本实测，再派一个专门推翻“查过没问题”的说法，最后合并成一份报告。比一个人从头审到尾找得全，也贵几倍。和 /goal 一样会一直做到验收通过、能排队') },
    { cmd: '/new', desc: T('开始新对话（Ctrl+N）') },
    { cmd: '/compact', desc: T('压缩上下文：把前面的内容总结成要点，后面每一轮更便宜') },
    { cmd: '/handoff', desc: T('把进度写进 PROGRESS.md，再开新对话接着干') },
    { cmd: '/model', args: 'opus / sonnet / haiku', desc: T('换模型') },
    { cmd: '/effort', args: LANG.startsWith('zh') ? '低 / 中 / 高 / 很高 / 最高' : 'low / medium / high / xhigh / max', desc: T('换思考强度（从下一句开始）') },
    { cmd: '/retry', desc: T('重新生成最近一轮') },
    { cmd: '/undo', desc: T('撤销最近一轮的文件改动') },
    { cmd: '/stop', desc: T('停止当前任务（同输入框右边的停止按钮）') },
    { cmd: '/export', desc: T('把这个对话导出为 Markdown，存到 output') },
    { cmd: '/cost', desc: T('打开用量面板') },
    { cmd: '/files', desc: T('打开文件面板') },
    { cmd: '/settings', desc: T('打开设置') },
    { cmd: '/shortcuts', desc: T('管理快捷指令') },
    { cmd: '/help', desc: T('查看全部命令') },
  ];
  const MODEL_WORDS = { fable: 'claude-fable-5-2', opus: 'claude-opus-5-6', sonnet: 'claude-sonnet-5-6', haiku: 'claude-haiku-5-5', 最强: 'claude-fable-5-2', 最聪明: 'claude-opus-5-6', 均衡: 'claude-sonnet-5-6', 最省: 'claude-haiku-5-5' };
  const EFFORT_WORDS = { low: 'low', medium: 'medium', high: 'high', xhigh: 'xhigh', max: 'max', 低: 'low', 中: 'medium', 高: 'high', 很高: 'xhigh', 最高: 'max' };

  // files：输入框上带着的附件。/goal、/audit、/plan 把它们写在要做的事后面，返回 'files' 表示用上了
  function runCommand(text, files = []) {
    const m = text.match(/^(\/\S+)\s*([\s\S]*)$/);
    const ALIASES = { '/审代码': '/audit' };
    const typed = m ? m[1].toLowerCase() : '';
    let name = ALIASES[typed] || typed, arg = m ? m[2].trim() : '';
    if (!COMMANDS.some((x) => x.cmd === name)) {
      // “/goalRead the file…”：命令后面忘了空格（2026-12-28 实际遇到，整段当成普通的话发出去，没有验收也没有预算）
      const glued = ['/goal', '/audit', '/plan', '/review'].find((c) => typed.startsWith(c));
      if (glued) { name = glued; arg = text.slice(glued.length).trim(); }
    }
    const task = [arg, files.length ? '📎 ' + files.join('、') : ''].filter(Boolean).join('\n\n');
    const sent = files.length ? 'files' : true;
    const c = COMMANDS.find((x) => x.cmd === name);
    if (!c) { toast(L`不认识 ${name}，输入 / 看看有哪些命令`, 'error'); return false; }
    // 需要后台执行的命令：没连上时保留输入框里的内容，不要假装成功
    const local = ['/cost', '/files', '/settings', '/shortcuts', '/help', '/export'];
    if (!local.includes(name) && !(ws && ws.readyState === 1)) { toast(T('还没连上后台，稍等一两秒再按 Enter'), 'error'); return false; }
    const busyMsg = () => toast(T('Agent 正在干活，等它做完或先停止'), 'error');
    switch (name) {
      case '/goal': {
        if (!task) { toast(T('用法：/goal 你的目标，例如 /goal 把 uploads 里的表格汇总成一份带图表的 Excel 报告'), 'info', 6000); return false; }
        if (['停止', 'stop', 'clear', '取消', '退出'].includes(arg.toLowerCase())) {
          const verifying = meta.goal && meta.goal.status === 'done' && meta.goal.verify === 'running' && meta.busy;
          if (!send({ type: 'goal_stop' })) return false;
          toast(verifying ? T('正在停止核对（目标照样算完成）') : T('已退出目标模式'), 'ok'); return true;
        }
        // 正在干活时也照发：后台把它排进队里，做完当前的事再在新对话里开始
        if (!send({ type: 'goal', text: task, cap: meta.busy ? null : nextCap })) return false;
        takeCap();
        askNotifyPermission(); stick = true; return sent;
      }
      case '/audit': {
        if (!task) { toast(T('用法：/audit 要审什么，例如 /audit 审一下 my-app 文件夹里的登录和付款流程，报告放 output'), 'info', 6000); return false; }
        // 后台把它当成一个目标（验收、预算、排队都一样），只是开头的说明换成“分头审”；退出也用 /goal 停止
        if (!send({ type: 'goal', text: task, audit: true, cap: meta.busy ? null : nextCap })) return false;
        takeCap();
        askNotifyPermission(); stick = true; return sent;
      }
      case '/plan': {
        if (!task) { toast(T('用法：/plan 你要做的事，例如 /plan 把 uploads 里的合同整理成一张对比表'), 'info', 6000); return false; }
        if (meta.busy) { busyMsg(); return false; }
        if (!send({ type: 'plan', text: task })) return false;
        askNotifyPermission(); stick = true; return sent;
      }
      case '/review': {
        // 当普通消息发（正在干活时就排队）：模型在同一个对话里，刚写的报告还在上下文里
        // 交给核对员（另一个模型、全新的上下文）：不顺着原来写报告的思路去“确认”
        // “派几个核对员”由后台按设置里的核对员模型填进 <<派核对员>>（Haiku 便宜：同时派三个，各自核对全部条目）；
        // /review 深度：这一次用深度核对员（高思考档逐条细查）
        const deep = /^(深度|deep)(\s|$)/i.test(arg);
        const extra = deep ? arg.replace(/^(深度|deep)\s*/i, '') : arg;
        const t = '请核对你刚才交出的成品（报告、分析或文档）里的结论：' + (deep ? '<<派深度核对员>>' : '<<派核对员>>')
          + '然后按核对结果修改成品：任何一个核对员说不属实或部分属实的条目，都先自己打开它引的那几行看一眼再决定怎么改'
          + '（核对员也会说错，说法不一致时以你自己看到的为准）：不属实的改正或删掉，部分属实的改准，存疑的注明“存疑”；'
          + '用 Edit 工具一处一处改，不要用 sed 或正则脚本批量替换，改完把改过的地方读回来看一眼；在成品开头加一小段“核对结果”，'
          + '写明属实、部分属实、不属实、存疑各几条，改了哪几条。除了这份成品不要改别的文件。最后用几句话告诉我改了什么。'
          + (extra ? `\n补充要求：${extra}` : '');
        if (!send({ type: 'send', text: t, display: '/review' + (arg ? ' ' + arg : ''), files: [] })) return false;
        stick = true; return true;
      }
      case '/new': newChat(); return true;
      case '/compact': if (meta.busy) { busyMsg(); return false; } return send({ type: 'compact' });
      case '/handoff': if (meta.busy) { busyMsg(); return false; } return send({ type: 'handoff' });
      case '/model': {
        const id = MODEL_WORDS[arg.toLowerCase()];
        if (!id) { $('#model-btn').click(); return true; }
        if (meta.busy) { busyMsg(); return false; }
        switchModel(id); return true;
      }
      case '/effort': {
        const e = EFFORT_WORDS[arg.toLowerCase()];
        if (!e) { $('#effort-btn').click(); return true; }
        if (meta.busy) { busyMsg(); return false; }
        if (e !== meta.effort) switchEffort(e, (EFFORT_INFO.find((x) => x.v === e) || {}).label || e);
        return true;
      }
      case '/retry': if (meta.busy) { busyMsg(); return false; } return send({ type: 'retry' });
      case '/undo': {
        const k = items.map((x, j) => (x && x.kind === 'turn' && x.can_undo ? j : -1)).filter((j) => j >= 0).pop();
        if (k === undefined) { toast(T('这个对话里没有可以撤销的文件改动'), 'error'); return true; }
        confirmBox(T('撤销最近一轮的文件改动？'), T('Agent 最近一轮在 workspace 里新建、修改、删除的文件都会恢复原样。对话内容不受影响。'), T('撤销'))
          .then((y) => { if (y) send({ type: 'undo', idx: k }); });
        return true;
      }
      case '/stop': return send({ type: 'stop' });
      case '/export': exportChat(); return true;
      case '/cost': showUsage(true); return true;
      case '/files': openFiles(); return true;
      case '/settings': openSettings(); return true;
      case '/shortcuts': openShortcutEditor(); return true;
      case '/help': showHelp(); return true;
    }
    return false;
  }
  function showHelp() {
    modal(L`<div class="modal-head"><h2>斜杠命令</h2><button class="icon-btn" data-close title="关闭" aria-label="关闭">${icon('x')}</button></div>
      <div class="modal-body"><p class="u-sub">在输入框里打 <b>/</b> 就能选，也可以直接输入。快捷指令（总结、翻译……）也在同一个菜单里。</p>
      <table class="u-table"><tbody>${COMMANDS.map((c) => `<tr><td><code>${esc(c.cmd)}${c.args ? ' ' + esc(c.args) : ''}</code></td><td style="text-align:left;white-space:normal">${esc(c.desc)}</td></tr>`).join('')}</tbody></table></div>
      <div class="modal-foot"><button class="btn" data-close>关闭</button></div>`, 'wide');
  }

  function slashMatches() {
    const raw = input.value.slice(1);
    const q = raw.trim().toLowerCase();
    const cmds = COMMANDS.filter((c) => !q || c.cmd.slice(1).startsWith(q) || c.desc.includes(q)).map((c) => ({ type: 'cmd', ...c }));
    const scs = (shortcuts || []).filter((s) => !q || s.name.toLowerCase().includes(q) || s.text.toLowerCase().includes(q)).map((s) => ({ type: 'sc', ...s }));
    return cmds.concat(scs);
  }
  async function updateSlash() {
    const box = $('#slash');
    const v = input.value;
    if (!v.startsWith('/') || v.includes('\n') || /^\/\S+\s/.test(v) || v.length > 30) { box.hidden = true; return; }
    if (!shortcuts) await loadShortcuts();
    if (!input.value.startsWith('/') || /^\/\S+\s/.test(input.value)) { box.hidden = true; return; }
    const list = slashMatches();
    slashSel = Math.min(slashSel, Math.max(0, list.length - 1));
    let html = '';
    let lastType = '';
    list.forEach((s, i) => {
      if (s.type !== lastType) { html += `<div class="slash-head">${s.type === 'cmd' ? T('命令') : T('快捷指令')}</div>`; lastType = s.type; }
      html += s.type === 'cmd'
        ? `<button class="menu-item ${i === slashSel ? 'sel' : ''}" data-i="${i}"><span class="mi-main"><b>${esc(s.cmd)}${s.args ? ` <em class="slash-args">${esc(s.args)}</em>` : ''}</b><span>${esc(s.desc)}</span></span></button>`
        : `<button class="menu-item ${i === slashSel ? 'sel' : ''}" data-i="${i}"><span class="mi-main"><b>${esc(s.name)}</b><span>${esc(s.text.replace(/\n/g, ' '))}</span></span></button>`;
    });
    html += L`<button class="menu-item" data-manage="1"><span class="mi-main"><b>管理快捷指令…</b><span>添加、修改、删除你自己的常用指令</span></span></button>`;
    box.innerHTML = html;
    box.querySelectorAll('.menu-item').forEach((b) => b.onmousedown = (e) => {
      e.preventDefault();
      if (b.dataset.manage) { box.hidden = true; input.value = ''; autosize(); openShortcutEditor(); return; }
      pickSlash(list[Number(b.dataset.i)]);
    });
    const sel = box.querySelector('.menu-item.sel');
    if (sel) sel.scrollIntoView({ block: 'nearest' });
    box.hidden = false;
    // 输入框上方有多高就放多高：窗口矮、字体放大时，以前最上面几条伸到窗口外面
    box.style.maxHeight = Math.max(96, Math.min(320, (box.parentElement.getBoundingClientRect().top - 16) / zoomLevel())) + 'px';
  }
  function pickSlash(s) {
    if (!s) return;
    $('#slash').hidden = true;
    if (s.type === 'cmd') {
      if (s.args) { input.value = s.cmd + ' '; autosize(); input.focus(); return; }
      input.value = '';
      autosize();
      runCommand(s.cmd);
      return;
    }
    setInput(s.text);
    autosize();
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }

  // 计划清单：Agent 用任务清单工具列出的步骤，做到哪一步一目了然
  function renderPlan() {
    const plan = meta.plan || [];
    const box = $('#plan');
    if (!plan.length) { box.hidden = true; return; }
    const done = plan.filter((p) => p.status === 'completed').length;
    const now = plan.find((p) => p.status === 'in_progress');
    const all = done === plan.length;
    const spin = meta.busy ? '<span class="spin"></span>' : icon('layout');      // 停下以后别再转圈，看着像还在干
    box.querySelector('summary').innerHTML = L`${all ? icon('check', 'ok') : now ? spin : icon('layout')}<b>计划 ${done}/${plan.length}</b>`
      + `<span class="plan-now">${all ? T('全部完成') : now ? (meta.busy ? T('正在：') + esc(now.active || now.subject) : esc(now.subject)) : ''}</span>`
      + `<span class="meter"><i style="width:${Math.max(4, (done / plan.length) * 100)}%"></i></span>${icon('down', 'chev')}`;
    box.querySelector('.plan-items').innerHTML = plan.map((p) => `<div class="plan-item ${esc(p.status)}">`
      + `${p.status === 'completed' ? icon('check') : p.status === 'in_progress' && meta.busy ? '<span class="spin"></span>' : icon('dot')}<span>${esc(p.subject)}</span></div>`).join('');
    if (!box.dataset.init) { box.dataset.init = '1'; box.open = store.get('planOpen', false); box.addEventListener('toggle', () => store.set('planOpen', box.open)); }
    box.hidden = false;
  }

  // 顶部的目标进度条
  let goalHiddenKey = '';
  function renderGoal() {
    const g = meta.goal;
    const bar = $('#goal-bar');
    renderResume();
    if (g && g.status === 'paused') { bar.hidden = true; return; }      // 上面那条“先暂停”已经说清楚了
    if (meta.planning && !(g && (g.status === 'active' || g.status === 'waiting'))) {
      bar.className = 'goal-bar';
      bar.innerHTML = L`${icon('layout')}<b>方案模式</b><span class="goal-text">Agent 只读文件、不做任何修改；方案写好后会请你批准</span>`
        + T('<button class="btn small" data-a="exit">退出方案模式</button>');
      $('[data-a=exit]', bar).onclick = () => { if (!send({ type: 'plan_exit' })) return; toast(T('已退出方案模式'), 'ok'); };
      bar.hidden = false;
      return;
    }
    const key = g ? g.text + '|' + g.status + '|' + (g.verify || '') : '';
    if (!g || goalHiddenKey === key) { bar.hidden = true; return; }
    const VERIFY = { done: T('已核对'), skipped: T('不需要核对'), unfinished: T('核对没做完'), no_money: T('钱不够没核对') };
    const verifying = g.status === 'done' && g.verify === 'running' && meta.busy;
    const st = verifying ? ['<span class="spin"></span>', T('已达成，正在核对')]
      : { active: ['<span class="spin"></span>', T('进行中')], waiting: [icon('help'), T('等你回答')], done: [icon('check', 'ok'), T('已达成') + (VERIFY[g.verify] ? PUNCT.comma + VERIFY[g.verify] : '')], stopped: [icon('alert'), T('已停止')], budget: [icon('alert'), T('花到上限了')], stalled: [icon('alert'), T('卡住了')] }[g.status] || ['', g.status];
    const live = g.status === 'active' || g.status === 'waiting';
    bar.className = 'goal-bar ' + g.status;
    const shown = g.shown || g.text;     // /audit 的目标原文开头有内部用的“分头审代码：”，显示你打的那句
    bar.innerHTML = L`${st[0]}<b>目标</b><span class="goal-text" title="${esc(shown)}">${esc(shown)}</span>
      <span class="goal-meta">${st[1]}${live ? L` · 已继续 ${g.rounds}/${g.max} 次` : ''} · 已花 ${fmtMoney((g.spent || 0) + ((live || verifying) && meta.busy ? meta.live_cost || 0 : 0))} / ${fmtMoney(g.budget)}${g.reason && !live ? ' · ' + esc(short(g.reason, 50)) : ''}</span>
      ${live ? T('<button class="btn small" data-a="stop">停止目标</button>')
        : verifying ? T('<button class="btn small" data-a="stop" data-tip="只停核对：目标照样算完成，排着的照常做">停止核对</button>')
        : g.status === 'done' ? L`<button class="icon-btn" data-a="hide" title="收起" aria-label="收起">${icon('x')}</button>`
        : L`<button class="btn small primary" data-a="resume" data-tip="再给一份预算和 10 次机会，接着完成这个目标">继续目标</button><button class="icon-btn" data-a="hide" title="收起" aria-label="收起">${icon('x')}</button>`}`;
    if (g.reason && !live) $('.goal-meta', bar).title = g.reason;      // 条上只放得下 50 个字：鼠标停上去看全
    bar.querySelectorAll('[data-a]').forEach((b) => b.onclick = () => {
      const a = b.dataset.a;
      // 没连上时 send() 已经提示“还没连上后台”：别再弹“已停止”，后台其实还在跑、还在花钱
      if (a === 'stop') { if (send({ type: 'goal_stop' })) toast(verifying ? T('正在停止核对') : T('已停止目标，正在中断这一步（文件可能改到一半，留意一下）'), 'ok'); }
      else if (a === 'resume') { if (meta.busy) return toast(T('等它做完再继续目标'), 'error'); send({ type: 'goal_resume' }); }
      else { goalHiddenKey = key; bar.hidden = true; }
    });
    bar.hidden = false;
  }
  // 没做完的事（电脑死机、断网）：问你要不要接着做；断网的写明多久以后自动接着做
  function renderResume() {
    const p = meta.resume, bar = $('#resume-bar');
    if (!p || meta.busy) { bar.hidden = true; return; }
    const auto = p.kind === 'auto', secs = Math.max(0, Math.ceil((p.next - Date.now()) / 1000));
    const facts = [auto && p.limit ? L`${p.why}，${fmtTime(p.next)} 自动接着做` : auto ? (secs ? L`${p.why}，${clock(secs)} 后自动接着做` : L`${p.why}，正在看能不能连上…`)
      : p.kind === 'crash' ? L`${fmtTime(p.last)} 断开（电脑死机、断电或程序被关掉）` : p.why || T('还没接着做')];
    if (p.spent) facts.push(L`已花 ${fmtMoney(p.spent)}`);
    if (p.queued > 0) facts.push(L`还排着 ${p.queued} 件`);
    bar.innerHTML = L`${icon(auto ? 'clock' : 'alert')}<b>${auto ? T('先暂停') : T('上次没做完')}</b><span class="goal-text" title="${esc(p.text)}">${esc(p.text)}</span>
      <span class="goal-meta">${esc(facts.join(' · '))}</span>
      ${auto && p.limit === 'day' ? `<button class="btn small primary" data-cap="1">${T('调高上限')}</button>`
        : (auto && p.limit ? `<a class="btn small" href="https://platform.claude.com/spending/spend-limits" target="_blank" rel="noopener">${T('去调高上限')}</a>` : '')
          + `<button class="btn small primary" data-a="resume_go">${auto ? T('现在就试') : T('接着做')}</button>`}<button class="btn small" data-a="resume_drop">不用了</button>`;
    const cap = bar.querySelector('[data-cap]');
    if (cap) cap.onclick = () => openSettings(false, '#daily-cap');
    bar.querySelectorAll('[data-a]').forEach((b) => b.onclick = () => { if (send({ type: b.dataset.a })) bar.querySelectorAll('button').forEach((x) => { x.disabled = true; }); });
    bar.hidden = false;
  }
  setInterval(() => { if (meta.resume && meta.resume.kind === 'auto' && !meta.busy) renderResume(); }, 1000);
  function handleSlashKey(e) {
    if ($('#slash').hidden) return false;
    const list = slashMatches();
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      slashSel = (slashSel + (e.key === 'ArrowDown' ? 1 : -1) + Math.max(1, list.length)) % Math.max(1, list.length);
      updateSlash();
      return true;
    }
    // 输入法选字时的回车不算（和主输入框一样判断 229）：以前会误选菜单项，输入框被换成“/goal ”
    if ((e.key === 'Enter' || e.key === 'Tab') && !e.isComposing && e.keyCode !== 229 && list.length) { e.preventDefault(); pickSlash(list[slashSel]); return true; }
    if (e.key === 'Escape') { $('#slash').hidden = true; e.preventDefault(); e.stopPropagation(); return true; }
    return false;
  }
  input.addEventListener('input', () => { slashSel = 0; updateSlash(); });
  input.addEventListener('blur', () => setTimeout(() => { $('#slash').hidden = true; }, 150));

  async function openShortcutEditor() {
    const list = (await loadShortcuts()).map((s) => ({ ...s }));
    const m = modal(L`<div class="modal-head"><h2>快捷指令</h2><button class="icon-btn" data-close title="关闭" aria-label="关闭">${icon('x')}</button></div>
      <div class="modal-body"><p class="u-sub">在输入框里打 <b>/</b> 就能选。左边是名字，右边是会填进输入框的内容，填进去之后还可以接着写。</p><div id="sc-list"></div>
      <div class="row" style="margin-top:10px"><button id="sc-add" class="btn small">${icon('plus')}添加一条</button></div></div>
      <div class="modal-foot"><button class="btn" data-close>取消</button><button id="sc-save" class="btn primary">保存</button></div>`, 'wide');
    const box = $('#sc-list', m);
    const draw = () => {
      box.innerHTML = list.map((s, i) => L`<div class="sc-row"><input class="input" data-k="name" data-i="${i}" maxlength="20" value="${esc(s.name)}" placeholder="名字">
        <textarea class="input" data-k="text" data-i="${i}" placeholder="内容">${esc(s.text)}</textarea>
        <button class="icon-btn" data-del="${i}" data-tip="删除这条" aria-label="删除这条">${icon('trash')}</button></div>`).join('') || T('<div class="u-empty">还没有快捷指令</div>');
      box.querySelectorAll('[data-k]').forEach((el) => el.oninput = () => { list[el.dataset.i][el.dataset.k] = el.value; });
      box.querySelectorAll('[data-del]').forEach((b) => b.onclick = () => { list.splice(Number(b.dataset.del), 1); draw(); });
    };
    draw();
    $('#sc-add', m).onclick = () => { list.push({ name: '', text: '' }); draw(); box.querySelector('.sc-row:last-child input').focus(); };
    $('#sc-save', m).onclick = async () => {
      try { shortcuts = (await post('/api/shortcuts', { items: list })).items; m.close(); toast(T('快捷指令已保存'), 'ok'); }
      catch (e) { toast(e.message, 'error'); }
    };
  }

  // ✨ 优化提示词：用最便宜的 Haiku 改写得更清楚，放回输入框给你确认，不会自动发送
  let beforeOptimize = null;
  let restoreTimer = null;
  $('#optimize-btn').innerHTML = L`${icon('spark')}<span class="label">优化</span>`;
  $('#optimize-btn').onclick = async () => {
    const text = input.value.trim();
    if (!text) return toast(T('先在输入框里写点什么，再点优化'), 'error');
    const b = $('#optimize-btn');
    b.disabled = true;
    b.innerHTML = T('<span class="spin"></span>优化中');
    try {
      const r = await post('/api/rewrite', { text });
      if (input.value.trim() !== text) {
        // 等结果的时候你又改了文字、或者已经发出去了：不拿旧文字的改写结果去盖（以前会盖掉新打的字、或冒回空输入框）
        toast(T('等优化结果时输入框里的文字变了，这次的优化结果没有放进去'), 'info', 5000);
        return;
      }
      beforeOptimize = input.value;
      setInput(r.text);
      autosize();
      input.focus();
      const rb = $('#restore-btn');
      rb.innerHTML = L`${icon('undo')}还原`;
      rb.dataset.tip = T('换回优化之前你写的原文');
      rb.hidden = false;
      clearTimeout(restoreTimer);
      restoreTimer = setTimeout(() => { rb.hidden = true; }, 60000);
      toast(L`已优化（花费 ${fmtMoney(r.cost)}）。看看对不对，可以再改，确认后按 Enter 发送`, 'ok', 5000);
    } catch (e) { toast(e.message, 'error', 5000); } finally {
      b.disabled = false;
      b.innerHTML = L`${icon('spark')}<span class="label">优化</span>`;
    }
  };
  $('#restore-btn').onclick = () => {
    if (beforeOptimize !== null) { input.value = beforeOptimize; beforeOptimize = null; autosize(); input.focus(); }
    $('#restore-btn').hidden = true;
  };

  // 顶栏“…”：导出、重命名、删除当前对话
  $('#more-btn').onclick = (e) => {
    e.stopPropagation();
    const cur = activeSessions.find((s) => s.id === meta.session_id) || sessions.find((s) => s.id === meta.session_id);
    popMenu(e.currentTarget, [
      { label: T('导出为 Markdown'), note: T('存到 output 文件夹，可以用记事本或 Word 打开'), run: exportChat },
      { label: T('重命名'), note: '', run: () => cur ? renameSession(cur) : toast(T('先聊一句，对话才会被保存'), 'error') },
      { label: cur && cur.pinned ? T('取消置顶') : T('置顶'), note: T('常用的对话放在列表最上面'), run: () => cur ? pinSession(cur) : toast(T('先聊一句，对话才会被保存'), 'error') },
      { label: T('删除这个对话'), note: T('聊天记录永久删除，做出来的文件不受影响'), run: () => cur ? deleteSession(cur) : toast(T('这个对话还没保存'), 'error') },
    ]);
  };
  async function exportChat() {
    try {
      const r = await post('/api/export');
      toast(L`已导出：${r.path}`, 'ok', 4000);
      openPath(r.path);
    } catch (e) { toast(e.message, 'error'); }
  }
  async function pinSession(s) {
    try { await post(`/api/sessions/${s.id}/pin`, { pinned: !s.pinned }); loadSessions(); toast(s.pinned ? T('已取消置顶') : T('已置顶'), 'ok'); }
    catch (e) { toast(e.message, 'error'); loadSessions(); }
  }

  // 截图提问（借鉴豆包、Kimi）：打开 Windows 截图，截好的图自动加到消息里
  $('#shot-btn').onclick = async () => {
    const b = $('#shot-btn');
    if (b.classList.contains('waiting')) { post('/api/screenshot/cancel').catch(() => {}); return; }
    b.classList.add('waiting');
    b.dataset.tip = T('正在等你截图……再点一次取消');
    toast(T('拖动鼠标框选要截的地方。不想截了就再点一次相机'), 'info', 3500);
    try {
      const r = await post('/api/screenshot', { launch: true });
      attachments.push({ name: r.name, path: r.path });
      renderAttachments();
      toast(T('截图已加到消息里，写上你的问题再发送'), 'ok');
      window.focus();
      input.focus();
    } catch (e) { toast(e.message, e.message.includes('取消') ? 'info' : 'error', 4000); }
    b.classList.remove('waiting');
    b.dataset.tip = 'shot';
  };

  // 回到底部
  const toBottom = $('#to-bottom');
  toBottom.innerHTML = icon('down');
  toBottom.onclick = () => { stick = true; scrollEl.scrollTo({ top: scrollEl.scrollHeight, behavior: 'smooth' }); };

  // 正在干活时关窗口，先提醒一下
  window.addEventListener('beforeunload', (e) => { if (meta.busy && !reloading) { e.preventDefault(); e.returnValue = ''; } });

  // 字体大小（整个界面一起缩放）
  function applyZoom(z) {
    document.body.style.zoom = String(z);
    document.documentElement.style.setProperty('--z', String(z));
    store.set('zoom', z);
  }
  function zoomLevel() { return Number(document.body.style.zoom) || 1; }
  applyZoom(store.get('zoom', 1));

  // ------------------------------------------------------------------ 快捷键
  let escAt = 0;
  document.addEventListener('keydown', (e) => {
    const modalOpen = !!$('#modal-root').children.length;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') { e.preventDefault(); if (!modalOpen) newChat(); return; }
    const target = e.target;
    const typingElsewhere = target && target !== input && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
    if (e.key === 'Escape' && document.querySelector('.pop')) {
      // 只关弹出菜单：不要连带关掉底下的设置窗口（未保存的修改会丢）；焦点在菜单里时回到打开它的按钮
      document.querySelectorAll('.pop').forEach((p) => {
        const back = p.contains(document.activeElement) && p.anchor;
        p.remove();
        if (back && back.isConnected) back.focus();
      });
      e.stopImmediatePropagation(); e.preventDefault();
      return;
    }
    if (e.key === 'Escape' && !$('#model-menu').hidden) {     // 模型菜单：Esc 关掉，焦点回到模型按钮
      closeModelMenu(true);
      e.stopImmediatePropagation(); e.preventDefault();
      return;
    }
    if (e.key === 'Escape' && !e.isComposing && !e.defaultPrevented && !typingElsewhere && !modalOpen && $('#slash').hidden) {
      if ($('#app').classList.contains('side-open')) $('#app').classList.remove('side-open');   // 窄窗口展开的侧栏：Esc 先收起它
      else if (!$('#files-panel').hidden) $('#files-panel').hidden = true;
      else if (!$('#act-drawer').hidden) closeActDrawer();
      else if (!$('#usage-view').hidden || !$('#activity-view').hidden || !$('#read-view').hidden) { showView(null); input.focus(); }   // 用量页按 Esc 是“返回”，不是停止
      else if (tidy) { tidy = null; renderSessions(); }      // 正在“整理”对话：Esc 是退出整理，不是停掉 Agent
      // 没连上时 send() 已经提示过了：别再弹“已停止”
      else if (meta.busy && (target === input || target === document.body)) {
        // 干了一分钟以上的活要连按两次：以前碰一下 Esc，跑了两个小时的任务就停了
        const long = meta.turn_started && Date.now() / 1000 - meta.turn_started > 60;
        if (long && Date.now() - escAt > 3000) { escAt = Date.now(); toast(T('再按一次 Esc 就停止'), 'info', 3000); return; }
        escAt = 0;
        if (send({ type: 'stop' })) toast(T('已停止（Esc）'), 'ok');
      }
    }
  });

  // ------------------------------------------------------------------ 启动
  fillIcons();
  applyTheme(store.get('theme', 'system'));
  autosize();
  connect();
  api('/api/settings').then((r) => { if (r.settings && r.settings.models) models = r.settings.models; }).catch(() => {});
  input.focus();
})();
