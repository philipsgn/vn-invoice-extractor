/**
 * VNExtract SP27AI28 Workslop Guard — Multi-Source Evidence Navigation & Offset Engine.
 * Supports:
 * - PDF multi-page Focus Pulse & Image BBox normalization (0-1000 space)
 * - Structured table & line_items cell navigation
 * - Exact Unicode code-point -> UTF-16 offset mapping (including non-BMP emojis/symbols)
 * - Safe DOM span highlighting and Excerpt Fallback Cards (zero XSS)
 * Exported both on `window.WorkslopNav` and CommonJS `module.exports` for Node E2E tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.WorkslopNav = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function _escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function _codePointLength(str) {
    let count = 0;
    for (const _ of String(str ?? '')) {
      count += 1;
    }
    return count;
  }

  /**
   * Maps a Unicode code-point index (from Python) to a JavaScript UTF-16 code-unit index.
   */
  function codePointToUtf16Index(str, cpIndex) {
    const s = String(str ?? '');
    const target = Number(cpIndex);
    if (!Number.isFinite(target) || target <= 0) return 0;

    let cp = 0;
    let utf16 = 0;
    for (const ch of s) {
      if (cp >= target) break;
      utf16 += ch.length;
      cp += 1;
    }
    return utf16;
  }

  /**
   * Slices a JS string safely using half-open Unicode code-point indices [startCp, endCp).
   */
  function sliceByCodePoints(str, startCp, endCp) {
    const s = String(str ?? '');
    if (startCp === null || startCp === undefined || endCp === null || endCp === undefined) {
      return '';
    }
    const startNum = Number(startCp);
    const endNum = Number(endCp);
    if (!Number.isFinite(startNum) || !Number.isFinite(endNum)) return '';

    const totalCp = _codePointLength(s);
    const clampedStart = Math.max(0, startNum);
    const clampedEnd = Math.min(totalCp, endNum);
    if (clampedStart >= totalCp || clampedEnd <= 0 || clampedEnd <= clampedStart) {
      return '';
    }

    const uStart = codePointToUtf16Index(s, clampedStart);
    const uEnd = codePointToUtf16Index(s, clampedEnd);
    return s.slice(uStart, uEnd);
  }

  /**
   * Normalizes bbox inputs ([x1,y1,x2,y2], {page, bbox}, {page, bbox_0_1000}) to {kind:'bbox', page, bbox_0_1000}.
   */
  function normalizeBBoxLocator(input, defaultPage = 1) {
    if (!input) return null;
    let page = Number(defaultPage) || 1;
    let coords = null;

    if (Array.isArray(input) && input.length >= 4) {
      coords = input.slice(0, 4).map(Number);
    } else if (typeof input === 'object') {
      if (input.page !== undefined && input.page !== null && Number.isFinite(Number(input.page))) {
        page = Math.max(1, Number(input.page));
      }
      const rawBox = input.bbox_0_1000 || input.bbox || input.coords;
      if (Array.isArray(rawBox) && rawBox.length >= 4) {
        coords = rawBox.slice(0, 4).map(Number);
      }
    }

    if (!coords || coords.some((n) => !Number.isFinite(n))) {
      return null;
    }
    return {
      kind: 'bbox',
      page,
      bbox_0_1000: coords,
    };
  }

  /**
   * Resolves scope text for paragraph/text_scope locators from extraction raw_json.
   */
  function resolveScopeText(rawObj, locator = {}) {
    if (!rawObj) return '';
    let parsed = rawObj;
    if (typeof rawObj === 'string') {
      try {
        parsed = JSON.parse(rawObj);
      } catch (_err) {
        return '';
      }
    }
    if (!parsed || typeof parsed !== 'object') return '';

    const loc = locator || {};
    const targetPage = loc.page !== undefined && loc.page !== null ? Number(loc.page) : null;
    const pages = Array.isArray(parsed.pages) ? parsed.pages : [];

    if (loc.text_scope === 'page_text' || (!loc.text_scope && targetPage !== null && pages.length > 0)) {
      if (targetPage === null || !Number.isFinite(targetPage)) return '';
      const matched = pages.find((p) => p && Number(p.page) === targetPage);
      return matched && typeof matched.text === 'string' ? matched.text : '';
    }
    if (loc.text_scope === 'paragraph_text') {
      const match = /^p_(\d+)$/.exec(loc.paragraph_id || '');
      const paragraph = match ? parsed.paragraphs?.[Number(match[1]) - 1] : null;
      return typeof paragraph === 'string' ? paragraph : '';
    }
    if (loc.text_scope && loc.text_scope !== 'document_text') return '';

    if (typeof parsed.full_text === 'string' && parsed.full_text) {
      return parsed.full_text;
    }
    if (Array.isArray(parsed.paragraphs) && parsed.paragraphs.length > 0) {
      return parsed.paragraphs.map((p) => String(p ?? '')).join('\n');
    }
    if (pages.length > 0) {
      return pages.map((p) => String((p && p.text) || '')).join('\n');
    }
    return '';
  }

  function _isReducedMotion(doc, explicitFlag) {
    if (explicitFlag === true) return true;
    try {
      const win = (doc && doc.defaultView) || (typeof window !== 'undefined' ? window : null);
      if (win && typeof win.matchMedia === 'function') {
        return Boolean(win.matchMedia('(prefers-reduced-motion: reduce)').matches);
      }
    } catch (_err) {
      // Ignore matchMedia absence in non-browser runners
    }
    return false;
  }

  function _clearSvgFocusRects(svgEl) {
    if (!svgEl) return;
    if (typeof svgEl.querySelectorAll === 'function') {
      const oldRects = svgEl.querySelectorAll('rect[data-evidence-focus="true"]');
      for (const r of oldRects) {
        if (typeof r.remove === 'function') r.remove();
        else if (r.parentNode && typeof r.parentNode.removeChild === 'function') r.parentNode.removeChild(r);
      }
    }
  }

  /**
   * Switches preview page if needed (1-based locator.page -> 0-based loadPageFn) and applies SVG Focus Pulse.
   */
  async function focusPdfOrImageBBox(ctx = {}, locator) {
    const doc = ctx.document || (typeof document !== 'undefined' ? document : null);
    const svgEl = ctx.svgEl || (doc ? doc.getElementById('dynamic-bbox-svg') : null);
    const state = ctx.state || { currentPage: 0, totalPages: 1 };
    const norm = normalizeBBoxLocator(locator, (state.currentPage || 0) + 1);

    if (!norm || !doc || !svgEl) {
      _clearSvgFocusRects(svgEl);
      return { focused: false, fallbackRequired: true };
    }

    const targetPageIdx = Math.max(0, (norm.page || 1) - 1);
    if (ctx.forcePageLoad || targetPageIdx !== Number(state.currentPage || 0)) {
      if (typeof ctx.loadPageFn === 'function') {
        const ok = await ctx.loadPageFn(targetPageIdx);
        if (ctx.isActive && !ctx.isActive()) return { focused: false, fallbackRequired: false };
        if (ok === false) {
          _clearSvgFocusRects(svgEl);
          return { focused: false, fallbackRequired: true };
        }
      } else if (state.totalPages && targetPageIdx >= Number(state.totalPages)) {
        _clearSvgFocusRects(svgEl);
        return { focused: false, fallbackRequired: true };
      } else {
        state.currentPage = targetPageIdx;
      }
    }

    if (ctx.isActive && !ctx.isActive()) return { focused: false, fallbackRequired: false };
    _clearSvgFocusRects(svgEl);
    const [x1, y1, x2, y2] = norm.bbox_0_1000;
    const w = Math.max(x2 - x1, 10);
    const h = Math.max(y2 - y1, 8);

    const rect = typeof doc.createElementNS === 'function'
      ? doc.createElementNS('http://www.w3.org/2000/svg', 'rect')
      : doc.createElement('rect');
    rect.setAttribute('x', String(x1));
    rect.setAttribute('y', String(y1));
    rect.setAttribute('width', String(w));
    rect.setAttribute('height', String(h));
    rect.setAttribute('data-evidence-focus', 'true');
    rect.setAttribute('data-evidence-page', String(norm.page));
    rect.classList.add('dynamic-bbox-rect', 'bbox-focus-pulse');
    svgEl.appendChild(rect);

    const reduced = _isReducedMotion(doc, ctx.reducedMotion);
    if (typeof rect.scrollIntoView === 'function') {
      rect.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
    }

    return {
      focused: true,
      fallbackRequired: false,
      page: norm.page,
      rect,
    };
  }

  /**
   * Navigates to a structured or line-item table cell using table_id/row/column + header_path.
   */
  function navigateToTableCell(rootEl, locator = {}, opts = {}) {
    const root = rootEl || (typeof document !== 'undefined' ? document.body : null);
    const loc = locator || {};
    const headerPathText = Array.isArray(loc.header_path)
      ? loc.header_path.map((h) => String(h ?? '')).join(' › ')
      : String(loc.header_path || '');

    if (!root) {
      return { found: false, fallbackRequired: true, headerPathText, element: null };
    }

    // Always clear previous cell focus pulses before navigating
    if (typeof root.querySelectorAll === 'function') {
      const prev = root.querySelectorAll('.cell-focus-pulse, [data-evidence-focused="true"]');
      for (const node of prev) {
        node.classList.remove('cell-focus-pulse');
        if (typeof node.removeAttribute === 'function') {
          node.removeAttribute('data-evidence-focused');
        } else {
          node.setAttribute('data-evidence-focused', 'false');
        }
      }
    }

    const tableId = loc.table_id !== undefined && loc.table_id !== null ? String(loc.table_id) : '';
    const rowStr = loc.row !== undefined && loc.row !== null ? String(loc.row) : '';
    const colStr = loc.column !== undefined && loc.column !== null ? String(loc.column) : '';

    let targetEl = null;
    if (tableId && rowStr && colStr && typeof root.querySelectorAll === 'function') {
      const candidates = root.querySelectorAll('[data-table-id]');
      for (const el of candidates) {
        if (
          el.getAttribute('data-table-id') === tableId &&
          String(el.getAttribute('data-row') ?? '') === rowStr &&
          String(el.getAttribute('data-column') ?? '') === colStr
        ) {
          targetEl = el;
          break;
        }
      }
    } else if (tableId && rowStr && typeof root.querySelectorAll === 'function') {
      const candidates = root.querySelectorAll('tr[data-table-id]');
      for (const tr of candidates) {
        if (tr.getAttribute('data-table-id') === tableId && String(tr.getAttribute('data-row') ?? '') === rowStr) {
          targetEl = tr;
          break;
        }
      }
    }

    if (!targetEl) {
      return {
        found: false,
        fallbackRequired: true,
        headerPathText,
        element: null,
      };
    }

    targetEl.classList.add('cell-focus-pulse');
    targetEl.setAttribute('data-evidence-focused', 'true');
    const reduced = _isReducedMotion(opts.document || root.ownerDocument, opts.reducedMotion);
    if (typeof targetEl.scrollIntoView === 'function') {
      targetEl.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
    }

    return {
      found: true,
      fallbackRequired: false,
      headerPathText,
      element: targetEl,
    };
  }

  /**
   * Highlights a code-point span [start, end) cleanly via DOM nodes (zero XSS)
   * or renders an Excerpt Fallback Card when geometry / text_scope / indices are unavailable.
   */
  function renderTextSpanOrExcerpt(container, sourceText, locator = {}, excerptText = '', opts = {}) {
    if (!container) {
      return { mode: 'excerpt_fallback', highlightedText: '' };
    }
    const doc = container.ownerDocument || (typeof document !== 'undefined' ? document : null);
    container.innerHTML = '';

    const loc = locator || {};
    const src = String(sourceText ?? '');
    const totalCp = _codePointLength(src);
    const hasIndices =
      loc.start !== undefined && loc.start !== null && loc.end !== undefined && loc.end !== null;
    const startNum = hasIndices ? Number(loc.start) : -1;
    const endNum = hasIndices ? Number(loc.end) : -1;

    const spanValid =
      Boolean(src) &&
      hasIndices &&
      Number.isFinite(startNum) &&
      Number.isFinite(endNum) &&
      startNum < totalCp &&
      endNum > 0 &&
      Math.min(totalCp, endNum) > Math.max(0, startNum);

    if (spanValid && doc) {
      const sCp = Math.max(0, startNum);
      const eCp = Math.min(totalCp, endNum);
      const before = sliceByCodePoints(src, 0, sCp);
      const mid = sliceByCodePoints(src, sCp, eCp);
      const after = sliceByCodePoints(src, eCp, totalCp);

      const wrapper = doc.createElement('div');
      wrapper.className = 'evidence-span-viewer';
      if (before) wrapper.appendChild(doc.createTextNode(before));

      const mark = doc.createElement('mark');
      mark.className = 'evidence-span-focus';
      mark.textContent = mid;
      wrapper.appendChild(mark);

      if (after) wrapper.appendChild(doc.createTextNode(after));
      container.appendChild(wrapper);

      if (typeof mark.scrollIntoView === 'function') {
        const reduced = _isReducedMotion(doc, opts.reducedMotion);
        mark.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
      }
      return { mode: 'span', highlightedText: mid };
    }

    // Excerpt Fallback Card (XSS-safe textContent construction)
    if (!doc) {
      return { mode: 'excerpt_fallback', highlightedText: '' };
    }
    const card = doc.createElement('div');
    card.className = 'excerpt-fallback-card';
    card.setAttribute('data-testid', 'excerpt-fallback-card');

    const metaRow = doc.createElement('div');
    metaRow.className = 'excerpt-fallback-meta';
    const metaParts = [];
    const srcVer = opts.sourceVersion ?? loc.source_version;
    if (srcVer !== undefined && srcVer !== null && srcVer !== '') {
      metaParts.push(`Nguồn khóa v${srcVer}`);
    }
    if (loc.page !== undefined && loc.page !== null && loc.page !== '') {
      metaParts.push(`Trang ${loc.page}`);
    }
    if (hasIndices) {
      metaParts.push(`Span [${loc.start}..${loc.end}]`);
    }
    if (Array.isArray(loc.header_path) && loc.header_path.length > 0) {
      metaParts.push(loc.header_path.join(' › '));
    } else if (loc.field) {
      metaParts.push(String(loc.field));
    }
    metaRow.textContent = metaParts.length > 0 ? metaParts.join(' · ') : 'Trích đoạn bằng chứng';

    const body = doc.createElement('div');
    body.className = 'excerpt-fallback-text';
    body.textContent = String(excerptText || src || 'Chưa có đoạn trích văn bản.');

    card.appendChild(metaRow);
    card.appendChild(body);
    container.appendChild(card);

    return {
      mode: 'excerpt_fallback',
      highlightedText: '',
      card,
    };
  }

  return {
    codePointToUtf16Index,
    sliceByCodePoints,
    normalizeBBoxLocator,
    resolveScopeText,
    focusPdfOrImageBBox,
    navigateToTableCell,
    renderTextSpanOrExcerpt,
    _escapeHtml,
  };
});
