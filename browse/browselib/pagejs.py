"""JavaScript run in the page: its text hidden from the pixels, and read back
with where each line or word is, so the terminal shows text as text."""

# Added to every document before its own scripts: the text keeps its colour
# (getComputedStyle still says it) but is not painted, so the screenshot is
# the page without its text, and the terminal draws the text over it sharp.
HIDE_TEXT = r"""
(() => {
  if (window.__imuxBrowse) return;
  window.__imuxBrowse = true;
  const css = `*:not(svg):not(svg *){-webkit-text-fill-color:transparent!important;text-shadow:none!important;caret-color:transparent!important}
*::placeholder{-webkit-text-fill-color:transparent!important}
*::before,*::after{-webkit-text-fill-color:currentColor!important}`;
  const add = () => {
    if (document.getElementById('__imux_browse_css')) return true;
    const root = document.documentElement;
    if (!root) return false;
    const s = document.createElement('style');
    s.id = '__imux_browse_css';
    s.textContent = css;
    root.appendChild(s);
    return true;
  };
  if (!add()) {
    new MutationObserver((_, o) => { if (add()) o.disconnect(); }).observe(document, {childList: true, subtree: true});
  }
  window.__imuxBrowseShow = (on) => {
    const s = document.getElementById('__imux_browse_css');
    if (s) s.disabled = !on;
  };
})();
"""

