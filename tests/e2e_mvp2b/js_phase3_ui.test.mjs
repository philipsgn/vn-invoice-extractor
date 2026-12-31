import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const qs = require('../../inference/web_app/static/js/quick_scan.js');

test('P3-JS-01: escapeHtml neutralizes XSS vectors strictly', () => {
  const dirty = `<img src=x onerror="alert('xss')">&`;
  const clean = qs.escapeHtml(dirty);
  assert.equal(clean.includes('<img'), false);
  assert.equal(clean.includes('&lt;img'), true);
  assert.equal(clean.includes('&quot;'), true);
  assert.equal(clean.includes('&#39;'), true);
  assert.equal(clean.includes('&amp;'), true);
});

test('P3-JS-02: mapGuestError handles 503 LOCAL_AI_UNAVAILABLE, 429, 410, 409', () => {
  const e503 = qs.mapGuestError(503, { error: { code: 'LOCAL_AI_UNAVAILABLE' }, request_id: 'abc123' });
  assert.equal(e503.code, 'LOCAL_AI_UNAVAILABLE');
  assert.equal(e503.tone, 'warn');
  assert.match(e503.message, /XML TT78/);
  assert.match(e503.message, /abc123/);

  const e429 = qs.mapGuestError(429, { error: { code: 'GUEST_QUOTA_EXCEEDED', message: 'Hết lượt.' }, request_id: 'q1' });
  assert.equal(e429.code, 'GUEST_QUOTA_EXCEEDED');
  assert.equal(e429.tone, 'warn');
  assert.match(e429.message, /Hết lượt/);

  const e410 = qs.mapGuestError(410, { error: { code: 'GUEST_SESSION_EXPIRED' } });
  assert.equal(e410.code, 'GUEST_SESSION_EXPIRED');

  const e409 = qs.mapGuestError(409, { error: { code: 'CLAIM_WORKSPACE_MISMATCH', message: 'Sai workspace' } });
  assert.equal(e409.tone, 'danger');
});

test('P3-JS-03: renderQuotaSummary computes remaining text and clamped percentages', () => {
  const q = qs.renderQuotaSummary({ fast_lane_remaining: 12, fast_lane_limit: 15, image_remaining: 3, image_limit: 5 });
  assert.equal(q.fastText, '12/15 XML · PDF');
  assert.equal(q.imageText, '3/5 Ảnh');
  assert.equal(q.fastPct, 80);
  assert.equal(q.imagePct, 60);
});

test('P3-JS-04: renderScanListHtml and renderScanDetailHtml escape OCR fields', () => {
  const scans = [
    {
      scan_id: 'gsc_1',
      filename: '<script>bad</script>.xml',
      doc_type: 'invoice_xml_hddt',
      extraction: {
        seller_name: 'Công ty "A" & <B>',
        seller_mst: '0312345678',
        invoice_number: '0001',
        invoice_date: '2026-12-29',
        total_amount_before_tax: 3000000,
        vat_amount: 300000,
        total_amount: 3300000,
      },
      line_items: [{ description: 'Giấy A4 <b>double</b>', quantity: 2, unit_price: 50000, total_amount: 100000 }],
    },
  ];
  const listHtml = qs.renderScanListHtml(scans, 'gsc_1');
  assert.equal(listHtml.includes('<script>'), false);
  assert.equal(listHtml.includes('is-active'), true);
  assert.equal(listHtml.includes('Fast-Lane'), true);

  const detailHtml = qs.renderScanDetailHtml(scans[0]);
  assert.equal(detailHtml.includes('<b>double</b>'), false);
  assert.equal(detailHtml.includes('0312345678'), true);
  assert.equal(detailHtml.includes('&lt;B&gt;'), true);
});

test('P3-JS-05: claimGuestScans rejects blank workspace_id and posts valid JSON payload', async () => {
  const bad = await qs.claimGuestScans('  ', async () => {
    throw new Error('Should not call fetch');
  });
  assert.equal(bad.ok, false);
  assert.equal(bad.error.code, 'MISSING_WORKSPACE_ID');

  let captured = null;
  const ok = await qs.claimGuestScans('ws_123', async (url, opts) => {
    captured = { url, opts };
    return {
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: { claimed_count: 2, session_revoked: true } }),
    };
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.data.claimed_count, 2);
  assert.equal(captured.url, '/api/v1/auth/claim-guest');
  assert.equal(captured.opts.method, 'POST');
  assert.deepEqual(JSON.parse(captured.opts.body), { workspace_id: 'ws_123' });
});

