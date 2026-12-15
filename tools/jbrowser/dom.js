/* DOM minimo do JBrowser. O Python fornece __parse, __read, __join, __load e __save. */
(function (g) {
  'use strict';
  let seq = 0, wanted = 0;
  const nodes = new Map(), timers = [];
  const camel = (k) => 'data-' + String(k).replace(/[A-Z]/g, (c) => '-' + c.toLowerCase());

  class Target {
    constructor() { this.on = {}; }
    addEventListener(type, fn) { (this.on[type] = this.on[type] || []).push(fn); }
  }
  class Text {
    constructor(text) { this.text = text; this.parentNode = null; }
    get textContent() { return this.text; }
  }
  class Element extends Target {
    constructor(tag, attrs) {
      super();
      this.tag = tag; this.attrs = attrs || {}; this.childNodes = []; this.parentNode = null;
      nodes.set(this.nid = ++seq, this);
      const set = (k, v) => {
        const rest = (this.attrs.style || '').split(';').filter((p) => p.trim() && p.split(':')[0].trim() !== k);
        this.attrs.style = [...rest, k + ':' + v].join(';');
        return true;
      };
      this.style = new Proxy({ setProperty: set }, {
        set: (_, k, v) => set(k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()), v)
      });
      this.dataset = new Proxy({}, {
        get: (_, k) => this.attrs[camel(k)],
        set: (_, k, v) => { this.attrs[camel(k)] = String(v); return true; }
      });
      this.classList = {
        contains: (c) => this.classes().includes(c),
        add: (c) => this.classList.toggle(c, true),
        remove: (c) => this.classList.toggle(c, false),
        toggle: (c, force) => {
          const list = this.classes().filter((x) => x !== c);
          const on = force === undefined ? !this.classes().includes(c) : !!force;
          if (on) list.push(c);
          this.attrs.class = list.join(' ');
          return on;
        }
      };
    }
    classes() { return (this.attrs.class || '').split(/\s+/).filter(Boolean); }
    get tagName() { return this.tag.toUpperCase(); }
    get children() { return this.childNodes.filter((n) => n instanceof Element); }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    removeAttribute(k) { delete this.attrs[k]; }
    appendChild(n) { n.parentNode = this; this.childNodes.push(n); return n; }
    get textContent() { return this.childNodes.map((n) => n.textContent).join(''); }
    set textContent(v) { this.childNodes = []; this.appendChild(new Text(String(v))); }
    set innerHTML(v) {
      this.childNodes = [];
      for (const c of JSON.parse(__parse(String(v))).c) this.appendChild(build(c));
    }
    get href() { return 'href' in this.attrs ? __join(location.href, this.attrs.href) : ''; }
    matches(selector) {
      return selector.split(',').some((s) => {
        const parts = s.trim().split(/\s+/);
        if (!simple(this, parts.pop())) return false;
        let node = this.parentNode;
        while (parts.length && node) {
          if (simple(node, parts[parts.length - 1])) parts.pop();
          node = node.parentNode;
        }
        return !parts.length;
      });
    }
    closest(s) { for (let n = this; n; n = n.parentNode) if (n.matches(s)) return n; return null; }
    querySelectorAll(s, out = []) {
      for (const c of this.children) { if (c.matches(s)) out.push(c); c.querySelectorAll(s, out); }
      return out;
    }
    querySelector(s) { return this.querySelectorAll(s)[0] || null; }
    focus() { wanted = this.nid; }
    scrollIntoView() {}
  }
  for (const name of ['id', 'title', 'value', 'content', 'src']) {
    Object.defineProperty(Element.prototype, name, {
      get() { return this.attrs[name] || ''; }, set(v) { this.attrs[name] = String(v); }
    });
  }
  Object.defineProperty(Element.prototype, 'className', {
    get() { return this.attrs.class || ''; }, set(v) { this.attrs.class = String(v); }
  });
  for (const name of ['hidden', 'disabled', 'open']) {
    Object.defineProperty(Element.prototype, name, {
      get() { return name in this.attrs; },
      set(v) { if (v) this.attrs[name] = ''; else delete this.attrs[name]; }
    });
  }

  function simple(el, s) {
    const last = s.endsWith(':last-child');
    if (last) {
      s = s.slice(0, -11);
      const siblings = el.parentNode ? el.parentNode.children : [];
      if (siblings[siblings.length - 1] !== el) return false;
    }
    return (s.match(/\[[^\]]*\]|[#.]?[\w-]+/g) || []).every((p) => {
      if (p[0] === '#') return el.attrs.id === p.slice(1);
      if (p[0] === '.') return el.classes().includes(p.slice(1));
      if (p[0] !== '[') return el.tag === p;
      const [k, v] = p.slice(1, -1).split('=');
      return k in el.attrs && (v === undefined || el.attrs[k] === v.replace(/["']/g, ''));
    });
  }
  function build(data) {
    if ('x' in data) return new Text(data.x);
    const el = new Element(data.t, data.a);
    for (const c of data.c) el.appendChild(build(c));
    return el;
  }
  function dump(n) {
    return n instanceof Text ? { x: n.text } : { t: n.tag, n: n.nid, a: n.attrs, c: n.childNodes.map(dump) };
  }

  class SearchParams {
    constructor(query) {
      this.map = new Map(String(query).replace(/^\?/, '').split('&').filter(Boolean)
        .map((p) => p.split('=').map((x) => decodeURIComponent(x.replace(/\+/g, ' ')))));
    }
    get(k) { return this.map.has(k) ? this.map.get(k) : null; }
  }
  class URLShim {
    constructor(ref, base) {
      this.href = base ? __join(String(base.href || base), String(ref)) : String(ref);
      const m = this.href.match(/^([a-z]+:\/\/[^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?$/i);
      if (!m) throw new TypeError('URL invalida');
      this.origin = m[1]; this.pathname = m[2] || '/'; this.search = m[3] || ''; this.hash = m[4] || '';
    }
  }

  const win = new Target();
  g.window = g;
  g.URL = URLShim;
  g.URLSearchParams = SearchParams;
  g.addEventListener = win.addEventListener.bind(win);
  g.console = { log() {}, warn() {}, error() {} };
  g.navigator = { onLine: true };
  g.matchMedia = () => ({ matches: false });
  g.scrollTo = () => {};
  g.scrollY = 0;
  g.innerHeight = 600;
  g.setTimeout = (fn, ms) => { timers.push({ id: ++seq, fn, ms: ms || 0 }); return seq; };
  g.clearTimeout = (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); };
  g.requestAnimationFrame = (fn) => g.setTimeout(fn, 0);
  g.localStorage = {
    getItem: (k) => { const v = JSON.parse(__load())[k]; return v === undefined ? null : v; },
    setItem: (k, v) => { const all = JSON.parse(__load()); all[k] = String(v); __save(JSON.stringify(all)); }
  };
  const go = (_, __, url) => { g.location = new URLShim(url, g.location); };
  g.history = { pushState: go, replaceState: go };
  g.fetch = (url) => {
    const r = JSON.parse(__read(__join(location.href, String(url))));
    return Promise.resolve({
      ok: r.ok, status: r.ok ? 200 : 404,
      text: () => Promise.resolve(r.body), json: () => Promise.resolve(JSON.parse(r.body))
    });
  };

  g.__boot = (url, tree) => {
    g.location = new URLShim(url);
    const root = build(JSON.parse(tree));
    const html = root.children.find((c) => c.tag === 'html') || root;
    const find = (tag) => html.querySelector(tag) || html.appendChild(new Element(tag));
    const doc = new Target();
    Object.assign(doc, {
      documentElement: html, head: find('head'), body: find('body'), title: '',
      createElement: (tag) => new Element(tag),
      querySelector: (s) => root.querySelector(s),
      querySelectorAll: (s) => root.querySelectorAll(s)
    });
    doc.getElementById = (id) => {
      const stack = [root];
      while (stack.length) { const n = stack.pop(); if (n.attrs.id === id) return n; stack.push(...n.children); }
      return null;
    };
    g.document = doc;
    g.__root = root;
  };
  // roda um timer pendente; devolve false quando nao ha mais
  g.__tick = () => {
    if (!timers.length) return false;
    timers.sort((a, b) => a.ms - b.ms);
    timers.shift().fn();
    return true;
  };
  g.__dump = () => JSON.stringify(dump(g.__root));
  g.__takeFocus = () => { const n = wanted; wanted = 0; return n; };
  g.__type = (nid, value, key) => {
    const target = nodes.get(nid);
    if (!target) return;
    const fire = (type) => {
      const event = { target, key, preventDefault() {} };
      for (let n = target; n; n = n.parentNode) for (const fn of n.on[type] || []) fn(event);
    };
    if (target.value !== value) { target.value = value; fire('input'); }
    if (key) fire('keydown');
  };
  // dispara o clique e devolve o link a seguir, se o JS nao cancelou
  g.__click = (nid) => {
    const target = nodes.get(nid);
    if (!target) return '';
    let stopped = false;
    const event = { target, preventDefault: () => { stopped = true; } };
    for (let n = target; n; n = n.parentNode) for (const fn of n.on.click || []) fn(event);
    const link = target.closest('a[href]');
    return !stopped && link ? link.href : '';
  };
})(globalThis);
