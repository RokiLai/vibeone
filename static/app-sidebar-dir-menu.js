    function closeSidebarDirMenus(exceptWrap) {
      if (!els.sidebarSessions || typeof els.sidebarSessions.querySelectorAll !== 'function') return;
      els.sidebarSessions.querySelectorAll('.sb-dir-menu.is-open').forEach((menu) => {
        const wrap = menu.parentElement;
        if (exceptWrap && wrap === exceptWrap) return;
        menu.classList.remove('is-open', 'sb-dir-menu-up');
        const btn = wrap && typeof wrap.querySelector === 'function'
          ? wrap.querySelector('[data-sb-action="dir-menu-toggle"]')
          : null;
        if (btn && btn.setAttribute) btn.setAttribute('aria-expanded', 'false');
      });
    }

    function toggleSidebarDirMenu(btn) {
      if (!btn || typeof btn.closest !== 'function') return;
      const wrap = btn.closest('.sb-dir-menu-wrap');
      const menu = wrap && typeof wrap.querySelector === 'function' ? wrap.querySelector('.sb-dir-menu') : null;
      if (!wrap || !menu) return;
      const willOpen = !menu.classList.contains('is-open');
      closeSidebarDirMenus(willOpen ? wrap : null);
      if (!willOpen) {
        menu.classList.remove('is-open', 'sb-dir-menu-up');
        btn.setAttribute('aria-expanded', 'false');
        return;
      }
      menu.classList.remove('sb-dir-menu-up');
      if (
        typeof btn.getBoundingClientRect === 'function' &&
        els.sidebarSessions &&
        typeof els.sidebarSessions.getBoundingClientRect === 'function'
      ) {
        const btnRect = btn.getBoundingClientRect();
        const listRect = els.sidebarSessions.getBoundingClientRect();
        const spaceBelow = listRect.bottom - btnRect.bottom;
        const spaceAbove = btnRect.top - listRect.top;
        if (spaceBelow < 148 && spaceAbove > spaceBelow) {
          menu.classList.add('sb-dir-menu-up');
        }
      }
      menu.classList.add('is-open');
      btn.setAttribute('aria-expanded', 'true');
    }

    function isSidebarDirResident(grp) {
      return Boolean(
        grp &&
        !grp.isGeneral &&
        state.currentProfile &&
        state.residentDirs?.profile === state.currentProfile &&
        state.residentDirs.paths.has(grp.cwd)
      );
    }

    function getSidebarResidentBadgeHtml(grp) {
      if (!isSidebarDirResident(grp)) return '';
      return '<span class="inline-flex items-center text-blue-300/90 shrink-0" data-sb-resident-badge="1" title="常驻目录"><svg class="w-3 h-3" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M8 3h8v3l-1 1v5l3 3v1H6v-1l3-3V7L8 6Z"/><path d="M12 16v6"/></svg></span>';
    }

    function createSidebarDirMenu(grp, isBatchDir, setSbAttrs) {
      const items = [];
      if (grp.sessions.length > 0) {
        const batchBtn = document.createElement('button');
        batchBtn.type = 'button';
        batchBtn.className = isBatchDir ? 'sb-dir-menu-item is-active-amber' : 'sb-dir-menu-item';
        batchBtn.title = isBatchDir ? '退出批量归档' : (grp.isGeneral ? '批量归档通用对话' : `批量归档 ${grp.dirName} 下的会话`);
        if (batchBtn.setAttribute) batchBtn.setAttribute('role', 'menuitem');
        setSbAttrs(batchBtn, 'batch-dir', 'data-cwd', grp.cwd);
        batchBtn.innerHTML = `<svg class="w-3.5 h-3.5 shrink-0 ${isBatchDir ? 'text-amber-300' : 'text-slate-400'}" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M20.25 7.5l-.625 10.632a2.25 2.25 0 01-2.247 2.118H6.622a2.25 2.25 0 01-2.247-2.118L3.75 7.5M10 11.25h4M3.375 7.5h17.25c.621 0 1.125-.504 1.125-1.125v-1.5c0-.621-.504-1.125-1.125-1.125H3.375c-.621 0-1.125.504-1.125 1.125v1.5c0 .621.504 1.125 1.125 1.125z"/></svg><span>${isBatchDir ? '退出批量归档' : '批量归档'}</span>`;
        items.push(batchBtn);
      }

      if (!grp.isGeneral && state.currentProfile && state.residentDirs?.profile === state.currentProfile) {
        const active = state.residentDirs.paths.has(grp.cwd);
        const pin = document.createElement('button');
        pin.type = 'button';
        pin.className = active ? 'sb-dir-menu-item is-active-blue' : 'sb-dir-menu-item';
        pin.title = active ? '取消常驻，恢复自动归档' : '设为常驻目录，禁止自动归档';
        if (pin.setAttribute) {
          pin.setAttribute('role', 'menuitem');
          pin.setAttribute('aria-label', pin.title);
          pin.setAttribute('aria-pressed', String(active));
        }
        setSbAttrs(pin, 'resident-dir', 'data-cwd', grp.cwd);
        pin.innerHTML = `<svg class="w-3.5 h-3.5 shrink-0 ${active ? 'text-blue-300' : 'text-slate-400'}" viewBox="0 0 24 24" fill="${active ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M8 3h8v3l-1 1v5l3 3v1H6v-1l3-3V7L8 6Z"/><path d="M12 16v6"/></svg><span>${active ? '取消常驻' : '设为常驻'}</span>`;
        items.push(pin);
      }

      if (!grp.isGeneral) {
        const removeDirBtn = document.createElement('button');
        removeDirBtn.type = 'button';
        removeDirBtn.className = 'sb-dir-menu-item is-danger';
        removeDirBtn.title = `从侧边栏移除目录 ${grp.dirName}`;
        if (removeDirBtn.setAttribute) removeDirBtn.setAttribute('role', 'menuitem');
        setSbAttrs(removeDirBtn, 'remove-dir', 'data-cwd', grp.cwd);
        removeDirBtn.innerHTML = '<svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0"/></svg><span>移除目录</span>';
        items.push(removeDirBtn);
      }

      if (!items.length) return null;

      const wrap = document.createElement('div');
      wrap.className = 'sb-dir-menu-wrap relative';

      const moreBtn = document.createElement('button');
      moreBtn.type = 'button';
      moreBtn.className = isBatchDir
        ? 'p-1 rounded-md text-amber-200 bg-amber-500/25 active:scale-95 transition'
        : 'p-1 rounded-md text-slate-500 hover:text-slate-200 hover:bg-card active:scale-95 transition';
      moreBtn.title = '更多操作';
      if (moreBtn.setAttribute) {
        moreBtn.setAttribute('aria-label', '更多操作');
        moreBtn.setAttribute('aria-haspopup', 'menu');
        moreBtn.setAttribute('aria-expanded', 'false');
      }
      setSbAttrs(moreBtn, 'dir-menu-toggle', 'data-cwd', grp.cwd);
      moreBtn.innerHTML = '<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM12.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM18.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0z"/></svg>';

      const menuEl = document.createElement('div');
      menuEl.className = 'sb-dir-menu';
      if (menuEl.setAttribute) {
        menuEl.setAttribute('role', 'menu');
        menuEl.setAttribute('aria-label', '目录操作');
      }
      items.forEach((item) => menuEl.appendChild(item));

      wrap.appendChild(moreBtn);
      wrap.appendChild(menuEl);
      return wrap;
    }

    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('click', (e) => {
        if (!e.target || typeof e.target.closest !== 'function' || !e.target.closest('.sb-dir-menu-wrap')) {
          closeSidebarDirMenus();
        }
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') closeSidebarDirMenus();
      });
    }
    if (els.sidebarSessions && typeof els.sidebarSessions.addEventListener === 'function') {
      els.sidebarSessions.addEventListener('scroll', () => closeSidebarDirMenus(), { passive: true });
    }