# Reads what is in the viewport. Returns:
#   vw, vh: the viewport; title, url
#   styles: [[r, g, b, a, flags]] (flags: 1 bold, 2 link, 4 underline, 8 italic, 16 monospace)
#   runs:   [[x, y, w, h, text, style, cut]]: a line of a text node, or words of one that wraps;
#           cut: the x an overflow hides it from (0: none)
#   fields: [[x, y, w, h, kind, text, style, extra]]: inputs, checkboxes, selects, images' alt
#   caret:  [x, y, h] where the text cursor of the focused field is, or null
SNAPSHOT = r"""
(() => {
  const W = innerWidth, H = innerHeight, MAX = 9000;
  const styles = [], styleIx = new Map(), runs = [], fields = [], pics = [];
  const runEl = new Map(), fieldEl = new Map();  // a run or field -> its element, for what covers it
  const range = document.createRange();
  const parse = (c) => {
    const m = c.match(/rgba?\(([\d.]+)[, ]+([\d.]+)[, ]+([\d.]+)(?:[,/ ]+([\d.]+%?))?/);
    if (!m) return [0, 0, 0, 1];
    let a = m[4] === undefined ? 1 : (m[4].endsWith('%') ? parseFloat(m[4]) / 100 : parseFloat(m[4]));
    return [Math.round(+m[1]), Math.round(+m[2]), Math.round(+m[3]), a];
  };
  const styleOf = (el) => {
    if (styleIx.has(el)) return styleIx.get(el);
    const cs = getComputedStyle(el);
    let ix = -1;
    if (cs.visibility === 'visible' && cs.display !== 'none' && parseFloat(cs.opacity) > 0.05) {
      const c = parse(cs.color);
      let f = 0;
      if (parseInt(cs.fontWeight) >= 600) f |= 1;
      if (el.closest('a[href]')) f |= 2;
      if (cs.textDecorationLine && cs.textDecorationLine.includes('underline')) f |= 4;
      if (cs.fontStyle === 'italic') f |= 8;
      if (/mono|courier|consolas|menlo/i.test(cs.fontFamily)) f |= 16;
      const key = c.join(',') + '|' + f;
      if (!styleIx.has(key)) { styleIx.set(key, styles.length); styles.push([c[0], c[1], c[2], c[3], f]); }
      ix = styleIx.get(key);
      ix = ix * 2 + (cs.whiteSpace.startsWith('pre') || cs.whiteSpace === 'break-spaces' ? 1 : 0);
    }
    styleIx.set(el, ix);
    return ix;
  };
  // The box text of el can show in: the viewport cut by the ancestors that
  // hide what overflows them (a label hidden in a 1px box, a cut menu).
  const clipIx = new Map();
  const clipOf = (el) => {
    if (clipIx.has(el)) return clipIx.get(el);
    let c = null;
    const cs = getComputedStyle(el);
    if ((cs.clip && cs.clip.startsWith('rect(0')) || cs.clipPath === 'inset(50%)' || cs.clipPath === 'inset(100%)') {
      c = [0, 0, 0, 0];
    } else {
      const par = el.parentElement && el.parentElement !== document.body ? clipOf(el.parentElement) : null;
      c = par;
      if (cs.overflowX !== 'visible' || cs.overflowY !== 'visible') {
        const r = el.getBoundingClientRect();
        const box = [r.left, r.top, r.right, r.bottom];
        c = par ? [Math.max(par[0], box[0]), Math.max(par[1], box[1]), Math.min(par[2], box[2]), Math.min(par[3], box[3])] : box;
      }
    }
    clipIx.set(el, c);
    return c;
  };
  const shown = (el, r) => {
    const c = clipOf(el);
    if (!c) return true;
    const w = Math.min(c[2], r.right) - Math.max(c[0], r.left), h = Math.min(c[3], r.bottom) - Math.max(c[1], r.top);
    return w > 0 && h > 0 && w * h >= 0.5 * r.width * r.height;
  };
  const visible = (r) => r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < H && r.right > 0 && r.left < W;
  const pitches = new Map(), widths = [];
  const notePitch = (d) => { if (d > 6 && d < 80) { const k = Math.round(d * 2) / 2; pitches.set(k, (pitches.get(k) || 0) + 1); } };
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA', 'OPTION', 'TEMPLATE', 'TITLE', 'SELECT']);
  const textNode = (n) => {
    const t = n.nodeValue;
    if (!t) return;
    const el = n.parentElement;
    if (!el || SKIP.has(el.tagName)) return;
    let a = t.search(/\S/);
    if (a < 0) return;
    let b = t.length;
    while (b > a && /\s/.test(t[b - 1])) b--;
    range.setStart(n, a); range.setEnd(n, b);
    const box = range.getBoundingClientRect();
    if (!visible(box)) return;
    const sx = styleOf(el);
    if (sx < 0 || !shown(el, box)) return;
    const pre = sx & 1, st = sx >> 1;
    const clip = clipOf(el), cr = clip && clip[2] < box.right - 1 ? clip[2] : 0;  // where an overflow cuts it
    const rects = range.getClientRects();
    const n0 = runs.length;
    try { textRuns(n, t, a, b, el, box, rects, pre, st, cr); } finally { for (let i = n0; i < runs.length; i++) runEl.set(runs[i], el); }
  };
  const textRuns = (n, t, a, b, el, box, rects, pre, st, cr) => {
    if (rects.length <= 1) {
      const txt = pre ? t.slice(a, b) : t.slice(a, b).replace(/\s+/g, ' ');
      runs.push([box.left, box.top, box.width, box.height, txt, st, cr]);
      if (txt.length >= 8 && !pre && widths.length < 400) widths.push([box.width / txt.length, txt.length]);
      return;
    }
    for (let i = 1; i < rects.length && i < 40; i++) if (rects[i].top - rects[i - 1].top > 1) notePitch(rects[i].top - rects[i - 1].top);
    if (pre) {  // a block of lines: each line on its own
      let start = a;
      const lines = t.slice(a, b).split('\n');
      for (const line of lines) {
        const end = start + line.length;
        if (line.trim()) {
          range.setStart(n, start); range.setEnd(n, end);
          const r = range.getBoundingClientRect();
          if (visible(r)) runs.push([r.left, r.top, r.width, r.height, line, st, cr]);
        }
        start = end + 1;
        if (runs.length > MAX) return;
      }
      return;
    }
    const re = /\S+/g;
    re.lastIndex = a;
    let m, line = null;
    while ((m = re.exec(t)) && m.index < b) {
      range.setStart(n, m.index); range.setEnd(n, m.index + m[0].length);
      const r = range.getClientRects();
      const r0 = r[0];
      if (!r0 || r0.bottom < 0) continue;
      if (r0.top > H) break;
      // Words on one line are joined: [x, y, w, h, text]
      if (line && Math.abs(line[1] - r0.top) < 2 && r0.left >= line[0] + line[2] - 1 && r0.left - (line[0] + line[2]) < r0.height) {
        line[4] += ' ' + m[0];
        line[2] = r0.right - line[0];
      } else {
        if (line && visible({left: line[0], top: line[1], right: line[0] + line[2], bottom: line[1] + line[3], width: line[2], height: line[3]})) {
          runs.push(line);
          if (line[4].length >= 8 && widths.length < 400) widths.push([line[2] / line[4].length, line[4].length]);
        }
        line = [r0.left, r0.top, r0.width, r0.height, m[0], st, cr];
      }
      if (runs.length > MAX) return;
    }
    if (line && line[1] < H) runs.push(line);
  };
  const field = (el) => {
    const f0 = fields.length;
    try { fieldOf(el); } finally { for (let i = f0; i < fields.length; i++) fieldEl.set(fields[i], el); }
  };
  // A picture: [x, y, w, h, label, kind]; kind img, video, canvas, svg, bg (a
  // background picture, or an icon drawn by a background or a mask), frame
  // (another page in it).
  const pic = (el, kind, label) => {
    if (pics.length > 300) return;
    const r = el.getBoundingClientRect();
    if (!visible(r) || r.width < 12 || r.height < 12) return;
    const cs = getComputedStyle(el);
    if (cs.visibility !== 'visible' || parseFloat(cs.opacity) < 0.05 || !shown(el, r)) return;
    const p = [r.left, r.top, r.width, r.height, (label || '').replace(/\s+/g, ' ').trim().slice(0, 120), kind];
    pics.push(p); fieldEl.set(p, el);
  };
  // A picture's file name as words: ".../330px-Hagia_Sophia_Mars.jpg" -> "Hagia Sophia Mars".
  const fileLabel = (src) => {
    if (!src || src.startsWith('data:')) return '';
    let f = src.split(/[?#]/)[0].split('/').pop() || '';
    try { f = decodeURIComponent(f); } catch (e) {}
    f = f.replace(/^\d+px-/, '').replace(/\.(jpe?g|png|gif|webp|avif|svg)(\.png)?$/i, '').replace(/[_+-]+/g, ' ').trim();
    return /[a-z]{3}/i.test(f) && f.length <= 80 ? f : '';
  };
  const fieldOf = (el) => {
    const r = el.getBoundingClientRect();
    if (!visible(r)) return;
    const sx = styleOf(el);
    if (sx < 0) return;
    const st = sx >> 1, tag = el.tagName, type = (el.type || '').toLowerCase();
    if (tag === 'INPUT' && (type === 'checkbox' || type === 'radio')) {
      fields.push([r.left, r.top, r.width, r.height, type, el.checked ? '1' : '', st, 0]);
    } else if (tag === 'INPUT' && ['submit', 'button', 'reset'].includes(type)) {
      fields.push([r.left, r.top, r.width, r.height, 'button', el.value || type, st, 0]);
    } else if (tag === 'INPUT' && ['hidden', 'file', 'image', 'range', 'color'].includes(type)) {
      if (type === 'file') fields.push([r.left, r.top, r.width, r.height, 'button', 'Choose file…', st, 0]);
    } else if (tag === 'INPUT' || tag === 'TEXTAREA') {
      let v = el.value, ph = 0;
      if (!v) { v = el.placeholder || ''; ph = 1; }
      else if (type === 'password') v = '•'.repeat(v.length);
      const cs = getComputedStyle(el);
      const padL = parseFloat(cs.paddingLeft) + parseFloat(cs.borderLeftWidth);
      const padT = parseFloat(cs.paddingTop) + parseFloat(cs.borderTopWidth);
      fields.push([r.left + padL, r.top + padT, r.width - padL, tag === 'TEXTAREA' ? r.height - padT : r.height - 2 * padT, tag === 'TEXTAREA' ? 'textarea' : 'input', v, st, ph]);
    } else if (tag === 'SELECT') {
      const o = el.options[el.selectedIndex];
      fields.push([r.left, r.top, r.width, r.height, 'select', o ? o.text : '', st, 0]);
    } else if (tag === 'IMG' && el.alt && (el.naturalWidth === 0 || !el.complete)) {
      fields.push([r.left, r.top, r.width, r.height, 'alt', el.alt, st, 0]);
    }
  };
  const walk = (root) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
      acceptNode: (n) => {
        if (n.nodeType === 1 && SKIP.has(n.tagName) && n.tagName !== 'TEXTAREA' && n.tagName !== 'SELECT') return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    let n;
    while ((n = w.nextNode())) {
      if (runs.length > MAX) return;
      if (n.nodeType === 3) { textNode(n); continue; }
      const tag = n.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'IMG') field(n);
      if (tag === 'IMG' && n.complete && n.naturalWidth > 0) pic(n, 'img', n.alt || n.title || fileLabel(n.currentSrc || n.src));
      else if (tag === 'VIDEO') pic(n, 'video', n.title || n.getAttribute('aria-label'));
      else if (tag === 'CANVAS') pic(n, 'canvas', n.getAttribute('aria-label'));
      else if (tag === 'svg' && !(n.parentElement && n.parentElement.closest('svg'))) pic(n, 'svg', n.getAttribute('aria-label') || (n.querySelector('title') || {}).textContent);
      else if (tag === 'IFRAME' || tag === 'EMBED' || tag === 'OBJECT') pic(n, 'frame', n.title || n.getAttribute('aria-label'));
      else if (tag !== 'HTML' && tag !== 'BODY' && pics.length <= 300) {
        const r = n.getBoundingClientRect();
        // A big background picture, or an icon: a small element without words
        // of its own drawn by a picture in its background or its mask, or in
        // those of its ::before or ::after (Google's chips, Wikipedia's icons),
        // a picture as much as an img is.
        const big = r.width >= 40 && r.height >= 40;
        const icon = !big && r.width >= 12 && r.height >= 12 && r.width <= 64 && r.height <= 64 && !n.textContent.trim();
        if ((big || icon) && visible(r)) {
          const url = (cs) => (cs.backgroundImage || '').includes('url(') ||
            (icon && ((cs.webkitMaskImage || cs.maskImage || '').includes('url(') || (cs.content || '').includes('url(')));
          let drawn = url(getComputedStyle(n));
          for (const pe of icon && !drawn ? ['::before', '::after'] : []) {
            const ps = getComputedStyle(n, pe);
            if (ps.content && ps.content !== 'none' && ps.content !== 'normal' && url(ps)) { drawn = true; break; }
          }
          if (drawn) pic(n, 'bg', n.getAttribute('aria-label') || n.title);
        }
      }
      if (n.shadowRoot) walk(n.shadowRoot);
    }
  };
  if (document.body) walk(document.body);
  // What another element covers is not shown (a dialog, a captcha's frame, a
  // sticky bar over the text): the element on top at its middle must be it,
  // inside it or around it.
  const within = (top, el) => {
    for (let e = el; e; e = e.parentElement || (e.getRootNode && e.getRootNode().host) || null) if (e === top) return true;
    return false;
  };
  // An element one cannot see over it covers nothing: a checkbox made
  // invisible over a menu's button (Wikipedia's), a file input over its own.
  const seeThrough = (e) => { const cs = getComputedStyle(e); return parseFloat(cs.opacity) < 0.05 || cs.visibility !== 'visible'; };
  const onTop = (el, x, y) => {
    if (x < 0 || y < 0 || x >= W || y >= H) return true;
    const related = (e) => e === el || within(e, el) || within(el, e);
    let top = document.elementFromPoint(x, y);
    while (top && top.shadowRoot) { const inner = top.shadowRoot.elementFromPoint(x, y); if (!inner || inner === top) break; top = inner; }
    if (!top || related(top)) return true;
    if (seeThrough(top)) {
      for (const e of document.elementsFromPoint(x, y)) {
        if (related(e)) return true;
        if (!seeThrough(e)) break;
      }
    }
    return getComputedStyle(el).pointerEvents === 'none';
  };
  const keep = (list, els, mid) => list.filter((r) => { const el = els.get(r); if (!el) return true; const [x, y] = mid(r); return onTop(el, x, y); });
  const runsShown = keep(runs, runEl, (r) => [r[0] + Math.min(r[2] / 2, 6), r[1] + r[3] / 2]);
  const fieldsShown = keep(fields, fieldEl, (r) => [r[0] + Math.min(r[2] / 2, 6), r[1] + r[3] / 2]);
  const picsShown = keep(pics, fieldEl, (r) => [r[0] + r[2] / 2, r[1] + r[3] / 2]);
  let caret = null, editable = false;
  let a = document.activeElement;
  while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
  if (a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA') && typeof a.selectionStart === 'number') {
    editable = true;
    const r = a.getBoundingClientRect(), cs = getComputedStyle(a);
    const before = a.value.slice(0, a.selectionStart);
    const lines = before.split('\n');
    const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.2;
    caret = [lines[lines.length - 1].length, lines.length - 1, r.left + parseFloat(cs.paddingLeft) + parseFloat(cs.borderLeftWidth),
             r.top + parseFloat(cs.paddingTop) + parseFloat(cs.borderTopWidth) - a.scrollTop, lh, r.height];
  } else if (a && a.isContentEditable) {
    editable = true;
    const s = getSelection();
    if (s.rangeCount) {
      const rr = s.getRangeAt(0).getClientRects()[0] || s.getRangeAt(0).getBoundingClientRect();
      if (rr) caret = [-1, 0, rr.left, rr.top, rr.height, rr.height];
    }
  }
  // The page's own text: the line spacing and the width of a character most
  // of its text has, so the terminal's grid can be fitted to them.
  let pitch = 0, best = 0;
  for (const [k, n] of pitches) if (n > best) { best = n; pitch = k; }
  let charW = 0;
  if (widths.length >= 3) {
    widths.sort((x, y) => x[0] - y[0]);
    const total = widths.reduce((s, x) => s + x[1], 0);
    let acc = 0;
    for (const [w, n] of widths) { acc += n; if (acc >= total / 2) { charW = w; break; } }
  }
  let selection = '', sel = [];
  const gs = getSelection();
  if (gs && !gs.isCollapsed && gs.rangeCount) {
    selection = gs.toString();
    if (selection.length > 200000) selection = selection.slice(0, 200000);
    for (const r of gs.getRangeAt(0).getClientRects()) {
      if (r.bottom > 0 && r.top < H && r.width > 0) sel.push([r.left, r.top, r.width, r.height]);
      if (sel.length > 400) break;
    }
  }
  return {vw: W, vh: H, title: document.title, url: location.href, styles, runs: runsShown, fields: fieldsShown, pics: picsShown, caret, editable, selection, sel, fit: [charW, best >= 3 ? pitch : 0],
          sx: scrollX, sy: scrollY, sh: document.documentElement ? document.documentElement.scrollHeight : H};
})()
"""

