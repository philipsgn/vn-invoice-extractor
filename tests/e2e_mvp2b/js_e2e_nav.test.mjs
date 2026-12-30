import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
const EVIDENCE_NAV_PATH = path.join(
  REPO_ROOT,
  "inference",
  "web_app",
  "static",
  "js",
  "evidence_navigation.js"
);
const INSPECTOR_JS_PATH = path.join(
  REPO_ROOT,
  "inference",
  "web_app",
  "static",
  "js",
  "inspector.js"
);

// ---------------------------------------------------------------------------
// Lightweight Faithful Browser DOM + HTML Micro-Parser + EventTarget Sandbox
// (No jsdom dependency; never mocks out target functions under test.)
// ---------------------------------------------------------------------------

const VOID_TAGS = new Set([
  "area", "base", "br", "col", "embed", "hr", "img", "input",
  "link", "meta", "param", "source", "track", "wbr",
]);

function toKebab(camel) {
  return camel.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
}

function toCamel(kebab) {
  return kebab.replace(/-([a-z0-9])/g, (_, c) => c.toUpperCase());
}

function decodeHtmlEntities(str) {
  return String(str)
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&nbsp;/g, " ");
}

function parseAttributes(rawAttrStr) {
  const attrs = [];
  const re = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let m;
  while ((m = re.exec(rawAttrStr)) !== null) {
    const name = m[1];
    const val = m[2] ?? m[3] ?? m[4] ?? "";
    attrs.push([name, decodeHtmlEntities(val)]);
  }
  return attrs;
}

function parseHtmlIntoChildren(html, ownerDocument, parentEl) {
  parentEl.childNodes = [];
  if (!html) return;
  const stack = [parentEl];
  const tokenRe = /<!--[\s\S]*?-->|<\/?([a-zA-Z0-9:-]+)([^>]*)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(String(html))) !== null) {
    const full = m[0];
    if (full.startsWith("<!--")) continue;
    const tag = m[1];
    const rawAttrs = m[2];
    const textChunk = m[3];

    if (textChunk !== undefined) {
      const node = ownerDocument.createTextNode(decodeHtmlEntities(textChunk));
      stack[stack.length - 1].appendChild(node);
      continue;
    }

    if (full.startsWith("</")) {
      const closeTag = tag.toUpperCase();
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === closeTag) {
          stack.length = i;
          break;
        }
      }
      continue;
    }

    const lowerTag = tag.toLowerCase();
    const selfClosing = rawAttrs.trim().endsWith("/") || VOID_TAGS.has(lowerTag);
    const cleanedAttrs = rawAttrs.replace(/\/\s*$/, "");
    const el = ownerDocument.createElement(lowerTag);
    for (const [k, v] of parseAttributes(cleanedAttrs)) {
      el.setAttribute(k, v);
    }
    stack[stack.length - 1].appendChild(el);
    if (!selfClosing) {
      stack.push(el);
    }
  }
}

class MockTextNode {
  constructor(text, ownerDocument) {
    this.nodeType = 3;
    this.nodeValue = String(text ?? "");
    this.parentNode = null;
    this.ownerDocument = ownerDocument;
  }
  get textContent() {
    return this.nodeValue;
  }
  set textContent(v) {
    this.nodeValue = String(v ?? "");
  }
}

class MockClassList {
  constructor(el) {
    this._el = el;
    this._set = new Set();
  }
  _syncFromString(clsStr) {
    this._set = new Set(String(clsStr || "").split(/\s+/).filter(Boolean));
  }
  _syncToAttr() {
    const val = Array.from(this._set).join(" ");
    this._el._attrs.set("class", val);
  }
  add(...tokens) {
    for (const t of tokens) {
      if (t) this._set.add(String(t));
    }
    this._syncToAttr();
  }
  remove(...tokens) {
    for (const t of tokens) {
      this._set.delete(String(t));
    }
    this._syncToAttr();
  }
  contains(token) {
    return this._set.has(String(token));
  }
  toggle(token, force) {
    const key = String(token);
    if (force === true) {
      this._set.add(key);
      this._syncToAttr();
      return true;
    }
    if (force === false) {
      this._set.delete(key);
      this._syncToAttr();
      return false;
    }
    if (this._set.has(key)) {
      this._set.delete(key);
      this._syncToAttr();
      return false;
    }
    this._set.add(key);
    this._syncToAttr();
    return true;
  }
  toString() {
    return Array.from(this._set).join(" ");
  }
}

function parseSingleSelector(sel) {
  const s = sel.trim();
  const attrMatches = [];
  let rest = s.replace(/\[([^\]]+)\]/g, (_, inner) => {
    const eqIdx = inner.indexOf("=");
    if (eqIdx === -1) {
      attrMatches.push({ name: inner.trim(), op: "exists", value: null });
    } else {
      const name = inner.slice(0, eqIdx).trim();
      let val = inner.slice(eqIdx + 1).trim();
      if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
        val = val.slice(1, -1);
      }
      attrMatches.push({ name, op: "=", value: val });
    }
    return "";
  });

  let id = null;
  const classes = [];
  rest = rest.replace(/#([a-zA-Z0-9_-]+)/g, (_, v) => {
    id = v;
    return "";
  });
  rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, v) => {
    classes.push(v);
    return "";
  });
  const tag = rest.trim() ? rest.trim().toUpperCase() : null;
  return { tag, id, classes, attrMatches };
}

function elementMatchesCompound(el, compound) {
  if (!el || el.nodeType !== 1) return false;
  if (compound.tag && compound.tag !== "*" && el.tagName !== compound.tag) return false;
  if (compound.id && el.id !== compound.id) return false;
  for (const cls of compound.classes) {
    if (!el.classList.contains(cls)) return false;
  }
  for (const attr of compound.attrMatches) {
    const has = el.hasAttribute(attr.name);
    if (!has) return false;
    if (attr.op === "=" && String(el.getAttribute(attr.name)) !== String(attr.value)) {
      return false;
    }
  }
  return true;
}

function elementMatchesSelector(el, selector) {
  return selector
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean)
    .some((branch) => {
      const tokens = branch.split(/\s+/).filter(Boolean);
      if (tokens.length === 0) return false;
      const last = parseSingleSelector(tokens[tokens.length - 1]);
      if (!elementMatchesCompound(el, last)) return false;
      if (tokens.length === 1) return true;
      let cur = el.parentNode;
      let idx = tokens.length - 2;
      while (idx >= 0 && cur) {
        const comp = parseSingleSelector(tokens[idx]);
        if (elementMatchesCompound(cur, comp)) {
          idx -= 1;
        }
        cur = cur.parentNode;
      }
      return idx < 0;
    });
}

class MockElement {
  constructor(tagName, ownerDocument, namespaceURI = null) {
    this.nodeType = 1;
    this.tagName = String(tagName).toUpperCase();
    this.namespaceURI = namespaceURI;
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.childNodes = [];
    this._attrs = new Map();
    this.classList = new MockClassList(this);
    this._listeners = new Map();
    this._value = "";
    this.disabled = false;
    this.checked = false;
    this.scrollCalls = [];
    this.focusCalls = 0;

    const styleMap = {};
    this.style = new Proxy(styleMap, {
      get(target, prop) {
        if (prop === "setProperty") return (k, v) => { target[k] = String(v); };
        if (prop === "getPropertyValue") return (k) => target[k] || "";
        return target[prop] || "";
      },
      set(target, prop, val) {
        target[prop] = val;
        return true;
      },
    });

    const self = this;
    this.dataset = new Proxy(
      {},
      {
        get(_, prop) {
          return self.getAttribute(`data-${toKebab(String(prop))}`) ?? undefined;
        },
        set(_, prop, val) {
          self.setAttribute(`data-${toKebab(String(prop))}`, String(val));
          return true;
        },
        has(_, prop) {
          return self.hasAttribute(`data-${toKebab(String(prop))}`);
        },
      }
    );
  }

