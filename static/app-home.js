    // =========================================================================
    // Home View Event Bindings & Initial View Boot
    // =========================================================================
    (function initHomeViewUi() {
      if (typeof document === 'undefined') return;

      const btnHomeNewGeneral = els.btnHomeNewGeneral || $('btn-home-new-general');
      if (btnHomeNewGeneral) {
        btnHomeNewGeneral.addEventListener('click', () => {
          if (typeof requestNewGeneralSession === 'function') requestNewGeneralSession();
        });
      }

      const btnHomePickDir = els.btnHomePickDir || $('btn-home-pick-dir');
      if (btnHomePickDir) {
        btnHomePickDir.addEventListener('click', () => {
          if (typeof openDirModal === 'function') openDirModal('');
        });
      }

      const btnHomeOpenSidebar = els.btnHomeOpenSidebar || $('btn-home-open-sidebar');
      if (btnHomeOpenSidebar) {
        btnHomeOpenSidebar.addEventListener('click', () => {
          if (typeof openSidebar === 'function') openSidebar();
        });
      }

      const btnSidebarHome = els.btnSidebarHome || $('btn-sidebar-home');
      if (btnSidebarHome) {
        btnSidebarHome.addEventListener('click', () => {
          if (typeof closeSidebar === 'function') closeSidebar();
          if (typeof goHome === 'function') goHome();
        });
      }

      const btnBrandHome = $('btn-brand-reload');
      if (btnBrandHome) {
        btnBrandHome.addEventListener('click', () => {
          if (typeof closeSidebar === 'function') closeSidebar();
          if (typeof goHome === 'function') goHome();
        });
      }

      const qs = typeof location !== 'undefined' ? new URLSearchParams(location.search) : null;
      const qsSession = qs ? String(qs.get('session') || '').trim() : '';
      const saved = typeof readTabViewState === 'function' ? readTabViewState() : { mode: 'home', session_id: '' };
      const initialSession = Boolean(qsSession || (saved.mode === 'session' && saved.session_id));
      state.viewMode = initialSession ? 'session' : 'home';
      if (typeof applyHomeViewChrome === 'function') {
        applyHomeViewChrome(!initialSession);
      }
    })();
