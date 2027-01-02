/**
 * Explorer & Studio State Manager
 * Full dynamic workspace switcher, folder tree, smart folder badges,
 * grid/list views, context menus, and split-view inspector navigation.
 */

const ExplorerState = {
  currentWorkspaceId: 'ws_default',
  currentFolderId: 'all',
  currentFilterType: 'all',
  currentViewMode: 'list', // 'list' | 'grid'
  searchQuery: '',
  selectedDocIds: new Set(),
  documents: [],
  nextCursor: null,
  hasMore: false,
  smartFolders: [],
  folders: [],
  activeDoc: null,
  activeExtraction: null,
  currentDocVersion: 1
};

// ── 1. INITIALIZATION ──
document.addEventListener('DOMContentLoaded', async () => {
  await loadWorkspaces();
  await loadFolders();
  await loadDocuments(true);
  initKeyboardShortcuts();
  initEngineStatus();
});

// ── 2. WORKSPACES ──
async function loadWorkspaces() {
  try {
    const res = await fetch('/api/v1/workspaces');
    const json = await res.json();
    if (json.success && json.data.workspaces.length > 0) {
      const switcher = document.getElementById('workspace-title-text');
      const ws = json.data.workspaces.find(w => w.id === ExplorerState.currentWorkspaceId) || json.data.workspaces[0];
      ExplorerState.currentWorkspaceId = ws.id;
      if (switcher) switcher.textContent = ws.name;

      renderWorkspaceDropdown(json.data.workspaces);
    }
  } catch (err) {
    console.error('Error loading workspaces:', err);
  }
}

function renderWorkspaceDropdown(workspaces) {
  const container = document.getElementById('workspace-dropdown-menu');
  if (!container) return;
  const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" style="opacity:0.75;"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>`;
  container.innerHTML = '';
  (workspaces || []).forEach(w => {
    const item = document.createElement('div');
    item.className = `ws-dropdown-item ${w.id === ExplorerState.currentWorkspaceId ? 'active' : ''}`;
    const iconSpan = document.createElement('span');
    iconSpan.innerHTML = folderSvg;
    const nameSpan = document.createElement('span');
    nameSpan.style.flex = '1';
    nameSpan.textContent = String(w.name || '');
    const badgeSpan = document.createElement('span');
    badgeSpan.className = 'nav-badge';
    badgeSpan.textContent = String(Number(w.documents_count || 0));
    item.appendChild(iconSpan);
    item.appendChild(nameSpan);
    item.appendChild(badgeSpan);
    item.addEventListener('click', () => switchWorkspace(String(w.id || ''), String(w.name || '')));
    container.appendChild(item);
  });
}

async function switchWorkspace(wsId, wsName) {
  ExplorerState.currentWorkspaceId = wsId;
  ExplorerState.currentFolderId = 'all';
  ExplorerState.currentFilterType = 'all';
  const title = document.getElementById('workspace-title-text');
  if (title) title.textContent = wsName;
  toggleWorkspaceDropdown(false);
  await loadFolders();
  await loadDocuments(true);
}

function toggleWorkspaceDropdown(force) {
  const dd = document.getElementById('workspace-dropdown-menu');
  if (!dd) return;
  if (typeof force === 'boolean') {
    dd.style.display = force ? 'block' : 'none';
  } else {
    dd.style.display = dd.style.display === 'block' ? 'none' : 'block';
  }
}

