/**
 * quick_scan.js — CamScanner-style Guest Quick-Scan client helpers & controller.
 * Dual-export: window.VNExtractQuickScan (browser) and module.exports (Node tests).
 * All user/OCR strings are strictly HTML-escaped before DOM insertion.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VNExtractQuickScan = api;
  }
})(typeof window !== 'undefined' ? window : null, function () {
  'use strict';

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatVnd(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return '—';
    try {
      return new Intl.NumberFormat('vi-VN').format(Math.round(num)) + ' đ';
    } catch (_) {
      return Math.round(num).toLocaleString() + ' đ';
    }
  }

  function mapGuestError(status, payload) {
    const err = (payload && payload.error) || {};
    const code = err.code || (payload && payload.error_code) || '';
    const reqId = (payload && payload.request_id) || '';
    const suffix = reqId ? ` (Mã: ${reqId})` : '';

    if (code === 'REMOTE_WORKER_DISPATCH_FAILED') {
      return {
        code: 'REMOTE_WORKER_DISPATCH_FAILED',
        tone: 'warn',
        message:
          (err.message || 'Không thể gửi ảnh tới AI Worker lúc này. Vui lòng thử lại sau ít phút.') +
          suffix,
      };
    }
    if (code === 'LOCAL_AI_UNAVAILABLE') {
      return {
        code: 'LOCAL_AI_UNAVAILABLE',
        tone: 'warn',
        message:
          'Chế độ serverless nhẹ hiện chỉ quét nhanh XML TT78 và PDF điện tử. ' +
          'Với ảnh chụp hoặc PDF scan, vui lòng đăng nhập vào Workspace để xử lý qua AI Worker.' +
          suffix,
      };
    }
    if (status === 503) {
      return {
        code: code || 'SERVICE_UNAVAILABLE',
        tone: 'danger',
        message:
          (err.message || 'Dịch vụ quét nhanh tạm thời chưa sẵn sàng. Vui lòng thử lại sau.') +
          suffix,
      };
    }
    if (status === 429 || code === 'GUEST_QUOTA_EXCEEDED') {
      return {
        code: 'GUEST_QUOTA_EXCEEDED',
        tone: 'warn',
        message:
          (err.message || 'Bạn đã đạt giới hạn quét nhanh miễn phí trong ngày.') +
          ' Đăng nhập để lưu trữ và xử lý không giới hạn.' +
          suffix,
      };
    }
    if (status === 410 || code === 'GUEST_SESSION_EXPIRED') {
      return {
        code: 'GUEST_SESSION_EXPIRED',
        tone: 'warn',
        message: 'Phiên quét tạm đã hết hạn. Vui lòng tải lại trang để tạo phiên mới.' + suffix,
      };
    }
    if (status === 409 && code === 'CLAIM_WORKSPACE_MISMATCH') {
      return {
        code: 'CLAIM_WORKSPACE_MISMATCH',
        tone: 'danger',
        message: (err.message || 'Phiên khách đang gắn với workspace khác.') + suffix,
      };
    }
    return {
      code: code || 'ERROR',
      tone: 'danger',
      message: (err.message || 'Không thể xử lý yêu cầu lúc này. Vui lòng thử lại.') + suffix,
    };
  }

  function renderQuotaSummary(quota) {
    const q = quota || {};
    const flRem = Number.isFinite(Number(q.fast_lane_remaining)) ? Number(q.fast_lane_remaining) : 0;
    const flLim = Number.isFinite(Number(q.fast_lane_limit)) ? Number(q.fast_lane_limit) : 15;
    const imRem = Number.isFinite(Number(q.image_remaining)) ? Number(q.image_remaining) : 0;
    const imLim = Number.isFinite(Number(q.image_limit)) ? Number(q.image_limit) : 5;
    return {
      fastText: `${flRem}/${flLim} XML · PDF`,
      imageText: `${imRem}/${imLim} Ảnh`,
      fastPct: flLim > 0 ? Math.max(0, Math.min(100, Math.round((flRem / flLim) * 100))) : 0,
      imagePct: imLim > 0 ? Math.max(0, Math.min(100, Math.round((imRem / imLim) * 100))) : 0,
    };
  }

  function renderScanListHtml(items, selectedScanId) {
    if (!Array.isArray(items) || items.length === 0) {
      return (
        '<div class="qs-empty">' +
        'Chưa có chứng từ nào trong phiên tạm 24 giờ. Hãy thả tệp XML, PDF hoặc chụp ảnh hóa đơn để bắt đầu.' +
        '</div>'
      );
    }
    return items
      .map((item) => {
        const ext = item.extraction || {};
        const sid = escapeHtml(item.scan_id || '');
        const fname = escapeHtml(item.filename || 'Chứng từ');
        const seller = escapeHtml(ext.seller_name || ext.vendor_name || 'Chưa rõ nhà cung cấp');
        const invNo = escapeHtml(ext.invoice_number || '—');
        const totalText = escapeHtml(formatVnd(ext.total_amount));
        const activeCls = item.scan_id === selectedScanId ? ' is-active' : '';
        const isFast = item.doc_type === 'invoice_xml_hddt' || item.doc_type === 'invoice_pdf_digital';
        const laneLabel = isFast ? 'Fast-Lane' : 'Ảnh/OCR';
        return (
          `<button type="button" class="qs-scan-row${activeCls}" data-scan-id="${sid}">` +
          '<div class="qs-scan-row-main">' +
          `<div class="qs-scan-name">${fname}</div>` +
          `<div class="qs-scan-meta">${seller} · Số ${invNo}</div>` +
          '</div>' +
          '<div class="qs-scan-row-right">' +
          `<div class="qs-scan-total">${totalText}</div>` +
          `<span class="qs-chip">${laneLabel}</span>` +
          '</div>' +
          '</button>'
        );
      })
      .join('');
  }

  function renderScanDetailHtml(scan) {
    if (!scan) {
      return '<div class="qs-empty">Chọn một chứng từ bên trái để xem chi tiết trích xuất.</div>';
    }
    const ext = scan.extraction || {};
    const items = Array.isArray(scan.line_items) ? scan.line_items : [];
    const fields = [
      ['Nhà cung cấp', ext.seller_name || ext.vendor_name || '—'],
      ['MST bên bán', ext.seller_mst || ext.vendor_tax_id || '—'],
      ['Số hóa đơn', ext.invoice_number || '—'],
      ['Ngày lập', ext.invoice_date || '—'],
      ['Tiền trước thuế', formatVnd(ext.total_amount_before_tax != null ? ext.total_amount_before_tax : ext.net_amount)],
      ['Thuế GTGT', formatVnd(ext.vat_amount)],
      ['Tổng thanh toán', formatVnd(ext.total_amount)],
    ];

    const fieldHtml = fields
      .map(
        ([k, v]) =>
          '<div class="qs-field">' +
          `<span class="qs-field-label">${escapeHtml(k)}</span>` +
          `<span class="qs-field-value">${escapeHtml(v)}</span>` +
          '</div>'
      )
      .join('');

    let linesHtml = '';
    if (items.length > 0) {
      const rows = items
        .map(
          (it, idx) =>
            '<tr>' +
            `<td>${idx + 1}</td>` +
            `<td>${escapeHtml(it.description || it.name || '—')}</td>` +
            `<td class="num">${escapeHtml(it.quantity != null ? it.quantity : '—')}</td>` +
            `<td class="num">${escapeHtml(formatVnd(it.unit_price))}</td>` +
            `<td class="num">${escapeHtml(formatVnd(it.total_amount != null ? it.total_amount : it.total))}</td>` +
            '</tr>'
        )
        .join('');
      linesHtml =
        '<div class="qs-table-wrap">' +
        '<table class="qs-table"><thead><tr>' +
        '<th>#</th><th>Hàng hóa / Dịch vụ</th><th class="num">SL</th><th class="num">Đơn giá</th><th class="num">Thành tiền</th>' +
        `</tr></thead><tbody>${rows}</tbody></table></div>`;
    }

    return (
      `<div class="qs-detail-head"><h3>${escapeHtml(scan.filename || 'Chứng từ')}</h3>` +
      '<span class="qs-badge-temp">Tạm giữ 24 giờ</span></div>' +
      `<div class="qs-field-grid">${fieldHtml}</div>` +
      linesHtml
    );
  }

  function formatClaimOutcome(data) {
    const d = data || {};
    const claimed = Number(d.claimed_count || 0);
    const failed = Number(d.failed_count || 0);
    const pending = Number(d.pending_count || 0);
    const revoked = Boolean(d.session_revoked);
    if (failed > 0 || pending > 0) {
      const bits = [`Đã chuyển ${claimed} chứng từ`];
      if (failed > 0) bits.push(`${failed} lỗi`);
      if (pending > 0) bits.push(`${pending} chưa hoàn tất`);
      return {
        tone: 'warn',
        shouldRedirect: false,
        message: `${bits.join(', ')}. Bạn có thể thử nhấn "Lưu vào Workspace" lại để hoàn tất.`,
      };
    }
    if (claimed === 0) {
      return {
        tone: 'info',
        shouldRedirect: false,
        message: 'Không có chứng từ tạm nào cần chuyển vào Workspace.',
      };
    }
    return {
      tone: 'success',
      shouldRedirect: revoked,
      message: `Đã chuyển ${claimed} chứng từ vào Workspace.`,
    };
  }

  async function claimGuestScans(workspaceId, fetchImpl) {
    const fn = fetchImpl || (typeof fetch !== 'undefined' ? fetch : null);
    if (!fn) throw new Error('Fetch API is unavailable');
    const cleanWs = String(workspaceId || '').trim();
    if (!cleanWs) {
      return { ok: false, status: 400, error: mapGuestError(400, { error: { code: 'MISSING_WORKSPACE_ID', message: 'Vui lòng chọn Workspace đích.' } }) };
    }
    const res = await fn('/api/v1/auth/claim-guest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ workspace_id: cleanWs }),
    });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok || !payload.success) {
      return { ok: false, status: res.status, error: mapGuestError(res.status, payload), payload };
    }
    return { ok: true, status: res.status, data: payload.data, payload };
  }

  async function pollGuestScanStatus(scanId, opts) {
    const options = opts || {};
    const fn = options.fetchImpl || (typeof fetch !== 'undefined' ? fetch : null);
    if (!fn) throw new Error('Fetch API is unavailable');
    const intervalMs = Number.isFinite(Number(options.intervalMs)) ? Math.max(0, Number(options.intervalMs)) : 2500;
    const maxAttempts = Number.isFinite(Number(options.maxAttempts)) ? Math.max(1, Math.floor(Number(options.maxAttempts))) : 48;
    const onTick = typeof options.onTick === 'function' ? options.onTick : null;
    const url = `/api/v1/guest/scans/${encodeURIComponent(String(scanId || ''))}`;

    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      if (onTick) onTick(attempt, maxAttempts);
      try {
        const res = await fn(url, { credentials: 'same-origin' });
        if (res && res.ok) {
          const payload = await res.json().catch(() => ({}));
          if (payload && payload.success && payload.data) {
            const st = String(payload.data.status || '');
            if (st === 'done') {
              return { ok: true, status: 'done', data: payload.data };
            }
            if (st === 'failed') {
              return {
                ok: false,
                status: 'failed',
                error:
                  payload.data.error_message ||
                  'AI Worker không thể trích xuất chứng từ này. Lượt quét ảnh đã được hoàn lại.',
                data: payload.data,
              };
            }
          }
        }
      } catch (_) {
        // Ignore transient network errors and retry until maxAttempts
      }
      if (attempt < maxAttempts && intervalMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, intervalMs));
      }
    }
    return {
      ok: false,
      status: 'timeout',
      error: 'AI Worker đang phản hồi chậm hơn dự kiến. Vui lòng đợi ít giây rồi tải lại trang để kiểm tra kết quả.',
    };
  }

  function initQuickScanPage() {
    if (typeof document === 'undefined') return;
    const cfg = window.__QS_CONFIG__ || {};
    const dropzone = document.getElementById('qs-dropzone');
    const fileInput = document.getElementById('qs-file-input');
    const cameraInput = document.getElementById('qs-camera-input');
    const cameraBtn = document.getElementById('qs-camera-btn');
    const cameraModal = document.getElementById('qs-camera-modal');
    const cameraVideo = document.getElementById('qs-camera-video');
    const cameraCanvas = document.getElementById('qs-camera-canvas');
    const cameraSnap = document.getElementById('qs-camera-snap');
    const cameraClose = document.getElementById('qs-camera-close');
    const infoWrap = document.getElementById('qs-info-wrap');
    const infoBtn = document.getElementById('qs-info-btn');
    const alertBox = document.getElementById('qs-alert');
    const listEl = document.getElementById('qs-scans-list');
    const detailEl = document.getElementById('qs-detail-panel');
    const claimBar = document.getElementById('qs-claim-bar');
    const claimWs = document.getElementById('qs-claim-ws');
    const claimBtn = document.getElementById('qs-claim-btn');
    const statusText = document.getElementById('qs-status-text');

    if (!dropzone || !listEl) return;

    let scansCache = [];
    let selectedId = null;
    let autoClaimPromptShown = false;

    function showAlert(tone, message) {
      if (!alertBox) return;
      if (!message) {
        alertBox.style.display = 'none';
        alertBox.textContent = '';
        return;
      }
      alertBox.className = `qs-alert qs-alert-${tone || 'info'}`;
      alertBox.textContent = message;
      alertBox.style.display = 'block';
    }

    function applyQuota(quota) {
      const s = renderQuotaSummary(quota);
      const fastEl = document.getElementById('qs-quota-fast');
      const imgEl = document.getElementById('qs-quota-image');
      const fastBar = document.getElementById('qs-quota-fast-bar');
      const imgBar = document.getElementById('qs-quota-image-bar');
      if (fastEl) fastEl.textContent = s.fastText;
      if (imgEl) imgEl.textContent = s.imageText;
      if (fastBar) fastBar.style.width = `${s.fastPct}%`;
      if (imgBar) imgBar.style.width = `${s.imagePct}%`;
    }

    function renderList() {
      const resultsSection = document.getElementById('qs-results-section');
      if (resultsSection) {
        resultsSection.style.display = scansCache.length > 0 ? 'grid' : 'none';
      }
      listEl.innerHTML = renderScanListHtml(scansCache, selectedId);
      if (claimBar) {
        claimBar.style.display = scansCache.length > 0 ? 'flex' : 'none';
      }
      listEl.querySelectorAll('.qs-scan-row').forEach((btn) => {
        btn.addEventListener('click', () => {
          selectedId = btn.getAttribute('data-scan-id');
          renderList();
          const chosen = scansCache.find((s) => s.scan_id === selectedId) || null;
          if (detailEl) detailEl.innerHTML = renderScanDetailHtml(chosen);
        });
      });
    }

    async function loadQuota() {
      try {
        const res = await fetch('/api/v1/guest/quota', { credentials: 'same-origin' });
        const json = await res.json().catch(() => ({}));
        if (res.ok && json && json.success && json.data) applyQuota(json.data);
      } catch (_) {}
    }

    async function loadScans() {
      try {
        const res = await fetch('/api/v1/guest/scans', { credentials: 'same-origin' });
        const json = await res.json().catch(() => ({}));
        if (!res.ok || !json || !json.success) {
          const mapped = mapGuestError(res.status, json);
          showAlert(mapped.tone, mapped.message);
          listEl.innerHTML = '<div class="qs-empty">Không thể tải danh sách chứng từ lúc này.</div>';
          return;
        }
        if (json.data) {
          scansCache = json.data.items || [];
          if (scansCache.length > 0 && !scansCache.some((s) => s.scan_id === selectedId)) {
            selectedId = scansCache[0].scan_id;
          }
          renderList();
          if (detailEl) {
            const chosen = scansCache.find((s) => s.scan_id === selectedId) || null;
            detailEl.innerHTML = renderScanDetailHtml(chosen);
          }
          if (cfg.autoClaim && !autoClaimPromptShown && scansCache.length > 0 && cfg.isAuthenticated) {
            autoClaimPromptShown = true;
            showAlert('info', 'Bạn có chứng từ quét nhanh chưa lưu. Chọn Workspace và nhấn "Lưu vào Workspace" bên dưới.');
          }
        }
      } catch (_) {
        listEl.innerHTML = '<div class="qs-empty">Lỗi kết nối khi tải danh sách chứng từ.</div>';
      }
    }

    async function uploadSingleFile(file) {
      if (!file) return;
      showAlert('', '');
      if (statusText) statusText.textContent = `Đang quét "${file.name}"...`;
      dropzone.classList.add('is-busy');
      try {
        const fd = new FormData();
        fd.append('file', file);
        const res = await fetch('/api/v1/guest/scan', {
          method: 'POST',
          credentials: 'same-origin',
          body: fd,
        });
        const json = await res.json().catch(() => ({}));
        if (!res.ok || !json.success) {
          const mapped = mapGuestError(res.status, json);
          showAlert(mapped.tone, mapped.message);
          return;
        }
        if (json.data && json.data.quota) applyQuota(json.data.quota);
        const scanData = json.data || {};
        selectedId = scanData.scan_id || null;
        if (res.status === 202 || scanData.status === 'extracting') {
          showAlert('info', 'Ảnh đã được gửi tới AI Worker (ZeroGPU). Đang trích xuất, vui lòng chờ 10–30 giây...');
          if (statusText) statusText.textContent = 'Đang trích xuất trên AI Worker...';
          const polled = await pollGuestScanStatus(scanData.scan_id);
          if (polled.ok) {
            showAlert('success', `Đã trích xuất xong "${file.name}". Kết quả tạm giữ 24 giờ.`);
            await loadScans();
            await loadQuota();
          } else if (polled.status === 'failed') {
            showAlert('danger', polled.error);
            await loadQuota();
          } else {
            showAlert('warn', polled.error);
            await loadQuota();
          }
          return;
        }
        showAlert('success', `Đã trích xuất xong "${file.name}". Kết quả tạm giữ 24 giờ.`);
        await loadScans();
      } catch (_) {
        showAlert('danger', 'Lỗi kết nối khi tải tệp quét nhanh. Vui lòng thử lại.');
      } finally {
        dropzone.classList.remove('is-busy');
        if (statusText) statusText.textContent = 'Kéo thả hóa đơn vào đây hoặc chọn tệp';
      }
    }

    ['dragenter', 'dragover'].forEach((evName) => {
      dropzone.addEventListener(evName, (e) => {
        e.preventDefault();
        dropzone.classList.add('is-dragover');
      });
    });
    ['dragleave', 'drop'].forEach((evName) => {
      dropzone.addEventListener(evName, (e) => {
        e.preventDefault();
        dropzone.classList.remove('is-dragover');
      });
    });
    dropzone.addEventListener('drop', (e) => {
      const files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length > 0) uploadSingleFile(files[0]);
    });

    if (fileInput) {
      fileInput.addEventListener('change', (e) => {
        const files = e.target.files;
        if (files && files.length > 0) uploadSingleFile(files[0]);
        e.target.value = '';
      });
    }
    if (cameraInput) {
      cameraInput.addEventListener('change', (e) => {
        const files = e.target.files;
        if (files && files.length > 0) uploadSingleFile(files[0]);
        e.target.value = '';
      });
    }

    // Info tooltip single state source (hover, focus, click, outside click & Escape always sync aria-expanded)
    let infoPinned = false;
    let infoSuppressed = false;
    function setInfoOpen(open, { pin = null } = {}) {
      if (!infoWrap || !infoBtn) return;
      if (pin !== null) infoPinned = Boolean(pin);
      infoWrap.classList.toggle('is-open', Boolean(open));
      infoBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    if (infoBtn && infoWrap) {
      infoBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        infoSuppressed = false;
        const willOpen = !(infoPinned && infoWrap.classList.contains('is-open'));
        setInfoOpen(willOpen, { pin: willOpen });
      });
      infoWrap.addEventListener('mouseenter', () => {
        if (!infoSuppressed) setInfoOpen(true);
      });
      infoWrap.addEventListener('mouseleave', () => {
        infoSuppressed = false;
        if (!infoPinned) setInfoOpen(false);
      });
      infoBtn.addEventListener('focus', () => {
        if (!infoSuppressed) setInfoOpen(true);
      });
      infoBtn.addEventListener('blur', () => {
        infoSuppressed = false;
        if (!infoPinned) setInfoOpen(false);
      });
      document.addEventListener('click', (e) => {
        if (infoWrap.classList.contains('is-open') && !infoWrap.contains(e.target)) {
          infoSuppressed = false;
          setInfoOpen(false, { pin: false });
        }
      });
    }

    // Live camera capture modal (single-flight request seq, guaranteed cleanup, focus trap & safe fallback)
    let activeStream = null;
    let cameraRequestSeq = 0;
    let cameraOpening = false;
    let cameraModalOpen = false;
    let cameraCaptureBusy = false;

    function stopStreamTracks(stream) {
      if (stream && typeof stream.getTracks === 'function') {
        stream.getTracks().forEach((track) => {
          try { track.stop(); } catch (_) {}
        });
      }
    }
    function stopCameraStream() {
      stopStreamTracks(activeStream);
      activeStream = null;
      if (cameraVideo) {
        try { cameraVideo.srcObject = null; } catch (_) {}
      }
    }
    function closeCameraModal({ restoreFocus = true } = {}) {
      cameraRequestSeq += 1; // invalidate any in-flight getUserMedia promise
      cameraOpening = false;
      cameraCaptureBusy = false;
      const wasOpen = cameraModalOpen || Boolean(cameraModal && cameraModal.classList.contains('is-open'));
      cameraModalOpen = false;
      stopCameraStream();
      if (cameraSnap) cameraSnap.disabled = false;
      if (cameraModal) cameraModal.classList.remove('is-open');
      if (restoreFocus && wasOpen && cameraBtn && typeof cameraBtn.focus === 'function') {
        try { cameraBtn.focus(); } catch (_) {}
      }
    }
    async function openLiveCamera() {
      if (cameraOpening || cameraModalOpen) return;
      const canGetMedia =
        typeof navigator !== 'undefined' &&
        navigator.mediaDevices &&
        typeof navigator.mediaDevices.getUserMedia === 'function';
      if (!canGetMedia || !cameraModal || !cameraVideo) {
        if (cameraInput) cameraInput.click();
        return;
      }
      const reqId = ++cameraRequestSeq;
      cameraOpening = true;
      let acquiredStream = null;
      try {
        acquiredStream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: 'environment' } },
          audio: false,
        });
        if (reqId !== cameraRequestSeq) {
          stopStreamTracks(acquiredStream);
          return;
        }
        activeStream = acquiredStream;
        cameraVideo.srcObject = activeStream;
        if (typeof cameraVideo.play === 'function') {
          await cameraVideo.play();
        }
        if (reqId !== cameraRequestSeq) {
          stopStreamTracks(acquiredStream);
          return;
        }
        cameraOpening = false;
        cameraModalOpen = true;
        cameraCaptureBusy = false;
        if (cameraSnap) cameraSnap.disabled = false;
        cameraModal.classList.add('is-open');
        const initialFocus = cameraClose || cameraSnap;
        if (initialFocus && typeof initialFocus.focus === 'function') {
          try { initialFocus.focus(); } catch (_) {}
        }
      } catch (err) {
        stopStreamTracks(acquiredStream);
        const isCurrent = reqId === cameraRequestSeq;
        if (isCurrent) {
          cameraOpening = false;
          closeCameraModal({ restoreFocus: false });
          if (!acquiredStream && err && (err.name === 'NotAllowedError' || err.name === 'NotFoundError' || err.name === 'PermissionDeniedError')) {
            if (cameraInput) cameraInput.click();
          } else {
            showAlert('warn', 'Không thể khởi động camera trực tiếp. Vui lòng chọn tệp ảnh hoặc thử lại.');
          }
        }
      }
    }
    if (cameraBtn) {
      cameraBtn.addEventListener('click', openLiveCamera);
    }
    if (cameraClose) {
      cameraClose.addEventListener('click', () => closeCameraModal({ restoreFocus: true }));
    }
    if (cameraModal) {
      cameraModal.addEventListener('click', (e) => {
        if (e.target === cameraModal) closeCameraModal({ restoreFocus: true });
      });
    }
    if (cameraSnap && cameraVideo && cameraCanvas) {
      cameraSnap.addEventListener('click', () => {
        if (cameraCaptureBusy || !cameraModalOpen) return;
        const vw = cameraVideo.videoWidth || 0;
        const vh = cameraVideo.videoHeight || 0;
        if (!vw || !vh) {
          showAlert('warn', 'Camera chưa sẵn sàng. Vui lòng đợi hình ảnh hiển thị rồi thử chụp lại.');
          return;
        }
        cameraCaptureBusy = true;
        cameraSnap.disabled = true;
        const snapSeq = cameraRequestSeq;
        try {
          cameraCanvas.width = vw;
          cameraCanvas.height = vh;
          const ctx2d = cameraCanvas.getContext('2d');
          if (!ctx2d) {
            closeCameraModal({ restoreFocus: true });
            showAlert('danger', 'Trình duyệt không hỗ trợ chụp khung hình. Vui lòng chọn tệp ảnh.');
            return;
          }
          ctx2d.drawImage(cameraVideo, 0, 0, vw, vh);
          cameraCanvas.toBlob(
            (blob) => {
              if (snapSeq !== cameraRequestSeq) return;
              closeCameraModal({ restoreFocus: true });
              if (!blob) {
                showAlert('danger', 'Không thể tạo ảnh từ camera. Vui lòng thử lại.');
                return;
              }
              const fileName = `camera_invoice_${Date.now()}.jpg`;
              const capturedFile = typeof File === 'function'
                ? new File([blob], fileName, { type: 'image/jpeg' })
                : blob;
              uploadSingleFile(capturedFile);
            },
            'image/jpeg',
            0.92
          );
        } catch (_) {
          closeCameraModal({ restoreFocus: true });
          showAlert('danger', 'Không thể chụp ảnh từ camera. Vui lòng chọn tệp ảnh.');
        }
      });
    }
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (cameraOpening || cameraModalOpen || (cameraModal && cameraModal.classList.contains('is-open'))) {
          closeCameraModal({ restoreFocus: true });
        }
        if (infoWrap && infoWrap.classList.contains('is-open')) {
          infoSuppressed = true;
          setInfoOpen(false, { pin: false });
        }
        return;
      }
      if (e.key === 'Tab' && cameraModalOpen && cameraModal && cameraModal.classList.contains('is-open')) {
        const focusables = [cameraClose, cameraSnap].filter((el) => el && !el.disabled);
        if (focusables.length >= 2) {
          const first = focusables[0];
          const last = focusables[focusables.length - 1];
          const active = document.activeElement;
          if (e.shiftKey && (active === first || !cameraModal.contains(active))) {
            e.preventDefault();
            last.focus();
          } else if (!e.shiftKey && (active === last || !cameraModal.contains(active))) {
            e.preventDefault();
            first.focus();
          }
        }
      }
    });
    if (typeof window !== 'undefined') {
      window.addEventListener('pagehide', () => closeCameraModal({ restoreFocus: false }));
    }

    if (claimBtn && claimWs) {
      claimBtn.addEventListener('click', async () => {
        const wsId = claimWs.value;
        claimBtn.disabled = true;
        try {
          const out = await claimGuestScans(wsId);
          if (!out.ok) {
            showAlert(out.error.tone, out.error.message);
            return;
          }
          const outcome = formatClaimOutcome(out.data);
          autoClaimPromptShown = true;
          showAlert(outcome.tone, outcome.message);
          if (outcome.shouldRedirect) {
            window.location.href = `/workspaces/${encodeURIComponent(wsId)}/explorer`;
          } else {
            await loadScans();
          }
        } catch (_) {
          showAlert('danger', 'Không thể chuyển dữ liệu vào Workspace. Vui lòng thử lại.');
        } finally {
          claimBtn.disabled = false;
        }
      });
    }

    loadQuota();
    loadScans();
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('DOMContentLoaded', initQuickScanPage);
  }

  return {
    escapeHtml,
    formatVnd,
    mapGuestError,
    renderQuotaSummary,
    renderScanListHtml,
    renderScanDetailHtml,
    formatClaimOutcome,
    claimGuestScans,
    pollGuestScanStatus,
    initQuickScanPage,
  };
});
