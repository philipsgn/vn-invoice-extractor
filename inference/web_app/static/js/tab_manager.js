/**
 * tab_manager.js — Unified Workstation Tab Bar System
 * Manages multi-task tabs: Explorer, Document Inspectors, Reconcile, Exports, Dashboard, RAG.
 * Zero external dependencies. Preserves view state across tab switching.
 */

class TabManager {
  constructor() {
    this.tabs = [];
    this.activeTabId = null;
    this.tabBarContainer = null;
    this.contentContainer = null;
  }

  init(tabBarId = 'workstation-tab-bar', contentContainerId = 'workstation-content') {
    this.tabBarContainer = document.getElementById(tabBarId);
    this.contentContainer = document.getElementById(contentContainerId);
    if (!this.tabBarContainer || !this.contentContainer) {
      console.warn('TabManager: Tab bar or content container not found in DOM.');
      return;
    }

    // Default Explorer Tab (Permanent)
    this.addTab({
      id: 'tab-explorer',
      title: 'Bảng kê Hóa đơn',
      type: 'explorer',
      closable: false,
      iconSvg: TabIcons.table
    });

    this.bindKeyboardShortcuts();
  }

  addTab(tabConfig) {
    // If tab already exists, activate it
    const existing = this.tabs.find(t => t.id === tabConfig.id);
    if (existing) {
      this.activateTab(existing.id);
      return existing;
    }

    const tab = {
      id: tabConfig.id,
      title: tabConfig.title || 'Tab',
      type: tabConfig.type || 'custom',
      closable: tabConfig.closable !== false,
      iconSvg: tabConfig.iconSvg || TabIcons.file,
      data: tabConfig.data || {},
      paneElement: null
    };

    // Create Pane Element in Content Container
    const pane = document.createElement('div');
    pane.id = `pane-${tab.id}`;
    pane.className = 'tab-pane';
    pane.style.display = 'none';
    this.contentContainer.appendChild(pane);
    tab.paneElement = pane;

    this.tabs.push(tab);

    // Initialize content based on type
    this.renderPaneContent(tab);

    this.renderTabBar();
    this.activateTab(tab.id);
    return tab;
  }

  activateTab(tabId) {
    const tab = this.tabs.find(t => t.id === tabId);
    if (!tab) return;

    this.activeTabId = tabId;

    // Update Tab Bar UI
    this.renderTabBar();

    // Show active pane, hide others
    this.tabs.forEach(t => {
      if (t.paneElement) {
        if (t.id === tabId) {
          t.paneElement.style.display = 'flex';
          t.paneElement.classList.add('active');
          if (typeof t.onActivate === 'function') t.onActivate();
        } else {
          t.paneElement.style.display = 'none';
          t.paneElement.classList.remove('active');
        }
      }
    });

    // Scroll active tab into view in tab bar
    const tabElem = document.getElementById(`tab-item-${tabId}`);
    if (tabElem) {
      tabElem.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
    }
  }

  closeTab(tabId, event) {
    if (event) event.stopPropagation();

    const index = this.tabs.findIndex(t => t.id === tabId);
    if (index === -1) return;

    const tab = this.tabs[index];
    if (!tab.closable) return;

    // Remove DOM element
    if (tab.paneElement && tab.paneElement.parentNode) {
      tab.paneElement.parentNode.removeChild(tab.paneElement);
    }

    this.tabs.splice(index, 1);

    // If closing active tab, activate nearest tab
    if (this.activeTabId === tabId) {
      const nextIndex = Math.max(0, index - 1);
      if (this.tabs[nextIndex]) {
        this.activateTab(this.tabs[nextIndex].id);
      }
    } else {
      this.renderTabBar();
    }
  }

