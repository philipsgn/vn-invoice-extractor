/**
 * copilot_widget.js — Floating Messenger drawer for VNExtract Tax & Audit Copilot.
 * Strictly renders untrusted text via textContent (zero innerHTML interpolation).
 */
(function () {
  'use strict';

  function initCopilotWidget() {
    const fab = document.getElementById('copilot-fab');
    const drawer = document.getElementById('copilot-drawer');
    const closeBtn = document.getElementById('copilot-close-btn');
    const messagesEl = document.getElementById('copilot-messages');
    const form = document.getElementById('copilot-form');
    const input = document.getElementById('copilot-input');
    const sendBtn = document.getElementById('copilot-send-btn');
    const wsId = window.__COPILOT_WS_ID || '';

    if (!fab || !drawer || !messagesEl || !form || !input || !wsId) return;

    let activeMode = 'chat';
    let isBusy = false;

    function setOpen(open) {
      drawer.hidden = !open;
      fab.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) {
        window.setTimeout(() => input.focus(), 40);
      }
    }

    function setMode(mode) {
      activeMode = mode === 'audit' ? 'audit' : 'chat';
      drawer.querySelectorAll('.copilot-mode-btn').forEach((btn) => {
        const isOn = btn.getAttribute('data-copilot-mode') === activeMode;
        btn.classList.toggle('is-active', isOn);
        btn.setAttribute('aria-selected', isOn ? 'true' : 'false');
      });
    }

    function formatPlainProse(raw) {
      return String(raw || '')
        .replace(/^#{1,4}\s+/gm, '')
        .replace(/\*\*([^*]+)\*\*/g, '$1')
        .replace(/__([^_]+)__/g, '$1')
        .replace(/(^|\s)_([^_\n]+)_(\s|$)/g, '$1$2$3')
        .replace(/`([^`]+)`/g, '$1');
    }

    function appendMessage(role, text, citations, isError) {
      const empty = messagesEl.querySelector('.copilot-empty');
      if (empty) empty.remove();

      const wrap = document.createElement('div');
      wrap.className = 'copilot-msg copilot-msg-' + role + (isError ? ' is-error' : '');

      const body = document.createElement('div');
      body.className = 'copilot-msg-text';
      body.textContent = role === 'assistant' && !isError ? formatPlainProse(text) : String(text || '');
      wrap.appendChild(body);

      if (Array.isArray(citations) && citations.length > 0) {
        const seen = new Set();
        const labels = [];
        citations.forEach((c) => {
          const rawLabel = (c && (c.label || c.title || c.filename || c.document_id || c.doc_id || c.source_id)) || '';
          const clean = String(rawLabel).trim();
          if (clean && !seen.has(clean)) {
            seen.add(clean);
            labels.push(clean);
          }
        });
        if (labels.length > 0) {
          const cites = document.createElement('div');
          cites.className = 'copilot-citations';
          labels.slice(0, 4).forEach((lbl) => {
            const chip = document.createElement('span');
            chip.className = 'copilot-cite-chip';
            chip.textContent = lbl;
            cites.appendChild(chip);
          });
          wrap.appendChild(cites);
        }
      }

      messagesEl.appendChild(wrap);
      messagesEl.scrollTop = messagesEl.scrollHeight;
      return wrap;
    }

    async function submitPrompt(rawPrompt) {
      const prompt = String(rawPrompt || '').trim();
      if (!prompt || isBusy) return;

      isBusy = true;
      sendBtn.disabled = true;
      input.value = '';
      appendMessage('user', prompt, [], false);
      const pendingNode = appendMessage(
        'assistant',
        activeMode === 'audit' ? 'Đang chạy kiểm toán 5 bước...' : 'Đang tra cứu dữ liệu...',
        [],
        false
      );
      pendingNode.classList.add('is-pending');

      const endpoint = activeMode === 'audit'
        ? `/api/v1/workspaces/${encodeURIComponent(wsId)}/copilot/audit-investigate`
        : `/api/v1/workspaces/${encodeURIComponent(wsId)}/copilot/query`;

      try {
        const res = await fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ prompt, scope_type: 'workspace' }),
        });
        const json = await res.json().catch(() => ({}));
        pendingNode.remove();

        if (!res.ok || !json || !json.success || !json.data) {
          const errMsg = (json && json.error && json.error.message)
            || `Không thể xử lý yêu cầu (HTTP ${res.status}).`;
          appendMessage('assistant', errMsg, [], true);
          return;
        }
        const answer = json.data.answer || json.data.summary || 'Chưa có đủ dữ liệu để trả lời.';
        const citations = json.data.citations || [];
        appendMessage('assistant', answer, citations, false);
      } catch (_) {
        pendingNode.remove();
        appendMessage('assistant', 'Lỗi kết nối tới Trợ lý Thuế. Vui lòng thử lại.', [], true);
      } finally {
        isBusy = false;
        sendBtn.disabled = false;
        input.focus();
      }
    }

    fab.addEventListener('click', () => setOpen(drawer.hidden));
    if (closeBtn) closeBtn.addEventListener('click', () => setOpen(false));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !drawer.hidden) setOpen(false);
    });

    drawer.querySelectorAll('.copilot-mode-btn').forEach((btn) => {
      btn.addEventListener('click', () => setMode(btn.getAttribute('data-copilot-mode')));
    });
    drawer.querySelectorAll('.copilot-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        const mode = chip.getAttribute('data-copilot-chip-mode');
        if (mode) setMode(mode);
        submitPrompt(chip.getAttribute('data-copilot-prompt') || chip.textContent);
      });
    });

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      submitPrompt(input.value);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initCopilotWidget);
  } else {
    initCopilotWidget();
  }
})();