test('P3-JS-06: formatClaimOutcome handles partial failure, empty, and full success', () => {
  const partialFail = qs.formatClaimOutcome({
    claimed_count: 0,
    failed_count: 1,
    pending_count: 1,
    session_revoked: false,
  });
  assert.equal(partialFail.tone, 'warn');
  assert.equal(partialFail.shouldRedirect, false);
  assert.match(partialFail.message, /1 lỗi/);
  assert.match(partialFail.message, /1 chưa hoàn tất/);

  const partialOk = qs.formatClaimOutcome({
    claimed_count: 2,
    failed_count: 1,
    pending_count: 1,
    session_revoked: false,
  });
  assert.equal(partialOk.tone, 'warn');
  assert.equal(partialOk.shouldRedirect, false);
  assert.match(partialOk.message, /Đã chuyển 2 chứng từ/);

  const empty = qs.formatClaimOutcome({ claimed_count: 0, failed_count: 0, pending_count: 0, session_revoked: false });
  assert.equal(empty.tone, 'info');
  assert.equal(empty.shouldRedirect, false);

  const done = qs.formatClaimOutcome({ claimed_count: 3, failed_count: 0, pending_count: 0, session_revoked: true });
  assert.equal(done.tone, 'success');
  assert.equal(done.shouldRedirect, true);
  assert.match(done.message, /3 chứng từ/);
});

test('P3-JS-07: apostrophes, quotes, and tags are escaped literally in Quick-Scan renderers', () => {
  const item = {
    scan_id: "gsc_x'1",
    filename: "O'Connor <inv>.xml",
    doc_type: 'invoice_xml_hddt',
    extraction: { seller_name: `D'Angelo & "Sons" <script>`, total_amount: 100000 },
    line_items: [{ description: `A'B "C" <img src=x>`, quantity: 1, unit_price: 100000, total_amount: 100000 }],
  };
  const listHtml = qs.renderScanListHtml([item], item.scan_id);
  assert.equal(listHtml.includes('&#39;'), true);
  assert.equal(listHtml.includes('<script>'), false);
  const detailHtml = qs.renderScanDetailHtml(item);
  assert.equal(detailHtml.includes('<img src=x>'), false);
  assert.equal(detailHtml.includes('A&#39;B'), true);
});

test('P3-JS-08: auto-claim prompt does not overwrite partial claim warning on refresh', () => {
  const fs = require('node:fs');
  const fileUrl = new URL('../../inference/web_app/static/js/quick_scan.js', import.meta.url);
  const src = fs.readFileSync(fileUrl, 'utf8');
  assert.match(src, /let\s+autoClaimPromptShown\s*=\s*false;/);
  assert.match(src, /cfg\.autoClaim\s*&&\s*!autoClaimPromptShown\s*&&\s*scansCache\.length\s*>\s*0/);
  assert.match(src, /const\s+outcome\s*=\s*formatClaimOutcome\(out\.data\);\s*autoClaimPromptShown\s*=\s*true;/);
});