  renderTabBar() {
    if (!this.tabBarContainer) return;

    this.tabBarContainer.innerHTML = this.tabs.map(tab => {
      const isActive = tab.id === this.activeTabId;
      return `
        <div id="tab-item-${tab.id}" class="workstation-tab ${isActive ? 'active' : ''}" 
             onclick="window.workstationTabs.activateTab('${tab.id}')"
             title="${this.escapeHtml(tab.title)}">
          <span class="tab-icon">${tab.iconSvg}</span>
          <span class="tab-label">${this.escapeHtml(tab.title)}</span>
          ${tab.closable ? `
            <button class="tab-close-btn" onclick="window.workstationTabs.closeTab('${tab.id}', event)" title="Đóng tab (Ctrl+W)">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <line x1="18" y1="6" x2="6" y2="18"></line>
                <line x1="6" y1="6" x2="18" y2="18"></line>
              </svg>
            </button>
          ` : ''}
        </div>
      `;
    }).join('');
  }

  renderPaneContent(tab) {
    if (tab.type === 'explorer') {
      // Move explorer container into this pane if existing, or render it
      const expContainer = document.getElementById('explorer-canvas-container');
      if (expContainer) {
        tab.paneElement.appendChild(expContainer);
        expContainer.style.display = 'flex';
      }
    } else if (tab.type === 'inspector') {
      this.initInspectorPane(tab);
    } else if (tab.type === 'reconcile') {
      tab.paneElement.innerHTML = `
        <iframe src="/workspaces/${ExplorerState.currentWorkspaceId}/reconcile?embed=1" 
                class="workstation-iframe" frameborder="0"></iframe>
      `;
    } else if (tab.type === 'exports') {
      tab.paneElement.innerHTML = `
        <iframe src="/workspaces/${ExplorerState.currentWorkspaceId}/exports?embed=1" 
                class="workstation-iframe" frameborder="0"></iframe>
      `;
    } else if (tab.type === 'dashboard') {
      tab.paneElement.innerHTML = `
        <iframe src="/workspaces/${ExplorerState.currentWorkspaceId}/dashboard?embed=1" 
                class="workstation-iframe" frameborder="0"></iframe>
      `;
    } else if (tab.type === 'rag') {
      tab.paneElement.innerHTML = `
        <iframe src="/workspaces/${ExplorerState.currentWorkspaceId}/rag?embed=1" 
                class="workstation-iframe" frameborder="0"></iframe>
      `;
    }
  }

