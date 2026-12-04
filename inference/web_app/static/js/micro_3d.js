/* VNExtract Micro-3D Engine — Zero-dependency 60fps CSS Perspective */
(function () {
  if (typeof window === 'undefined') return;
  const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reducedMotion) return;

  function bindMicro3D(el) {
    if (el.dataset.micro3dBound) return;
    el.dataset.micro3dBound = '1';
    let rafId = null;

    el.addEventListener('pointermove', (e) => {
      if (e.pointerType === 'touch') return;
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const x = (e.clientX - rect.left) / rect.width;
      const y = (e.clientY - rect.top) / rect.height;
      const maxTilt = parseFloat(el.dataset.micro3dTilt || '3.5');
      const rx = ((0.5 - y) * 2 * maxTilt).toFixed(2);
      const ry = ((x - 0.5) * 2 * maxTilt).toFixed(2);

      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        el.style.setProperty('--mx', `${(x * 100).toFixed(1)}%`);
        el.style.setProperty('--my', `${(y * 100).toFixed(1)}%`);
        el.style.transform = `perspective(900px) rotateX(${rx}deg) rotateY(${ry}deg) translateZ(2px)`;
      });
    });

    el.addEventListener('pointerleave', () => {
      if (rafId) cancelAnimationFrame(rafId);
      el.style.transform = '';
      el.style.removeProperty('--mx');
      el.style.removeProperty('--my');
    });
  }

  function initMicro3D() {
    document.querySelectorAll('[data-micro-3d]').forEach(bindMicro3D);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initMicro3D);
  } else {
    initMicro3D();
  }
  window.initMicro3D = initMicro3D;
})();