function createQuickScanDomSandbox({ getUserMedia, toBlobImpl } = {}) {
  const vm = require('node:vm');
  const fs = require('node:fs');
  const makeEl = (id) => {
    const classes = new Set();
    const listeners = {};
    const attrs = {};
    const el = {
      id,
      disabled: false,
      value: '',
      textContent: '',
      innerHTML: '',
      style: {},
      videoWidth: 640,
      videoHeight: 480,
      srcObject: null,
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c),
        contains: (c) => classes.has(c),
        toggle: (c, force) => {
          if (force === true) classes.add(c);
          else if (force === false) classes.delete(c);
          else if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        },
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      addEventListener: (ev, fn) => { (listeners[ev] = listeners[ev] || []).push(fn); },
      dispatch: (ev, evtObj = {}) => {
        const event = { target: el, preventDefault() {}, stopPropagation() {}, ...evtObj };
        (listeners[ev] || []).forEach((fn) => fn(event));
      },
      querySelectorAll: () => [],
      contains: (node) => node === el || (el._children || []).includes(node),
      focus: () => { doc.activeElement = el; },
      click: () => { el.clickCount = (el.clickCount || 0) + 1; el.dispatch('click'); },
      play: async () => {},
      getContext: () => ({ drawImage: () => {} }),
      toBlob: toBlobImpl || ((cb) => setTimeout(() => cb({ type: 'image/jpeg', size: 100 }), 0)),
      clickCount: 0,
    };
    return el;
  };

  const els = {};
  [
    'qs-dropzone', 'qs-file-input', 'qs-camera-input', 'qs-camera-btn',
    'qs-camera-modal', 'qs-camera-video', 'qs-camera-canvas',
    'qs-camera-snap', 'qs-camera-close', 'qs-info-wrap', 'qs-info-btn',
    'qs-alert', 'qs-scans-list', 'qs-detail-panel', 'qs-claim-bar',
    'qs-claim-ws', 'qs-claim-btn', 'qs-status-text',
  ].forEach((id) => { els[id] = makeEl(id); });
  els['qs-info-wrap']._children = [els['qs-info-btn']];
  els['qs-camera-modal']._children = [els['qs-camera-close'], els['qs-camera-snap']];

  const docListeners = {};
  const winListeners = {};
  const uploads = [];
  const doc = {
    activeElement: els['qs-camera-btn'],
    getElementById: (id) => els[id] || null,
    addEventListener: (ev, fn) => { (docListeners[ev] = docListeners[ev] || []).push(fn); },
    dispatch: (ev, evtObj = {}) => {
      const event = { target: doc, preventDefault() {}, stopPropagation() {}, ...evtObj };
      (docListeners[ev] || []).forEach((fn) => fn(event));
    },
  };
  const win = {
    __QS_CONFIG__: { isAuthenticated: false, autoClaim: false },
    addEventListener: (ev, fn) => { (winListeners[ev] = winListeners[ev] || []).push(fn); },
    dispatch: (ev, evtObj = {}) => { (winListeners[ev] || []).forEach((fn) => fn(evtObj)); },
  };
  const sandbox = {
    window: win,
    document: doc,
    navigator: getUserMedia ? { mediaDevices: { getUserMedia } } : {},
    FormData: class { constructor() { this.items = []; } append(k, v) { this.items.push([k, v]); } },
    File: class { constructor(parts, name, opts) { this.parts = parts; this.name = name; this.type = opts?.type || ''; } },
    fetch: async (url, opts) => {
      if (url === '/api/v1/guest/scan') uploads.push(opts.body);
      return { ok: true, status: 200, json: async () => ({ success: true, data: { items: [], scan_id: 'gsc_cam' } }) };
    },
    setTimeout,
    clearTimeout,
    Promise,
    Date,
    Number,
    String,
    Boolean,
    Array,
    Object,
    Intl,
    Math,
  };
  const ctx = vm.createContext(sandbox);
  const src = fs.readFileSync(new URL('../../inference/web_app/static/js/quick_scan.js', import.meta.url), 'utf8');
  vm.runInContext(src, ctx);
  win.VNExtractQuickScan.initQuickScanPage();
  return { els, doc, win, uploads };
}

test('P3-JS-09: overlapping camera requests and Escape while pending leave zero live tracks', async () => {
  const resolvers = [];
  const trackStates = [];
  const makeStream = () => {
    const t = { state: 'live', stop() { this.state = 'ended'; } };
    trackStates.push(t);
    return { getTracks: () => [t] };
  };
  const { els, doc } = createQuickScanDomSandbox({
    getUserMedia: () => new Promise((res) => resolvers.push(res)),
  });

  // Trigger two clicks before first resolves -> only 1 getUserMedia request issued
  els['qs-camera-btn'].dispatch('click');
  els['qs-camera-btn'].dispatch('click');
  assert.equal(resolvers.length, 1);

  // Dismiss via Escape while permission prompt is pending
  doc.dispatch('keydown', { key: 'Escape' });

  // Resolve late -> stream must be stopped immediately and modal must stay closed
  resolvers[0](makeStream());
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(trackStates[0].state, 'ended');
  assert.equal(els['qs-camera-modal'].classList.contains('is-open'), false);
});