# What is under the pointer: a link's address, the cursor's kind, and the
# element's box (for picking an element to send to an agent).
HIT = r"""
((x, y) => {
  let e = document.elementFromPoint(x, y);
  while (e && e.shadowRoot) { const d = e.shadowRoot.elementFromPoint(x, y); if (!d || d === e) break; e = d; }
  if (!e) return null;
  const a = e.closest('a[href]');
  const r = e.getBoundingClientRect();
  return {href: a ? a.href : '', cursor: getComputedStyle(e).cursor, box: [r.left, r.top, r.width, r.height],
          tag: e.tagName.toLowerCase()};
})
"""

# The element at x, y described for an agent: a selector, its HTML (cut)
# and its text.
DESCRIBE = r"""
((x, y) => {
  let e = document.elementFromPoint(x, y);
  while (e && e.shadowRoot) { const d = e.shadowRoot.elementFromPoint(x, y); if (!d || d === e) break; e = d; }
  if (!e) return null;
  const sel = (el) => {
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 6) {
      let p = el.tagName.toLowerCase();
      if (el.id) { parts.unshift(p + '#' + CSS.escape(el.id)); break; }
      const cls = [...el.classList].filter(c => !/^(css|sc|jsx|_)-?[a-z0-9]{4,}$/i.test(c)).slice(0, 2);
      if (cls.length) p += '.' + cls.map(c => CSS.escape(c)).join('.');
      const par = el.parentElement;
      if (par) {
        const same = [...par.children].filter(c => c.tagName === el.tagName);
        if (same.length > 1) p += ':nth-of-type(' + (same.indexOf(el) + 1) + ')';
      }
      parts.unshift(p);
      el = par;
    }
    return parts.join(' > ');
  };
  let html = e.outerHTML || '';
  if (html.length > 3000) html = html.slice(0, 3000) + '\n<!-- … cut, ' + e.outerHTML.length + ' characters in all -->';
  let text = (e.innerText || '').trim();
  if (text.length > 1500) text = text.slice(0, 1500) + ' …';
  const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
  return {selector: sel(e), html, text, box: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)],
          style: {color: cs.color, background: cs.backgroundColor, font: cs.fontSize + ' ' + cs.fontFamily.split(',')[0],
                  display: cs.display}};
})
"""