  get children() {
    return this.childNodes.filter((n) => n.nodeType === 1);
  }

  get id() {
    return this._attrs.get("id") || "";
  }
  set id(v) {
    this.setAttribute("id", String(v));
  }

  get className() {
    return this.classList.toString();
  }
  set className(v) {
    this.setAttribute("class", String(v));
  }

  get value() {
    if (this.tagName === "SELECT" && this._value === "") {
      const opts = this.querySelectorAll("option");
      const selected = opts.find((o) => o.hasAttribute("selected")) || opts[0];
      if (selected) {
        return selected.hasAttribute("value") ? selected.getAttribute("value") : selected.textContent;
      }
    }
    return this._value;
  }
  set value(v) {
    this._value = String(v ?? "");
    this._attrs.set("value", this._value);
  }

  get src() {
    return this.getAttribute("src") || "";
  }
  set src(v) {
    this.setAttribute("src", String(v ?? ""));
  }

  get textContent() {
    return this.childNodes.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this.childNodes = [];
    if (v !== null && v !== undefined && String(v) !== "") {
      this.appendChild(this.ownerDocument.createTextNode(String(v)));
    }
  }

  get innerHTML() {
    return this.childNodes
      .map((c) => {
        if (c.nodeType === 3) return c.nodeValue;
        const attrs = Array.from(c._attrs.entries())
          .map(([k, val]) => ` ${k}="${String(val).replace(/"/g, "&quot;")}"`)
          .join("");
        const tag = c.tagName.toLowerCase();
        if (VOID_TAGS.has(tag)) return `<${tag}${attrs}>`;
        return `<${tag}${attrs}>${c.innerHTML}</${tag}>`;
      })
      .join("");
  }
  set innerHTML(html) {
    parseHtmlIntoChildren(html, this.ownerDocument, this);
  }

  setAttribute(name, val) {
    const key = String(name);
    const strVal = String(val ?? "");
    this._attrs.set(key, strVal);
    if (key === "class") {
      this.classList._syncFromString(strVal);
    } else if (key === "value") {
      this._value = strVal;
    } else if (key === "disabled") {
      this.disabled = strVal !== "false";
    }
  }

  getAttribute(name) {
    const key = String(name);
    return this._attrs.has(key) ? this._attrs.get(key) : null;
  }

  hasAttribute(name) {
    return this._attrs.has(String(name));
  }

  removeAttribute(name) {
    const key = String(name);
    this._attrs.delete(key);
    if (key === "class") this.classList._syncFromString("");
    if (key === "disabled") this.disabled = false;
  }

  appendChild(child) {
    if (child && child._isFragment) {
      for (const item of [...child.childNodes]) {
        this.appendChild(item);
      }
      child.childNodes = [];
      return child;
    }
    if (child.parentNode) {
      child.parentNode.removeChild(child);
    }
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }

  removeChild(child) {
    const idx = this.childNodes.indexOf(child);
    if (idx !== -1) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }

  replaceChildren(...nodes) {
    this.childNodes = [];
    for (const n of nodes) {
      this.appendChild(n);
    }
  }