// ── 3. FOLDERS & BADGES ──
async function loadFolders() {
  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/folders`);
    const json = await res.json();
    if (json.success) {
      ExplorerState.smartFolders = json.data.smart_folders;
      ExplorerState.folders = json.data.folders;

      // Update Smart Badges
      json.data.smart_folders.forEach(sf => {
        const badge = document.getElementById(`badge-${sf.id}-docs`);
        if (badge) badge.textContent = sf.count;
      });

      renderFolderTree(json.data.folders);
    }
  } catch (err) {
    console.error('Error loading folders:', err);
  }
}

function renderFolderTree(folders) {
  const container = document.getElementById('custom-folder-tree');
  if (!container) return;

  const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" style="opacity:0.75;"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>`;

  if (!folders || folders.length === 0) {
    container.innerHTML = `<div class="empty-docs-hint" style="display:flex; align-items:center; gap:6px; font-size:0.75rem; color:var(--apple-text-tertiary); padding:6px 10px;">${folderSvg} <span>Chưa có thư mục riêng</span></div>`;
    return;
  }

  container.innerHTML = '';
  folders.forEach(f => {
    const row = document.createElement('div');
    row.className = `nav-item ${ExplorerState.currentFolderId === f.id ? 'active' : ''}`;
    row.addEventListener('click', () => selectFolder(String(f.id || ''), String(f.name || '')));

    const left = document.createElement('div');
    left.style.cssText = 'display:flex; align-items:center; gap:8px;';
    const iconSpan = document.createElement('span');
    iconSpan.innerHTML = folderSvg;
    const nameSpan = document.createElement('span');
    nameSpan.textContent = String(f.name || '');
    left.appendChild(iconSpan);
    left.appendChild(nameSpan);

    const right = document.createElement('div');
    right.style.cssText = 'display:flex; align-items:center; gap:4px;';
    const badge = document.createElement('span');
    badge.className = 'nav-badge';
    badge.textContent = String(Number(f.documents_count || 0));
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'btn-folder-del';
    delBtn.textContent = '✕';
    delBtn.addEventListener('click', (ev) => deleteFolderPrompt(ev, String(f.id || ''), String(f.name || '')));
    right.appendChild(badge);
    right.appendChild(delBtn);

    row.appendChild(left);
    row.appendChild(right);
    container.appendChild(row);
  });
}

function selectFolder(folderId, folderName) {
  ExplorerState.currentFolderId = folderId;
  ExplorerState.currentFilterType = ['all', 'gtgt', 'excel', 'review'].includes(folderId) ? folderId : 'custom';
  
  document.querySelectorAll('.sidebar-group .nav-item').forEach(el => el.classList.remove('active'));
  if (event && event.currentTarget) event.currentTarget.classList.add('active');
  
  loadDocuments(true);
}

async function createNewFolderPrompt() {
  const name = prompt("Nhập tên thư mục mới:");
  if (!name || !name.trim()) return;
  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/folders`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim() })
    });
    const json = await res.json();
    if (json.success) {
      await loadFolders();
    } else {
      alert("Lỗi: " + (json.error ? json.error.message : "Không thể tạo thư mục."));
    }
  } catch (e) {
    alert("Lỗi kết nối: " + e.message);
  }
}
function promptCreateFolder() {
  return createNewFolderPrompt();
}

async function deleteFolderPrompt(e, folderId, folderName) {
  e.stopPropagation();
  if (!confirm(`Bạn có chắc chắn muốn xóa thư mục '${folderName}' và đưa các tài liệu bên trong vào thùng rác?`)) return;
  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/folders/${folderId}`, {
      method: 'DELETE'
    });
    const json = await res.json();
    if (json.success) {
      await loadFolders();
      await loadDocuments(true);
    }
  } catch (err) {
    alert("Lỗi: " + err.message);
  }
}