# Find in page: the matches' boxes, the current one scrolled to.
FIND = r"""
((q, n) => {
  const out = [];
  if (!q) return {count: 0, boxes: []};
  const lq = q.toLowerCase();
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const hits = [];
  let t;
  while ((t = w.nextNode())) {
    const v = t.nodeValue.toLowerCase();
    let i = v.indexOf(lq);
    while (i >= 0) { hits.push([t, i]); if (hits.length > 999) break; i = v.indexOf(lq, i + lq.length); }
    if (hits.length > 999) break;
  }
  if (!hits.length) return {count: 0, boxes: []};
  const k = ((n % hits.length) + hits.length) % hits.length;
  const r = document.createRange();
  r.setStart(hits[k][0], hits[k][1]); r.setEnd(hits[k][0], hits[k][1] + q.length);
  const el = hits[k][0].parentElement;
  const b = r.getBoundingClientRect();
  if (b.top < 0 || b.bottom > innerHeight) el.scrollIntoView({block: 'center'});
  for (const [node, i] of hits) {
    r.setStart(node, i); r.setEnd(node, i + q.length);
    const x = r.getBoundingClientRect();
    if (x.bottom > 0 && x.top < innerHeight && x.width > 0) out.push([x.left, x.top, x.width, x.height, node === hits[k][0] && i === hits[k][1] ? 1 : 0]);
  }
  return {count: hits.length, index: k, boxes: out};
})
"""