test('P3-JS-10: rapid double snap uploads only once and toBlob error cleans up tracks & modal', async () => {
  let blobCb = null;
  const track = { state: 'live', stop() { this.state = 'ended'; } };
  const sb1 = createQuickScanDomSandbox({
    getUserMedia: async () => ({ getTracks: () => [track] }),
    toBlobImpl: (cb) => { blobCb = cb; },
  });
  sb1.els['qs-camera-btn'].dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(sb1.els['qs-camera-modal'].classList.contains('is-open'), true);
  assert.equal(sb1.doc.activeElement, sb1.els['qs-camera-close']);

  sb1.els['qs-camera-snap'].dispatch('click');
  sb1.els['qs-camera-snap'].dispatch('click');
  assert.equal(sb1.els['qs-camera-snap'].disabled, true);
  blobCb({ type: 'image/jpeg', size: 120 });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(sb1.uploads.length, 1);
  assert.equal(track.state, 'ended');
  assert.equal(sb1.els['qs-camera-modal'].classList.contains('is-open'), false);
  assert.equal(sb1.doc.activeElement, sb1.els['qs-camera-btn']);

  // Synchronous toBlob error closes modal, stops track, and shows danger alert
  const errTrack = { state: 'live', stop() { this.state = 'ended'; } };
  const sb2 = createQuickScanDomSandbox({
    getUserMedia: async () => ({ getTracks: () => [errTrack] }),
    toBlobImpl: () => { throw new Error('encode boom'); },
  });
  sb2.els['qs-camera-btn'].dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  sb2.els['qs-camera-snap'].dispatch('click');
  assert.equal(errTrack.state, 'ended');
  assert.equal(sb2.els['qs-camera-modal'].classList.contains('is-open'), false);
  assert.match(sb2.els['qs-alert'].className, /danger/);
});

test('P3-JS-11: pagehide closes modal & stops tracks; tooltip Escape syncs aria-expanded', async () => {
  const track = { state: 'live', stop() { this.state = 'ended'; } };
  const { els, doc, win } = createQuickScanDomSandbox({
    getUserMedia: async () => ({ getTracks: () => [track] }),
  });

  // Tooltip open -> Escape closes and syncs aria-expanded="false"
  els['qs-info-btn'].dispatch('focus');
  assert.equal(els['qs-info-wrap'].classList.contains('is-open'), true);
  assert.equal(els['qs-info-btn'].getAttribute('aria-expanded'), 'true');
  doc.dispatch('keydown', { key: 'Escape' });
  assert.equal(els['qs-info-wrap'].classList.contains('is-open'), false);
  assert.equal(els['qs-info-btn'].getAttribute('aria-expanded'), 'false');

  // pagehide closes modal and stops stream
  els['qs-camera-btn'].dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(els['qs-camera-modal'].classList.contains('is-open'), true);
  win.dispatch('pagehide');
  assert.equal(track.state, 'ended');
  assert.equal(els['qs-camera-modal'].classList.contains('is-open'), false);
});

test('P3-JS-12: stale play() does not terminate session B; playback NotAllowedError shows alert', async () => {
  // Part A (R2-01): delayed play() from dismissed session A must NOT stop session B
  const tracks = [];
  const playResolvers = [];
  const streams = [];
  const makeStream = () => {
    const t = { state: 'live', stop() { this.state = 'ended'; } };
    tracks.push(t);
    const s = { getTracks: () => [t] };
    streams.push(s);
    return s;
  };
  const sb = createQuickScanDomSandbox({
    getUserMedia: async () => makeStream(),
  });
  let playIdx = 0;
  sb.els['qs-camera-video'].play = () => {
    const idx = playIdx++;
    if (idx === 0) return new Promise((res) => playResolvers.push(res));
    return Promise.resolve();
  };

  // Start session A, wait for getUserMedia, cancel while play() is still pending
  sb.els['qs-camera-btn'].dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  sb.doc.dispatch('keydown', { key: 'Escape' });
  assert.equal(tracks[0].state, 'ended');

  // Start session B and confirm live
  sb.els['qs-camera-btn'].dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(tracks[1].state, 'live');
  assert.equal(sb.els['qs-camera-video'].srcObject, streams[1]);
  assert.equal(sb.els['qs-camera-modal'].classList.contains('is-open'), true);

  // Now resolve stale session A play() -> B MUST remain live and attached
  playResolvers[0]();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(tracks[0].state, 'ended');
  assert.equal(tracks[1].state, 'live');
  assert.equal(sb.els['qs-camera-video'].srcObject, streams[1]);
  assert.equal(sb.els['qs-camera-modal'].classList.contains('is-open'), true);

  // Part B (R2-02): video.play() rejecting with NotAllowedError shows warning alert (no silent fallback)
  const deniedTrack = { state: 'live', stop() { this.state = 'ended'; } };
  const sb2 = createQuickScanDomSandbox({
    getUserMedia: async () => ({ getTracks: () => [deniedTrack] }),
  });
  sb2.els['qs-camera-video'].play = () => {
    const e = new Error('blocked');
    e.name = 'NotAllowedError';
    return Promise.reject(e);
  };
  sb2.els['qs-camera-btn'].dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(deniedTrack.state, 'ended');
  assert.equal(sb2.els['qs-camera-modal'].classList.contains('is-open'), false);
  assert.equal(sb2.els['qs-camera-input'].clickCount, 0);
  assert.match(sb2.els['qs-alert'].className, /warn/);
  assert.equal(sb2.els['qs-alert'].style.display, 'block');
});