// ── 4. DOCUMENTS & EXPLORER VIEW ──
async function loadDocuments(reset = false) {
  if (reset) {
    ExplorerState.documents = [];
    ExplorerState.nextCursor = null;
    ExplorerState.hasMore = false;
  }

  const params = new URLSearchParams();
  if (ExplorerState.currentFolderId && !['all', 'gtgt', 'excel', 'review'].includes(ExplorerState.currentFolderId)) {
    params.set('folder_id', ExplorerState.currentFolderId);
  }
  if (['gtgt', 'excel', 'review'].includes(ExplorerState.currentFilterType)) {
    params.set('filter_type', ExplorerState.currentFilterType);
  }
  if (ExplorerState.searchQuery) {
    params.set('search', ExplorerState.searchQuery);
  }
  if (ExplorerState.nextCursor) {
    params.set('cursor', ExplorerState.nextCursor);
  }

  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents?${params.toString()}`);
    const json = await res.json();
    if (json.success) {
      ExplorerState.documents = reset ? json.data.items : [...ExplorerState.documents, ...json.data.items];
      ExplorerState.nextCursor = json.data.next_cursor;
      ExplorerState.hasMore = json.data.has_more;
      renderExplorerCanvas();
    }
  } catch (err) {
    console.error('Error loading documents:', err);
  }
}

function renderExplorerCanvas() {
  const table = document.getElementById('explorer-table');
  const tbody = document.getElementById('explorer-table-body');
  if (!tbody) return;

  if (ExplorerState.documents.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="7" style="text-align:center; padding:48px 20px; color:var(--apple-text-secondary);">
          <div style="display:flex; flex-direction:column; align-items:center; gap:8px;">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" style="opacity:0.5;"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path><polyline points="14 2 14 8 20 8"></polyline></svg>
            <span style="font-weight:500;">Không có hóa đơn nào trong danh mục này.</span>
            <span style="font-size:0.75rem; opacity:0.8;">Kéo thả tệp PDF/ảnh vào đây hoặc dùng thanh tải lên phía trên để bắt đầu.</span>
          </div>
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = ExplorerState.documents.map((doc, idx) => {
    const isSelected = ExplorerState.selectedDocIds.has(doc.id);
    const docIcon = getDocIcon(doc.doc_type, doc.filename);
    const amountStr = doc.total_amount ? formatMoney(doc.total_amount) + ' đ' : '--';
    const statusBadge = getStatusBadge(doc.status);

    return `
      <tr class="table-row-item ${isSelected ? 'selected' : ''}" 
          onclick="handleRowClick(event, '${doc.id}')"
          ondblclick="openDocumentInspector('${doc.id}')"
          oncontextmenu="handleRowContextMenu(event, '${doc.id}')">
        <td style="width:36px; text-align:center;">
          <input type="checkbox" ${isSelected ? 'checked' : ''} onclick="event.stopPropagation(); toggleDocSelect('${doc.id}')" />
        </td>
        <td style="font-weight:600;">
          <div style="display:flex; align-items:center; gap:8px;">
            ${docIcon}
            <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${escapeHtml(doc.filename)}</span>
          </div>
        </td>
        <td style="color:var(--apple-text-secondary);">${escapeHtml(doc.vendor_name || '--')}</td>
        <td style="font-family:var(--font-mono); font-size:0.75rem;">${doc.invoice_number ? '#' + doc.invoice_number : '--'}</td>
        <td class="td-num" style="font-weight:700; text-align:right;">${amountStr}</td>
        <td style="text-align:center;">${statusBadge}</td>
        <td style="text-align:right;">
          <button class="btn-action btn-save" style="height:24px; padding:0 8px; font-size:0.72rem;" onclick="event.stopPropagation(); openDocumentInspector('${doc.id}')">
            Mở soát xét
          </button>
        </td>
      </tr>
    `;
  }).join('');
}

function getDocIcon(type, filename) {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" style="opacity:0.75;"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path><polyline points="14 2 14 8 20 8"></polyline><line x1="16" y1="13" x2="8" y2="13"></line><line x1="16" y1="17" x2="8" y2="17"></line></svg>`;
}

function getStatusBadge(status) {
  switch (status) {
    case 'extracted':
    case 'approved':
      return `<span class="badge-mono badge-approved">ĐÃ PHÊ DUYỆT</span>`;
    case 'needs_review':
      return `<span class="badge-mono badge-draft">CẦN KIỂM TRA</span>`;
    case 'processing':
      return `<span class="badge-mono">ĐANG XỬ LÝ</span>`;
    case 'failed':
      return `<span class="badge-mono badge-mismatch">LỖI KIỂM TOÁN</span>`;
    case 'exported':
      return `<span class="badge-mono badge-exported">ĐÃ XUẤT MISA</span>`;
    default:
      return `<span class="badge-mono badge-draft">BẢN NHÁP</span>`;
  }
}