# The page's text, for an agent ("send the page").
PAGE_TEXT = r"""
(() => {
  let t = (document.body ? document.body.innerText : '') || '';
  if (t.length > 20000) t = t.slice(0, 20000) + '\n… (cut)';
  return {title: document.title, url: location.href, text: t};
})()
"""

# The page for an agent (D200): its text in reading order, each link, button
# and field numbered [n] (window.__browseRefs keeps them for click, fill…).
# Called with {max}: the characters at most.
AGENT_SNAPSHOT = r"""
(({max}) => {
  const refs = []; window.__browseRefs = refs;
  const lines = []; let line = '', size = 0, cut = 0;
  const flush = () => { const t = line.replace(/\s+/g, ' ').trim(); if (t) { if (size + t.length > max) cut += t.length; else { lines.push(t); size += t.length + 1; } } line = ''; };
  const say = (s) => { line += s; };
  const clean = (s, n) => { s = (s || '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
  const hidden = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse' || parseFloat(cs.opacity) < 0.05) return true;
    if (el.getAttribute('aria-hidden') === 'true' && !el.querySelector('input,button,a,select,textarea')) return true;
    const r = el.getBoundingClientRect();
    return (r.width === 0 || r.height === 0) && cs.display !== 'contents' && cs.overflow !== 'visible';
  };
  const ROLES = new Set(['button', 'link', 'checkbox', 'radio', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'switch', 'option', 'combobox', 'textbox', 'searchbox', 'slider', 'treeitem']);
  // A label's own words, without the text of the controls in it.
  const labelText = (el) => {
    if (!el.labels || !el.labels.length) return '';
    const c = el.labels[0].cloneNode(true);
    c.querySelectorAll('input,select,textarea,button,option').forEach((x) => x.remove());
    return c.textContent;
  };
  const labelOf = (el) => {
    let l = el.getAttribute('aria-label');
    if (!l && el.getAttribute('aria-labelledby')) l = el.getAttribute('aria-labelledby').split(/\s+/).map((id) => (document.getElementById(id) || {}).innerText || '').join(' ');
    if (!l) l = labelText(el);
    if (!l) l = el.innerText || el.value || '';
    if (!l) { const img = el.querySelector && el.querySelector('img[alt]'); if (img) l = img.alt; }
    if (!l) l = el.getAttribute('title') || el.getAttribute('placeholder') || el.getAttribute('name') || '';
    return clean(l, 80);
  };
  const kindOf = (el) => {
    const tag = el.tagName, type = (el.type || '').toLowerCase(), role = el.getAttribute('role');
    if (tag === 'A' && el.hasAttribute('href')) return 'link';
    if (tag === 'BUTTON' || (tag === 'INPUT' && ['submit', 'button', 'reset', 'image'].includes(type))) return 'button';
    if (tag === 'INPUT' && type === 'checkbox') return 'checkbox';
    if (tag === 'INPUT' && type === 'radio') return 'radio';
    if (tag === 'INPUT' && type === 'file') return 'file';
    if (tag === 'INPUT' && type === 'range') return 'slider';
    if (tag === 'INPUT' && type !== 'hidden') return 'textbox';
    if (tag === 'TEXTAREA') return 'textbox';
    if (tag === 'SELECT') return 'select';
    if (tag === 'SUMMARY') return 'button';
    if (role && ROLES.has(role)) return role === 'searchbox' ? 'textbox' : role;
    if (el.isContentEditable && (!el.parentElement || !el.parentElement.isContentEditable)) return 'editor';
    if (el.hasAttribute('onclick') || (getComputedStyle(el).cursor === 'pointer' && !(el.parentElement && getComputedStyle(el.parentElement).cursor === 'pointer'))) return 'clickable';
    return '';
  };
  const describe = (el, kind) => {
    refs.push(el);
    const n = refs.length;
    let s = '[' + n + '] ' + kind;
    const label = kind === 'textbox' || kind === 'select' || kind === 'editor' ? clean(el.getAttribute('aria-label') || labelText(el) || el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '', 60) : labelOf(el);
    if (label) s += ' "' + label + '"';
    if (kind === 'link') {
      let h = el.getAttribute('href') || '';
      try { const u = new URL(el.href); h = u.origin === location.origin ? u.pathname + u.search + u.hash : u.href; } catch (e) {}
      if (h && !h.startsWith('javascript:')) s += ' → ' + clean(h, 100);
    } else if (kind === 'textbox') {
      const type = (el.type || '').toLowerCase();
      if (type && type !== 'text' && el.tagName === 'INPUT') s += ' (' + type + ')';
      const v = el.value || '';
      s += ' = "' + (type === 'password' ? '•'.repeat(Math.min(v.length, 12)) : clean(v, 120)) + '"';
      if (!v && el.placeholder && el.placeholder !== label) s += ' placeholder "' + clean(el.placeholder, 60) + '"';
    } else if (kind === 'editor') {
      s += ' = "' + clean(el.innerText, 160) + '"';
    } else if (kind === 'checkbox' || kind === 'radio' || kind === 'switch') {
      const on = el.checked !== undefined ? el.checked : el.getAttribute('aria-checked') === 'true';
      s += on ? ' [x]' : ' [ ]';
    } else if (kind === 'select') {
      const o = el.options[el.selectedIndex];
      s += ' = "' + clean(o ? o.text : '', 60) + '"';
      const all = Array.from(el.options).slice(0, 12).map((x) => clean(x.text, 30));
      s += ' (options: ' + all.join(' | ') + (el.options.length > 12 ? ' | …' : '') + ')';
    } else if (kind === 'tab' || kind === 'option' || kind === 'menuitem') {
      if (el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-current')) s += ' (selected)';
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') s += ' (disabled)';
    if (el.getAttribute('aria-expanded')) s += el.getAttribute('aria-expanded') === 'true' ? ' (open)' : ' (closed)';
    return s;
  };
  const BLOCK = /^(block|flex|grid|list-item|table|table-row|table-caption|flow-root)$/;
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'HEAD', 'svg', 'CANVAS']);
  // skip: a label's own words, said with its control.
  const walk = (node, skip) => {
    for (let n = node.firstChild; n; n = n.nextSibling) {
      if (cut && size > max) return;
      if (n.nodeType === 3) { if (!skip) say(n.nodeValue); continue; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName)) continue;
      if (hidden(n)) continue;
      const tag = n.tagName;
      if (tag === 'BR') { flush(); continue; }
      if (tag === 'IFRAME') { flush(); say('[frame' + (n.title ? ' "' + clean(n.title, 60) + '"' : '') + ']'); flush(); continue; }
      if (tag === 'IMG') { const a = clean(n.alt, 80); if (a) say(' [picture "' + a + '"] '); continue; }
      const block = BLOCK.test(getComputedStyle(n).display);
      const h = /^H([1-6])$/.exec(tag);
      if (block) flush();
      if (h) say('#'.repeat(+h[1]) + ' ');
      else if (tag === 'LI') say('- ');
      const kind = kindOf(n);
      if (kind) {
        if (kind !== 'link' && kind !== 'clickable') flush();
        say(' ' + describe(n, kind) + ' ');
        if (kind !== 'link' && kind !== 'clickable') flush();
        if (block) flush();
        continue;
      }
      walk(n, skip || (tag === 'LABEL' && !!n.control && n.contains(n.control)));
      if (n.shadowRoot) walk(n.shadowRoot);
      if (block || h) flush();
    }
  };
  if (document.body) walk(document.body);
  flush();
  const de = document.documentElement;
  return {title: document.title, url: location.href, text: lines.join('\n'), cut, refs: refs.length,
          scroll: [Math.round(scrollY), Math.round(Math.max(de.scrollHeight - innerHeight, 0))]};
})
"""