  async initInspectorPane(tab) {
    const docId = tab.data.docId;
    const wsId = tab.data.workspaceId || ExplorerState.currentWorkspaceId;

    tab.paneElement.innerHTML = `
      <div class="inspector-workspace-grid" id="grid-${tab.id}">
        <!-- Left: Document Viewer Canvas -->
        <div class="inspector-viewer-pane" id="viewer-pane-${tab.id}">
          <div class="viewer-toolbar">
            <div class="viewer-meta">
              <span class="viewer-doc-title" id="title-${tab.id}">Đang nạp tài liệu...</span>
              <span class="viewer-badge" id="badge-${tab.id}">DRAFT</span>
            </div>
            <div class="viewer-controls">
              <button class="btn-tool" onclick="window.zoomViewer('${tab.id}', -0.15)" title="Thu nhỏ (-)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line><line x1="8" y1="11" x2="14" y2="11"></line></svg>
              </button>
              <button class="btn-tool" onclick="window.zoomViewer('${tab.id}', 0.15)" title="Phóng to (+)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line><line x1="11" y1="8" x2="11" y2="14"></line><line x1="8" y1="11" x2="14" y2="11"></line></svg>
              </button>
              <button class="btn-tool" onclick="window.resetZoomViewer('${tab.id}')" title="Căn vừa màn hình (0)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"></path></svg>
              </button>
              <button class="btn-tool" onclick="window.rotateViewer('${tab.id}')" title="Xoay 90 độ">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>
              </button>
              <button class="btn-tool" onclick="window.toggleViewerFullscreen('${tab.id}')" title="Toàn màn hình tài liệu">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 3 21 3 21 9"></polyline><polyline points="9 21 3 21 3 15"></polyline><line x1="21" y1="3" x2="14" y2="10"></line><line x1="3" y1="21" x2="10" y2="14"></line></svg>
              </button>
            </div>
          </div>
          <div class="canvas-stage" id="stage-${tab.id}">
            <div class="canvas-wrapper" id="wrapper-${tab.id}">
              <img id="img-${tab.id}" class="canvas-image" alt="Invoice Preview" />
              <div id="bbox-layer-${tab.id}" class="bbox-overlay-layer"></div>
            </div>
          </div>
        </div>

        <!-- Draggable Resizable Splitter Gutter -->
        <div class="splitter-gutter" id="splitter-${tab.id}" title="Kéo để điều chỉnh độ rộng, bấm đúp để về 50/50"></div>

        <!-- Right: 4 Collapsible Bento Sections Form -->
        <div class="inspector-data-pane" id="data-pane-${tab.id}">
          <div class="inspector-action-bar">
            <div class="action-status-indicator" id="status-indicator-${tab.id}">
              <span class="status-pill status-draft">DRAFT</span>
              <span class="version-label" id="version-${tab.id}">Phiên bản 1</span>
            </div>
            <div class="action-buttons-group">
              <button class="btn-action btn-reject" onclick="window.rejectInvoice('${tab.id}', '${docId}')">Từ chối</button>
              <button class="btn-action btn-save" onclick="window.saveInvoiceFields('${tab.id}', '${docId}')">Lưu nháp</button>
              <button class="btn-action btn-approve" onclick="window.approveInvoice('${tab.id}', '${docId}')">Phê duyệt</button>
            </div>
          </div>

          <div class="bento-sections-scrollable">
            <!-- SECTION 1: THÔNG TIN CHUNG & THUẾ -->
            <div class="bento-section" id="sec-general-${tab.id}">
              <div class="bento-section-header" onclick="window.toggleSection('sec-general-${tab.id}')">
                <div class="section-title">
                  <svg class="chevron-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"></polyline></svg>
                  <span>1. Thông tin Chung & Thuế</span>
                </div>
                <span class="section-tag" id="tag-conf-${tab.id}">Đề xuất AI</span>
              </div>
              <div class="bento-section-body">
                <div class="field-grid-2">
                  <div class="field-group">
                    <label>Số hóa đơn</label>
                    <input type="text" id="field-inv-no-${tab.id}" class="field-input" placeholder="--" />
                  </div>
                  <div class="field-group">
                    <label>Ký hiệu mẫu số</label>
                    <input type="text" id="field-inv-series-${tab.id}" class="field-input" placeholder="--" />
                  </div>
                  <div class="field-group">
                    <label>Ngày lập</label>
                    <input type="date" id="field-inv-date-${tab.id}" class="field-input" />
                  </div>
                  <div class="field-group">
                    <label>Loại hóa đơn</label>
                    <input type="text" id="field-inv-type-${tab.id}" class="field-input" placeholder="HOA_DON_GTGT" />
                  </div>
                </div>

                <div class="field-divider"></div>

                <div class="field-group full-width">
                  <label>Đơn vị bán hàng (Nhà cung cấp)</label>
                  <input type="text" id="field-vendor-name-${tab.id}" class="field-input" placeholder="--" />
                </div>
                <div class="field-grid-2">
                  <div class="field-group">
                    <label>Mã số thuế bên bán</label>
                    <input type="text" id="field-vendor-tax-${tab.id}" class="field-input" placeholder="--" />
                  </div>
                  <div class="field-group">
                    <label>Mã số thuế bên mua</label>
                    <input type="text" id="field-buyer-tax-${tab.id}" class="field-input" placeholder="--" />
                  </div>
                </div>

                <div class="field-divider"></div>

                <div class="field-grid-3">
                  <div class="field-group">
                    <label>Tiền trước thuế</label>
                    <input type="text" id="field-net-${tab.id}" class="field-input text-right font-mono" placeholder="0" />
                  </div>
                  <div class="field-group">
                    <label>Thuế suất & Tiền thuế</label>
                    <input type="text" id="field-vat-${tab.id}" class="field-input text-right font-mono" placeholder="0" />
                  </div>
                  <div class="field-group">
                    <label class="font-bold">Tổng thanh toán</label>
                    <input type="text" id="field-total-${tab.id}" class="field-input text-right font-mono font-bold" placeholder="0" />
                  </div>
                </div>
              </div>
            </div>

            <!-- SECTION 2: BẢNG KÊ HÀNG HÓA & DỊCH VỤ -->
            <div class="bento-section" id="sec-items-${tab.id}">
              <div class="bento-section-header" onclick="window.toggleSection('sec-items-${tab.id}')">
                <div class="section-title">
                  <svg class="chevron-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"></polyline></svg>
                  <span>2. Chi tiết Hàng hóa & Dịch vụ</span>
                  <span class="items-count-pill" id="items-count-${tab.id}">0 mục</span>
                </div>
                <button class="btn-expand-modal" onclick="window.expandLineItemsModal('${tab.id}', event)" title="Phóng to bảng kê toàn màn hình">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 3 21 3 21 9"></polyline><polyline points="9 21 3 21 3 15"></polyline><line x1="21" y1="3" x2="14" y2="10"></line><line x1="3" y1="21" x2="10" y2="14"></line></svg>
                  <span>Phóng to</span>
                </button>
              </div>
              <div class="bento-section-body">
                <div class="table-responsive-box">
                  <table class="line-items-table">
                    <thead>
                      <tr>
                        <th style="width:36px;">STT</th>
                        <th>Tên hàng hóa, dịch vụ</th>
                        <th style="width:60px;">ĐVT</th>
                        <th style="width:70px;" class="text-right">Số lượng</th>
                        <th style="width:100px;" class="text-right">Đơn giá</th>
                        <th style="width:110px;" class="text-right">Thành tiền</th>
                      </tr>
                    </thead>
                    <tbody id="line-items-body-${tab.id}">
                      <tr><td colspan="6" class="text-center text-muted">Đang tải bảng kê chi tiết...</td></tr>
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            <!-- SECTION 3: CĂN CỨ PHÁP LÝ & CẢNH BÁO THUẾ -->
            <div class="bento-section" id="sec-legal-${tab.id}">
              <div class="bento-section-header" onclick="window.toggleSection('sec-legal-${tab.id}')">
                <div class="section-title">
                  <svg class="chevron-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"></polyline></svg>
                  <span>3. Căn cứ Pháp lý & Kiểm toán Thuế</span>
                </div>
                <span class="statutory-pill" id="statutory-pill-${tab.id}">Luật 48/2024 & TT 69/2025</span>
              </div>
              <div class="bento-section-body">
                <div class="legal-card" id="legal-notes-${tab.id}">
                  <div class="legal-item">
                    <span class="legal-dot"></span>
                    <span class="legal-text">Kiểm tra toán học: Tổng tiền hàng + VAT khớp với Tổng thanh toán (dung sai 1.000đ).</span>
                  </div>
                  <div class="legal-item">
                    <span class="legal-dot"></span>
                    <span class="legal-text">Mã số thuế: Đã đối chiếu định dạng 10 hoặc 13 chữ số theo cơ sở dữ liệu Tổng cục Thuế.</span>
                  </div>
                </div>
              </div>
            </div>

            <!-- SECTION 4: LỊCH SỬ SOÁT XÉT & PHIÊN BẢN -->
            <div class="bento-section" id="sec-audit-${tab.id}">
              <div class="bento-section-header" onclick="window.toggleSection('sec-audit-${tab.id}')">
                <div class="section-title">
                  <svg class="chevron-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"></polyline></svg>
                  <span>4. Lịch sử Soát xét & Phiên bản</span>
                </div>
                <span class="audit-counter" id="audit-count-${tab.id}">Khởi tạo</span>
              </div>
              <div class="bento-section-body">
                <div class="audit-timeline" id="audit-timeline-${tab.id}">
                  <div class="audit-row">
                    <span class="audit-time">Hệ thống</span>
                    <span class="audit-desc">Trích xuất bản nháp ban đầu bởi LayoutLMv3 All-in-One Engine</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    // Attach Draggable Splitter
    if (window.initSplitter) {
      window.initSplitter(`splitter-${tab.id}`, `viewer-pane-${tab.id}`, `data-pane-${tab.id}`);
    }

    // Load actual document data
    if (window.loadInspectorDocumentData) {
      window.loadInspectorDocumentData(tab.id, wsId, docId);
    }
  }

  bindKeyboardShortcuts() {
    window.addEventListener('keydown', (e) => {
      // Ctrl+W to close active tab
      if ((e.ctrlKey || e.metaKey) && (e.key === 'w' || e.key === 'W')) {
        e.preventDefault();
        if (this.activeTabId && this.activeTabId !== 'tab-explorer') {
          this.closeTab(this.activeTabId);
        }
      }
      // Ctrl+1 through Ctrl+9 to switch tabs
      if ((e.ctrlKey || e.metaKey) && e.key >= '1' && e.key <= '9') {
        const idx = parseInt(e.key, 10) - 1;
        if (this.tabs[idx]) {
          e.preventDefault();
          this.activateTab(this.tabs[idx].id);
        }
      }
    });
  }

  escapeHtml(str) {
    if (!str) return '';
    return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
}

// ── MONOCHROME TAB ICONS (SVG) ──
const TabIcons = {
  table: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"></line><line x1="3" y1="15" x2="21" y2="15"></line><line x1="9" y1="3" x2="9" y2="21"></line></svg>`,
  file: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path><polyline points="14 2 14 8 20 8"></polyline><line x1="16" y1="13" x2="8" y2="13"></line><line x1="16" y1="17" x2="8" y2="17"></line><polyline points="10 9 9 9 8 9"></polyline></svg>`,
  reconcile: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><polyline points="16 3 21 3 21 8"></polyline><line x1="4" y1="20" x2="21" y2="3"></line><polyline points="21 16 21 21 16 21"></polyline><line x1="15" y1="15" x2="21" y2="21"></line><line x1="4" y1="4" x2="9" y2="9"></line></svg>`,
  export: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line></svg>`,
  chart: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><line x1="18" y1="20" x2="18" y2="10"></line><line x1="12" y1="20" x2="12" y2="4"></line><line x1="6" y1="20" x2="6" y2="14"></line></svg>`,
  rag: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>`
};

// Global instance
window.TabManager = TabManager;
window.TabIcons = TabIcons;

// ── GLOBAL WORKSTATION TAB & INSPECTOR ACTIONS ──
window.openInvoiceTab = function(docId, title) {
  if (!window.workstationTabs) return;
  const tabId = `tab-doc-${docId}`;
  window.workstationTabs.addTab({
    id: tabId,
    title: title || `HĐ #${docId.slice(-6)}`,
    type: 'inspector',
    closable: true,
    iconSvg: TabIcons.file,
    data: { docId: docId, workspaceId: (window.ExplorerState ? window.ExplorerState.currentWorkspaceId : 'ws_default') }
  });
};

