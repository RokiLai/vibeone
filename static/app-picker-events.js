    // =========================================================================
    // Event Bindings: Mode, Model, Directory Picker, Diff, Logout
    // =========================================================================
    const MODE_PRIVILEGE_RANK = {
      'read-only': 10, readonly: 10,
      plan: 20,
      ask: 30, 'on-request': 30, on_request: 30, default: 30,
      acceptedits: 40, 'accept-edits': 40, 'auto-edit': 40,
      auto: 50, agent: 50,
      dontask: 60, 'dont-ask': 60,
      bypasspermissions: 70, 'bypass-permissions': 70, 'full-access': 70, full_access: 70, yolo: 70,
    };

    function sortModesByPrivilege(modes) {
      return (modes || [])
        .map((m, i) => ({ m, i, rank: MODE_PRIVILEGE_RANK[String(m?.id ?? m?.value ?? '').toLowerCase()] ?? 45 }))
        .sort((a, b) => a.rank - b.rank || a.i - b.i)
        .map((x) => x.m);
    }

    const MODE_LABELS = {
      'read-only': { zh: '只读', en: 'Read-only', zhDesc: '仅可读取文件，禁止修改与写入操作', enDesc: 'Read files only; no edits or writes' },
      readonly: { zh: '只读', en: 'Read-only', zhDesc: '仅可读取文件，禁止修改与写入操作', enDesc: 'Read files only; no edits or writes' },
      plan: { zh: '规划模式', en: 'Plan', zhDesc: '仅分析与制定方案，不直接改代码', enDesc: 'Analyze and plan only; no direct edits' },
      default: { zh: '默认', en: 'Default', zhDesc: '修改文件与执行命令前需你确认', enDesc: 'Ask before editing files or running commands' },
      ask: { zh: '按需审批', en: 'Ask', zhDesc: '执行编辑或命令前按需向你确认', enDesc: 'Ask for approval before edits or commands' },
      'on-request': { zh: '按需审批', en: 'On request', zhDesc: '工作区内可写，关键操作前按需确认', enDesc: 'Workspace writes; ask approval as needed' },
      on_request: { zh: '按需审批', en: 'On request', zhDesc: '工作区内可写，关键操作前按需确认', enDesc: 'Workspace writes; ask approval as needed' },
      acceptedits: { zh: '自动编辑', en: 'Accept edits', zhDesc: '自动应用文件修改，执行命令仍需确认', enDesc: 'Auto-apply file edits; ask before commands' },
      'accept-edits': { zh: '自动编辑', en: 'Accept edits', zhDesc: '自动应用文件修改，执行命令仍需确认', enDesc: 'Auto-apply file edits; ask before commands' },
      'auto-edit': { zh: '自动编辑', en: 'Accept edits', zhDesc: '自动应用文件修改，执行命令仍需确认', enDesc: 'Auto-apply file edits; ask before commands' },
      auto: { zh: '自动执行', en: 'Auto', zhDesc: '工作区内自动编辑与执行，高风险操作再确认', enDesc: 'Auto-run in workspace; confirm risky actions' },
      agent: { zh: '智能代理', en: 'Agent', zhDesc: '自主规划并调用工具完成任务', enDesc: 'Autonomously plan and run tools' },
      dontask: { zh: '免询问', en: 'Don\'t ask', zhDesc: '跳过常规确认，按预设规则自动执行', enDesc: 'Skip routine prompts using preset rules' },
      'dont-ask': { zh: '免询问', en: 'Don\'t ask', zhDesc: '跳过常规确认，按预设规则自动执行', enDesc: 'Skip routine prompts using preset rules' },
      bypasspermissions: { zh: '完全权限', en: 'Full access', zhDesc: '跳过所有确认与沙箱限制，拥有完全权限', enDesc: 'Skip all prompts & sandbox; full access' },
      'bypass-permissions': { zh: '完全权限', en: 'Full access', zhDesc: '跳过所有确认与沙箱限制，拥有完全权限', enDesc: 'Skip all prompts & sandbox; full access' },
      'full-access': { zh: '完全权限', en: 'Full access', zhDesc: '跳过所有确认与沙箱限制，拥有完全权限', enDesc: 'Skip all prompts & sandbox; full access' },
      full_access: { zh: '完全权限', en: 'Full access', zhDesc: '跳过所有确认与沙箱限制，拥有完全权限', enDesc: 'Skip all prompts & sandbox; full access' },
      yolo: { zh: '完全权限', en: 'Full access', zhDesc: '跳过所有确认与沙箱限制，拥有完全权限', enDesc: 'Skip all prompts & sandbox; full access' },
    };

    function formatModeLabel(text, val) {
      const isEn = typeof window.getVibeOneLang === 'function' && window.getVibeOneLang() === 'en';
      const key = String(val || '').toLowerCase();
      const hit = MODE_LABELS[key];
      if (hit) return isEn ? hit.en : hit.zh;
      const raw = String(text || val || '').trim();
      const m = raw.match(/^([^(]+?)\s*\(([^()]+)\)\s*$/);
      if (m) return (isEn ? m[1] : m[2]).trim();
      return raw || (isEn ? 'Auto' : '自动执行');
    }

    function formatModeDesc(opt) {
      const isEn = typeof window.getVibeOneLang === 'function' && window.getVibeOneLang() === 'en';
      const key = String(opt?.value || '').toLowerCase();
      const hit = MODE_LABELS[key];
      if (hit) return isEn ? hit.enDesc : hit.zhDesc;
      return String(opt?.dataset?.desc || '').trim();
    }

    function closeComposerModeMenu() {
      if (!els.modeMenu || !els.btnMode) return;
      els.modeMenu.classList.add('hidden');
      els.btnMode.setAttribute('aria-expanded', 'false');
    }

    function syncComposerModeMenu() {
      if (!els.modeSelect || !els.btnMode) return;
      const opts = Array.from(els.modeSelect.options || []);
      const curVal = els.modeSelect.value || '';
      const activeOpt = opts.find((o) => o.value === curVal) || opts[0];
      const isFull = curVal === 'full-access' || curVal === 'bypassPermissions';
      const labelText = formatModeLabel(activeOpt?.textContent, curVal);
      if (els.btnModeLabel) els.btnModeLabel.textContent = labelText;
      els.btnMode.classList.toggle('is-full', isFull);
      els.btnMode.title = activeOpt ? `执行模式：${labelText}` : '执行模式';
      if (!els.modeMenuList) return;
      els.modeMenuList.innerHTML = '';
      opts.forEach((opt) => {
        const active = opt.value === curVal;
        const optFull = opt.value === 'full-access' || opt.value === 'bypassPermissions';
        const optLabel = formatModeLabel(opt.textContent, opt.value);
        const optDesc = formatModeDesc(opt);
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.setAttribute('role', 'menuitemradio');
        btn.setAttribute('aria-checked', String(active));
        btn.className = `composer-mode-opt${active ? ' is-active' : ''}${optFull ? ' is-full' : ''}`;
        btn.innerHTML =
          `<div class="min-w-0 flex-1">` +
          `<div class="composer-mode-opt-title truncate" data-i18n-skip="1">${escapeHtml(optLabel)}</div>` +
          (optDesc ? `<div class="composer-mode-opt-desc" data-i18n-skip="1">${escapeHtml(optDesc)}</div>` : '') +
          `</div>` +
          (active ? '<svg class="w-3.5 h-3.5 shrink-0 mt-0.5" fill="none" stroke="currentColor" stroke-width="2.4" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l6 6 9-13.5"/></svg>' : '');
        btn.addEventListener('click', () => {
          closeComposerModeMenu();
          if (els.modeSelect.value !== opt.value) {
            els.modeSelect.value = opt.value;
            els.modeSelect.dispatchEvent(new Event('change', { bubbles: true }));
          }
        });
        els.modeMenuList.appendChild(btn);
      });
    }

    if (els.btnMode && els.modeMenu) {
      els.btnMode.addEventListener('click', (e) => {
        e.stopPropagation();
        const willOpen = els.modeMenu.classList.contains('hidden');
        if (willOpen) syncComposerModeMenu();
        els.modeMenu.classList.toggle('hidden', !willOpen);
        els.btnMode.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      });
      document.addEventListener('click', (e) => {
        if (els.modeMenu.classList.contains('hidden')) return;
        if (!els.modeMenu.contains(e.target) && !els.btnMode.contains(e.target)) closeComposerModeMenu();
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !els.modeMenu.classList.contains('hidden')) closeComposerModeMenu();
      });
    }

    els.modeSelect.addEventListener('change', (e) => {
      if (typeof syncModeSelectStyle === 'function') syncModeSelectStyle();
      sendWs({ type: 'set_mode', mode_id: e.target.value });
    });

    els.btnModel.addEventListener('click', openModelModal);
    window.addEventListener('vibeone:langchange', () => {
      if (typeof syncComposerModelDisplay === 'function') syncComposerModelDisplay();
      syncComposerModeMenu();
    });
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
    try { sessionStorage.removeItem('vibeone_reopen_sidebar'); } catch (_) {}
    const btnBrandReload = $('btn-brand-reload');
    if (btnBrandReload) {
      btnBrandReload.addEventListener('click', async () => {
        btnBrandReload.disabled = true;
        btnBrandReload.classList.add('opacity-60');
        try {
          if (typeof syncStateBeforeForceReload === 'function') syncStateBeforeForceReload();
        } catch (_) {}
        const refreshAssets = async () => {
          try {
            if (typeof window !== 'undefined' && 'caches' in window && (typeof navigator === 'undefined' || navigator.onLine !== false)) {
              const keys = await caches.keys();
              await Promise.all(
                (keys || []).map((k) => Promise.resolve(caches.open(k)).then((c) => c.delete('/')).catch(() => {}))
              );
            }
          } catch (_) {}
          try {
            if (typeof navigator !== 'undefined' && 'serviceWorker' in navigator) {
              const reg = await navigator.serviceWorker.getRegistration();
              if (reg && typeof reg.update === 'function') {
                await Promise.race([
                  Promise.resolve(reg.update()).catch(() => {}),
                  new Promise((r) => setTimeout(r, 500)),
                ]);
              }
            }
          } catch (_) {}
        };
        try {
          await Promise.race([refreshAssets(), new Promise((r) => setTimeout(r, 800))]);
        } catch (_) {}
        window.location.reload();
      });
    }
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