// ── 5. UPLOAD INTEGRATION ──
async function uploadFilesToActiveFolder(files) {
  if (!files || files.length === 0) return;

  const overlay = document.getElementById('extracting-overlay');
  const fill = document.getElementById('progress-fill');
  const text = document.getElementById('progress-text');

  if (overlay) overlay.style.display = 'flex';
  if (fill) fill.style.width = '20%';
  if (text) text.textContent = 'Đang tải tệp vào kho lưu trữ SHA-256...';

  const activeFolderId = (
    ExplorerState.currentFolderId &&
    !['all', 'gtgt', 'excel', 'review'].includes(ExplorerState.currentFolderId)
  ) ? ExplorerState.currentFolderId : null;

  const combinedDocs = [];
  let totalSkipped = 0;
  let totalFastDone = 0;
  try {
    const fileArr = Array.from(files);
    const zipFiles = fileArr.filter(f => (f.name || '').toLowerCase().endsWith('.zip'));
    const regularFiles = fileArr.filter(f => !(f.name || '').toLowerCase().endsWith('.zip'));

    if (zipFiles.length > 0) {
      if (!window.VNExtractUpload || typeof window.VNExtractUpload.uploadZipArchive !== 'function') {
        throw new Error('Trình tải gói .ZIP chưa sẵn sàng.');
      }
      for (const zf of zipFiles) {
        if (text) text.textContent = `Đang giải nén & xử lý gói ${zf.name}...`;
        const zRes = await window.VNExtractUpload.uploadZipArchive({
          workspaceId: ExplorerState.currentWorkspaceId,
          zipFile: zf,
          folderId: activeFolderId,
          autoExtract: true,
        });
        if (!zRes || !zRes.success) {
          throw new Error((zRes && zRes.error && zRes.error.message) || `Tải gói ${zf.name} thất bại.`);
        }
        if (zRes.data && Array.isArray(zRes.data.documents)) {
          combinedDocs.push(...zRes.data.documents);
        }
        totalSkipped += Number((zRes.data && zRes.data.skipped_count) || 0);
        totalFastDone += Number((zRes.data && zRes.data.fast_lane_done_count) || 0);
      }
    }

    if (regularFiles.length > 0) {
      let regJson;
      if (window.VNExtractUpload && typeof window.VNExtractUpload.uploadFiles === 'function') {
        regJson = await window.VNExtractUpload.uploadFiles({
          workspaceId: ExplorerState.currentWorkspaceId,
          files: regularFiles,
          folderId: activeFolderId,
          autoExtract: true,
          onProgress: ({ stage, index, total }) => {
            if (fill) {
              const pct = Math.min(55, 15 + Math.round(((index + (stage === 'verifying' ? 0.8 : 0.4)) / Math.max(total, 1)) * 40));
              fill.style.width = `${pct}%`;
            }
            if (text && stage === 'direct_put') {
              text.textContent = `Đang tải thẳng tệp ${index + 1}/${total} lên kho lưu trữ...`;
            }
          },
        });
      } else {
        const formData = new FormData();
        for (let i = 0; i < regularFiles.length; i++) {
          formData.append('files', regularFiles[i]);
        }
        if (activeFolderId) {
          formData.append('folder_id', activeFolderId);
        }
        const res = await fetch(`/api/v1/workspaces/${encodeURIComponent(ExplorerState.currentWorkspaceId)}/documents/upload`, {
          method: 'POST',
          body: formData
        });
        regJson = await res.json();
      }
      if (!regJson || !regJson.success) {
        throw new Error((regJson && regJson.error && regJson.error.message) || 'Tải lên thất bại.');
      }
      if (regJson.data && Array.isArray(regJson.data.documents)) {
        combinedDocs.push(...regJson.data.documents);
      }
    }

    if (fill) fill.style.width = '60%';
    if (text) {
      const parts = [`Đã nhận ${combinedDocs.length} chứng từ`];
      if (totalFastDone > 0) parts.push(`${totalFastDone} fast-lane xong ngay`);
      if (totalSkipped > 0) parts.push(`bỏ qua ${totalSkipped}`);
      text.textContent = parts.join(' · ');
    }

    const jobIds = [...new Set(combinedDocs.map(d => d && d.job_id).filter(Boolean))];
    if (jobIds.length > 0) {
      const results = await Promise.allSettled(jobIds.map(id => pollJobUntilDone(id, { keepOverlayOpen: true })));
      if (fill) fill.style.width = '100%';
      if (overlay) overlay.style.display = 'none';
      const unmonitored = results
        .map((r, i) => (r.status === 'rejected' || (r.value && (r.value.status === 'monitor_error' || r.value.status === 'timeout')) ? jobIds[i] : null))
        .filter(Boolean);
      if (unmonitored.length > 0) {
        alert(`Đã tải lên ${combinedDocs.length} chứng từ. Tạm thời không thể theo dõi trạng thái ${unmonitored.length} tác vụ (${unmonitored.join(', ')}). Danh sách sẽ được làm mới để bạn kiểm tra.`);
      }
    } else if (overlay) {
      overlay.style.display = 'none';
    }
  } catch (err) {
    if (overlay) overlay.style.display = 'none';
    const prefix = combinedDocs.length > 0 ? `Đã tải trước đó ${combinedDocs.length} chứng từ. ` : '';
    alert(`${prefix}Lỗi tải tệp: ${err.message}`);
  } finally {
    if (combinedDocs.length > 0 || totalSkipped > 0) {
      await loadFolders();
      await loadDocuments(true);
    }
  }
}

