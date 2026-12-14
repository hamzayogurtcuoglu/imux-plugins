"""JavaScript run in the page for an agent (D200, D204): its text read back
with each link, button and field numbered, and what the agent does
outlined on the page, so Termium's picture shows it."""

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


# What the agent does, outlined a moment (D204): a box at {box} (the
# viewport's CSS px) and a label, in a closed shadow root that takes no
# pointer events and is gone after 1.6 s; Termium's picture shows it.
OUTLINE = r"""
((o) => {
  const id = '__imux_browse_outline';
  const old = document.getElementById(id);
  if (old) old.remove();
  const host = document.createElement('div');
  host.id = id;
  host.setAttribute('aria-hidden', 'true');
  host.style.cssText = 'all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483647';
  const root = host.attachShadow({mode: 'closed'});
  const label = document.createElement('div');
  label.textContent = o.label;
  label.style.cssText = 'position:fixed;left:8px;bottom:8px;max-width:70%;padding:4px 10px;border-radius:6px;' +
    'background:rgba(24,24,32,.88);color:#fff;font:600 13px/1.4 system-ui,sans-serif;white-space:nowrap;' +
    'overflow:hidden;text-overflow:ellipsis;box-shadow:0 2px 8px rgba(0,0,0,.3)';
  root.appendChild(label);
  if (o.box) {
    const [x, y, w, h] = o.box;
    const b = document.createElement('div');
    b.style.cssText = `position:fixed;left:${x - 3}px;top:${y - 3}px;width:${w + 6}px;height:${h + 6}px;` +
      'border:3px solid #ff3d7f;border-radius:6px;box-sizing:border-box';
    root.appendChild(b);
  }
  (document.body || document.documentElement).appendChild(host);
  setTimeout(() => host.remove(), 1600);
  return true;
})
"""

UNOUTLINE = r"""
(() => { const o = document.getElementById('__imux_browse_outline'); if (o) o.remove(); return true; })()
"""
