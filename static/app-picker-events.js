    // =========================================================================
    // Event Bindings: Mode, Model, Directory Picker, Diff, Logout
    // =========================================================================
    els.modeSelect.addEventListener('change', (e) => {
      if (typeof syncModeSelectStyle === 'function') syncModeSelectStyle();
      sendWs({ type: 'set_mode', mode_id: e.target.value });
    });

    els.btnModel.addEventListener('click', openModelModal);
    els.btnModelBack.addEventListener('click', () => {
      state.selectedModelGroupKey = null;
      renderModelList();
      els.modelList.scrollTop = 0;
    });
    $('btn-model-close').addEventListener('click', closeModelModal);
    els.modelModal.addEventListener('click', (e) => {
      if (e.target === els.modelModal) closeModelModal();
    });
    els.modelSearch.addEventListener('input', renderModelList);

    const btnSidebarNewGeneral = $('btn-sidebar-new-general');
    if (btnSidebarNewGeneral) {
      btnSidebarNewGeneral.addEventListener('click', () => requestNewGeneralSession());
    }
    $('btn-sidebar-new').addEventListener('click', () => openDirModal(state.currentWorkdir));
    $('btn-header-new').addEventListener('click', () => {
      if (isGeneralWorkdir(state.currentWorkdir)) {
        requestNewGeneralSession();
      } else if (state.currentWorkdir) {
        requestNewSession(state.currentWorkdir);
      } else {
        requestNewGeneralSession();
      }
    });
    const btnHeaderMore = $('btn-header-more');
    const headerActionsMenu = $('header-actions-menu');
    if (btnHeaderMore && headerActionsMenu) {
      const closeHeaderMoreMenu = () => {
        headerActionsMenu.classList.remove('is-open');
        btnHeaderMore.setAttribute('aria-expanded', 'false');
      };
      btnHeaderMore.addEventListener('click', (e) => {
        e.stopPropagation();
        const open = headerActionsMenu.classList.toggle('is-open');
        btnHeaderMore.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      headerActionsMenu.addEventListener('click', (e) => {
        if (e.target.closest('button')) closeHeaderMoreMenu();
      });
      document.addEventListener('click', (e) => {
        if (!headerActionsMenu.classList.contains('is-open')) return;
        if (!headerActionsMenu.contains(e.target) && !btnHeaderMore.contains(e.target)) {
          closeHeaderMoreMenu();
        }
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && headerActionsMenu.classList.contains('is-open')) {
          closeHeaderMoreMenu();
        }
      });
    }
    const btnBrandReload = $('btn-brand-reload');
    if (btnBrandReload) {
      btnBrandReload.addEventListener('click', async () => {
        btnBrandReload.disabled = true;
        btnBrandReload.classList.add('opacity-60');
        try {
          if (els.sidebar && !els.sidebar.classList.contains('-translate-x-full')) {
            sessionStorage.setItem('vibeone_reopen_sidebar', '1');
          }
          if ('caches' in window && navigator.onLine !== false) {
            const keys = await caches.keys();
            await Promise.all(
              keys.map((k) => caches.open(k).then((c) => c.delete('/')).catch(() => {}))
            );
          }
          if ('serviceWorker' in navigator) {
            const reg = await navigator.serviceWorker.getRegistration();
            if (reg) await Promise.race([reg.update(), new Promise((r) => setTimeout(r, 500))]);
          }
        } catch (_) {}
        window.location.reload();
      });
    }
    try {
      if (sessionStorage.getItem('vibeone_reopen_sidebar') === '1') {
        sessionStorage.removeItem('vibeone_reopen_sidebar');
        if (els.sidebar && els.sidebarBackdrop) {
          els.sidebar.style.transition = 'none';
          els.sidebar.classList.remove('-translate-x-full');
          els.sidebarBackdrop.classList.remove('hidden');
          requestAnimationFrame(() => {
            els.sidebar.style.transition = '';
          });
        }
      }
    } catch (_) {}
    $('btn-dir-close').addEventListener('click', closeDirModal);
    els.dirModal.addEventListener('click', (e) => {
      if (e.target === els.dirModal) closeDirModal();
    });
    els.dirPathForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const target = els.dirPathInput.value.trim();
      if (target) loadDirectory(target);
    });
    els.btnDirUp.addEventListener('click', () => {
      if (state.browseParent) loadDirectory(state.browseParent);
    });
    els.btnDirHidden.addEventListener('click', () => {
      state.browseShowHidden = !state.browseShowHidden;
      els.btnDirHidden.className = `px-2 py-1 rounded-lg border text-[11px] ${
        state.browseShowHidden
          ? 'border-blue-500/50 bg-blue-500/15 text-blue-300'
          : 'border-border bg-bg hover:bg-card text-slate-400'
      }`;
      loadDirectory(state.browsePath || state.currentWorkdir);
    });
    els.btnDirMkdir.addEventListener('click', async () => {
      const parentPath = state.browsePath || state.currentWorkdir;
      if (!parentPath) return;
      const name = prompt(`在 ${parentPath} 下新建文件夹名称：`);
      if (!name || !name.trim()) return;
      try {
        const res = await apiFetch('/api/fs/mkdir', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({ parent_path: parentPath, name: name.trim() }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          showToast(data.detail || '创建目录失败', true);
          return;
        }
        showToast(`已创建目录: ${data.name}`);
        loadDirectory(data.path);
      } catch (_) {
        showToast('创建目录失败', true);
      }
    });
    els.btnDirCreateSession.addEventListener('click', () => {
      createSessionInDir(state.browsePath || state.currentWorkdir);
    });
    const btnDirCreateGeneral = $('btn-dir-create-general');
    if (btnDirCreateGeneral) {
      btnDirCreateGeneral.addEventListener('click', () => requestNewGeneralSession());
    }