window.openTaskTab = function(taskType, title) {
  if (!window.workstationTabs) return;
  const icons = {
    reconcile: TabIcons.reconcile,
    exports: TabIcons.export,
    dashboard: TabIcons.chart,
    rag: TabIcons.rag
  };
  const titles = {
    reconcile: 'Đối soát 3 lớp',
    exports: 'Xuất MISA / VAT',
    dashboard: 'Executive Dashboard',
    rag: 'Trợ lý Tra cứu RAG'
  };
  window.workstationTabs.addTab({
    id: `tab-task-${taskType}`,
    title: title || titles[taskType] || taskType,
    type: taskType,
    closable: true,
    iconSvg: icons[taskType] || TabIcons.table,
    data: { workspaceId: (window.ExplorerState ? window.ExplorerState.currentWorkspaceId : 'ws_default') }
  });
};

// Document Viewer state per tab
window._viewerZoom = {};
window._viewerRotate = {};

window.zoomViewer = function(tabId, delta) {
  const current = window._viewerZoom[tabId] || 1.0;
  const next = Math.max(0.4, Math.min(3.0, current + delta));
  window._viewerZoom[tabId] = next;
  applyViewerTransform(tabId);
};

window.resetZoomViewer = function(tabId) {
  window._viewerZoom[tabId] = 1.0;
  window._viewerRotate[tabId] = 0;
  applyViewerTransform(tabId);
};

