/**
 * Inspector JavaScript State Manager
 * Split-View Document Inspector with Optimistic Locking, Realtime Rule Validation,
 * Bounding Box Focus Pulse, RBAC Approvals, and Multi-page Canvas.
 */

const _urlParams = (typeof window !== 'undefined' && window.location && window.location.search)
  ? new URLSearchParams(window.location.search)
  : null;

const InspectorState = {
  workspaceId: window.INSPECTOR_WS_ID || 'ws_default',
  documentId: window.INSPECTOR_DOC_ID || '',
  previewDocumentId: window.INSPECTOR_DOC_ID || '',
  renderedPreviewDocumentId: null,
  previewRequest: 0,
  sourceRequest: 0,
  documentVersion: 1,
  lockedVersion: window.INSPECTOR_LOCKED_VERSION ?? (_urlParams && _urlParams.get('version') ? Number(_urlParams.get('version')) : null),
  runId: window.INSPECTOR_RUN_ID || (_urlParams ? _urlParams.get('run_id') : null),
  selectedClaimId: window.INSPECTOR_CLAIM_ID || (_urlParams ? _urlParams.get('claim_id') : null),
  selectedEvidenceId: window.INSPECTOR_EVIDENCE_ID || (_urlParams ? _urlParams.get('evidence_id') : null),
  workslopRun: null,
  activeSourceRaw: null,
  currentPage: 0,
  totalPages: 1,
  zoomLevel: 1.0,
  rotation: 0,
  extraction: null,
  hasExtraction: false,
  lineItems: [],
  validations: [],
  confidenceSummary: {},
  semanticAudit: {},
  confidenceThreshold: 0.85,
  _previewObjectUrl: null
};

document.addEventListener('DOMContentLoaded', async () => {
  initKeyboardShortcuts();
  if (InspectorState.documentId) {
    await loadExtractionData(InspectorState.documentId, InspectorState.lockedVersion);
    await loadDocumentPreview(0);
    if (InspectorState.runId) {
      await loadWorkslopVerificationRun(InspectorState.runId);
    }
  }
});