# Where the agent's element [n] is, scrolled into the middle of the view:
# [x, y, w, h, what it is, what is on top of it there or ""], or null.
AGENT_TARGET = r"""
((n) => {
  const el = window.__browseRefs && window.__browseRefs[n - 1];
  if (!el || !el.isConnected) return null;
  el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  const r = el.getBoundingClientRect();
  const x = r.left + Math.min(r.width / 2, Math.max(r.width - 2, 1)), y = r.top + r.height / 2;
  let top = document.elementFromPoint(x, y), over = '';
  if (top && top !== el && !el.contains(top) && !top.contains(el)) over = (top.tagName.toLowerCase() + (top.id ? '#' + top.id : '') + ' ' + (top.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60)).trim();
  let lab = '';
  if (el.labels && el.labels.length) { const c = el.labels[0].cloneNode(true); c.querySelectorAll('input,select,textarea,button,option').forEach((x) => x.remove()); lab = c.textContent; }
  const what = (el.tagName.toLowerCase() + ' ' + (el.getAttribute('aria-label') || lab || el.innerText || el.placeholder || el.value || '').replace(/\s+/g, ' ').trim().slice(0, 60)).trim();
  return [r.left, r.top, r.width, r.height, what, over];
})
"""

# The first [n] whose words hold text (an exact match first), or 0.
AGENT_FIND = r"""
((q) => {
  const refs = window.__browseRefs || [];
  q = q.toLowerCase().trim();
  const name = (el) => (el.getAttribute('aria-label') || el.innerText || el.value || el.placeholder || el.title || '').replace(/\s+/g, ' ').trim().toLowerCase();
  let i = refs.findIndex((el) => name(el) === q);
  if (i < 0) i = refs.findIndex((el) => name(el).includes(q));
  return i + 1;
})
"""