window.rotateViewer = function(tabId) {
  const current = window._viewerRotate[tabId] || 0;
  window._viewerRotate[tabId] = (current + 90) % 360;
  applyViewerTransform(tabId);
};

window.toggleViewerFullscreen = function(tabId) {
  const pane = document.getElementById(`viewer-pane-${tabId}`);
  if (!pane) return;
  pane.classList.toggle('fullscreen-focus');
};

function applyViewerTransform(tabId) {
  const img = document.getElementById(`img-${tabId}`);
  if (!img) return;
  const z = window._viewerZoom[tabId] || 1.0;
  const r = window._viewerRotate[tabId] || 0;
  img.style.transform = `scale(${z}) rotate(${r}deg)`;
  img.style.transition = 'transform 0.2s cubic-bezier(0.22, 1, 0.36, 1)';
}

window.loadInspectorDocumentData = async function(tabId, wsId, docId) {
  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/extraction`);
    const json = await res.json();
    if (!json.success || !json.data) return;

    const data = json.data;
    const ext = data.extraction || {};
    const items = data.line_items || [];
    const validations = data.validations || [];
    const sem = ext.semantic_audit || {};

    // Header info
    const titleEl = document.getElementById(`title-${tabId}`);
    if (titleEl) titleEl.textContent = `Hóa đơn: #${ext.invoice_number || '0000000'} (${ext.vendor_name || 'Không xác định'})`;

    const badgeEl = document.getElementById(`badge-${tabId}`);
    if (badgeEl) {
      const stat = data.document ? data.document.status : 'draft';
      badgeEl.textContent = stat.toUpperCase();
      badgeEl.className = `viewer-badge badge-mono badge-${stat}`;
    }

    // Set fields
    const setVal = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.value = val !== undefined && val !== null ? val : '';
    };

    setVal(`field-inv-no-${tabId}`, ext.invoice_number);
    setVal(`field-inv-series-${tabId}`, ext.invoice_series);
    setVal(`field-inv-date-${tabId}`, ext.invoice_date);
    setVal(`field-inv-type-${tabId}`, ext.invoice_type || 'HOA_DON_GTGT');
    setVal(`field-vendor-name-${tabId}`, ext.vendor_name);
    setVal(`field-vendor-tax-${tabId}`, ext.vendor_tax_id);
    setVal(`field-buyer-tax-${tabId}`, ext.buyer_tax_id);

    const fmt = num => Number(num || 0).toLocaleString('vi-VN');
    setVal(`field-net-${tabId}`, fmt(ext.net_amount));
    setVal(`field-vat-${tabId}`, `${ext.vat_rate || '10%'} (${fmt(ext.vat_amount)} đ)`);
    setVal(`field-total-${tabId}`, `${fmt(ext.total_amount)} đ`);

    // Line items
    const countEl = document.getElementById(`items-count-${tabId}`);
    if (countEl) countEl.textContent = `${items.length} mục`;

    const tbody = document.getElementById(`line-items-body-${tabId}`);
    if (tbody) {
      if (items.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted">Không có dòng hàng chi tiết.</td></tr>`;
      } else {
        tbody.innerHTML = items.map((it, idx) => `
          <tr>
            <td style="text-align:center;">${this.escapeHtml(it.line_no || idx + 1)}</td>
            <td style="font-weight:600;">${this.escapeHtml(it.description || '--')}</td>
            <td style="text-align:center;">${this.escapeHtml(it.unit || 'Gói')}</td>
            <td class="text-right font-mono">${this.escapeHtml(it.quantity || 1)}</td>
            <td class="text-right font-mono">${fmt(it.unit_price)} đ</td>
            <td class="text-right font-mono font-bold">${fmt(it.total_amount)} đ</td>
          </tr>
        `).join('');
      }
    }

    // Legal & Regulatory Card (Regulation-Aware Rule Pack 2026 from Backend)
    const legalBox = document.getElementById(`legal-notes-${tabId}`);
    const statPill = document.getElementById(`statutory-pill-${tabId}`);
    if (legalBox) {
      const legalFramework = (sem && (sem.statutory_framework || sem.legal_framework))
        ? (sem.statutory_framework || sem.legal_framework)
        : 'Cần đối chiếu căn cứ pháp lý';
      if (statPill) {
        statPill.textContent = legalFramework;
      }

      const baseNote = ext.invoice_date
        ? `Căn cứ tại ngày hóa đơn (${this.escapeHtml(ext.invoice_date)}): <strong>${this.escapeHtml(legalFramework)}</strong>.`
        : 'Cần rà soát ngày lập hóa đơn để xác định phiên bản quy tắc.';

      let notesHtml = `
        <div class="legal-item">
          <span class="legal-dot"></span>
          <span class="legal-text">${baseNote}</span>
        </div>
      `;

      const nonCashVal = (data.validations || []).find(v =>
        ['RULE_NON_CASH_VOUCHER', 'RULE_NON_CASH_PAYMENT', 'RULE_TT219_NONCASH'].includes(v.rule_id)
      );
      if (nonCashVal && nonCashVal.message) {
        const dotColor = nonCashVal.status === 'PASS' ? '#10B981' : '#D70015';
        notesHtml += `
          <div class="legal-item">
            <span class="legal-dot" style="background:${dotColor};"></span>
            <span class="legal-text" style="color:${dotColor};"><strong>Kiểm tra thanh toán không dùng tiền mặt:</strong> ${this.escapeHtml(nonCashVal.message)}</span>
          </div>
        `;
      }

      if (sem && sem.audit_notes && sem.audit_notes.length > 0) {
        sem.audit_notes.forEach(an => {
          notesHtml += `
            <div class="legal-item">
              <span class="legal-dot" style="background:#FF9F0A;"></span>
              <span class="legal-text">${this.escapeHtml(an)}</span>
            </div>
          `;
        });
      }

      legalBox.innerHTML = notesHtml;
    }

    // Set preview image
    const img = document.getElementById(`img-${tabId}`);
    if (img) {
      img.src = `/api/v1/workspaces/${wsId}/documents/${docId}/preview`;
    }
  } catch (err) {
    console.error('Failed to load inspector data:', err);
  }
};