// ── 1. LOAD EXTRACTION & POPULATE FIELDS ──
async function loadExtractionData(targetDocId = null, targetVersion = null) {
  const wsId = InspectorState.workspaceId;
  const docId = targetDocId || InspectorState.documentId;
  if (!docId) return;

  try {
    const verQuery = (targetVersion !== null && targetVersion !== undefined && targetVersion !== '')
      ? `?version=${encodeURIComponent(targetVersion)}`
      : '';
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/extraction${verQuery}`);
    const json = await res.json().catch(() => ({}));

    if (res.ok && json && json.success && json.data) {
      InspectorState.hasExtraction = true;
      hideExtractionMissingState();
      InspectorState.extraction = json.data.extraction || {};
      InspectorState.lineItems = json.data.line_items || [];
      InspectorState.validations = json.data.validations || [];
      InspectorState.documentVersion = InspectorState.extraction.version || Number(targetVersion || 1);
      const verBadgeEl = document.getElementById('disp-version-badge');
      if (verBadgeEl) verBadgeEl.textContent = `Phiên bản ${InspectorState.documentVersion}`;
      InspectorState.confidenceSummary = InspectorState.extraction.confidence_summary || {};
      InspectorState.semanticAudit = InspectorState.extraction.semantic_audit || {};
      if (json.data.document && json.data.document.page_count) {
        InspectorState.totalPages = Math.max(1, Number(json.data.document.page_count));
        updatePageIndicator();
      }
      if (json.data.is_locked_version || (targetVersion !== null && targetVersion !== undefined)) {
        InspectorState.isLockedVersion = true;
        updateLockedVersionBanner(true, InspectorState.documentVersion, json.data.document?.filename || docId);
      } else {
        InspectorState.isLockedVersion = false;
      }

      const ext = InspectorState.extraction;
      const sem = InspectorState.semanticAudit || {};
      const isKnowledgeDoc = (
        String(ext.invoice_type || '').toUpperCase() === 'TAI_LIEU_NOI_BO'
        || ['docx_knowledge', 'pdf_knowledge'].includes(String(sem.doc_category || '').toLowerCase())
      );

      if (isKnowledgeDoc) {
        renderKnowledgeReaderView(ext, sem);
        return;
      }

      const krPanel = document.getElementById('knowledge-reader-panel');
      const invPanel = document.getElementById('invoice-inspector-panel');
      if (krPanel) krPanel.style.display = 'none';
      if (invPanel) invPanel.style.display = 'flex';

      renderHeaderFields();
      renderLineItems();
      renderValidations();
      renderSemanticAdvisory();
      renderDynamicBoundingBoxes(json.data.entities_bbox || InspectorState.extraction.entities_bbox);
      loadAuditTrail();
    } else if (res.status === 404) {
      console.warn('Extraction not found:', json && json.error);
      showExtractionMissingState(json, { status: 404, kind: 'missing' });
    } else {
      console.error('Extraction request failed:', res.status, json && json.error);
      showExtractionMissingState(json, { status: res.status, kind: 'error' });
    }
  } catch (err) {
    console.error('Failed to load extraction:', err);
    showExtractionMissingState(null, { status: 0, kind: 'network' });
  }
}

function hideExtractionMissingState() {
  const banner = document.getElementById('extraction-failed-banner');
  if (banner) banner.style.display = 'none';
  const approveBtn = document.getElementById('btn-approve-doc');
  if (approveBtn) {
    approveBtn.disabled = false;
    approveBtn.title = 'Phê duyệt vào sổ kế toán';
  }
  const confPill = document.getElementById('disp-conf-pill');
  if (confPill) confPill.style.display = '';
}

function showExtractionMissingState(json, meta = { status: 404, kind: 'missing' }) {
  InspectorState.hasExtraction = false;
  const docStatus = String(window.INSPECTOR_DOC_STATUS || '').toLowerCase();
  const isFailed = docStatus === 'failed';
  const isActiveJob = docStatus === 'queued' || docStatus === 'processing';
  const banner = document.getElementById('extraction-failed-banner');
  const msgEl = document.getElementById('extraction-failed-msg');
  const retryBtn = document.getElementById('btn-retry-extraction');
  const statusEl = document.getElementById('disp-doc-status-text');
  const approveBtn = document.getElementById('btn-approve-doc');
  const invNo = document.getElementById('disp-inv-no');
  const confPill = document.getElementById('disp-conf-pill');
  const serverMsg = json && json.error && json.error.message ? String(json.error.message) : '';

  if (approveBtn) {
    approveBtn.disabled = true;
    approveBtn.title = 'Không thể phê duyệt khi chưa tải được dữ liệu trích xuất';
  }
  if (confPill) confPill.style.display = 'none';

  // Distinguish HTTP/network load failures from a real missing extraction (404)
  if (meta.kind === 'error' || meta.kind === 'network') {
    if (banner) {
      banner.style.display = 'flex';
      banner.style.background = 'var(--color-danger-bg)';
      banner.style.borderColor = 'rgba(220,38,38,0.3)';
      banner.style.color = 'var(--color-danger)';
    }
    if (msgEl) {
      msgEl.textContent = meta.kind === 'network'
        ? 'Lỗi kết nối khi tải dữ liệu trích xuất. Vui lòng thử tải lại.'
        : (serverMsg || `Không thể tải dữ liệu trích xuất (HTTP ${meta.status}).`);
    }
    if (retryBtn) {
      retryBtn.style.display = '';
      retryBtn.disabled = false;
      retryBtn.setAttribute('data-action', 'reload');
      retryBtn.textContent = 'Tải lại';
    }
    return;
  }

  // HTTP 404 — genuine missing extraction: differentiate active job vs failed vs not-yet-extracted
  if (isActiveJob) {
    if (banner) {
      banner.style.display = 'flex';
      banner.style.background = 'var(--color-warning-bg)';
      banner.style.borderColor = 'rgba(245,158,11,0.35)';
      banner.style.color = '#92400E';
    }
    if (msgEl) {
      msgEl.textContent = 'Chứng từ đang được AI Worker xử lý. Vui lòng đợi ít giây rồi tải lại trang.';
    }
    if (retryBtn) {
      retryBtn.style.display = '';
      retryBtn.disabled = false;
      retryBtn.setAttribute('data-action', 'reload');
      retryBtn.textContent = 'Kiểm tra lại';
    }
    if (statusEl) {
      statusEl.textContent = docStatus === 'queued' ? 'Đang chờ xử lý' : 'Đang xử lý';
      statusEl.style.color = 'var(--color-warning, #B45309)';
    }
    if (invNo) invNo.textContent = 'Đang xử lý';
    return;
  }

  if (banner) {
    banner.style.display = 'flex';
    if (isFailed) {
      banner.style.background = 'var(--color-danger-bg)';
      banner.style.borderColor = 'rgba(220,38,38,0.3)';
      banner.style.color = 'var(--color-danger)';
    } else {
      banner.style.background = 'var(--color-warning-bg)';
      banner.style.borderColor = 'rgba(245,158,11,0.35)';
      banner.style.color = '#92400E';
    }
  }
  if (msgEl) {
    msgEl.textContent = isFailed
      ? 'Trích xuất chứng từ thất bại. Bấm "Thử trích xuất lại" để chạy lại AI Worker.'
      : (serverMsg || 'Chứng từ chưa có dữ liệu trích xuất.');
  }
  if (retryBtn) {
    retryBtn.style.display = '';
    retryBtn.disabled = false;
    retryBtn.setAttribute('data-action', 'retry');
    retryBtn.textContent = isFailed ? 'Thử trích xuất lại' : 'Trích xuất ngay';
  }
  if (statusEl) {
    statusEl.textContent = isFailed ? 'Trích xuất thất bại' : 'Chưa trích xuất';
    statusEl.style.color = isFailed ? 'var(--color-danger)' : 'var(--color-warning, #B45309)';
  }
  if (invNo) invNo.textContent = isFailed ? 'Lỗi trích xuất' : 'Chưa trích xuất';
}

async function retryDocumentExtraction() {
  const wsId = window.INSPECTOR_WS_ID || InspectorState.workspaceId;
  const docId = window.INSPECTOR_DOC_ID || InspectorState.documentId;
  const btn = document.getElementById('btn-retry-extraction');
  const msgEl = document.getElementById('extraction-failed-msg');
  if (!wsId || !docId) return;
  if (btn && btn.getAttribute('data-action') === 'reload') {
    await loadExtractionData();
    return;
  }
  const idleLabel = String(window.INSPECTOR_DOC_STATUS || '').toLowerCase() === 'failed'
    ? 'Thử trích xuất lại'
    : 'Trích xuất ngay';
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Đang gửi lại...';
  }
  try {
    const res = await fetch(`/api/v1/workspaces/${encodeURIComponent(wsId)}/documents/batch-extract`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document_ids: [docId] }),
    });
    const json = await res.json().catch(() => ({}));
    const jobs = (json && json.data && Array.isArray(json.data.jobs)) ? json.data.jobs : [];
    const targetJob = jobs.find((j) => j && String(j.document_id) === String(docId)) || jobs[0] || null;
    const jobStatus = targetJob ? String(targetJob.status || '').toLowerCase() : '';
    const jobFailed = !targetJob || jobStatus === 'failed';

    if (res.ok && json && json.success && !jobFailed) {
      if (typeof notifyInspector === 'function') {
        notifyInspector('Đã gửi yêu cầu trích xuất lại. Vui lòng đợi trong giây lát.', 'success');
      }
      if (msgEl) msgEl.textContent = 'Đã đưa chứng từ vào hàng đợi trích xuất lại. Bấm "Kiểm tra lại" sau ít giây để xem kết quả.';
      if (btn) {
        btn.disabled = false;
        btn.setAttribute('data-action', 'reload');
        btn.textContent = 'Kiểm tra lại';
      }
      return;
    }

    const errMsg = jobFailed && res.ok && json && json.success
      ? 'AI Worker không thể nhận yêu cầu trích xuất lúc này. Vui lòng thử lại sau.'
      : ((json && json.error && json.error.message) || 'Không thể gửi yêu cầu trích xuất lại.');
    if (typeof notifyInspector === 'function') notifyInspector(errMsg, 'danger');
    if (msgEl) msgEl.textContent = errMsg;
    if (btn) {
      btn.disabled = false;
      btn.setAttribute('data-action', 'retry');
      btn.textContent = idleLabel;
    }
  } catch (err) {
    if (typeof notifyInspector === 'function') notifyInspector('Lỗi kết nối khi thử trích xuất lại.', 'danger');
    if (btn) {
      btn.disabled = false;
      btn.setAttribute('data-action', 'retry');
      btn.textContent = idleLabel;
    }
  }
}

function updateLockedVersionBanner(visible, version, labelText = '') {
  const banner = document.getElementById('inspector-locked-version-banner');
  if (!banner) return;
  if (!visible) {
    banner.style.display = 'none';
    return;
  }
  banner.style.display = 'flex';
  const txtEl = document.getElementById('locked-version-text');
  const msg = `Đang xem phiên bản khóa v${version}${labelText ? ` (${labelText})` : ''}`;
  if (txtEl) {
    txtEl.textContent = msg;
  } else {
    banner.textContent = msg;
  }
  const backBtn = document.getElementById('btn-back-to-draft');
  if (backBtn) {
    backBtn.style.display = InspectorState.previewDocumentId !== InspectorState.documentId ? 'inline-flex' : 'none';
  }
}

function renderStructuredTablesIntoContainer(tables, tablesHost = document.getElementById('kr-tables-container')) {
  if (!tablesHost) return;
  tablesHost.innerHTML = '';
  if (!Array.isArray(tables) || tables.length === 0) return;

  tables.forEach((tbl, tIdx) => {
    const tableId = (tbl && !Array.isArray(tbl) && tbl.table_id) ? String(tbl.table_id) : `table_${tIdx + 1}`;
    const rows = Array.isArray(tbl) ? tbl : (Array.isArray(tbl?.rows) ? tbl.rows : []);
    if (rows.length === 0) return;

    const tableEl = document.createElement('table');
    tableEl.className = 'data-table';
    tableEl.setAttribute('data-table-id', tableId);
    tableEl.style.width = '100%';
    tableEl.style.borderCollapse = 'collapse';
    tableEl.style.fontSize = '0.78rem';

    const thead = document.createElement('thead');
    const hdrRow = document.createElement('tr');
    const hdrCells = Array.isArray(rows[0]) ? rows[0] : [];
    hdrCells.forEach((h) => {
      const th = document.createElement('th');
      th.style.padding = '6px 8px';
      th.style.textAlign = 'left';
      th.textContent = String(h ?? '');
      hdrRow.appendChild(th);
    });
    thead.appendChild(hdrRow);
    tableEl.appendChild(thead);

    const tbody = document.createElement('tbody');
    rows.slice(1).forEach((rowCells, rOffset) => {
      if (!Array.isArray(rowCells)) return;
      const rowNo = tbl.lineNumbers?.[rOffset] ?? (rOffset + 1);
      const tr = document.createElement('tr');
      tr.setAttribute('data-table-id', tableId);
      tr.setAttribute('data-row', String(rowNo));
      rowCells.forEach((cellVal, cIdx) => {
        const td = document.createElement('td');
        td.style.padding = '6px 8px';
        td.setAttribute('data-table-id', tableId);
        td.setAttribute('data-row', String(rowNo));
        td.setAttribute('data-column', String(tbl.columnKeys?.[cIdx] ?? cIdx));
        td.textContent = String(cellVal ?? '');
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    tableEl.appendChild(tbody);
    tablesHost.appendChild(tableEl);
  });
}

function renderKnowledgeReaderView(ext, sem) {
  const krPanel = document.getElementById('knowledge-reader-panel');
  const invPanel = document.getElementById('invoice-inspector-panel');
  const bboxBtn = document.getElementById('btn-toggle-bbox');
  const bboxSvg = document.getElementById('dynamic-bbox-svg');
  if (invPanel) invPanel.style.display = 'none';
  if (krPanel) krPanel.style.display = 'flex';
  if (bboxBtn) bboxBtn.style.display = 'none';
  if (bboxSvg) bboxSvg.innerHTML = '';

  let raw = {};
  try {
    raw = typeof ext.raw_json === 'string' ? JSON.parse(ext.raw_json || '{}') : (ext.raw_json || {});
  } catch (e) { raw = {}; }

  const paragraphs = Array.isArray(raw.paragraphs) ? raw.paragraphs : [];
  const tables = Array.isArray(raw.tables) ? raw.tables : [];
  const headings = Array.isArray(raw.headings) ? raw.headings : [];
  const pageCount = Number(raw.page_count || 0);
  const fullText = String(raw.full_text || paragraphs.join('\n')).trim();

  const breadcrumb = document.getElementById('disp-inv-no-breadcrumb');
  if (breadcrumb) breadcrumb.textContent = 'Tài liệu nội bộ';

  const statsBadge = document.getElementById('kr-stats-badge');
  if (statsBadge) {
    const parts = [];
    if (pageCount > 0) parts.push(`${pageCount} trang`);
    parts.push(`${paragraphs.length} đoạn văn`);
    if (tables.length > 0) parts.push(`${tables.length} bảng`);
    statsBadge.textContent = parts.join(' · ');
  }

  const summaryEl = document.getElementById('kr-analyst-summary');
  if (summaryEl) {
    summaryEl.textContent = sem.analyst_summary || raw.analyst_summary || 'Tài liệu nội bộ đã được lập chỉ mục văn bản cho Trợ lý RAG.';
  }

  const headingsEl = document.getElementById('kr-headings-list');
  if (headingsEl && headings.length > 0) {
    headingsEl.style.display = 'flex';
    headingsEl.innerHTML = headings.slice(0, 6).map(h => (
      `<span class="badge" style="font-size:0.7rem;">${escapeHtml(String(h))}</span>`
    )).join('');
  }

  renderStructuredTablesIntoContainer(tables);

  const fullTextEl = document.getElementById('kr-full-text');
  if (fullTextEl) {
    fullTextEl.textContent = fullText || 'Chưa có nội dung văn bản.';
  }
}

function copyKnowledgeText() {
  const txt = document.getElementById('kr-full-text')?.textContent || '';
  if (!txt) return;
  navigator.clipboard?.writeText(txt).then(() => {
    notifyInspector('Đã sao chép nội dung văn bản.');
  });
}

async function overrideInspectorCategory(newCategory) {
  try {
    const res = await fetch(`/api/v1/workspaces/${InspectorState.workspaceId}/documents/${InspectorState.documentId}/category`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category: newCategory })
    });
    const json = await res.json();
    if (json.success) {
      notifyInspector('Đã cập nhật phân loại tài liệu.');
      window.location.reload();
    } else {
      notifyInspector(json.error?.message || 'Không thể đổi phân loại', 'danger');
    }
  } catch (e) {
    notifyInspector('Lỗi kết nối khi đổi phân loại.', 'danger');
  }
}

function renderHeaderFields() {
  const ext = InspectorState.extraction;
  if (!ext) return;

  const cleanStr = (v) => String(v || '').replace(/~/g, ' ').replace(/\s+/g, ' ').trim();

  const cleanInvNo = cleanStr(ext.invoice_number);
  const invNoText = cleanInvNo || 'Chưa có số';
  const invNo = document.getElementById('disp-inv-no');
  if (invNo) invNo.textContent = cleanInvNo ? `#${cleanInvNo}` : 'Chưa có số';

  const invBreadcrumb = document.getElementById('disp-inv-no-breadcrumb');
  if (invBreadcrumb && cleanInvNo) invBreadcrumb.textContent = `#${cleanInvNo}`;

  const vendor = document.getElementById('disp-vendor-name');
  if (vendor) vendor.value = cleanStr(ext.vendor_name);

  const tax = document.getElementById('disp-seller-tax');
  if (tax) tax.value = cleanStr(ext.vendor_tax_id);

  const date = document.getElementById('disp-date');
  if (date) date.value = cleanStr(ext.invoice_date);

  const total = document.getElementById('disp-grand-total');
  if (total) total.textContent = `${safeFormatMoney(ext.total_amount)} đ`;

  const confPill = document.getElementById('disp-conf-pill');
  if (confPill) {
    const conf = Math.round((ext.confidence_score || 0.95) * 100);
    confPill.textContent = `Độ tin cậy: ${conf}%`;
    if (ext.confidence_score < InspectorState.confidenceThreshold) {
      confPill.style.background = 'var(--color-warning-bg)';
      confPill.style.color = 'var(--color-warning)';
    }
  }

  const confSummary = InspectorState.confidenceSummary || {};
  const fieldTiers = confSummary.field_tiers || confSummary;
  applyFieldTier('badge-vendor', 'disp-vendor-name', 'bbox-vendor', fieldTiers['vendor_name']);
  applyFieldTier('badge-tax', 'disp-seller-tax', 'bbox-tax', fieldTiers['vendor_tax_id']);
  applyFieldTier('badge-total', null, 'bbox-total', fieldTiers['total_amount']);
  applyFieldTier('badge-date', 'disp-date', null, fieldTiers['invoice_date']);
  applyFieldTier('badge-inv-no', null, null, fieldTiers['invoice_number']);
}

function applyFieldTier(badgeId, inputId, bboxId, tierData) {
  const tier = (tierData && tierData.tier) ? tierData.tier.toUpperCase() : 'YELLOW';
  const reason = (tierData && tierData.reason) ? tierData.reason : 'Cần đối chiếu dữ liệu trích xuất.';

  // 1. Badge element (100% clean monochrome/emerald mint text, zero emojis)
  const badge = document.getElementById(badgeId);
  if (badge) {
    badge.className = 'badge-tier';
    if (tier === 'GREEN') {
      badge.classList.add('badge-tier-green');
      badge.textContent = 'Đề xuất (Cần duyệt)';
      badge.title = `Đề xuất ít rủi ro (Cần người duyệt): ${reason}`;
    } else if (tier === 'RED') {
      badge.classList.add('badge-tier-red');
      badge.textContent = 'Cần kiểm tra';
      badge.title = `Cảnh báo cần kiểm tra: ${reason}`;
    } else {
      badge.classList.add('badge-tier-yellow');
      badge.textContent = 'Cần đối chiếu';
      badge.title = `Cần kiểm tra viên đối chiếu: ${reason}`;
    }
  }

  // 2. Input border element
  if (inputId) {
    const inputEl = document.getElementById(inputId);
    if (inputEl) {
      if (tier === 'RED') {
        inputEl.style.borderColor = 'var(--color-danger)';
        inputEl.style.background = 'var(--color-danger-bg)';
      } else if (tier === 'YELLOW') {
        inputEl.style.borderColor = 'var(--color-warning)';
        inputEl.style.background = 'var(--color-warning-bg)';
      } else {
        inputEl.style.borderColor = 'var(--primary-border)';
        inputEl.style.background = 'var(--bg-surface)';
      }
    }
  }

  // 3. Canvas Bounding Box Color Coding
  if (bboxId) {
    const boxEl = document.getElementById(bboxId);
    if (boxEl) {
      if (tier === 'RED') {
        boxEl.style.borderColor = '#DC2626';
        boxEl.style.backgroundColor = 'rgba(220, 38, 38, 0.14)';
      } else if (tier === 'YELLOW') {
        boxEl.style.borderColor = '#D97706';
        boxEl.style.backgroundColor = 'rgba(217, 119, 6, 0.14)';
      } else {
        boxEl.style.borderColor = '#0D9488';
        boxEl.style.backgroundColor = 'rgba(13, 148, 136, 0.14)';
      }
    }
  }
}

function renderSemanticAdvisory() {
  const audit = InspectorState.semanticAudit || {};
  const pill = document.getElementById('advisory-framework-pill');
  const list = document.getElementById('advisory-notes-list');

  if (pill) {
    const fullFramework = audit.statutory_framework || 'Luật Thuế GTGT 2024 & TT 69/2025';
    pill.title = fullFramework;
    pill.textContent = fullFramework.length > 34
      ? 'Luật 48/2024 · NĐ 181/2025'
      : fullFramework;
  }

  if (list) {
    const notes = audit.advisory_notes || [];
    const flags = audit.flags || [];

    if (notes.length === 0 && flags.length === 0) {
      list.innerHTML = `<div style="color:var(--color-success); font-weight:500;">Hóa đơn phù hợp với quy định thuế hiện hành và chưa phát hiện rủi ro chi phí.</div>`;
      return;
    }

    let html = '';
    notes.forEach(n => {
      const isWarn = flags.length > 0;
      const dotColor = isWarn ? 'var(--color-warning)' : 'var(--primary-color)';
      const textColor = isWarn ? 'var(--color-warning)' : 'var(--text-primary)';
      html += `<div style="color:${textColor}; display:flex; align-items:flex-start; gap:8px;">
        <span style="width:6px; height:6px; border-radius:50%; background:${dotColor}; margin-top:6px; flex-shrink:0;"></span>
        <span>${escapeHtml(n)}</span>
      </div>`;
    });
    list.innerHTML = html;
  }
}

function renderLineItems() {
  const tbody = document.getElementById('line-items-tbody');
  if (!tbody) return;

  const cleanStr = (v) => String(v || '').replace(/~/g, ' ').replace(/\s+/g, ' ').trim();

  if (!InspectorState.lineItems || InspectorState.lineItems.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="5" style="padding:20px; text-align:center; color:var(--text-muted); font-size:0.78rem;">
          Chưa có dòng hàng hóa chi tiết nào được bóc tách.
        </td>
      </tr>
    `;
  } else {
    tbody.innerHTML = InspectorState.lineItems.map((item, idx) => {
      const desc = cleanStr(item.description || item.name || '');
      const rowTotal = item.total_amount ?? item.total ?? item.amount ?? 0;
      const rowNo = item.line_no || idx + 1;
      return `
        <tr id="line-item-row-${idx}" class="line-item-row" data-table-id="line_items" data-row="${rowNo}" data-line-no="${rowNo}">
          <td data-table-id="line_items" data-row="${rowNo}" data-column="description">
            <input class="table-input" value="${escapeHtml(desc)}"
                   onchange="updateLineItemField(${idx}, 'description', this.value)" />
          </td>
          <td style="width:64px;" data-table-id="line_items" data-row="${rowNo}" data-column="quantity">
            <input class="table-input font-mono text-right" type="number" step="any" value="${item.quantity || 0}"
                   onchange="updateLineItemField(${idx}, 'quantity', this.value)" />
          </td>
          <td style="width:112px; min-width:104px;" data-table-id="line_items" data-row="${rowNo}" data-column="unit_price">
            <input class="table-input font-mono text-right" style="min-width:96px;" type="number" step="any" value="${item.unit_price || 0}"
                   onchange="updateLineItemField(${idx}, 'unit_price', this.value)" />
          </td>
          <td style="width:115px; font-weight:700;" class="font-mono text-right" data-table-id="line_items" data-row="${rowNo}" data-column="total_amount">
            ${safeFormatMoney(rowTotal)} đ
          </td>
          <td style="width:34px; text-align:center;">
            <button class="btn-delete-row" onclick="deleteLineItem(${idx})" title="Xóa dòng">×</button>
          </td>
        </tr>
      `;
    }).join('');
  }

  const countBadge = document.getElementById('disp-items-count-text');
  if (countBadge) countBadge.textContent = `Hàng hóa & dịch vụ (${InspectorState.lineItems.length} mục)`;
}

const RULE_LABELS_VI = {
  Kiem_Tra_Dinh_Dang_MST: 'Kiểm tra mã số thuế',
  Kiem_Tra_Toan_Hoc_Hoa_Don: 'Kiểm tra phép tính tổng tiền',
  Kiem_Tra_Thue_Suat_GTGT: 'Kiểm tra thuế suất GTGT',
  Thanh_Toan_Khong_Dung_Tien_Mat_RulePack_2026: 'Điều kiện thanh toán không dùng tiền mặt',
  Phat_Hien_Trung_Lap_Tuyet_Doi: 'Phát hiện trùng lặp tuyệt đối',
  Nghi_Van_Trung_Lap_Hoa_Don: 'Nghi ngờ trùng lặp hóa đơn',
  Kiem_Tra_Duy_Nhat: 'Kiểm tra tính duy nhất hóa đơn',
  Kiem_Tra_Chi_Trung_Thanh_Toan: 'Kiểm tra chi trùng thanh toán',
  RULE_MATH_001: 'Kiểm tra phép tính',
  RULE_MST_001: 'Kiểm tra mã số thuế',
  RULE_DUP_EXACT: 'Phát hiện hóa đơn trùng',
  RULE_DUP_NEAR: 'Nghi ngờ trùng lặp',
  DUPLICATE_CHECK: 'Kiểm tra trùng lặp',
  RULE_NON_CASH_5M: 'Ngưỡng thanh toán không dùng tiền mặt',
  RULE_VAT_RATE: 'Kiểm tra thuế suất GTGT',
};

const AUDIT_ACTION_LABELS_VI = {
  REVIEW_APPROVE: 'Phê duyệt',
  REVIEW_REJECT: 'Từ chối',
  REVIEW_EDIT: 'Chỉnh sửa dữ liệu',
  EXTRACTION_EDIT: 'Chỉnh sửa dữ liệu',
  EDIT_EXTRACTION: 'Chỉnh sửa dữ liệu',
  REVIEW_REOPEN: 'Mở lại rà soát',
  DOCUMENT_UPLOAD: 'Tải lên chứng từ',
  UPLOAD: 'Tải lên chứng từ',
  EXPORT_BATCH_CREATED: 'Xuất dữ liệu',
  RECONCILE_MATCH: 'Đối soát sao kê',
};

const AUDIT_DIFF_LABELS_VI = {
  comment: 'Ghi chú',
  status: 'Trạng thái',
  version: 'Phiên bản',
  reason: 'Lý do',
};

function renderValidations() {
  const list = document.getElementById('validations-list');
  if (!list) return;

  if (InspectorState.validations.length === 0) {
    list.innerHTML = `<div style="font-size:0.76rem; color:var(--text-muted); font-weight:500;">Chưa có kết quả kiểm tra quy tắc.</div>`;
    return;
  }

  list.innerHTML = InspectorState.validations.map(v => {
    const status = (v.status || '').toUpperCase();
    const isPass = status === 'PASS' || v.severity === 'info';
    const isFail = status === 'FAIL';
    const color = isPass ? 'var(--color-success)' : (isFail ? 'var(--color-danger)' : 'var(--color-warning)');
    const rawKey = v.rule_name || v.rule_id || '';
    const title = RULE_LABELS_VI[rawKey] || RULE_LABELS_VI[v.rule_id] || rawKey || 'Kiểm tra quy tắc';
    return `
      <div style="font-size:0.76rem; margin-bottom:4px; color:${color}; display:flex; align-items:flex-start; gap:8px;">
        <span style="width:6px; height:6px; border-radius:50%; background:${color}; margin-top:6px; flex-shrink:0;"></span>
        <span><strong>${escapeHtml(title)}:</strong> ${escapeHtml(v.message)}</span>
      </div>
    `;
  }).join('');
}

async function loadAuditTrail() {
  const wsId = InspectorState.workspaceId;
  const docId = InspectorState.documentId;
  const container = document.querySelector('.audit-timeline');
  if (!container) return;

  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/audit`);
    const json = await res.json();
    if (json.success && json.data && json.data.length > 0) {
      container.innerHTML = json.data.map(item => {
        const timeStr = item.created_at ? new Date(item.created_at).toLocaleString('vi-VN') : 'Vừa xong';
        const user = escapeHtml(item.user_name || 'Hệ thống');
        const rawAction = String(item.action || '').trim();
        const action = escapeHtml(AUDIT_ACTION_LABELS_VI[rawAction] || rawAction || 'Chỉnh sửa');
        let diffDesc = '';
        if (item.diff) {
          if (typeof item.diff === 'object') {
            const keys = Object.keys(item.diff);
            if (keys.length > 0) {
              diffDesc = keys.map(k => {
                const label = AUDIT_DIFF_LABELS_VI[k] || k;
                return `<strong>${escapeHtml(label)}</strong>: ${escapeHtml(String(item.diff[k]))}`;
              }).join(', ');
            }
          } else {
            diffDesc = escapeHtml(String(item.diff));
          }
        }
        return `
          <div class="audit-row" style="display:flex; flex-direction:column; gap:4px; padding:8px 0; border-bottom:1px solid var(--border-subtle);">
            <div style="display:flex; justify-content:space-between; font-size:0.75rem; color:var(--text-muted);">
              <span class="audit-time" style="font-weight:600; color:var(--text-primary);">${user}</span>
              <span>${timeStr}</span>
            </div>
            <div style="font-size:0.78rem; color:var(--text-secondary);">
              <span class="badge-mono" style="font-size:0.7rem; padding:1px 5px; margin-right:4px;">${action}</span>
              ${diffDesc || 'Đã ghi nhận thay đổi kiểm toán'}
            </div>
          </div>
        `;
      }).join('');
    } else {
      container.innerHTML = `
        <div class="audit-row">
          <span class="audit-time">Hệ thống</span>
          <span>Trích xuất ban đầu qua LayoutLMv3 All-in-One Engine</span>
        </div>
      `;
    }
  } catch (err) {
    console.error('Failed to load audit trail:', err);
  }
}

