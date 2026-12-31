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

    (async () => {
      if (document.body.dataset.vibeoneRelay === '1') {
        VibeRelay.purgeLegacyCredentials?.();
        if (await window.VibeAccountWorkspace.restore()) return;
      } else {
        for (const name of ['sessionStorage', 'localStorage']) {
          try {
            const store = window[name];
            if (JSON.parse(store.getItem(VIEW_STORAGE_KEY))?.profile === 'muse') store.removeItem(VIEW_STORAGE_KEY);
          } catch (_) {}
        }
      }
      VibeRelayUi.renderModeBadge();
      await checkAuthAndBoot();
    })();
