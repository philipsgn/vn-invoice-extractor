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