// ── 2. EDITING WITH OPTIMISTIC LOCKING & SAFE REALTIME MATH ──
async function saveFieldChange(fieldName, newValue) {
  const wsId = InspectorState.workspaceId;
  const docId = InspectorState.documentId;
  const ver = InspectorState.documentVersion;

  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/extraction/field`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        version: ver,
        field: fieldName,
        value: newValue
      })
    });
    const json = await res.json();

    if (json.success) {
      InspectorState.documentVersion = json.data.new_version;
      notifyInspector(`Đã lưu ${fieldName} (v${json.data.new_version})`);
      if (json.data.validations) {
        InspectorState.validations = json.data.validations;
        renderValidations();
      }
      loadAuditTrail();
    } else if (res.status === 409) {
      alert("XUNG ĐỘT PHIÊN BẢN (409 Conflict): " + (json.error ? json.error.message : "Dữ liệu đã bị sửa bởi phiên khác. Đang tải lại."));
      await loadExtractionData();
    } else {
      alert("Lỗi lưu dữ liệu: " + (json.error ? json.error.message : "Thất bại."));
    }
  } catch (err) {
    alert("Lỗi kết nối: " + err.message);
  }
}

function updateLineItemField(idx, field, rawValue) {
  const item = InspectorState.lineItems[idx];
  if (!item) return;

  if (field === 'quantity') {
    item.quantity = safeParseNumber(rawValue);
    item.total_amount = item.quantity * (item.unit_price || 0);
  } else if (field === 'unit_price') {
    item.unit_price = safeParseNumber(rawValue);
    item.total_amount = (item.quantity || 1) * item.unit_price;
  } else {
    item[field] = rawValue;
  }

  // Recalculate grand total
  recalculateGrandTotal();
  renderLineItems();

  // Save via optimistic locking
  saveFieldChange(`line_item_${idx}_${field}`, rawValue);
}

function deleteLineItem(idx) {
  InspectorState.lineItems.splice(idx, 1);
  recalculateGrandTotal();
  renderLineItems();
  saveFieldChange('line_items', JSON.stringify(InspectorState.lineItems));
}

function addLineItem() {
  const newLine = {
    line_no: InspectorState.lineItems.length + 1,
    description: "Hàng hóa / dịch vụ mới",
    quantity: 1.0,
    unit_price: 0.0,
    total_amount: 0.0
  };
  InspectorState.lineItems.push(newLine);
  renderLineItems();
  saveFieldChange('line_items', JSON.stringify(InspectorState.lineItems));
}

function recalculateGrandTotal() {
  let sum = 0.0;
  for (const it of InspectorState.lineItems) {
    sum += safeParseNumber(it.total_amount);
  }
  if (InspectorState.extraction) {
    InspectorState.extraction.total_amount = sum;
  }
  const total = document.getElementById('disp-grand-total');
  if (total) total.textContent = `${safeFormatMoney(sum)} đ`;
}

// ── 3. RBAC REVIEW APPROVAL (Chief/Admin Only) ──
function requestReviewComment(action) {
  const dialog = document.getElementById('review-comment-dialog');
  const form = document.getElementById('review-comment-form');
  const input = document.getElementById('review-comment-input');
  const title = document.getElementById('review-comment-title');
  const submit = document.getElementById('review-comment-submit');
  if (!dialog || !form || !input || !title || !submit || dialog.open) return Promise.resolve(null);

  title.textContent = action === 'approve' ? 'Ghi chú phê duyệt' : 'Ghi chú từ chối';
  submit.textContent = action === 'approve' ? 'Phê duyệt' : 'Từ chối';
  input.value = '';

  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      resolve(dialog.returnValue === 'submit' ? input.value.trim() : null);
    }, { once: true });
    dialog.showModal();
    input.focus();
  });
}

async function reviewDocument(action) {
  if (action === 'approve' && !InspectorState.hasExtraction) {
    notifyInspector('Không thể phê duyệt chứng từ chưa có dữ liệu trích xuất.', 'warning');
    return;
  }
  if (action === 'approve' && InspectorState.isLockedVersion) {
    notifyInspector('Đang xem phiên bản lịch sử. Vui lòng quay về phiên bản hiện tại trước khi phê duyệt.', 'warning');
    return;
  }
  const wsId = InspectorState.workspaceId;
  const docId = InspectorState.documentId;
  const comment = await requestReviewComment(action);
  if (comment === null) return;

  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        action: action,
        comment: comment,
        expected_version: InspectorState.documentVersion
      })
    });
    const json = await res.json();

    if (json.success) {
      notifyInspector(`Đã ${action === 'approve' ? 'phê duyệt' : 'từ chối'} chứng từ.`, 'success');
      window.setTimeout(() => window.location.reload(), 500);
    } else if (res.status === 403) {
      notifyInspector(json.error?.message || 'Tài khoản hiện tại không có quyền phê duyệt.', 'danger');
    } else {
      notifyInspector(json.error?.message || 'Không thể cập nhật trạng thái chứng từ.', 'danger');
    }
  } catch (err) {
    notifyInspector(`Lỗi kết nối: ${err.message}`, 'danger');
  }
}

function isCurrentDocXml() {
  const extType = String((InspectorState.extraction && InspectorState.extraction.invoice_type) || '').toUpperCase();
  const bcEl = document.getElementById('disp-inv-no-breadcrumb');
  const docName = String((bcEl && bcEl.textContent) || '').toLowerCase();
  return extType.includes('XML') || docName.endsWith('.xml');
}

function showPreviewPlaceholder(img, title, message, isError) {
  if (img) img.style.display = 'none';
  const viewport = document.getElementById('canvas-viewport');
  if (!viewport) return;
  let ph = document.getElementById('xml-preview-placeholder');
  if (!ph) {
    ph = document.createElement('div');
    ph.id = 'xml-preview-placeholder';
    ph.style.cssText = 'max-width:340px; padding:28px 24px; border-radius:16px; background:var(--bg-surface); border:1px solid var(--border-color); text-align:center; color:var(--text-secondary); font-size:0.84rem; line-height:1.6; box-shadow:var(--shadow-sm);';
    viewport.appendChild(ph);
  }
  ph.innerHTML = '';
  const heading = document.createElement('div');
  heading.style.cssText = `font-weight:600; color:${isError ? 'var(--color-danger)' : 'var(--text-primary)'}; margin-bottom:6px;`;
  heading.textContent = title;
  const body = document.createElement('div');
  body.textContent = message;
  ph.appendChild(heading);
  ph.appendChild(body);
  ph.style.display = 'block';
}

function showXmlPreviewPlaceholder(img, httpStatus = 0) {
  if (isCurrentDocXml()) {
    showPreviewPlaceholder(
      img,
      'Hóa đơn điện tử XML TT78',
      'Dữ liệu gốc đã được đọc trực tiếp từ tệp XML. Xem chi tiết và kiểm tra thuế ở cột bên phải.',
      false
    );
    return;
  }
  showPreviewPlaceholder(
    img,
    'Không tải được bản xem trước',
    httpStatus ? `Máy chủ trả về lỗi HTTP ${httpStatus} khi tạo ảnh xem trước chứng từ.` : 'Chưa thể hiển thị ảnh xem trước cho chứng từ này.',
    true
  );
}

function hideXmlPreviewPlaceholder(img) {
  const ph = document.getElementById('xml-preview-placeholder');
  if (ph) ph.style.display = 'none';
  if (img) img.style.display = '';
}

// ── 4. CANVAS PREVIEW, MULTI-PAGE, ZOOM & ROTATION ──
async function loadDocumentPreview(pageOverride = null) {
  const wsId = InspectorState.workspaceId;
  const docId = InspectorState.previewDocumentId || InspectorState.documentId;
  const targetPage = (pageOverride !== null && pageOverride !== undefined)
    ? Math.max(0, Number(pageOverride))
    : InspectorState.currentPage;
  const img = document.getElementById('active-doc-img');
  if (!docId) return false;
  if (isCurrentDocXml()) {
    showXmlPreviewPlaceholder(img, 0);
    return false;
  }
  const previewRequest = ++InspectorState.previewRequest;

  try {
    const url = `/api/v1/workspaces/${wsId}/documents/${docId}/preview?page=${targetPage}`;
    const res = await fetch(url);
    if (!res.ok) {
      if (targetPage === 0) showXmlPreviewPlaceholder(img, res.status);
      return false;
    }
    const contentType = res.headers?.get('Content-Type');
    if (contentType && !contentType.startsWith('image/')) {
      if (targetPage === 0) showXmlPreviewPlaceholder(img, res.status);
      return false;
    }
    hideXmlPreviewPlaceholder(img);
    const canUseBlob = img && typeof res.blob === 'function' && typeof URL.createObjectURL === 'function';
    const blob = canUseBlob ? await res.blob() : null;
    if (previewRequest !== InspectorState.previewRequest || docId !== InspectorState.previewDocumentId) return false;

    const totalHdr = res.headers && typeof res.headers.get === 'function'
      ? res.headers.get('X-Total-Pages')
      : null;
    if (totalHdr && Number.isFinite(Number(totalHdr)) && Number(totalHdr) > 0) {
      InspectorState.totalPages = Number(totalHdr);
    }
    InspectorState.currentPage = targetPage;
    InspectorState.renderedPreviewDocumentId = docId;
    updatePageIndicator();
    if (InspectorState.entitiesBBox && InspectorState.entitiesBBoxDocId === docId) {
      renderDynamicBoundingBoxes(InspectorState.entitiesBBox, targetPage + 1);
    } else {
      renderDynamicBoundingBoxes(null, targetPage + 1);
    }

    if (img) {
      if (blob) {
        if (InspectorState._previewObjectUrl && typeof URL.revokeObjectURL === 'function') {
          URL.revokeObjectURL(InspectorState._previewObjectUrl);
        }
        const objUrl = URL.createObjectURL(blob);
        InspectorState._previewObjectUrl = objUrl;
        img.src = objUrl;
      } else {
        img.src = url;
      }
      applyTransform();
    }
    return true;
  } catch (err) {
    console.warn('Preview load error:', err);
    return false;
  }
}
window.loadDocumentPreview = loadDocumentPreview;

function zoomDoc(delta) {
  InspectorState.zoomLevel = Math.max(0.4, Math.min(3.0, InspectorState.zoomLevel + delta));
  applyTransform();
}

function rotateDoc() {
  InspectorState.rotation = (InspectorState.rotation + 90) % 360;
  applyTransform();
}

function resetDoc() {
  InspectorState.zoomLevel = 1.0;
  InspectorState.rotation = 0;
  applyTransform();
}

function prevDocPage() {
  if (InspectorState.currentPage > 0) {
    InspectorState.currentPage--;
    updatePageIndicator();
    loadDocumentPreview();
  }
}

function nextDocPage() {
  if (InspectorState.currentPage < InspectorState.totalPages - 1) {
    InspectorState.currentPage++;
    updatePageIndicator();
    loadDocumentPreview();
  }
}

function updatePageIndicator() {
  const ind = document.getElementById('page-num-indicator');
  if (ind) ind.textContent = `${InspectorState.currentPage + 1} / ${InspectorState.totalPages}`;
}

function applyTransform() {
  const img = document.getElementById('active-doc-img');
  const levelText = document.getElementById('zoom-level-text');
  if (img) {
    img.style.transform = `scale(${InspectorState.zoomLevel}) rotate(${InspectorState.rotation}deg)`;
    img.style.transition = 'transform 0.2s cubic-bezier(0.22, 1, 0.36, 1)';
  }
  if (levelText) {
    levelText.textContent = `${Math.round(InspectorState.zoomLevel * 100)}%`;
  }
}

// ── 5. FOCUS PULSE ON BOUNDING BOX ──
function highlightField(fieldKey, isHighlight) {
  const boxMap = {
    'vendor': 'bbox-vendor',
    'tax': 'bbox-tax',
    'total': 'bbox-total',
    'item': 'bbox-item'
  };
  const boxId = boxMap[fieldKey];
  if (!boxId) return;
  const el = document.getElementById(boxId);
  if (el) {
    if (isHighlight) {
      el.classList.add('bbox-focus-pulse');
    } else {
      el.classList.remove('bbox-focus-pulse');
    }
  }
}

// ── 6. KEYBOARD SHORTCUTS (J/K/A/E) ──
function initKeyboardShortcuts() {
  window.addEventListener('keydown', (e) => {
    if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;

    if (e.key === 'a' || e.key === 'A') {
      if (!InspectorState.hasExtraction) {
        notifyInspector('Không thể phê duyệt chứng từ chưa có dữ liệu trích xuất.', 'warning');
        return;
      }
      reviewDocument('approve');
    } else if (e.key === 'e' || e.key === 'E') {
      const taxInput = document.getElementById('disp-seller-tax');
      if (taxInput) taxInput.focus();
    } else if (e.key === 'j' || e.key === 'J') {
      nextDocPage();
    } else if (e.key === 'k' || e.key === 'K') {
      prevDocPage();
    }
  });
}

// ── 7. ZERO TRUST HELPERS ──
function safeParseNumber(val) {
  if (val === null || val === undefined || val === '') return 0.0;
  const clean = String(val).replace(/,/g, '').replace(/[^\d.-]/g, '');
  const parsed = parseFloat(clean);
  return isNaN(parsed) ? 0.0 : parsed;
}

function safeFormatMoney(val) {
  const num = safeParseNumber(val);
  return num.toLocaleString('vi-VN');
}

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

const _hostToast = (typeof window !== 'undefined' && typeof window.showToast === 'function')
  ? window.showToast
  : null;
function notifyInspector(msg, type = 'info') {
  if (_hostToast) {
    try {
      _hostToast(msg, type);
      return;
    } catch (_e) { /* fallback */ }
  }
  console.log(`[Inspector Toast][${type}]:`, msg);
}

// ── 8. WORKSLOP GUARD PANEL, LOCKED SOURCE VERSION & MULTI-SOURCE NAVIGATION ──
function _verdictMeta(verdict) {
  if (verdict === 'Supported') return { cls: 'verdict-supported', label: 'Supported' };
  if (verdict === 'Contradicted') return { cls: 'verdict-contradicted', label: 'Contradicted' };
  return { cls: 'verdict-unverified', label: 'Unverified' };
}

function _reviewStatusLabel(status) {
  const map = {
    pending: 'Chờ rà soát (pending)',
    confirmed: 'Đã xác nhận (confirmed)',
    dismissed: 'Đã bỏ qua (dismissed)',
    needs_edit: 'Cần chỉnh sửa (needs_edit)'
  };
  return map[status] || String(status || 'pending');
}

async function loadWorkslopVerificationRun(runId) {
  const wsId = InspectorState.workspaceId;
  const panel = document.getElementById('workslop-guard-panel');
  if (!runId || !panel) return;

  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/verification/runs/${encodeURIComponent(runId)}`);
    const json = await res.json();
    if (!json.success || !json.data) return;

    InspectorState.workslopRun = json.data;
    panel.style.display = 'flex';
    renderWorkslopRunSummary(json.data);
    renderWorkslopClaimsList(json.data.claims || []);

    const claims = json.data.claims || [];
    const targetClaim = claims.find(c => c.id === InspectorState.selectedClaimId) || claims[0];
    if (targetClaim) {
      selectWorkslopClaim(targetClaim.id, InspectorState.selectedEvidenceId);
    }
  } catch (err) {
    console.error('Failed to load Workslop verification run:', err);
  }
}
window.loadWorkslopVerificationRun = loadWorkslopVerificationRun;