# Focuses [n] and selects what is in it, so typing replaces it.
AGENT_FOCUS = r"""
((n) => {
  const el = window.__browseRefs && window.__browseRefs[n - 1];
  if (!el || !el.isConnected) return 'gone';
  const type = (el.type || '').toLowerCase();
  const field = (el.tagName === 'INPUT' && !['submit', 'button', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color', 'hidden'].includes(type)) ||
                el.tagName === 'TEXTAREA' || el.isContentEditable || ['textbox', 'searchbox', 'combobox'].includes(el.getAttribute('role'));
  if (!field) return 'not a field';
  el.focus();
  if (typeof el.select === 'function' && el.tagName !== 'SELECT') { try { el.select(); } catch (e) {} }
  else if (el.isContentEditable) { const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
  return document.activeElement === el || el.contains(document.activeElement) ? 'ok' : 'unfocused';
})
"""

# Chooses an option of the select [n] by its text or value.
AGENT_SELECT = r"""
((n, want) => {
  const el = window.__browseRefs && window.__browseRefs[n - 1];
  if (!el || !el.isConnected) return 'gone';
  if (el.tagName !== 'SELECT') return 'not a select';
  const w = want.toLowerCase().trim();
  const o = Array.from(el.options).find((x) => x.text.trim().toLowerCase() === w || x.value.toLowerCase() === w) ||
            Array.from(el.options).find((x) => x.text.toLowerCase().includes(w));
  if (!o) return 'no option "' + want + '"';
  el.value = o.value;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return 'ok:' + o.text.trim();
})
"""