  querySelectorAll(selector) {
    const results = [];
    const walk = (node) => {
      for (const ch of node.childNodes) {
        if (ch.nodeType === 1) {
          if (elementMatchesSelector(ch, selector)) results.push(ch);
          walk(ch);
        }
      }
    };
    walk(this);
    return results;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  closest(selector) {
    let cur = this;
    while (cur && cur.nodeType === 1) {
      if (elementMatchesSelector(cur, selector)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }

  scrollIntoView(opts) {
    this.scrollCalls.push(opts === undefined ? {} : opts);
  }

  focus() {
    this.focusCalls += 1;
    if (this.ownerDocument) {
      this.ownerDocument.activeElement = this;
    }
  }

  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }

  removeEventListener(type, fn) {
    const arr = this._listeners.get(type);
    if (!arr) return;
    const idx = arr.indexOf(fn);
    if (idx !== -1) arr.splice(idx, 1);
  }

  dispatchEvent(evt) {
    const eventObj = typeof evt === "string" ? { type: evt } : evt;
    eventObj.target = eventObj.target || this;
    let stopped = false;
    eventObj.preventDefault = eventObj.preventDefault || (() => {});
    const origStop = eventObj.stopPropagation;
    eventObj.stopPropagation = () => {
      stopped = true;
      if (typeof origStop === "function") origStop.call(eventObj);
    };

    const bubbles = eventObj.bubbles !== false;
    let cur = this;
    while (cur && cur.nodeType === 1 && !stopped) {
      eventObj.currentTarget = cur;
      const inlineProp = cur[`on${eventObj.type}`];
      if (typeof inlineProp === "function") {
        inlineProp.call(cur, eventObj);
      } else {
        const inlineCode = cur.getAttribute(`on${eventObj.type}`);
        if (inlineCode && this.ownerDocument && typeof this.ownerDocument._evalInline === "function") {
          this.ownerDocument._evalInline(inlineCode, eventObj, cur);
        }
      }
      const handlers = [...(cur._listeners.get(eventObj.type) || [])];
      for (const fn of handlers) {
        const res = fn.call(cur, eventObj);
        if (res && typeof res.then === "function" && this.ownerDocument) {
          this.ownerDocument._trackAsyncResult(res);
        }
      }
      if (!bubbles) break;
      cur = cur.parentNode;
    }
    return true;
  }

  click() {
    this.dispatchEvent({ type: "click", target: this, bubbles: true });
  }
}

class MockDocument {
  constructor() {
    this.documentElement = new MockElement("html", this);
    this.body = new MockElement("body", this);
    this.documentElement.appendChild(this.body);
    this.activeElement = this.body;
    this.readyState = "loading";
    this._listeners = new Map();
    this._pendingAsyncResults = [];
    this._asyncErrors = [];
    this._evalInline = null;
  }
  _trackAsyncResult(promise) {
    const tracked = Promise.resolve(promise).catch((err) => {
      this._asyncErrors.push(err);
    });
    this._pendingAsyncResults.push(tracked);
  }
  createElement(tag) {
    return new MockElement(tag, this);
  }
  createElementNS(ns, tag) {
    return new MockElement(tag, this, ns);
  }
  createTextNode(txt) {
    return new MockTextNode(txt, this);
  }
  createDocumentFragment() {
    return {
      _isFragment: true,
      childNodes: [],
      appendChild(n) {
        if (n.parentNode) n.parentNode.removeChild(n);
        this.childNodes.push(n);
        return n;
      },
    };
  }
  getElementById(id) {
    return this.body.querySelector(`#${id}`);
  }
  querySelector(sel) {
    return this.body.querySelector(sel);
  }
  querySelectorAll(sel) {
    return this.body.querySelectorAll(sel);
  }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const arr = this._listeners.get(type);
    if (!arr) return;
    const idx = arr.indexOf(fn);
    if (idx !== -1) arr.splice(idx, 1);
  }
  dispatchEvent(evt) {
    const eventObj = typeof evt === "string" ? { type: evt } : evt;
    if (eventObj.type === "DOMContentLoaded") {
      this.readyState = "interactive";
    }
    for (const fn of [...(this._listeners.get(eventObj.type) || [])]) {
      const res = fn(eventObj);
      if (res && typeof res.then === "function") {
        this._trackAsyncResult(res);
      }
    }
    return true;
  }
  async dispatchEventAsync(evt) {
    const eventObj = typeof evt === "string" ? { type: evt } : evt;
    if (eventObj.type === "DOMContentLoaded") {
      this.readyState = "interactive";
    }
    const pending = [];
    for (const fn of [...(this._listeners.get(eventObj.type) || [])]) {
      const res = fn(eventObj);
      if (res && typeof res.then === "function") {
        pending.push(res);
      }
    }
    await Promise.all(pending);
    if (this._pendingAsyncResults.length > 0) {
      await Promise.all(this._pendingAsyncResults.splice(0));
    }
    if (this._asyncErrors.length > 0) {
      throw this._asyncErrors.shift();
    }
    return true;
  }
}

function createInspectorDomScaffold(doc) {
  const mk = (tag, id, attrs = {}) => {
    const el = doc.createElement(tag);
    if (id) el.id = id;
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    return el;
  };

  const main = mk("div", "inspector-main");
  const canvasPane = mk("div", "inspector-canvas-pane");
  const viewport = mk("div", "canvas-viewport");
  const img = mk("img", "active-doc-img", { class: "invoice-preview-card" });
  const svg = doc.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.id = "dynamic-bbox-svg";
  svg.setAttribute("viewBox", "0 0 1000 1000");
  svg.setAttribute("preserveAspectRatio", "none");
  viewport.appendChild(img);
  viewport.appendChild(svg);

  const pageIndicator = mk("span", "page-num-indicator");
  pageIndicator.textContent = "1 / 1";
  const zoomText = mk("span", "zoom-level-text");
  zoomText.textContent = "100%";
  const btnToggleBbox = mk("button", "btn-toggle-bbox");
  canvasPane.appendChild(viewport);
  canvasPane.appendChild(pageIndicator);
  canvasPane.appendChild(zoomText);
  canvasPane.appendChild(btnToggleBbox);

  const dataPane = mk("div", "inspector-data-pane");
  const lockedBanner = mk("div", "inspector-locked-version-banner", { style: "display:none;" });

  const workslopPanel = mk("section", "workslop-guard-panel");
  const runSummary = mk("div", "workslop-run-summary");
  const claimsList = mk("div", "workslop-claims-list");
  const evidenceDetail = mk("div", "workslop-evidence-detail");
  const excerptFallback = mk("div", "workslop-excerpt-fallback");
  workslopPanel.appendChild(runSummary);
  workslopPanel.appendChild(claimsList);
  workslopPanel.appendChild(evidenceDetail);
  workslopPanel.appendChild(mk("div", "workslop-source-tables"));
  workslopPanel.appendChild(excerptFallback);

  const krPanel = mk("div", "knowledge-reader-panel", { style: "display:none;" });
  krPanel.appendChild(mk("span", "kr-type-badge"));
  krPanel.appendChild(mk("span", "kr-stats-badge"));
  krPanel.appendChild(mk("select", "kr-category-override"));
  krPanel.appendChild(mk("div", "kr-analyst-summary"));
  krPanel.appendChild(mk("div", "kr-headings-list"));
  krPanel.appendChild(mk("div", "kr-tables-container"));
  const krReader = mk("div", "kr-text-reader");
  krReader.appendChild(mk("div", "kr-full-text"));
  krPanel.appendChild(krReader);

  const invPanel = mk("div", "invoice-inspector-panel");
  invPanel.appendChild(mk("span", "disp-inv-no"));
  invPanel.appendChild(mk("span", "disp-conf-pill"));
  invPanel.appendChild(mk("input", "disp-vendor-name", { class: "editable-field" }));
  invPanel.appendChild(mk("input", "disp-seller-tax", { class: "editable-field" }));
  invPanel.appendChild(mk("input", "disp-date", { class: "editable-field" }));
  invPanel.appendChild(mk("input", "disp-grand-total", { class: "editable-field" }));
  invPanel.appendChild(mk("button", "btn-approve-doc"));
  invPanel.appendChild(mk("button", "btn-reject-doc"));
  const table = doc.createElement("table");
  const tbody = mk("tbody", "line-items-tbody");
  table.appendChild(tbody);
  invPanel.appendChild(table);
  invPanel.appendChild(mk("div", "validations-list"));
  invPanel.appendChild(mk("div", "advisory-notes-list"));
  invPanel.appendChild(mk("div", "sec-audit"));

  dataPane.appendChild(lockedBanner);
  dataPane.appendChild(workslopPanel);
  dataPane.appendChild(krPanel);
  dataPane.appendChild(invPanel);

  main.appendChild(canvasPane);
  main.appendChild(dataPane);
  doc.body.appendChild(main);
  return { doc, svg, tbody, krPanel, invPanel, workslopPanel, claimsList, evidenceDetail };
}

function loadWorkslopNav() {
  assert.ok(
    fs.existsSync(EVIDENCE_NAV_PATH),
    `Missing ${EVIDENCE_NAV_PATH} (expected from M2)`
  );
  delete require.cache[require.resolve(EVIDENCE_NAV_PATH)];
  return require(EVIDENCE_NAV_PATH);
}

function createInspectorVmSandbox({
  wsId = "ws_1",
  docId = "doc_draft",
  runId = "vrun_1",
  lockedVersion = null,
  claimId = null,
  evidenceId = null,
  reducedMotion = false,
  search = "",
  fetchImpl = null,
} = {}) {
  assert.ok(fs.existsSync(EVIDENCE_NAV_PATH), `Missing ${EVIDENCE_NAV_PATH}`);
  assert.ok(fs.existsSync(INSPECTOR_JS_PATH), `Missing ${INSPECTOR_JS_PATH}`);

  const doc = new MockDocument();
  createInspectorDomScaffold(doc);
  const fetchCalls = [];
  const toastCalls = [];

  const defaultFetch = async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), opts });
    if (fetchImpl) return fetchImpl(String(url), opts);
    return {
      ok: true,
      status: 200,
      headers: { get: () => null },
      json: async () => ({ success: true, data: {} }),
      blob: async () => new Uint8Array([0x89, 0x50, 0x4e, 0x47]),
    };
  };

  const windowListeners = new Map();

  const sandbox = {
    document: doc,
    console,
    setTimeout,
    clearTimeout,
    requestAnimationFrame: (cb) => setTimeout(() => cb(Date.now()), 0),
    cancelAnimationFrame: (id) => clearTimeout(id),
    alert: () => {},
    prompt: () => "",
    addEventListener: (type, fn) => {
      if (!windowListeners.has(type)) windowListeners.set(type, []);
      windowListeners.get(type).push(fn);
    },
    removeEventListener: (type, fn) => {
      const arr = windowListeners.get(type);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx !== -1) arr.splice(idx, 1);
    },
    dispatchEvent: (evt) => {
      const eventObj = typeof evt === "string" ? { type: evt } : evt;
      for (const fn of [...(windowListeners.get(eventObj.type) || [])]) {
        const res = fn(eventObj);
        if (res && typeof res.then === "function") {
          doc._trackAsyncResult(res);
        }
      }
      return true;
    },
    URLSearchParams,
    URL: {
      createObjectURL: () => "blob:mock-preview-url",
      revokeObjectURL: () => {},
    },
    navigator: {
      clipboard: { writeText: async () => {} },
    },
    fetch: defaultFetch,
    showToast: (msg, type) => {
      toastCalls.push({ msg, type });
    },
    INSPECTOR_WS_ID: wsId,
    INSPECTOR_DOC_ID: docId,
    INSPECTOR_RUN_ID: runId,
    INSPECTOR_LOCKED_VERSION: lockedVersion,
    INSPECTOR_CLAIM_ID: claimId,
    INSPECTOR_EVIDENCE_ID: evidenceId,
    matchMedia: (q) => ({
      matches: Boolean(reducedMotion && String(q).includes("prefers-reduced-motion")),
      media: q,
    }),
    location: {
      href: `http://localhost/workspaces/${wsId}/documents/${docId}/inspector${search}`,
      search,
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;

  const ctx = vm.createContext(sandbox);
  doc._evalInline = (code, evt, el) => {
    const fn = vm.runInContext(`(function(event){ ${code} })`, ctx);
    return fn.call(el, evt);
  };
  const navCode = fs.readFileSync(EVIDENCE_NAV_PATH, "utf-8");
  const inspCode = fs.readFileSync(INSPECTOR_JS_PATH, "utf-8");
  vm.runInContext(navCode, ctx, { filename: EVIDENCE_NAV_PATH });
  vm.runInContext(inspCode, ctx, { filename: INSPECTOR_JS_PATH });

  const readInspectorState = () => vm.runInContext("InspectorState", ctx);
  return { ctx, doc, fetchCalls, toastCalls, readInspectorState };
}