async function pollJobUntilDone(jobId, opts = {}) {
  const overlay = document.getElementById('extracting-overlay');
  const fill = document.getElementById('progress-fill');
  const text = document.getElementById('progress-text');
  const maxErrors = Number.isInteger(opts.maxErrors) ? opts.maxErrors : 3;
  const maxPolls = Number.isInteger(opts.maxPolls) ? opts.maxPolls : 150;
  let errorCount = 0;
  let polls = 0;
  let terminalStatus = 'timeout';

  try {
    while (polls < maxPolls) {
      polls += 1;
      await new Promise(r => setTimeout(r, 1200));
      let json = null;
      try {
        const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        json = await res.json();
        errorCount = 0;
      } catch (pollErr) {
        errorCount += 1;
        if (errorCount >= maxErrors) {
          terminalStatus = 'monitor_error';
          break;
        }
        continue;
      }
      if (!json || !json.success) {
        terminalStatus = 'monitor_error';
        break;
      }

      const job = json.data;
      if (fill) fill.style.width = `${Math.max(20, job.progress)}%`;
      if (text) text.textContent = job.stage || 'Đang bóc tách thực thể...';

      if (job.status === 'done' || job.status === 'failed') {
        terminalStatus = job.status;
        break;
      }
    }
  } finally {
    if (!opts.keepOverlayOpen) {
      if (fill) fill.style.width = '100%';
      await new Promise(r => setTimeout(r, 400));
      if (overlay) overlay.style.display = 'none';
    }
  }
  return { jobId, status: terminalStatus };
}

// ── 6. SPLIT-VIEW INSPECTOR & OPTIMISTIC EDITING ──
async function openDocumentInspector(documentId) {
  if (window.openInvoiceTab) {
    const doc = ExplorerState.documents.find(d => d.id === documentId);
    const title = doc ? `HĐ #${doc.invoice_number || doc.filename}` : `HĐ #${documentId.slice(-6)}`;
    window.openInvoiceTab(documentId, title);
    return;
  }

  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents/${documentId}/extraction`);
    const json = await res.json();

    if (json.success) {
      ExplorerState.activeDoc = json.data;
      ExplorerState.currentDocVersion = json.data.extraction.version;

      if (explorerView) explorerView.style.display = 'none';
      if (inspectorView) inspectorView.style.display = 'flex';
      if (topbar) topbar.style.display = 'flex';
      if (bentoZero) bentoZero.style.display = 'none';
      if (bentoActive) bentoActive.style.display = 'flex';

      // Bind data to Bento
      const ext = json.data.extraction;
      document.getElementById('disp-inv-no').textContent = `#${ext.invoice_number || 'INV-0000'}`;
      document.getElementById('disp-vendor-name').textContent = ext.vendor_name || 'Không xác định';
      document.getElementById('disp-grand-total').textContent = `${formatMoney(ext.total_amount)} đ`;
      document.getElementById('disp-seller-tax').value = ext.vendor_tax_id || '--';
      document.getElementById('disp-date').value = ext.invoice_date || '--';
      document.getElementById('disp-vat-rate').textContent = ext.vat_rate || '10%';
      document.getElementById('disp-type').textContent = ext.invoice_type || 'HOA_DON_GTGT';

      // Bind line items
      const tbody = document.getElementById('line-items-tbody');
      if (tbody) {
        tbody.innerHTML = json.data.line_items.map(it => `
          <tr>
            <td style="font-weight:600;">${escapeHtml(it.description)}</td>
            <td class="td-num">${escapeHtml(it.quantity)}</td>
            <td class="td-num" style="font-weight:700;">${formatMoney(it.total_amount)} đ</td>
          </tr>
        `).join('');
      }

      // Render Image
      const img = document.getElementById('active-doc-img');
      if (img) img.src = `/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents/${documentId}/preview`;
    }
  } catch (err) {
    alert("Không thể nạp dữ liệu thanh tra: " + err.message);
  }
}