function renderWorkslopRunSummary(runData) {
  const host = document.getElementById('workslop-run-summary');
  if (!host) return;
  const s = runData.summary || {};
  host.innerHTML = `
    <span class="verdict-badge verdict-supported">Supported: ${Number(s.supported_count || 0)}</span>
    <span class="verdict-badge verdict-contradicted">Contradicted: ${Number(s.contradicted_count || 0)}</span>
    <span class="verdict-badge verdict-unverified">Unverified: ${Number(s.unverified_count || 0)}</span>
  `;
}

function renderWorkslopClaimsList(claims) {
  const listEl = document.getElementById('workslop-claims-list');
  if (!listEl) return;
  if (!claims || claims.length === 0) {
    listEl.innerHTML = '<div style="font-size:0.78rem; color:var(--text-muted);">Không có claim nào được trích xuất trong đợt kiểm chứng này.</div>';
    return;
  }

  listEl.innerHTML = claims.map((c) => {
    const vm = _verdictMeta(c.verdict);
    const isSelected = InspectorState.selectedClaimId === c.id;
    const borderStyle = isSelected ? '2px solid var(--primary-color)' : '1px solid var(--border-color)';
    return `
      <div class="workslop-claim-card" data-claim-id="${escapeHtml(c.id)}"
           style="padding:10px 12px; border:${borderStyle}; border-radius:var(--radius-md); background:var(--bg-canvas); cursor:pointer;"
           onclick="selectWorkslopClaim('${escapeHtml(c.id)}')">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; flex-wrap:wrap; margin-bottom:6px;">
          <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
            <span class="verdict-badge ${vm.cls}">${escapeHtml(vm.label)}</span>
            <span class="badge-mono">${escapeHtml(c.severity || 'MEDIUM')}</span>
            <span class="badge">${escapeHtml(c.reason_code || '')}</span>
          </div>
          <span class="badge-mono" data-claim-review-badge="${escapeHtml(c.id)}">${escapeHtml(_reviewStatusLabel(c.review_status))}</span>
        </div>
        <div style="font-size:0.82rem; font-weight:600; color:var(--text-primary); margin-bottom:4px;">${escapeHtml(c.claim_text)}</div>
        <div style="font-size:0.75rem; color:var(--text-secondary);">${escapeHtml(c.explanation || '')}</div>
      </div>
    `;
  }).join('');
}