async function flushMicrotasks(rounds = 8, doc = null) {
  for (let i = 0; i < rounds; i++) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  if (doc) {
    if (doc._pendingAsyncResults.length > 0) {
      await Promise.all(doc._pendingAsyncResults.splice(0));
    }
    if (doc._asyncErrors.length > 0) {
      throw doc._asyncErrors.shift();
    }
  }
}

// ---------------------------------------------------------------------------
// Tier 1 — Core R2 Contracts (T1-R2-01 .. T1-R2-06)
// ---------------------------------------------------------------------------

test("T1-R2-01: PDF Multi-Page Preview & Focus Pulse (1-based page -> 0-based /preview)", async () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { svg } = createInspectorDomScaffold(doc);
  const loadedPages = [];
  const state = { currentPage: 0, totalPages: 3 };

  const res = await nav.focusPdfOrImageBBox(
    {
      document: doc,
      svgEl: svg,
      state,
      loadPageFn: async (pageIdx) => {
        loadedPages.push(pageIdx);
        state.currentPage = pageIdx;
        doc.getElementById("page-num-indicator").textContent = `${pageIdx + 1} / ${state.totalPages}`;
        return true;
      },
    },
    { kind: "bbox", page: 2, bbox_0_1000: [120, 240, 620, 310], field: "total_amount" }
  );

  assert.equal(res.focused, true);
  assert.deepEqual(loadedPages, [1]);
  assert.equal(doc.getElementById("page-num-indicator").textContent, "2 / 3");
  const rect = svg.querySelector('rect[data-evidence-focus="true"]');
  assert.ok(rect, "Expected focused <rect> inside #dynamic-bbox-svg");
  assert.equal(rect.getAttribute("x"), "120");
  assert.equal(rect.getAttribute("y"), "240");
  assert.equal(rect.getAttribute("width"), "500");
  assert.equal(rect.getAttribute("height"), "70");
  assert.ok(rect.classList.contains("bbox-focus-pulse"));
  assert.ok(rect.scrollCalls.length >= 1, "Expected scrollIntoView on focused <rect>");
});

test("T1-R2-02: Image BBox Focus Pulse & Dict/List Normalization", async () => {
  const nav = loadWorkslopNav();
  const normList = nav.normalizeBBoxLocator([50, 150, 280, 190], 1);
  const normDict = nav.normalizeBBoxLocator({ page: 1, bbox: [50, 80, 300, 130] }, 1);
  assert.deepEqual(normList, { kind: "bbox", page: 1, bbox_0_1000: [50, 150, 280, 190] });
  assert.deepEqual(normDict, { kind: "bbox", page: 1, bbox_0_1000: [50, 80, 300, 130] });

  const doc = new MockDocument();
  const { svg } = createInspectorDomScaffold(doc);
  const res = await nav.focusPdfOrImageBBox(
    { document: doc, svgEl: svg, state: { currentPage: 0, totalPages: 1 } },
    normDict
  );
  assert.equal(res.focused, true);
  const rect = svg.querySelector("rect.bbox-focus-pulse");
  assert.ok(rect);
  assert.equal(rect.getAttribute("x"), "50");
  assert.equal(rect.getAttribute("y"), "80");
  assert.equal(rect.getAttribute("width"), "250");
  assert.equal(rect.getAttribute("height"), "50");
});

test("T1-R2-03: Structured Table Cell Navigation (table_1)", () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { krPanel } = createInspectorDomScaffold(doc);
  const container = krPanel.querySelector("#kr-tables-container");
  container.innerHTML = `
    <table data-table-id="table_1">
      <thead><tr><th>Chỉ tiêu</th><th>Q1/2026</th></tr></thead>
      <tbody>
        <tr data-table-id="table_1" data-row="1">
          <td data-table-id="table_1" data-row="1" data-column="0">Doanh thu</td>
          <td data-table-id="table_1" data-row="1" data-column="1">8 tỷ</td>
        </tr>
        <tr data-table-id="table_1" data-row="2">
          <td data-table-id="table_1" data-row="2" data-column="0">Lợi nhuận</td>
          <td data-table-id="table_1" data-row="2" data-column="1">1.2 tỷ</td>
        </tr>
      </tbody>
    </table>`;

  const res = nav.navigateToTableCell(doc.body, {
    kind: "table_cell",
    table_id: "table_1",
    row: 2,
    column: 1,
    header_path: ["Lợi nhuận", "Q1/2026"],
  });

  assert.equal(res.found, true);
  assert.equal(res.fallbackRequired, false);
  assert.ok(
    typeof res.headerPathText === "string" &&
      res.headerPathText.includes("Lợi nhuận") &&
      res.headerPathText.includes("Q1/2026"),
    `Expected headerPathText to include both header segments, got ${res.headerPathText}`
  );
  assert.ok(res.element.classList.contains("cell-focus-pulse"));
  assert.equal(res.element.getAttribute("data-evidence-focused"), "true");
  assert.equal(res.element.textContent, "1.2 tỷ");
  assert.ok(res.element.scrollCalls.length >= 1);
});