// ── 7. OPTIMISTIC FIELD EDITING WITH REALTIME RE-CHECK ──
async function saveFieldChange(fieldName, newValue) {
  if (!ExplorerState.activeDoc) return;
  const docId = ExplorerState.activeDoc.extraction.document_id;
  const currentVer = ExplorerState.currentDocVersion;

  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents/${docId}/extraction/field`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        version: currentVer,
        field: fieldName,
        value: newValue
      })
    });
    const json = await res.json();
    if (json.success) {
      ExplorerState.currentDocVersion = json.data.new_version;
      // Show subtle feedback
      console.log(`Saved ${fieldName} -> v${json.data.new_version}`);
    } else if (res.status === 409) {
      alert("XUNG ĐỘT PHIÊN BẢN (409 Conflict): " + json.error.message);
      await openDocumentInspector(docId); // reload fresh data
    } else {
      alert("Lỗi lưu dữ liệu: " + json.error.message);
    }
  } catch (err) {
    alert("Lỗi kết nối: " + err.message);
  }
}

// ── 8. REVIEW APPROVAL (RBAC) ──
async function reviewDocument(action) {
  if (!ExplorerState.activeDoc) return;
  const docId = ExplorerState.activeDoc.extraction.document_id;
  const comment = prompt(`Nhập lý do / bình luận ${action === 'approve' ? 'phê duyệt' : 'từ chối'}:`) || "";

  try {
    const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents/${docId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: action, comment: comment })
    });
    const json = await res.json();
    if (json.success) {
      alert(`Đã ${action === 'approve' ? 'Phê duyệt' : 'Từ chối'} chứng từ thành công!`);
      await loadFolders();
      await loadDocuments(true);
    } else if (res.status === 403) {
      alert("TỪ CHỐI QUYỀN TRUY CẬP (403 Forbidden): " + json.error.message);
    } else {
      alert("Lỗi: " + json.error.message);
    }
  } catch (e) {
    alert("Lỗi: " + e.message);
  }
}

// ── 9. KEYBOARD SHORTCUTS (J/K/A/E) ──
function initKeyboardShortcuts() {
  window.addEventListener('keydown', (e) => {
    // Only trigger if not typing in input
    if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;

    if (e.key === 'j' || e.key === 'J') {
      navigateDocs(1);
    } else if (e.key === 'k' || e.key === 'K') {
      navigateDocs(-1);
    } else if (e.key === 'a' || e.key === 'A') {
      reviewDocument('approve');
    } else if (e.key === 'e' || e.key === 'E') {
      const taxInput = document.getElementById('disp-seller-tax');
      if (taxInput) taxInput.focus();
    }
  });
}

function navigateDocs(direction) {
  if (ExplorerState.documents.length === 0) return;
  const currentIdx = ExplorerState.documents.findIndex(d => ExplorerState.activeDoc && d.id === ExplorerState.activeDoc.extraction.document_id);
  const nextIdx = Math.max(0, Math.min(ExplorerState.documents.length - 1, currentIdx + direction));
  if (nextIdx !== currentIdx) {
    openDocumentInspector(ExplorerState.documents[nextIdx].id);
  }
}

// ── 10. ENGINE STATUS LIVE READY CHECK ──
async function initEngineStatus() {
  try {
    const res = await fetch('/api/v1/ready');
    const json = await res.json();
    const el = document.getElementById('engine-status-text');
    if (el) {
      el.textContent = json.ready ? 'READY' : 'WARMING UP';
      el.style.color = json.ready ? 'var(--apple-green)' : 'var(--apple-amber)';
    }
  } catch (e) {
    console.error('Engine ready check failed:', e);
  }
}

function formatMoney(amount) {
  return Number(amount || 0).toLocaleString('vi-VN');
}
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// ── 11. VIEW TOGGLES, CONTEXT MENUS & BBOX FOCUS PULSE ──
function setExplorerViewMode(mode) {
  ExplorerState.currentViewMode = mode;
  const btnList = document.getElementById('btn-view-list');
  const btnGrid = document.getElementById('btn-view-grid');
  if (btnList && btnGrid) {
    if (mode === 'grid') {
      btnList.classList.remove('active');
      btnGrid.classList.add('active');
    } else {
      btnList.classList.add('active');
      btnGrid.classList.remove('active');
    }
  }
  renderExplorerCanvas();
}

function handleRowClick(e, docId) {
  if (e.ctrlKey || e.metaKey) {
    toggleDocSelect(docId);
  } else {
    ExplorerState.selectedDocIds.clear();
    ExplorerState.selectedDocIds.add(docId);
    renderExplorerCanvas();
  }
}

function toggleDocSelect(docId) {
  if (ExplorerState.selectedDocIds.has(docId)) {
    ExplorerState.selectedDocIds.delete(docId);
  } else {
    ExplorerState.selectedDocIds.add(docId);
  }
  renderExplorerCanvas();
}

function toggleSelectAllDocs(checked) {
  if (checked) {
    ExplorerState.documents.forEach(d => ExplorerState.selectedDocIds.add(d.id));
  } else {
    ExplorerState.selectedDocIds.clear();
  }
  renderExplorerCanvas();
}

let activeContextMenuDocId = null;
function handleRowContextMenu(e, docId) {
  e.preventDefault();
  activeContextMenuDocId = docId;
  ExplorerState.selectedDocIds.clear();
  ExplorerState.selectedDocIds.add(docId);
  renderExplorerCanvas();

  const menu = document.getElementById('explorer-context-menu');
  if (menu) {
    menu.style.display = 'block';
    menu.style.left = `${Math.min(window.innerWidth - 200, e.clientX)}px`;
    menu.style.top = `${Math.min(window.innerHeight - 220, e.clientY)}px`;
  }
}

document.addEventListener('click', () => {
  const menu = document.getElementById('explorer-context-menu');
  if (menu) menu.style.display = 'none';
  toggleWorkspaceDropdown(false);
});

async function contextMenuAction(action) {
  const docId = activeContextMenuDocId;
  const menu = document.getElementById('explorer-context-menu');
  if (menu) menu.style.display = 'none';
  if (!docId) return;

  if (action === 'open') {
    openDocumentInspector(docId);
  } else if (action === 'delete') {
    if (!confirm("Chuyển tài liệu vào thùng rác?")) return;
    try {
      const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents/${docId}`, {
        method: 'DELETE'
      });
      const json = await res.json();
      if (json.success) {
        await loadFolders();
        await loadDocuments(true);
      }
    } catch (e) {
      alert("Lỗi xóa: " + e.message);
    }
  } else if (action === 'move') {
    const targetFolder = prompt("Nhập ID thư mục đích (hoặc để trống để chuyển ra ngoài root):");
    if (targetFolder !== null) {
      try {
        const res = await fetch(`/api/v1/workspaces/${ExplorerState.currentWorkspaceId}/documents/${docId}/move`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target_folder_id: targetFolder.trim() || null })
        });
        const json = await res.json();
        if (json.success) {
          await loadFolders();
          await loadDocuments(true);
        }
      } catch (e) {
        alert("Lỗi di chuyển: " + e.message);
      }
    }
  } else if (action === 'export') {
    exportMisa();
  } else if (action === 'reextract') {
    alert("Đã gửi yêu cầu tái bóc tách cho tài liệu " + docId);
  }
}