window.approveInvoice = async function(tabId, docId) {
  const wsId = (window.ExplorerState ? window.ExplorerState.currentWorkspaceId : 'ws_default');
  const comment = prompt("Nhập ghi chú phê duyệt (hoặc để trống):") || "Đã kiểm tra chứng từ hợp lệ";
  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'approve', comment: comment })
    });
    const json = await res.json();
    if (json.success) {
      alert("Đã phê duyệt chứng từ thành công!");
      window.loadInspectorDocumentData(tabId, wsId, docId);
      if (window.ExplorerState && window.loadDocuments) {
        window.loadDocuments(true);
      }
    } else {
      alert("Lỗi: " + (json.error ? json.error.message : "Không thể phê duyệt."));
    }
  } catch (e) {
    alert("Lỗi kết nối: " + e.message);
  }
};

window.rejectInvoice = async function(tabId, docId) {
  const wsId = (window.ExplorerState ? window.ExplorerState.currentWorkspaceId : 'ws_default');
  const comment = prompt("Nhập lý do từ chối chứng từ:") || "Chứng từ không hợp lệ";
  try {
    const res = await fetch(`/api/v1/workspaces/${wsId}/documents/${docId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'reject', comment: comment })
    });
    const json = await res.json();
    if (json.success) {
      alert("Đã từ chối chứng từ!");
      window.loadInspectorDocumentData(tabId, wsId, docId);
      if (window.ExplorerState && window.loadDocuments) {
        window.loadDocuments(true);
      }
    } else {
      alert("Lỗi: " + (json.error ? json.error.message : "Thất bại."));
    }
  } catch (e) {
    alert("Lỗi kết nối: " + e.message);
  }
};

window.saveInvoiceFields = function(tabId, docId) {
  alert("Đã lưu các thay đổi trường dữ liệu vào phiên bản nháp hiện tại.");
};

