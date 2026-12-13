// 翻译用的“切块”：一段带 HTML 的界面文字，按块级标签切成一句一句、再加上提示文字（title、placeholder 等），每一块单独翻译。
// 这样改布局、改样式（加个 class、改个宽度）不会让翻译对不上；以前整段 HTML 当一个翻译条目，动一个属性 9 种语言整段退回英文。
// 页面（app.js 的 T / L）和测试（tests/test_i18n_1212.py 用 node 跑）用的是同一份，切法一定一致。
// Splits UI text that contains HTML into sentences plus hint attributes, so layout changes never break translations.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.I18N_SPLIT = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  // 要翻译的块：有汉字或全角标点（只有“（{0}）”这种的也要换成别的语言的标点）
  const NEEDS = /[　-〿一-鿿＀-￯“”‘’]/;
  // 句子里面的标签：留在句子里一起翻（粗体、代码、链接……）；别的标签都是分界
  const INLINE = new Set(['a', 'b', 'strong', 'i', 'em', 'code', 'kbd', 'br', 'wbr', 'small', 'u', 's', 'sub', 'sup', 'mark']);
  // 要翻译的属性
  const ATTRS = new Set(['title', 'placeholder', 'aria-label', 'alt', 'data-tip']);
  const TAG = /<!--[\s\S]*?-->|<\/?([a-zA-Z][\w-]*)((?:\s+[^\s"'<>\/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'<>]+))?)*)\s*\/?>/g;
  const ATTR = /([^\s"'<>\/=]+)(?:(\s*=\s*)(?:"([^"]*)"|'([^']*)'|([^\s"'<>]+)))?/g;
  const LEAD = /^\s*/;
  const TRAIL = /\s*$/;

  // 不管内容，按结构切成 [{lit}] 和 [{cand, attr}]：cand 是句子或属性值（迁移旧翻译时，中文和译文按位置一一对上）
  // 没有块级标签、也没有要翻译的属性时返回 null（整句翻，和以前一样）
  function segments(src) {
    const out = [];
    let run = '';
    let split = false;
    const lit = (s) => { if (!s) return; const last = out[out.length - 1]; if (last && last.lit !== undefined) last.lit += s; else out.push({ lit: s }); };
    const flush = () => {
      if (!run) return;
      const lead = run.match(LEAD)[0];
      const body = run.slice(lead.length);
      const trail = body.match(TRAIL)[0];
      const core = body.slice(0, body.length - trail.length);
      lit(lead);
      if (core) out.push({ cand: core, attr: false });
      lit(trail);
      run = '';
    };
    let pos = 0;
    TAG.lastIndex = 0;
    for (let m = TAG.exec(src); m; m = TAG.exec(src)) {
      run += src.slice(pos, m.index);
      pos = m.index + m[0].length;
      const name = (m[1] || '').toLowerCase();
      if (name && INLINE.has(name)) { run += m[0]; continue; }
      split = true;
      flush();
      if (!name || !m[2]) { lit(m[0]); continue; }
      // 块级标签：属性里要翻译的值单独成块，其余原样
      const head = m[0].slice(0, 1 + (m[0][1] === '/' ? 1 : 0) + m[1].length);
      lit(head);
      const attrs = m[2];
      let ap = 0;
      ATTR.lastIndex = 0;
      for (let a = ATTR.exec(attrs); a; a = ATTR.exec(attrs)) {
        const val = a[3] !== undefined ? a[3] : a[4] !== undefined ? a[4] : a[5];
        if (val === undefined || !ATTRS.has(a[1].toLowerCase()) || !val) continue;
        const vStart = a.index + a[1].length + a[2].length + (a[5] !== undefined ? 0 : 1);
        lit(attrs.slice(ap, vStart));
        out.push({ cand: val, attr: true });
        ap = vStart + val.length;
      }
      lit(attrs.slice(ap));
      lit(m[0].slice(head.length + attrs.length));
    }
    run += src.slice(pos);
    if (!split) return null;
    flush();
    return out;
  }

  // 一块里的 {n} 按出现顺序重新编号成 {0} {1}…：别处加了占位符，这一块的条目也不变
  function renumber(text) {
    const map = [];
    const key = text.replace(/\{(\d+)\}/g, (all, n) => {
      let i = map.indexOf(+n);
      if (i < 0) { i = map.length; map.push(+n); }
      return '{' + i + '}';
    });
    return { key, map };
  }

  // 切好、只留要翻译的块：[{lit}] 和 [{key, map, attr}]；不用切时返回 null
  function split(src) {
    const segs = segments(src);
    if (!segs) return null;
    const parts = segs.map((s) => {
      if (s.lit !== undefined || !NEEDS.test(s.cand)) return { lit: s.lit !== undefined ? s.lit : s.cand };
      const r = renumber(s.cand);
      return { key: r.key, map: r.map, attr: s.attr };
    });
    // 没有一块要翻译：整段原样
    return parts.some((p) => p.key !== undefined) ? parts : null;
  }

  return { split, segments, renumber, NEEDS };
});