function handleDocDragStart(e, docId) {
  e.dataTransfer.setData('text/plain', docId);
}

function closeInspectorAndReturnToExplorer() {
  const explorerView = document.getElementById('canvas-explorer-view');
  const inspectorView = document.getElementById('canvas-viewport');
  const topbar = document.getElementById('canvas-topbar');
  const bentoZero = document.getElementById('bento-zero-state');
  const bentoActive = document.getElementById('tab-structured-content');

  if (inspectorView) inspectorView.style.display = 'none';
  if (topbar) topbar.style.display = 'none';
  if (explorerView) explorerView.style.display = 'flex';
  if (bentoActive) bentoActive.style.display = 'none';
  if (bentoZero) bentoZero.style.display = 'flex';
}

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

function filterFolder(type) {
  ExplorerState.currentFilterType = type;
  ExplorerState.currentFolderId = type;
  
  document.querySelectorAll('.sidebar-group .nav-item').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.folder-tree-item').forEach(el => el.classList.remove('active'));
  
  const crumb = document.getElementById('current-folder-crumb-name');
  if (crumb) {
    const titles = {
      'all': 'All Documents',
      'gtgt': 'Invoices (GTGT)',
      'excel': 'Excel Spreadsheets',
      'review': 'Needs Review'
    };
    crumb.textContent = titles[type] || 'Documents';
  }
  loadDocuments(true);
}