test("T1-R2-04: Line-Item Table Cell Navigation (line_items)", () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { tbody } = createInspectorDomScaffold(doc);
  tbody.innerHTML = `
    <tr id="line-item-row-0" data-table-id="line_items" data-row="1">
      <td data-table-id="line_items" data-row="1" data-column="description">Tư vấn</td>
      <td data-table-id="line_items" data-row="1" data-column="total_amount">10.000.000</td>
    </tr>
    <tr id="line-item-row-1" data-table-id="line_items" data-row="2">
      <td data-table-id="line_items" data-row="2" data-column="description">Dịch vụ cloud</td>
      <td data-table-id="line_items" data-row="2" data-column="total_amount">50.000.000</td>
    </tr>`;

  const res = nav.navigateToTableCell(doc.body, {
    kind: "table_cell",
    table_id: "line_items",
    row: 2,
    column: "total_amount",
    header_path: ["Dịch vụ cloud", "Thành tiền"],
  });

  assert.equal(res.found, true);
  assert.ok(
    typeof res.headerPathText === "string" &&
      res.headerPathText.includes("Dịch vụ cloud") &&
      res.headerPathText.includes("Thành tiền"),
    `Expected headerPathText to include both header segments, got ${res.headerPathText}`
  );
  assert.equal(res.element.textContent, "50.000.000");
  assert.ok(res.element.classList.contains("cell-focus-pulse"));
});

test("T1-R2-05: Non-BMP Unicode -> UTF-16 Offset Mapping (page_text)", () => {
  const nav = loadWorkslopNav();
  const page2Text = "📊 Doanh thu đạt 8 tỷ VND 🚀";
  const resolved = nav.resolveScopeText(
    { pages: [{ page: 1, text: "Trang 1" }, { page: 2, text: page2Text }] },
    { kind: "paragraph", page: 2, text_scope: "page_text", start: 16, end: 24 }
  );
  assert.equal(resolved, page2Text);
  assert.equal(nav.codePointToUtf16Index(page2Text, 16), 17);
  assert.equal(nav.codePointToUtf16Index(page2Text, 24), 25);
  assert.equal(nav.sliceByCodePoints(page2Text, 16, 24), "8 tỷ VND");

  const doc = new MockDocument();
  const container = doc.createElement("div");
  const out = nav.renderTextSpanOrExcerpt(
    container,
    resolved,
    { kind: "paragraph", page: 2, text_scope: "page_text", start: 16, end: 24 },
    "8 tỷ VND"
  );
  assert.equal(out.mode, "span");
  assert.equal(out.highlightedText, "8 tỷ VND");
  const mark = container.querySelector("mark.evidence-span-focus");
  assert.ok(mark);
  assert.equal(mark.textContent, "8 tỷ VND");
  assert.equal(container.textContent, page2Text);
});

test("T1-R2-06: Excerpt Fallback Card When Geometry Missing", () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { svg } = createInspectorDomScaffold(doc);
  const cardHost = doc.getElementById("workslop-excerpt-fallback");

  const out = nav.renderTextSpanOrExcerpt(
    cardHost,
    "",
    { kind: "field", page: 1, field: "revenue" },
    "Doanh thu thuần: 8 tỷ VND",
    { sourceVersion: 2 }
  );
  assert.equal(out.mode, "excerpt_fallback");
  assert.equal(svg.querySelectorAll("rect").length, 0);
  const card = cardHost.querySelector('[data-testid="excerpt-fallback-card"]');
  assert.ok(card, "Expected Excerpt Fallback Card [data-testid='excerpt-fallback-card']");
  assert.match(card.textContent, /Doanh thu thuần: 8 tỷ VND/);
  assert.match(card.textContent, /v2|2/);
});

// ---------------------------------------------------------------------------
// Tier 2 — R2 Boundary & Corner Cases (T2-R2-01 .. T2-R2-09)
// ---------------------------------------------------------------------------

test("T2-R2-01: Non-BMP at Index 0", () => {
  const nav = loadWorkslopNav();
  const text = "📊 Doanh thu";
  assert.equal(nav.codePointToUtf16Index(text, 0), 0);
  assert.equal(nav.codePointToUtf16Index(text, 1), 2);
  assert.equal(nav.sliceByCodePoints(text, 0, 1), "📊");
  assert.equal(nav.sliceByCodePoints(text, 2, 11), "Doanh thu");
});

test("T2-R2-02: Multiple Non-BMP in Middle", () => {
  const nav = loadWorkslopNav();
  const text = "Mục 🧾 chi phí 🏢 quý 1";
  assert.equal(nav.codePointToUtf16Index(text, 14), 15);
  assert.equal(nav.codePointToUtf16Index(text, 16), 18);
  assert.equal(nav.codePointToUtf16Index(text, 21), 23);
  assert.equal(nav.sliceByCodePoints(text, 14, 21), "🏢 quý 1");
  assert.equal(nav.sliceByCodePoints(text, 16, 21), "quý 1");
});

test("T2-R2-03: Non-BMP at End of String", () => {
  const nav = loadWorkslopNav();
  const text = "Tổng: 100đ 🎯";
  assert.equal(nav.sliceByCodePoints(text, 6, 10), "100đ");
  assert.equal(nav.sliceByCodePoints(text, 11, 12), "🎯");
  assert.equal(nav.codePointToUtf16Index(text, 12), text.length);
  assert.equal(text.length, 13);
});

test("T2-R2-04: Out-of-Range / Negative / Reversed Code-Point Indices", () => {
  const nav = loadWorkslopNav();
  const text = "📊 ABC";
  assert.equal(nav.codePointToUtf16Index(text, -3), 0);
  assert.equal(nav.codePointToUtf16Index(text, 999), text.length);
  assert.equal(nav.sliceByCodePoints(text, 99, 105), "");
  assert.equal(nav.sliceByCodePoints(text, 3, 2), "");
  assert.equal(nav.sliceByCodePoints(text, 2, 999), "ABC");

  const doc = new MockDocument();
  const host = doc.createElement("div");
  const out = nav.renderTextSpanOrExcerpt(host, text, { start: 99, end: 105 }, "ABC");
  assert.equal(out.mode, "excerpt_fallback");

  const hostRev = doc.createElement("div");
  const outRev = nav.renderTextSpanOrExcerpt(hostRev, text, { start: 4, end: 1 }, "ABC");
  assert.equal(outRev.mode, "excerpt_fallback");
});

test("T2-R2-05-JS: Out-of-Bounds PDF /preview?page= Triggers Safe Fallback", async () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { svg } = createInspectorDomScaffold(doc);
  const res = await nav.focusPdfOrImageBBox(
    {
      document: doc,
      svgEl: svg,
      state: { currentPage: 0, totalPages: 2 },
      loadPageFn: async () => false,
    },
    { kind: "bbox", page: 99, bbox_0_1000: [10, 10, 100, 100] }
  );
  assert.equal(res.focused, false);
  assert.equal(res.fallbackRequired, true);
  assert.equal(svg.querySelectorAll("rect").length, 0);
});

test("T2-R2-06: Missing Geometry + Unresolved text_scope Renders Excerpt Fallback", () => {
  const nav = loadWorkslopNav();
  assert.equal(
    nav.resolveScopeText({ pages: [{ page: 1, text: "Trang 1" }] }, { page: 3, text_scope: "page_text" }),
    ""
  );
  assert.equal(nav.resolveScopeText("{malformed", { page: 1, text_scope: "page_text" }), "");

  const doc = new MockDocument();
  const host = doc.createElement("div");
  const out = nav.renderTextSpanOrExcerpt(
    host,
    "",
    { kind: "paragraph", page: 3, text_scope: "page_text", start: 4, end: 12 },
    "Lợi nhuận đạt 1,5 tỷ",
    { sourceVersion: 1 }
  );
  assert.equal(out.mode, "excerpt_fallback");
  const card = host.querySelector('[data-testid="excerpt-fallback-card"]');
  assert.ok(card);
  assert.match(card.textContent, /Lợi nhuận đạt 1,5 tỷ/);
  assert.match(card.textContent, /4.*12/);
  assert.match(card.textContent, /3/);
});