function selectWorkslopClaim(claimId, preferredEvidenceId = null) {
  const runData = InspectorState.workslopRun;
  if (!runData) return;
  const claim = (runData.claims || []).find(c => c.id === claimId);
  if (!claim) return;

  InspectorState.selectedClaimId = claim.id;
  InspectorState.selectedEvidenceId = preferredEvidenceId || null;
  renderWorkslopClaimsList(runData.claims || []);
  renderWorkslopClaimDetail(claim, runData.id, preferredEvidenceId);
}
window.selectWorkslopClaim = selectWorkslopClaim;

function renderWorkslopClaimDetail(claim, runId, preferredEvidenceId = null) {
  const detailEl = document.getElementById('workslop-evidence-detail');
  if (!detailEl) return;

  const evidences = Array.isArray(claim.evidences) ? claim.evidences : [];
  const evHtml = evidences.length > 0
    ? evidences.map((ev, idx) => {
        const isPref = preferredEvidenceId ? ev.id === preferredEvidenceId : idx === 0;
        const loc = ev.locator || {};
        const locLabel = loc.kind === 'table_cell' || loc.kind === 'table_row'
          ? `Bảng ${escapeHtml(loc.table_id || 'table_1')} · hàng ${escapeHtml(loc.row ?? '')} cột ${escapeHtml(loc.column ?? '')}`
          : (loc.page ? `Trang ${escapeHtml(loc.page)}` : 'Đoạn trích');
        return `
          <div style="padding:8px 10px; border:1px solid ${isPref ? 'var(--primary-border)' : 'var(--border-subtle)'}; border-radius:var(--radius-sm); background:var(--bg-surface); margin-bottom:6px;">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
              <span style="font-size:0.72rem; font-weight:600; color:var(--text-secondary);">
                Nguồn v${escapeHtml(ev.source_version || 1)} · ${locLabel}
              </span>
              <button type="button" class="btn btn-sm btn-primary"
                      data-source-doc-id="${escapeHtml(ev.source_document_id)}"
                      data-source-version="${escapeHtml(ev.source_version || 1)}"
                      data-evidence-id="${escapeHtml(ev.id || '')}"
                      onclick="openLockedEvidenceSource('${escapeHtml(runId)}', '${escapeHtml(claim.id)}', '${escapeHtml(ev.id || '')}')">
                Mở nguồn (v${escapeHtml(ev.source_version || 1)})
              </button>
            </div>
            <div style="font-size:0.78rem; color:var(--text-primary); margin-top:4px;">${escapeHtml(ev.excerpt || '')}</div>
          </div>
        `;
      }).join('')
    : '<div style="font-size:0.76rem; color:var(--text-muted);">Chưa có bằng chứng trực tiếp trong tập nguồn đã khóa.</div>';

  const curStatus = claim.review_status || 'pending';
  const rawNote = String(claim.review_note || '');
  const displayNote = rawNote.replace(/^\s*\[HUMAN_VERDICT:(Supported|Contradicted|Unverified)\]\s*/s, '');

  detailEl.innerHTML = `
    <div style="border-top:1px solid var(--border-subtle); padding-top:10px;" data-claim-id="${escapeHtml(claim.id)}">
      <div style="font-size:0.76rem; font-weight:700; color:var(--text-primary); margin-bottom:6px;">Bằng chứng tham chiếu &amp; Rà soát claim</div>
      ${evHtml}
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-top:8px;">
        <select id="claim-review-select-${escapeHtml(claim.id)}" class="form-control" style="height:32px; font-size:0.76rem;">
          <option value="pending" ${curStatus === 'pending' ? 'selected' : ''}>Chờ duyệt (pending)</option>
          <option value="confirmed" ${curStatus === 'confirmed' ? 'selected' : ''}>Đã xác nhận (confirmed)</option>
          <option value="dismissed" ${curStatus === 'dismissed' ? 'selected' : ''}>Bỏ qua (dismissed)</option>
          <option value="needs_edit" ${curStatus === 'needs_edit' ? 'selected' : ''}>Cần chỉnh sửa (needs_edit)</option>
        </select>
        <input id="claim-review-note-${escapeHtml(claim.id)}" class="form-control" type="text"
               placeholder="Ghi chú rà soát..." value="${escapeHtml(displayNote)}"
               style="flex:1; min-width:140px; height:32px; font-size:0.76rem;" />
        <button type="button" class="btn btn-sm btn-primary"
                onclick="submitWorkslopClaimReview('${escapeHtml(claim.id)}')">
          Lưu rà soát
        </button>
      </div>
    </div>
  `;
}

