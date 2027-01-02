/**
 * splitter.js — Draggable Resizable Splitters, Collapsible Rails & Section Toggles
 * Clean, lightweight, 60fps tracking, zero external dependencies.
 */

(function () {
  'use strict';

  // ── 1. DRAGGABLE SPLITTER CONTROLLER ──
  function initSplitter(splitterId, leftPaneId, rightPaneId) {
    const splitter = document.getElementById(splitterId);
    const leftPane = document.getElementById(leftPaneId);
    const rightPane = document.getElementById(rightPaneId);

    if (!splitter || !leftPane || !rightPane) return;

    let isDragging = false;
    let startX = 0;
    let startLeftWidth = 0;
    let containerWidth = 0;

    // Load saved split ratio from localStorage
    const savedRatio = localStorage.getItem('splitter_ratio_horizontal');
    if (savedRatio) {
      const ratio = parseFloat(savedRatio);
      if (ratio >= 0.2 && ratio <= 0.8) {
        leftPane.style.flex = `${ratio} 1 0px`;
        rightPane.style.flex = `${1 - ratio} 1 0px`;
      }
    } else {
      // Default 50/50
      leftPane.style.flex = '1 1 0px';
      rightPane.style.flex = '1 1 0px';
    }

    splitter.addEventListener('mousedown', (e) => {
      isDragging = true;
      startX = e.clientX;
      startLeftWidth = leftPane.getBoundingClientRect().width;
      const parent = splitter.parentElement;
      containerWidth = parent ? parent.getBoundingClientRect().width : window.innerWidth;

      splitter.classList.add('dragging');
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';
      e.preventDefault();
    });

    window.addEventListener('mousemove', (e) => {
      if (!isDragging) return;

      const deltaX = e.clientX - startX;
      let newLeftWidth = startLeftWidth + deltaX;
      let leftPercent = (newLeftWidth / containerWidth) * 100;

      // Clamp between 20% and 80%
      if (leftPercent < 20) leftPercent = 20;
      if (leftPercent > 80) leftPercent = 80;

      const rightPercent = 100 - leftPercent;
      leftPane.style.flex = `${leftPercent} 1 0px`;
      rightPane.style.flex = `${rightPercent} 1 0px`;

      // Save ratio
      localStorage.setItem('splitter_ratio_horizontal', (leftPercent / 100).toFixed(3));
    });

    window.addEventListener('mouseup', () => {
      if (isDragging) {
        isDragging = false;
        splitter.classList.remove('dragging');
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
      }
    });

    // Double-click splitter to snap 50/50
    splitter.addEventListener('dblclick', () => {
      leftPane.style.flex = '1 1 0px';
      rightPane.style.flex = '1 1 0px';
      localStorage.setItem('splitter_ratio_horizontal', '0.5');
    });
  }

  // ── 2. COLLAPSIBLE SIDEBAR CONTROLLER ──
  function toggleSidebar(forceState) {
    const sidebar = document.getElementById('workstation-sidebar');
    const toggleBtn = document.getElementById('btn-toggle-sidebar');
    if (!sidebar) return;

    let isCollapsed;
    if (typeof forceState === 'boolean') {
      isCollapsed = forceState;
    } else {
      isCollapsed = !sidebar.classList.contains('collapsed');
    }

    if (isCollapsed) {
      sidebar.classList.add('collapsed');
      if (toggleBtn) toggleBtn.setAttribute('title', 'Mở rộng Sidebar (Ctrl+B)');
      localStorage.setItem('sidebar_collapsed', '1');
    } else {
      sidebar.classList.remove('collapsed');
      if (toggleBtn) toggleBtn.setAttribute('title', 'Thu gọn Sidebar (Ctrl+B)');
      localStorage.setItem('sidebar_collapsed', '0');
    }
  }

  // Restore sidebar state
  document.addEventListener('DOMContentLoaded', () => {
    if (localStorage.getItem('sidebar_collapsed') === '1') {
      toggleSidebar(true);
    }

    // base.html owns Ctrl+B when #app-sidebar is present.
    if (document.getElementById('workstation-sidebar') && !document.getElementById('app-sidebar')) {
      window.addEventListener('keydown', (e) => {
        if ((e.ctrlKey || e.metaKey) && (e.key === 'b' || e.key === 'B')) {
          e.preventDefault();
          toggleSidebar();
        }
      });
    }
  });

  // ── 3. COLLAPSIBLE SECTION CONTROLLER (ACCORDION) ──
  function toggleSection(sectionId) {
    const sec = document.getElementById(sectionId);
    if (!sec) return;
    sec.classList.toggle('collapsed');
  }

  // ── 4. FULLSCREEN MODAL CONTROLLER FOR LINE ITEMS ──
  function expandLineItemsModal(tabId, event) {
    if (event) event.stopPropagation();

    const lineItemsBody = document.getElementById(`line-items-body-${tabId}`);
    if (!lineItemsBody) return;

    let modal = document.getElementById('modal-line-items-expanded');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'modal-line-items-expanded';
      modal.className = 'workstation-modal-overlay';
      modal.innerHTML = `
        <div class="workstation-modal-box">
          <div class="modal-header">
            <div class="modal-title">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"></line><line x1="3" y1="15" x2="21" y2="15"></line></svg>
              <span>Chi tiết Toàn bộ Bảng kê Hàng hóa & Dịch vụ</span>
            </div>
            <button class="btn-modal-close" onclick="window.closeLineItemsModal()" title="Đóng (Esc)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
            </button>
          </div>
          <div class="modal-body">
            <div class="table-modal-box">
              <table class="line-items-table expanded">
                <thead>
                  <tr>
                    <th style="width:48px;">STT</th>
                    <th>Tên hàng hóa, dịch vụ</th>
                    <th style="width:80px;">ĐVT</th>
                    <th style="width:100px;" class="text-right">Số lượng</th>
                    <th style="width:140px;" class="text-right">Đơn giá</th>
                    <th style="width:160px;" class="text-right">Thành tiền</th>
                  </tr>
                </thead>
                <tbody id="modal-line-items-content"></tbody>
              </table>
            </div>
          </div>
          <div class="modal-footer">
            <span class="modal-note text-muted">Dữ liệu được chuẩn hóa số học theo định dạng tiền tệ Việt Nam (VNĐ).</span>
            <button class="btn-action btn-save" onclick="window.closeLineItemsModal()">Đóng cửa sổ</button>
          </div>
        </div>
      `;
      document.body.appendChild(modal);

      // Close on Esc
      window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') closeLineItemsModal();
      });
    }

    const modalBody = document.getElementById('modal-line-items-content');
    if (modalBody) {
      modalBody.innerHTML = lineItemsBody.innerHTML;
    }
    modal.style.display = 'flex';
  }

  function closeLineItemsModal() {
    const modal = document.getElementById('modal-line-items-expanded');
    if (modal) modal.style.display = 'none';
  }

  // Expose the legacy controller only on pages that own workstation-sidebar.
  window.initSplitter = initSplitter;
  if (document.getElementById('workstation-sidebar') && !document.getElementById('app-sidebar')) {
    window.toggleSidebar = toggleSidebar;
  }
  window.toggleSection = toggleSection;
  window.expandLineItemsModal = expandLineItemsModal;
  window.closeLineItemsModal = closeLineItemsModal;
})();