test("T2-R2-07-JS: prefers-reduced-motion Uses behavior='auto' on scrollIntoView", async () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { svg } = createInspectorDomScaffold(doc);
  const res = await nav.focusPdfOrImageBBox(
    {
      document: doc,
      svgEl: svg,
      state: { currentPage: 0, totalPages: 1 },
      reducedMotion: true,
    },
    { kind: "bbox", page: 1, bbox_0_1000: [10, 20, 200, 120] }
  );
  assert.equal(res.focused, true);
  const rect = svg.querySelector("rect.bbox-focus-pulse");
  assert.ok(rect);
  assert.equal(rect.scrollCalls[0]?.behavior, "auto");
});

test("T2-R2-08: Unmatched Table Cell Clears Prior Pulses & Returns fallbackRequired", () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const { krPanel } = createInspectorDomScaffold(doc);
  const container = krPanel.querySelector("#kr-tables-container");
  container.innerHTML = `<table data-table-id="table_1"><tbody><tr data-table-id="table_1" data-row="1"><td class="cell-focus-pulse" data-evidence-focused="true" data-table-id="table_1" data-row="1" data-column="0">X</td></tr></tbody></table>`;

  const res = nav.navigateToTableCell(doc.body, {
    kind: "table_cell",
    table_id: "table_99",
    row: 9,
    column: 4,
    header_path: ["Mục X", "2026"],
  });
  assert.equal(res.found, false);
  assert.equal(res.fallbackRequired, true);
  assert.ok(
    typeof res.headerPathText === "string" &&
      res.headerPathText.includes("Mục X") &&
      res.headerPathText.includes("2026"),
    `Expected headerPathText to include both header segments, got ${res.headerPathText}`
  );
  assert.equal(doc.querySelectorAll(".cell-focus-pulse").length, 0);
});

test("T2-R2-09: XSS in Source Text & Excerpt Is Strictly Escaped", () => {
  const nav = loadWorkslopNav();
  const doc = new MockDocument();
  const host1 = doc.createElement("div");
  const src = "Đạt <script>window.__xss=1</script> 8 tỷ";
  const start = Array.from("Đạt <script>window.__xss=1</script> ").length;
  const end = start + Array.from("8 tỷ").length;
  const spanRes = nav.renderTextSpanOrExcerpt(host1, src, { start, end }, "8 tỷ");
  assert.equal(spanRes.mode, "span");
  assert.equal(host1.querySelectorAll("script").length, 0);
  assert.ok(host1.textContent.includes("<script>window.__xss=1</script>"));

  const host2 = doc.createElement("div");
  const fbRes = nav.renderTextSpanOrExcerpt(host2, "", { kind: "field" }, "<img src=x onerror=alert(1)>");
  assert.equal(fbRes.mode, "excerpt_fallback");
  assert.equal(host2.querySelectorAll("img").length, 0);
  assert.ok(host2.textContent.includes("<img src=x onerror=alert(1)>"));
});

// ---------------------------------------------------------------------------
// Tier 3 — Full Inspector.js Integration via node:vm (T3-JS-01, T3-JS-02)
// ---------------------------------------------------------------------------