async function openLockedEvidenceSource(runId, claimId, evidenceId) {
  const wsId = InspectorState.workspaceId;
  const runData = InspectorState.workslopRun;
  if (!runData) return;
  const claim = (runData.claims || []).find(c => c.id === claimId);
  if (!claim) return;
  const ev = (claim.evidences || []).find(e => e.id === evidenceId) || (claim.evidences || [])[0];
  if (!ev) return;
  const sourceRequest = ++InspectorState.sourceRequest;
  const isActive = () => sourceRequest === InspectorState.sourceRequest;

  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/verification/runs/${encodeURIComponent(runId)}/sources/${encodeURIComponent(ev.source_document_id)}`);
    const json = await res.json();
    if (!isActive()) return;
    if (!json.success || !json.data) {
      notifyInspector('Không thể mở tài liệu nguồn đã khóa.', 'danger');
      return;
    }

    const srcData = json.data;
    const lockedVer = srcData.source_version || ev.source_version || 1;
    ++InspectorState.previewRequest;
    InspectorState.previewDocumentId = ev.source_document_id;
    InspectorState.lockedVersion = lockedVer;
    InspectorState.activeSourceRaw = srcData.extraction ? srcData.extraction.raw_json : null;
    document.getElementById('dynamic-bbox-svg')?.replaceChildren();
    if (InspectorState.renderedPreviewDocumentId !== ev.source_document_id) {
      document.getElementById('active-doc-img')?.removeAttribute('src');
      InspectorState.renderedPreviewDocumentId = null;
    }

    updateLockedVersionBanner(true, lockedVer, srcData.document?.filename || ev.source_document_id);

    // Render structured tables / line items into DOM if present on locked source
    let rawObj = {};
    try {
      rawObj = typeof InspectorState.activeSourceRaw === 'string'
        ? JSON.parse(InspectorState.activeSourceRaw || '{}')
        : (InspectorState.activeSourceRaw || {});
    } catch (_e) { rawObj = {}; }
    const sourceTables = Array.isArray(rawObj.tables) ? [...rawObj.tables] : [];
    const rows = Array.isArray(srcData.line_items) ? srcData.line_items : [];
    if (rows.length) {
      const columnKeys = ['description', 'quantity', 'unit_price', 'total_amount', 'vat_amount'];
      sourceTables.push({
        table_id: 'line_items',
        columnKeys,
        lineNumbers: rows.map((row, index) => row.line_no ?? index + 1),
        rows: [
          ['Hàng hóa', 'Số lượng', 'Đơn giá', 'Thành tiền', 'Tiền thuế GTGT'],
          ...rows.map(row => columnKeys.map(key => row[key])),
        ],
      });
    }
    renderStructuredTablesIntoContainer(sourceTables, document.getElementById('workslop-source-tables'));
    document.getElementById('workslop-excerpt-fallback')?.replaceChildren();

    if (ev.locator?.kind !== 'bbox' && InspectorState.renderedPreviewDocumentId !== ev.source_document_id) {
      const page = Number(ev.locator?.page || 1);
      await loadDocumentPreview(Math.max(0, page - 1));
    }
    if (isActive()) await navigateToEvidenceLocator(ev, rawObj, lockedVer, isActive);
  } catch (err) {
    console.error('openLockedEvidenceSource error:', err);
  }
}
window.openLockedEvidenceSource = openLockedEvidenceSource;

async function navigateToEvidenceLocator(ev, rawObj = {}, lockedVersion = 1, isActive = () => true) {
  const nav = (typeof window !== 'undefined' && window.WorkslopNav) ? window.WorkslopNav : null;
  const loc = ev.locator || {};
  const fallbackHost = document.getElementById('workslop-excerpt-fallback');
  if (!nav) return;

  if (loc.kind === 'bbox') {
    const focusRes = await nav.focusPdfOrImageBBox(
      {
        document,
        svgEl: document.getElementById('dynamic-bbox-svg'),
        state: InspectorState,
        forcePageLoad: InspectorState.renderedPreviewDocumentId !== InspectorState.previewDocumentId,
        isActive,
        loadPageFn: (pageIdx) => loadDocumentPreview(pageIdx),
      },
      loc
    );
    if (isActive() && !focusRes.focused && fallbackHost) {
      nav.renderTextSpanOrExcerpt(fallbackHost, '', loc, ev.excerpt || '', { sourceVersion: lockedVersion });
    }
    return;
  }

  if (loc.kind === 'table_cell' || loc.kind === 'table_row') {
    const sourceTables = document.getElementById('workslop-source-tables');
    const cellRes = sourceTables ? nav.navigateToTableCell(sourceTables, loc, { document }) : { found: false };
    if (!cellRes.found && fallbackHost) {
      nav.renderTextSpanOrExcerpt(fallbackHost, '', loc, ev.excerpt || '', { sourceVersion: lockedVersion });
    }
    return;
  }

  const scopeText = nav.resolveScopeText(rawObj, loc);
  if (fallbackHost) {
    nav.renderTextSpanOrExcerpt(fallbackHost, scopeText, loc, ev.excerpt || '', { sourceVersion: lockedVersion });
  }
}

async function returnToDraftDocument() {
  ++InspectorState.sourceRequest;
  ++InspectorState.previewRequest;
  document.getElementById('workslop-source-tables')?.replaceChildren();
  document.getElementById('workslop-excerpt-fallback')?.replaceChildren();
  InspectorState.previewDocumentId = InspectorState.documentId;
  await loadExtractionData(InspectorState.documentId, InspectorState.workslopRun ? InspectorState.workslopRun.draft_version : null);
  await loadDocumentPreview(0);
}
window.returnToDraftDocument = returnToDraftDocument;

async function submitWorkslopClaimReview(claimId) {
  const wsId = InspectorState.workspaceId;
  const sel = document.getElementById(`claim-review-select-${claimId}`);
  const noteInput = document.getElementById(`claim-review-note-${claimId}`);
  const reviewStatus = sel ? sel.value : 'confirmed';
  const cleanedNote = String(noteInput ? noteInput.value : '')
    .replace(/^\s*\[HUMAN_VERDICT:(Supported|Contradicted|Unverified)\]\s*/g, '')
    .trim();
  const reviewNote = cleanedNote;

  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/verification/claims/${encodeURIComponent(claimId)}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ review_status: reviewStatus, review_note: reviewNote })
    });
    const json = await res.json();
    if (json.success && json.data) {
      const runData = InspectorState.workslopRun;
      if (runData && Array.isArray(runData.claims)) {
        const idx = runData.claims.findIndex(c => c.id === claimId);
        if (idx !== -1) {
          runData.claims[idx].review_status = json.data.review_status;
          runData.claims[idx].review_note = json.data.review_note || '';
        }
        renderWorkslopClaimsList(runData.claims);
        renderWorkslopClaimDetail(runData.claims[idx] || json.data, runData.id, InspectorState.selectedEvidenceId);
      }
      notifyInspector(`Đã cập nhật rà soát claim (${json.data.review_status})`, 'success');
    } else {
      notifyInspector(json.error || 'Không thể cập nhật rà soát claim.', 'danger');
    }
  } catch (err) {
    notifyInspector('Lỗi kết nối khi lưu rà soát claim.', 'danger');
  }
}
window.submitWorkslopClaimReview = submitWorkslopClaimReview;

// ── DYNAMIC SVG BOUNDING BOX ENGINE & 2-WAY INTERACTION ──
let isBBoxVisible = true;

function toggleBBoxOverlay() {
  const svg = document.getElementById('dynamic-bbox-svg');
  const btn = document.getElementById('btn-toggle-bbox');
  if (!svg) return;
  isBBoxVisible = !isBBoxVisible;
  svg.style.display = isBBoxVisible ? 'block' : 'none';
  if (btn) {
    btn.style.opacity = isBBoxVisible ? '1' : '0.5';
    btn.classList.toggle('active', isBBoxVisible);
  }
}

function _validateNormalizedBBoxArray(coords) {
  if (!Array.isArray(coords) || coords.length !== 4) return null;
  for (let i = 0; i < 4; i++) {
    if (typeof coords[i] !== 'number' || !Number.isFinite(coords[i])) return null;
  }
  const [x1, y1, x2, y2] = coords;
  if (x1 < 0 || y1 < 0 || x2 > 1000 || y2 > 1000) return null;
  if (x2 <= x1 || y2 <= y1) return null;
  return [x1, y1, x2, y2];
}

function resolveBBoxForPage(boxOrLocator, activePage) {
  const pageNum = (typeof activePage === 'number' && Number.isInteger(activePage) && activePage >= 1)
    ? activePage
    : ((typeof InspectorState !== 'undefined' && typeof InspectorState.currentPage === 'number' && Number.isInteger(InspectorState.currentPage) && InspectorState.currentPage >= 0)
      ? InspectorState.currentPage + 1
      : 1);

  if (!boxOrLocator) return null;

  // Legacy 4-tuple array defaults to page 1
  if (Array.isArray(boxOrLocator)) {
    if (pageNum !== 1) return null;
    return _validateNormalizedBBoxArray(boxOrLocator);
  }

  // Multipage evidence locator contract: { kind: 'bbox', page: N, bbox_0_1000: [x1, y1, x2, y2] }
  if (typeof boxOrLocator === 'object' && boxOrLocator.kind === 'bbox') {
    const locPage = boxOrLocator.page;
    if (typeof locPage !== 'number' || !Number.isInteger(locPage) || locPage < 1 || locPage !== pageNum) return null;
    return _validateNormalizedBBoxArray(boxOrLocator.bbox_0_1000);
  }

  return null;
}
window.resolveBBoxForPage = resolveBBoxForPage;

function renderDynamicBoundingBoxes(entitiesBBox, activePage) {
  const svg = document.getElementById('dynamic-bbox-svg');
  if (svg) svg.innerHTML = '';
  if (!entitiesBBox || typeof entitiesBBox !== 'object') {
    InspectorState.entitiesBBox = null;
    InspectorState.entitiesBBoxDocId = null;
    return;
  }
  InspectorState.entitiesBBox = entitiesBBox;
  InspectorState.entitiesBBoxDocId = InspectorState.previewDocumentId || null;
  if (!svg) return;

  const pageNum = (Number.isInteger(activePage) && activePage >= 1)
    ? activePage
    : ((typeof InspectorState !== 'undefined' && Number.isInteger(InspectorState.currentPage))
      ? InspectorState.currentPage + 1
      : 1);

  const fieldConfigs = [
    { key: 'vendor_name', label: 'Đơn vị bán', inputId: 'disp-vendor-name', cls: 'bbox-vendor-rect' },
    { key: 'vendor_tax_id', label: 'MST bên bán', inputId: 'disp-seller-tax', cls: 'bbox-tax-rect' },
    { key: 'invoice_date', label: 'Ngày lập HĐ', inputId: 'disp-date', cls: 'dynamic-bbox-rect' },
    { key: 'invoice_number', label: 'Số hóa đơn', inputId: 'disp-inv-no', cls: 'dynamic-bbox-rect' },
    { key: 'total_amount', label: 'Tổng thanh toán', inputId: 'disp-grand-total', cls: 'bbox-total-rect' }
  ];

  fieldConfigs.forEach(cfg => {
    const box = resolveBBoxForPage(entitiesBBox[cfg.key], pageNum);
    if (box) {
      const [x1, y1, x2, y2] = box;
      const w = Math.max(x2 - x1, 10);
      const h = Math.max(y2 - y1, 8);

      const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      rect.setAttribute('id', `svg-bbox-${cfg.key}`);
      rect.setAttribute('x', x1);
      rect.setAttribute('y', y1);
      rect.setAttribute('width', w);
      rect.setAttribute('height', h);
      rect.setAttribute('class', `dynamic-bbox-rect ${cfg.cls}`);
      rect.setAttribute('data-field-key', cfg.key);
      rect.setAttribute('data-page', String(pageNum));
      rect.setAttribute('data-target-input', cfg.inputId);
      rect.setAttribute('data-label', cfg.label);

      // 2-Way Link: Click on SVG rect -> scroll & focus right pane field
      rect.addEventListener('click', (e) => {
        e.stopPropagation();
        focusRightPaneField(cfg.inputId);
      });

      // Hover: live tooltip
      rect.addEventListener('mouseenter', (e) => showBBoxTooltip(e, cfg.label));
      rect.addEventListener('mouseleave', hideBBoxTooltip);

      svg.appendChild(rect);
    }
  });

  // Render items bounding boxes
  const itemsBBox = entitiesBBox.items || [];
  if (Array.isArray(itemsBBox)) {
    itemsBBox.forEach((rawBox, idx) => {
      const box = resolveBBoxForPage(rawBox, pageNum);
      if (box) {
        const [x1, y1, x2, y2] = box;
        const w = Math.max(x2 - x1, 10);
        const h = Math.max(y2 - y1, 8);

        const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
        rect.setAttribute('id', `svg-bbox-item-${idx}`);
        rect.setAttribute('x', x1);
        rect.setAttribute('y', y1);
        rect.setAttribute('width', w);
        rect.setAttribute('height', h);
        rect.setAttribute('class', 'dynamic-bbox-rect bbox-item-rect');
        rect.setAttribute('data-field-key', `item_${idx}`);
        rect.setAttribute('data-page', String(pageNum));
        rect.setAttribute('data-target-input', `item-name-${idx}`);
        rect.setAttribute('data-label', `Dòng hàng ${idx + 1}`);

        rect.addEventListener('click', (e) => {
          e.stopPropagation();
          focusLineItemRow(idx);
        });
        rect.addEventListener('mouseenter', (e) => showBBoxTooltip(e, `Dòng hàng ${idx + 1}`));
        rect.addEventListener('mouseleave', hideBBoxTooltip);

        svg.appendChild(rect);
      }
    });
  }

  // Wire form fields hover/focus back to SVG pulse
  wireFormFieldsToBBox();
}
window.renderDynamicBoundingBoxes = renderDynamicBoundingBoxes;

function wireFormFieldsToBBox() {
  const binds = [
    { id: 'disp-vendor-name', key: 'vendor_name' },
    { id: 'disp-seller-tax', key: 'vendor_tax_id' },
    { id: 'disp-date', key: 'invoice_date' },
    { id: 'disp-grand-total', key: 'total_amount' }
  ];

  binds.forEach(b => {
    const el = document.getElementById(b.id);
    if (el && !el._bboxBound) {
      el._bboxBound = true;
      el.addEventListener('focus', () => highlightSvgBBox(b.key, true));
      el.addEventListener('blur', () => highlightSvgBBox(b.key, false));
      el.addEventListener('mouseenter', () => highlightSvgBBox(b.key, true));
      el.addEventListener('mouseleave', () => highlightSvgBBox(b.key, false));
    }
  });
}

function highlightSvgBBox(fieldKey, isHighlight) {
  let rect = document.getElementById(`svg-bbox-${fieldKey}`);
  if (!rect && fieldKey.startsWith('item_')) {
    const idx = fieldKey.replace('item_', '');
    rect = document.getElementById(`svg-bbox-item-${idx}`);
  }
  if (rect) {
    if (isHighlight) {
      rect.classList.add('bbox-focus-pulse');
    } else {
      rect.classList.remove('bbox-focus-pulse');
    }
  }
}

function focusRightPaneField(targetId) {
  const el = document.getElementById(targetId);
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if (typeof el.focus === 'function') el.focus();
    el.classList.add('field-highlight-flash');
    setTimeout(() => el.classList.remove('field-highlight-flash'), 1200);
  }
}

function focusLineItemRow(index) {
  const row = document.getElementById(`line-item-row-${index}`);
  if (row) {
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const input = row.querySelector('input');
    if (input) input.focus();
    row.style.background = 'var(--primary-light)';
    setTimeout(() => row.style.background = '', 1200);
  }
}

function showBBoxTooltip(e, label) {
  let tooltip = document.getElementById('bbox-live-tooltip');
  if (!tooltip) {
    tooltip = document.createElement('div');
    tooltip.id = 'bbox-live-tooltip';
    tooltip.className = 'svg-bbox-tooltip';
    document.body.appendChild(tooltip);
  }
  tooltip.textContent = label;
  tooltip.style.left = `${e.pageX + 10}px`;
  tooltip.style.top = `${e.pageY + 10}px`;
  tooltip.style.display = 'block';
}

function hideBBoxTooltip() {
  const tooltip = document.getElementById('bbox-live-tooltip');
  if (tooltip) tooltip.style.display = 'none';
}