test('P3-JS-13: pollGuestScanStatus handles extracting->done, failed, and timeout', async () => {
  const eDisp = qs.mapGuestError(503, { error: { code: 'REMOTE_WORKER_DISPATCH_FAILED', message: 'Worker bận.' }, request_id: 'd1' });
  assert.equal(eDisp.code, 'REMOTE_WORKER_DISPATCH_FAILED');
  assert.equal(eDisp.tone, 'warn');
  assert.match(eDisp.message, /Worker bận/);
  assert.doesNotMatch(eDisp.message, /serverless nhẹ/);

  // extracting -> done
  let calls1 = 0;
  const resDone = await qs.pollGuestScanStatus('gsc_abc123', {
    intervalMs: 0,
    maxAttempts: 5,
    fetchImpl: async () => {
      calls1 += 1;
      const status = calls1 < 2 ? 'extracting' : 'done';
      return {
        ok: true,
        status: 200,
        json: async () => ({ success: true, data: { scan_id: 'gsc_abc123', status } }),
      };
    },
  });
  assert.equal(resDone.ok, true);
  assert.equal(resDone.status, 'done');
  assert.equal(calls1, 2);

  // extracting -> failed
  const resFail = await qs.pollGuestScanStatus('gsc_fail', {
    intervalMs: 0,
    maxAttempts: 3,
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: { scan_id: 'gsc_fail', status: 'failed', error_message: 'OCR failed' } }),
    }),
  });
  assert.equal(resFail.ok, false);
  assert.equal(resFail.status, 'failed');
  assert.match(resFail.error, /OCR failed/);

  // timeout
  const resTimeout = await qs.pollGuestScanStatus('gsc_slow', {
    intervalMs: 0,
    maxAttempts: 2,
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: { scan_id: 'gsc_slow', status: 'extracting' } }),
    }),
  });
  assert.equal(resTimeout.ok, false);
  assert.equal(resTimeout.status, 'timeout');
});

test('P3-JS-14: mapGuestError does not misclassify generic 503 as LOCAL_AI_UNAVAILABLE', () => {
  const eCfg = qs.mapGuestError(503, {
    error: {
      code: 'GUEST_CONFIG_ERROR',
      message: 'Production bắt buộc cấu hình GUEST_SIGNING_SECRET riêng biệt.',
    },
    request_id: 'cfg503',
  });
  assert.equal(eCfg.code, 'GUEST_CONFIG_ERROR');
  assert.equal(eCfg.tone, 'danger');
  assert.match(eCfg.message, /GUEST_SIGNING_SECRET/);
  assert.doesNotMatch(eCfg.message, /serverless nhẹ/);
  assert.match(eCfg.message, /cfg503/);

  // Non-JSON 503 response (empty parsed payload) still maps to SERVICE_UNAVAILABLE danger
  const eNonJson = qs.mapGuestError(503, {});
  assert.equal(eNonJson.code, 'SERVICE_UNAVAILABLE');
  assert.equal(eNonJson.tone, 'danger');
  assert.doesNotMatch(eNonJson.message, /serverless nhẹ/);
});

