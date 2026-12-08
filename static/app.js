    // Keep #app pinned to the WebView bottom when idle, and track visualViewport when soft keyboard opens
    const appEl = $('app');
    function syncAppViewportHeight() {
      const vv = window.visualViewport;
      const keyboardOpen = Boolean(vv && vv.height < window.innerHeight - 100);
      document.documentElement.classList.toggle('keyboard-open', keyboardOpen);
      if (keyboardOpen) {
        const kh = `${Math.round(vv.height)}px`;
        document.documentElement.style.setProperty('--app-height', kh);
        appEl.style.bottom = 'auto';
        if (vv.offsetTop) window.scrollTo(0, 0);
      } else {
        document.documentElement.style.removeProperty('--app-height');
        appEl.style.bottom = '0';
      }
    }
    syncAppViewportHeight();
    document.querySelectorAll('link[data-async-css="1"][media="print"]').forEach((l) => { l.media = 'all'; });
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', syncAppViewportHeight);
      window.visualViewport.addEventListener('scroll', syncAppViewportHeight);
    }
    window.addEventListener('resize', syncAppViewportHeight);
    window.addEventListener('orientationchange', () => setTimeout(syncAppViewportHeight, 120));

    // Boot (restore backup credentials & auto-pair if ?relay_code=... is present in URL)
    (async () => {
      try {
        if (typeof VibeRelay !== 'undefined' && typeof VibeRelay.restoreFromBackup === 'function') {
          await VibeRelay.restoreFromBackup();
        }
        if (typeof VibeRelayUi !== 'undefined' && typeof VibeRelayUi.renderModeBadge === 'function') {
          VibeRelayUi.renderModeBadge();
        }
        if (typeof VibeRelayUi !== 'undefined' && typeof VibeRelayUi.maybeAutoPairFromUrl === 'function') {
          await VibeRelayUi.maybeAutoPairFromUrl();
        }
      } catch (_) {}
      if (typeof VibeRelayAuth !== 'undefined' && typeof VibeRelayAuth.initBindFromUrlIfPresent === 'function' && VibeRelayAuth.initBindFromUrlIfPresent()) {
        return;
      }
      if (typeof VibeDirectPasskeyQr !== 'undefined' && typeof VibeDirectPasskeyQr.initBindFromUrlIfPresent === 'function' && VibeDirectPasskeyQr.initBindFromUrlIfPresent()) {
        return;
      }
      await checkAuthAndBoot();
      const bootParams = typeof location !== 'undefined' ? new URLSearchParams(location.search || '') : null;
      if (!state.booted && bootParams && bootParams.get('relay_approve')) {
        if (typeof showOfflineOverlay === 'function') {
          showOfflineOverlay('正在授权新设备登录，请先点击「Passkey 一键连接」验证身份，验证后将自动授权。', { rejected: true });
        }
      } else if (!state.booted && bootParams && bootParams.get('direct_login')) {
        if (typeof showAuthOverlay === 'function') {
          showAuthOverlay('正在授权新设备登录，请先解锁当前设备，解锁后将自动弹出授权确认。');
        }
      }
    })();