test("T3-JS-01: Full inspector.js Run Load, 3 Verdicts, Locked Source Opening, Claim Review & Toast Safety", async () => {
  const runPayload = {
    id: "vrun_1",
    workspace_id: "ws_1",
    draft_document_id: "doc_draft",
    draft_version: 1,
    reference_manifest: [{ document_id: "doc_ref", source_version: 1 }],
    summary: { total_claims: 3, supported_count: 1, contradicted_count: 1, unverified_count: 1 },
    claims: [
      {
        id: "clm_1",
        ordinal: 1,
        claim_text: "Doanh thu đạt 8,2 tỷ VND",
        verdict: "Supported",
        severity: "LOW",
        reason_code: "NUMERIC_VERIFIED",
        explanation: "Khớp BCTC v1",
        review_status: "pending",
        review_note: "",
        evidences: [
          {
            id: "cev_1",
            source_document_id: "doc_ref",
            source_version: 1,
            locator: { kind: "table_cell", table_id: "table_1", row: 1, column: 1, header_path: ["Doanh thu", "Q1"] },
            excerpt: "8,2 tỷ VND",
          },
        ],
      },
      {
        id: "clm_2",
        ordinal: 2,
        claim_text: "Lợi nhuận tăng 14 điểm phần trăm",
        verdict: "Contradicted",
        severity: "CRITICAL",
        reason_code: "PERCENT_VS_PP_MISMATCH",
        explanation: "Nguồn ghi 14% thay vì 14 điểm phần trăm",
        review_status: "pending",
        review_note: "",
        evidences: [
          {
            id: "cev_2",
            source_document_id: "doc_ref",
            source_version: 1,
            locator: { kind: "bbox", page: 2, bbox_0_1000: [100, 200, 400, 250] },
            excerpt: "Biên lợi nhuận 14%",
          },
        ],
      },
      {
        id: "clm_3",
        ordinal: 3,
        claim_text: "Chi phí marketing 200 triệu",
        verdict: "Unverified",
        severity: "MEDIUM",
        reason_code: "INSUFFICIENT_EVIDENCE",
        explanation: "Chưa tìm thấy bằng chứng",
        review_status: "pending",
        review_note: "",
        evidences: [],
      },
    ],
  };

  const { ctx, doc, fetchCalls } = createInspectorVmSandbox({
    wsId: "ws_1",
    docId: "doc_draft",
    runId: "vrun_1",
    claimId: "clm_2",
    evidenceId: "cev_2",
    fetchImpl: async (url, opts) => {
      if (url.includes("/verification/runs/vrun_1/sources/doc_ref")) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          json: async () => ({
            success: true,
            data: {
              run_id: "vrun_1",
              document_id: "doc_ref",
              source_version: 1,
              is_locked_version: true,
              document: { id: "doc_ref", filename: "bctc.pdf", page_count: 2, current_version: 2 },
              extraction: {
                version: 1,
                is_current: 0,
                raw_json: JSON.stringify({
                  tables: [{ table_id: "table_1", rows: [["Chỉ tiêu", "Q1"], ["Doanh thu", "8,2 tỷ VND"]] }],
                }),
              },
              line_items: [],
              evidence_units: [],
            },
          }),
        };
      }
      if (url.includes("/verification/runs/vrun_1")) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          json: async () => ({ success: true, data: runPayload }),
        };
      }
      if (url.includes("/verification/claims/clm_2/review") && opts.method === "POST") {
        const body = JSON.parse(opts.body);
        runPayload.claims[1].review_status = body.review_status;
        runPayload.claims[1].review_note = body.review_note || "";
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          json: async () => ({
            success: true,
            data: { ...runPayload.claims[1] },
          }),
        };
      }
      if (url.includes("/extraction")) {
        const isLocked = url.includes("version=1");
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          json: async () => ({
            success: true,
            data: {
              extraction: { id: "ext_1", version: 1, is_current: isLocked ? 0 : 1, raw_json: "{}" },
              entities_bbox: {},
              line_items: [],
              validations: [],
              is_locked_version: isLocked,
              document: { id: isLocked ? "doc_ref" : "doc_draft", page_count: 2, current_version: isLocked ? 2 : 1 },
            },
          }),
        };
      }
      if (url.includes("/preview")) {
        return {
          ok: true,
          status: 200,
          headers: { get: (k) => (k.toLowerCase() === "x-total-pages" ? "2" : null) },
          json: async () => ({}),
          blob: async () => new Uint8Array([0x89, 0x50, 0x4e, 0x47]),
        };
      }
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ success: true, data: {} }) };
    },
  });

  // Trigger DOMContentLoaded and await async listener completion
  await doc.dispatchEventAsync({ type: "DOMContentLoaded" });
  await flushMicrotasks(8, doc);

  // Toast safety check: window.showToast must remain functional with 2 arguments and no recursion/shadowing crash
  assert.equal(typeof ctx.showToast, "function");
  assert.doesNotThrow(() => ctx.showToast("ok", "success"));

  const panel = doc.getElementById("workslop-guard-panel");
  const panelText = panel.textContent;
  const panelHtml = panel.innerHTML;
  assert.match(panelText, /Supported/);
  assert.match(panelText, /Contradicted/);
  assert.match(panelText, /Unverified/);
  assert.match(panelText, /PERCENT_VS_PP_MISMATCH/);
  assert.match(panelText, /CRITICAL/i);
  assert.match(panelText, /Nguồn ghi 14% thay vì 14 điểm phần trăm|Khớp BCTC v1/);
  assert.ok(
    /pending|chờ duyệt|chờ soát xét/i.test(panelText) || panelHtml.includes("pending"),
    "Expected review_status rendering in #workslop-guard-panel"
  );

  assert.ok(
    fetchCalls.some((c) => c.url.includes("/verification/runs/vrun_1")),
    "Expected inspector.js to fetch GET /verification/runs/vrun_1"
  );

  // Ensure clm_2 is active/selected if open-source or review controls appear on claim selection
  let openSourceBtn = panel
    .querySelectorAll("button, a")
    .find((el) => /mở nguồn/i.test(el.textContent || "") || el.getAttribute("data-source-doc-id") === "doc_ref");
  if (!openSourceBtn) {
    const clm2El =
      panel.querySelector('[data-claim-id="clm_2"]') ||
      panel.querySelectorAll("div, li, button, tr").find((el) => (el.textContent || "").includes("Lợi nhuận tăng 14 điểm phần trăm"));
    if (clm2El) {
      clm2El.click();
      await flushMicrotasks(8, doc);
    }
    openSourceBtn = panel
      .querySelectorAll("button, a")
      .find((el) => /mở nguồn/i.test(el.textContent || "") || el.getAttribute("data-source-doc-id") === "doc_ref");
  }
  assert.ok(openSourceBtn, "Expected locked source control (matching 'Mở nguồn') in #workslop-guard-panel");
  openSourceBtn.click();
  await flushMicrotasks(8, doc);

  assert.ok(
    fetchCalls.some(
      (c) =>
        c.url.includes("/verification/runs/vrun_1/sources/doc_ref") ||
        (c.url.includes("/documents/doc_ref/extraction") && c.url.includes("version=1"))
    ),
    "Expected clicking locked source control to fetch GET .../sources/doc_ref or ?version=1"
  );
  const lockedBanner = doc.getElementById("inspector-locked-version-banner");
  assert.ok(
    lockedBanner && lockedBanner.style.display !== "none" && /v?1|khóa|locked/i.test(lockedBanner.textContent || ""),
    "Expected #inspector-locked-version-banner to become visible with locked version info"
  );

  // Programmatically trigger claim review submission for clm_2
  const claimToReview = panel.querySelector('.workslop-claim-card[data-claim-id="clm_2"]');
  assert.ok(claimToReview);
  claimToReview.click();
  await flushMicrotasks(8, doc);
  const clm2Scope = panel.querySelector('[data-claim-id="clm_2"]') || panel;
  const noteInput =
    clm2Scope.querySelector("textarea, input") ||
    panel.querySelector('textarea, input[name*="note"], input[id*="note"], input[placeholder*="Ghi chú"], input[placeholder*="ghi chú"]');
  if (noteInput) {
    noteInput.value = "Đã đối chiếu BCTC v1";
    noteInput.dispatchEvent({ type: "input", target: noteInput, bubbles: true });
    noteInput.dispatchEvent({ type: "change", target: noteInput, bubbles: true });
  }

  const reviewSelect = clm2Scope
    .querySelectorAll("select")
    .concat(panel.querySelectorAll("select"))
    .find((sel) => sel.querySelectorAll("option").some((opt) => (opt.getAttribute("value") || opt.value) === "confirmed"));
  if (reviewSelect) {
    reviewSelect.value = "confirmed";
    reviewSelect.dispatchEvent({ type: "change", target: reviewSelect, bubbles: true });
    await flushMicrotasks(8, doc);
    const alreadySubmitted = fetchCalls.some(
      (c) => c.url.includes("/verification/claims/clm_2/review") && String(c.opts?.method || "").toUpperCase() === "POST"
    );
    if (!alreadySubmitted) {
      const saveBtn = clm2Scope
        .querySelectorAll("button")
        .concat(panel.querySelectorAll("button"))
        .find((b) => /lưu|cập nhật|gửi|xác nhận|submit|save|review/i.test(b.textContent || "") && !/mở nguồn/i.test(b.textContent || ""));
      assert.ok(saveBtn, "Expected claim review submit button alongside review <select>");
      saveBtn.click();
      await flushMicrotasks(8, doc);
    }
  } else {
    const confirmBtn = clm2Scope
      .querySelectorAll("button")
      .concat(panel.querySelectorAll("button"))
      .find(
        (b) =>
          b.getAttribute("data-review-status") === "confirmed" ||
          (/xác nhận|confirmed/i.test(b.textContent || "") && !/mở nguồn/i.test(b.textContent || ""))
      );
    assert.ok(confirmBtn, "Expected claim review control (<select> or confirmed button) in #workslop-guard-panel");
    confirmBtn.click();
    await flushMicrotasks(8, doc);
  }

  const reviewCall = fetchCalls.find(
    (c) => c.url.includes("/verification/claims/clm_2/review") && String(c.opts?.method || "").toUpperCase() === "POST"
  );
  assert.ok(reviewCall, "Expected POST /verification/claims/clm_2/review");
  const sentReview = JSON.parse(reviewCall.opts.body || "{}");
  assert.equal(sentReview.review_status, "confirmed");
  assert.ok(
    /confirmed|đã xác nhận/i.test(panel.textContent) || panel.innerHTML.includes("confirmed"),
    "Expected DOM status update to reflect confirmed review_status"
  );
});