test('P3-JS-15: inspector.js blocks A/approve without extraction, handles HTTP 500/processing vs 404 failed, and detects failed retry job', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const inspectorSrc = fs.readFileSync(
    path.resolve(import.meta.dirname, '../../inference/web_app/static/js/inspector.js'),
    'utf8'
  );

  function makeEl(id) {
    const attrs = {};
    return {
      id,
      textContent: '',
      innerHTML: '',
      disabled: false,
      title: '',
      tagName: 'DIV',
      style: {},
      classList: { add() {}, remove() {}, contains() { return false; } },
      setAttribute(k, v) { attrs[k] = String(v); },
      getAttribute(k) { return attrs[k] ?? null; },
      addEventListener() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
    };
  }

  const els = {
    'extraction-failed-banner': makeEl('extraction-failed-banner'),
    'extraction-failed-msg': makeEl('extraction-failed-msg'),
    'btn-retry-extraction': makeEl('btn-retry-extraction'),
    'disp-doc-status-text': makeEl('disp-doc-status-text'),
    'btn-approve-doc': makeEl('btn-approve-doc'),
    'disp-inv-no': makeEl('disp-inv-no'),
    'disp-conf-pill': makeEl('disp-conf-pill'),
  };
  els['disp-doc-status-text'].textContent = 'Trích xuất thất bại';

  const keyHandlers = [];
  const fetchCalls = [];
  const notifications = [];
  let nextFetchImpl = async () => ({
    ok: false,
    status: 404,
    json: async () => ({ success: false, error: { message: 'Chưa có extraction.' } }),
  });

  const ctx = {
    console: { log() {}, warn() {}, error() {} },
    URLSearchParams,
    document: {
      activeElement: { tagName: 'BODY' },
      getElementById: (id) => els[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {},
      createElement: (tag) => makeEl(tag),
    },
    window: {
      INSPECTOR_WS_ID: 'ws_1',
      INSPECTOR_DOC_ID: 'doc_1',
      INSPECTOR_DOC_STATUS: 'failed',
      location: { search: '', reload() {} },
      addEventListener(ev, fn) { if (ev === 'keydown') keyHandlers.push(fn); },
      setTimeout,
    },
    fetch: async (url, opts) => {
      fetchCalls.push({ url, opts });
      return nextFetchImpl(url, opts);
    },
    notifyInspector: (msg, tone) => notifications.push({ msg, tone }),
    setTimeout,
  };
  ctx.globalThis = ctx;
  vm.runInNewContext(inspectorSrc, ctx);
  ctx.notifyInspector = (msg, tone) => notifications.push({ msg, tone });

  // 1) 404 on failed doc -> shows banner, disables approve, sets retry action
  await vm.runInNewContext('loadExtractionData()', ctx);
  assert.equal(els['extraction-failed-banner'].style.display, 'flex');
  assert.equal(els['btn-approve-doc'].disabled, true);
  assert.equal(els['btn-retry-extraction'].getAttribute('data-action'), 'retry');
  assert.equal(els['disp-doc-status-text'].textContent, 'Trích xuất thất bại');

  // 2) Keyboard shortcut 'a' AND reviewDocument('approve') are blocked without calling /review
  const beforeCalls = fetchCalls.length;
  vm.runInNewContext('initKeyboardShortcuts()', ctx);
  keyHandlers.forEach((fn) => fn({ key: 'a' }));
  await vm.runInNewContext("reviewDocument('approve')", ctx);
  assert.equal(fetchCalls.length, beforeCalls);
  assert.ok(notifications.some((n) => n.msg.includes('chưa có dữ liệu trích xuất')));

  // 3) Retry returning HTTP 200 with data.jobs[0].status === 'failed' MUST NOT report success or lock button
  nextFetchImpl = async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      success: true,
      data: { enqueued_count: 1, jobs: [{ document_id: 'doc_1', job_id: 'j_1', status: 'failed' }] },
    }),
  });
  await vm.runInNewContext('retryDocumentExtraction()', ctx);
  assert.equal(els['btn-retry-extraction'].disabled, false);
  assert.equal(els['btn-retry-extraction'].getAttribute('data-action'), 'retry');
  assert.equal(notifications.at(-1).tone, 'danger');

  // 4) HTTP 500 error MUST NOT overwrite document status or offer retry (offers reload instead)
  els['disp-doc-status-text'].textContent = 'Đã trích xuất';
  nextFetchImpl = async () => ({
    ok: false,
    status: 500,
    json: async () => ({ success: false, error: { message: 'DB error' } }),
  });
  await vm.runInNewContext('loadExtractionData()', ctx);
  assert.equal(els['disp-doc-status-text'].textContent, 'Đã trích xuất');
  assert.equal(els['btn-retry-extraction'].getAttribute('data-action'), 'reload');

  // 5) HTTP 404 on processing doc MUST NOT offer duplicate retry
  ctx.window.INSPECTOR_DOC_STATUS = 'processing';
  nextFetchImpl = async () => ({
    ok: false,
    status: 404,
    json: async () => ({ success: false, error: { message: 'Missing' } }),
  });
  await vm.runInNewContext('loadExtractionData()', ctx);
  assert.equal(els['btn-retry-extraction'].getAttribute('data-action'), 'reload');
  assert.equal(els['disp-doc-status-text'].textContent, 'Đang xử lý');

  // 6) Reload action invokes loadExtractionData() cleanly without ReferenceError
  await vm.runInNewContext('retryDocumentExtraction()', ctx);
  assert.equal(els['btn-retry-extraction'].getAttribute('data-action'), 'reload');
});