test("T3-JS-02: inspector.js Updates totalPages From X-Total-Pages and Handles /preview 404 Without Throwing", async () => {
  const { ctx, doc } = createInspectorVmSandbox({
    wsId: "ws_1",
    docId: "doc_pdf",
    runId: null,
    lockedVersion: 1,
    fetchImpl: async (url) => {
      if (url.includes("/extraction")) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          json: async () => ({
            success: true,
            data: {
              extraction: { id: "ext_1", version: 1, raw_json: "{}" },
              entities_bbox: {},
              line_items: [],
              validations: [],
              is_locked_version: true,
              document: { id: "doc_pdf", page_count: 3, current_version: 2 },
            },
          }),
        };
      }
      if (url.includes("/preview?page=0")) {
        return {
          ok: true,
          status: 200,
          headers: { get: (k) => (k.toLowerCase() === "x-total-pages" ? "3" : null) },
          blob: async () => new Uint8Array([0x89, 0x50, 0x4e, 0x47]),
        };
      }
      if (url.includes("/preview?page=")) {
        return {
          ok: false,
          status: 404,
          headers: { get: () => null },
          json: async () => ({ success: false, error: "Page out of range" }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ success: true, data: { items: [] } }) };
    },
  });

  await doc.dispatchEventAsync({ type: "DOMContentLoaded" });
  await flushMicrotasks(8, doc);

  assert.equal(doc.getElementById("page-num-indicator").textContent.trim(), "1 / 3");
  assert.equal(typeof ctx.loadDocumentPreview, "function", "Expected inspector.js to expose loadDocumentPreview");
  const okOutOfRange = await ctx.loadDocumentPreview(9);
  assert.equal(okOutOfRange, false);
  assert.equal(doc.getElementById("page-num-indicator").textContent.trim(), "1 / 3");
});

test("Inspector reloads a different document on the same page and focuses its own locked rows", async () => {
  const bbox = { id: "ev_bbox", source_document_id: "doc_source", locator: {kind: "bbox", page: 1, bbox: [5, 10, 50, 80]} };
  const cell = { id: "ev_cell", source_document_id: "doc_source", locator: {kind: "table_cell", table_id: "line_items", row: 5, column: "total_amount"} };
  const source = { source_version: 1, document: { filename: "source.pdf" },
    extraction: { raw_json: "{}" }, line_items: [{ line_no: 5, description: "Frozen source", total_amount: 820 }] };
  const run = { id: "run_locked", claims: [{ id: "claim", verdict: "Supported", evidences: [bbox, cell] }] };
  const { ctx, doc, fetchCalls } = createInspectorVmSandbox({
    runId: null,
    fetchImpl: async (url) => ({
      ok: true,
      headers: { get: () => null },
      json: async () => ({ success: true, data: url.includes("/sources/") ? source : run }),
    }),
  });
  await ctx.loadDocumentPreview(0);
  await ctx.loadWorkslopVerificationRun("run_locked");
  await ctx.openLockedEvidenceSource("run_locked", "claim", "ev_bbox");
  assert.ok(fetchCalls.some(c => c.url.endsWith("/documents/doc_source/preview?page=0")));
  assert.equal(doc.querySelectorAll('rect[data-evidence-focus="true"]').length, 1);
  await ctx.openLockedEvidenceSource("run_locked", "claim", "ev_cell");
  const host = doc.getElementById("workslop-source-tables");
  const focused = host.querySelector('.cell-focus-pulse');
  assert.equal(focused?.textContent, "820");
  assert.equal(doc.getElementById("line-items-tbody").querySelector('.cell-focus-pulse'), null);
});

test("Text navigation selects the declared paragraph and falls back for unknown scopes", () => {
  const nav = loadWorkslopNav();
  const source = { full_text: "whole document", paragraphs: ["first", "second 📊"] };
  assert.equal(nav.resolveScopeText(source, {text_scope: "paragraph_text", paragraph_id: "p_2"}), "second 📊");
  assert.equal(nav.resolveScopeText(source, {text_scope: "draft_override"}), "");
});

test("Inspector resolves legacy and multipage bbox locators strictly for the active page", async () => {
  const { ctx, doc, readInspectorState } = createInspectorVmSandbox({
    runId: null,
    fetchImpl: async () => ({ ok: true, headers: { get: () => null }, json: async () => ({ success: true, data: {} }) }),
  });

  const entitiesBBox = {
    vendor_name: [10, 20, 300, 80], // legacy 4-tuple -> page 1 only
    total_amount: { kind: "bbox", page: 2, bbox_0_1000: [500, 700, 900, 760] },
    items: [
      [50, 200, 900, 250], // page 1
      { kind: "bbox", page: 2, bbox_0_1000: [50, 120, 900, 180] }, // page 2
      { kind: "bbox", page: 2, bbox_0_1000: [900, 120, 50, 180] }, // inverted -> rejected
    ],
  };

  assert.deepEqual(Array.from(ctx.resolveBBoxForPage(entitiesBBox.vendor_name, 1)), [10, 20, 300, 80]);
  assert.equal(ctx.resolveBBoxForPage(entitiesBBox.vendor_name, 2), null);
  assert.equal(ctx.resolveBBoxForPage(entitiesBBox.total_amount, 1), null);
  assert.deepEqual(Array.from(ctx.resolveBBoxForPage(entitiesBBox.total_amount, 2)), [500, 700, 900, 760]);
  assert.equal(ctx.resolveBBoxForPage(entitiesBBox.items[2], 2), null);

  // P4B-R1-006: Reject JS coercion tricks, non-numeric coords, boolean page, out-of-bounds [0..1000]
  assert.equal(ctx.resolveBBoxForPage([null, false, 3, 4], 1), null);
  assert.equal(ctx.resolveBBoxForPage({ kind: "bbox", page: true, bbox_0_1000: [1, 2, 30, 40] }, 1), null);
  assert.equal(ctx.resolveBBoxForPage([1, 2, 9999, 4], 1), null);
  assert.equal(ctx.resolveBBoxForPage(["10", "20", "30", "40"], 1), null);

  // P4B-R1-007 & P4B-R2-004: Verify REAL lexical InspectorState cache lifecycle across clear, reload, and doc switch
  const state = readInspectorState();
  state.previewDocumentId = "doc_A";

  ctx.renderDynamicBoundingBoxes(entitiesBBox, 1);
  const svg = doc.getElementById("dynamic-bbox-svg");
  const p1Ids = svg.children.map((el) => el.getAttribute("id"));
  assert.deepEqual(p1Ids, ["svg-bbox-vendor_name", "svg-bbox-item-0"]);
  assert.equal(state.entitiesBBoxDocId, "doc_A");
  assert.ok(state.entitiesBBox !== null);

  ctx.renderDynamicBoundingBoxes(entitiesBBox, 2);
  const p2Ids = svg.children.map((el) => el.getAttribute("id"));
  assert.deepEqual(p2Ids, ["svg-bbox-total_amount", "svg-bbox-item-1"]);
  assert.equal(svg.children[0].getAttribute("data-page"), "2");

  // Explicit clear wipes both SVG and lexical cache fields
  ctx.renderDynamicBoundingBoxes(null, 2);
  assert.equal(svg.children.length, 0);
  assert.equal(state.entitiesBBox, null);
  assert.equal(state.entitiesBBoxDocId, null);

  // Same-doc reload does NOT resurrect cleared overlay
  state.previewDocumentId = "doc_A";
  await ctx.loadDocumentPreview(0);
  assert.equal(svg.children.length, 0);
  assert.equal(state.entitiesBBox, null);
  assert.equal(state.entitiesBBoxDocId, null);

  // Reseed on doc_A, then switch to doc_B -> stale doc_A boxes cleared
  ctx.renderDynamicBoundingBoxes(entitiesBBox, 1);
  assert.equal(svg.children.length, 2);
  assert.equal(state.entitiesBBoxDocId, "doc_A");
  state.previewDocumentId = "doc_B";
  await ctx.loadDocumentPreview(0);
  assert.equal(svg.children.length, 0);
  assert.equal(state.entitiesBBox, null);
  assert.equal(state.entitiesBBoxDocId, null);
});
