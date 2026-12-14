    // =========================================================================
    // SFTP-Style Read-Only File Browser & Download Helper
    // =========================================================================
    const fileBrowserState = {
      current: '',
      parent: null,
      home: '',
      defaultWorkdir: '',
      shortcuts: [],
      entries: [],
      dirCount: 0,
      fileCount: 0,
      showHidden: false,
      sortBy: 'name', // 'name' | 'mtime' | 'size'
      sortDir: 'asc', // 'asc' | 'desc'
      filterQuery: '',
      requestSeq: 0,
    };

    const fbEls = {
      btnOpen: $('btn-files'),
      modal: $('file-browser-modal'),
      stats: $('fb-stats'),
      btnRefresh: $('btn-fb-refresh'),
      btnClose: $('btn-fb-close'),
      shortcuts: $('fb-shortcuts'),
      pathForm: $('fb-path-form'),
      pathInput: $('fb-path-input'),
      btnUp: $('btn-fb-up'),
      breadcrumbs: $('fb-breadcrumbs'),
      filterInput: $('fb-filter-input'),
      btnHidden: $('btn-fb-hidden'),
      list: $('fb-list'),
    };

    function formatFileMtime(ts) {
      const n = Number(ts || 0);
      if (!Number.isFinite(n) || n <= 0) return '-';
      const d = new Date(n * 1000);
      if (Number.isNaN(d.getTime())) return '-';
      const now = new Date();
      const pad = (v) => String(v).padStart(2, '0');
      const hhmm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
      if (
        d.getFullYear() === now.getFullYear() &&
        d.getMonth() === now.getMonth() &&
        d.getDate() === now.getDate()
      ) {
        return hhmm;
      }
      if (d.getFullYear() === now.getFullYear()) {
        return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hhmm}`;
      }
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    }

    function triggerBlobDownload(blob, filename) {
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename || 'download';
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {
        a.remove();
        URL.revokeObjectURL(url);
      }, 2000);
    }

    async function downloadServerFile(filePath, opts = {}) {
      if (!filePath) return;
      const fileName = opts.name || basenamePath(filePath) || 'download';
      const qs = new URLSearchParams({ path: filePath });
      const effectiveWorkdir = opts.workdir || state.currentWorkdir;
      if (effectiveWorkdir) qs.set('workdir', effectiveWorkdir);
      if (state.currentProfile) qs.set('profile', state.currentProfile);
      if (state.currentSessionId) qs.set('session_id', state.currentSessionId);
      const urlPath = `/api/fs/file/download?${qs.toString()}`;

      // For very large files in direct mode, use native browser streaming download
      const isDirect = typeof VibeTransport === 'undefined' || VibeTransport.getMode() === 'direct';
      if (isDirect && Number(opts.size || 0) > 50 * 1024 * 1024) {
        const a = document.createElement('a');
        a.href = resolveVibeAssetUrl(urlPath);
        a.download = fileName;
        a.style.display = 'none';
        document.body.appendChild(a);
        a.click();
        setTimeout(() => a.remove(), 1000);
        showToast(`开始下载: ${fileName}`);
        return;
      }

      showToast(`正在下载: ${fileName}`);
      try {
        const res = await apiFetch(urlPath, { credentials: 'same-origin' });
        if (res.status === 401) {
          showAuthOverlay();
          return;
        }
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          showToast(data.detail || `下载失败 (HTTP ${res.status})`);
          return;
        }
        const blob = await res.blob();
        triggerBlobDownload(blob, fileName);
      } catch (err) {
        showToast(`下载失败: ${(err && err.message) || '网络异常'}`);
      }
    }

    function closeFileBrowser() {
      if (fbEls.modal) fbEls.modal.classList.add('hidden');
    }

    function getDefaultFileBrowserPath() {
      const hasProjectDir =
        state.currentWorkdir &&
        (typeof isGeneralWorkdir !== 'function' || !isGeneralWorkdir(state.currentWorkdir));
      if (hasProjectDir) return state.currentWorkdir;
      return '~';
    }

    function openFileBrowser(targetPath) {
      if (!fbEls.modal) return;
      fbEls.modal.classList.remove('hidden');
      const initial = targetPath || getDefaultFileBrowserPath();
      loadFileBrowser(initial);
    }

    function renderFileBrowserShortcuts() {
      if (!fbEls.shortcuts) return;
      const items = [];
      const seen = new Set();
      const hasProjectDir =
        state.currentWorkdir &&
        (typeof isGeneralWorkdir !== 'function' || !isGeneralWorkdir(state.currentWorkdir));
      if (hasProjectDir) {
        items.push({ label: '当前工作区', path: state.currentWorkdir, accent: true });
        seen.add(state.currentWorkdir);
      }
      for (const sc of fileBrowserState.shortcuts || []) {
        if (!sc || !sc.path || seen.has(sc.path)) continue;
        seen.add(sc.path);
        items.push({ label: sc.label || basenamePath(sc.path) || sc.path, path: sc.path, accent: false });
      }
      fbEls.shortcuts.innerHTML = '';
      for (const item of items) {
        const active = fileBrowserState.current === item.path;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = active
          ? 'px-2.5 py-1 rounded-full text-[11px] border border-blue-500/60 bg-blue-500/20 text-blue-200 shrink-0 transition'
          : item.accent
            ? 'px-2.5 py-1 rounded-full text-[11px] border border-emerald-500/40 bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-300 shrink-0 transition'
            : 'px-2.5 py-1 rounded-full text-[11px] border border-border bg-bg hover:bg-card text-slate-300 shrink-0 transition';
        btn.textContent = item.label;
        btn.title = item.path;
        btn.addEventListener('click', () => loadFileBrowser(item.path));
        fbEls.shortcuts.appendChild(btn);
      }
    }

    function renderFileBrowserBreadcrumbs() {
      if (!fbEls.breadcrumbs) return;
      const cur = fileBrowserState.current || '';
      fbEls.breadcrumbs.innerHTML = '';
      if (!cur) return;

      const parts = cur.split('/').filter(Boolean);
      const crumbs = [{ label: '/', path: '/' }];
      let acc = '';
      for (const seg of parts) {
        acc += `/${seg}`;
        crumbs.push({ label: seg, path: acc });
      }

      crumbs.forEach((crumb, idx) => {
        if (idx > 0) {
          const sep = document.createElement('span');
          sep.className = 'text-slate-600 shrink-0';
          sep.textContent = '/';
          fbEls.breadcrumbs.appendChild(sep);
        }
        const isLast = idx === crumbs.length - 1;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = isLast
          ? 'px-1.5 py-0.5 rounded text-slate-100 font-medium shrink-0'
          : 'px-1.5 py-0.5 rounded hover:bg-card hover:text-slate-100 text-slate-400 shrink-0 transition';
        btn.textContent = crumb.label;
        btn.title = crumb.path;
        if (!isLast) {
          btn.addEventListener('click', () => loadFileBrowser(crumb.path));
        }
        fbEls.breadcrumbs.appendChild(btn);
      });
      fbEls.breadcrumbs.scrollLeft = fbEls.breadcrumbs.scrollWidth;
    }

    function renderFileBrowserSortButtons() {
      if (!fbEls.modal) return;
      const btns = fbEls.modal.querySelectorAll('.fb-sort-btn');
      const labels = { name: '名称', mtime: '时间', size: '大小' };
      btns.forEach((btn) => {
        const key = btn.dataset.fbSort;
        const active = fileBrowserState.sortBy === key;
        const arrow = active ? (fileBrowserState.sortDir === 'asc' ? ' ↑' : ' ↓') : '';
        btn.textContent = `${labels[key] || key}${arrow}`;
        btn.className = active
          ? 'fb-sort-btn px-2 py-0.5 rounded-md bg-card text-blue-300 font-medium transition'
          : 'fb-sort-btn px-2 py-0.5 rounded-md text-slate-400 hover:text-white transition';
      });
      if (fbEls.btnHidden) {
        fbEls.btnHidden.classList.toggle('border-blue-500/60', fileBrowserState.showHidden);
        fbEls.btnHidden.classList.toggle('text-blue-300', fileBrowserState.showHidden);
      }
    }

    function getFileEntryIconHtml(entry) {
      if (entry.kind === 'dir') {
        const color = entry.is_git ? 'text-emerald-400' : 'text-amber-400';
        return `<svg class="w-4 h-4 ${color} shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M2.25 12.75V12A2.25 2.25 0 014.5 9.75h15A2.25 2.25 0 0121.75 12v.75m-8.69-6.44l-2.12-2.12a1.5 1.5 0 00-1.061-.44H4.5A2.25 2.25 0 002.25 6v12a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9a2.25 2.25 0 00-2.25-2.25h-5.379a1.5 1.5 0 01-1.06-.44z"/></svg>`;
      }
      if (entry.is_image) {
        return `<svg class="w-4 h-4 text-purple-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909m-18 3.75h16.5a1.5 1.5 0 001.5-1.5V6a1.5 1.5 0 00-1.5-1.5H3.75A1.5 1.5 0 002.25 6v12a1.5 1.5 0 001.5 1.5zm10.5-11.25h.008v.008h-.008V8.25zm.375 0a.375.375 0 11-.75 0 .375.375 0 01.75 0z"/></svg>`;
      }
      return `<svg class="w-4 h-4 text-blue-300/80 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z"/></svg>`;
    }

    function renderFileBrowserList() {
      if (!fbEls.list) return;
      const q = fileBrowserState.filterQuery.trim().toLowerCase();
      let items = (fileBrowserState.entries || []).slice();
      if (q) {
        items = items.filter((e) => String(e.name || '').toLowerCase().includes(q));
      }

      const dirSign = fileBrowserState.sortDir === 'asc' ? 1 : -1;
      const sortBy = fileBrowserState.sortBy;
      items.sort((a, b) => {
        const kindDiff = (a.kind === 'dir' ? 0 : 1) - (b.kind === 'dir' ? 0 : 1);
        if (kindDiff !== 0) return kindDiff;
        if (sortBy === 'mtime') {
          const diff = Number(a.mtime || 0) - Number(b.mtime || 0);
          if (diff !== 0) return diff * dirSign;
        } else if (sortBy === 'size') {
          const diff = Number(a.size || 0) - Number(b.size || 0);
          if (diff !== 0) return diff * dirSign;
        }
        return String(a.name || '').toLowerCase().localeCompare(String(b.name || '').toLowerCase()) * dirSign;
      });

      if (!items.length) {
        const msg = q ? '当前目录无匹配项' : '空目录';
        fbEls.list.innerHTML = `<div class="py-16 text-center text-xs text-slate-500">${escapeHtml(msg)}</div>`;
        return;
      }

      const frag = document.createDocumentFragment();
      for (const entry of items) {
        const row = document.createElement('div');
        row.className = 'flex items-center gap-2 px-4 py-2.5 hover:bg-card/70 active:bg-card cursor-pointer transition';

        const isDir = entry.kind === 'dir';
        const sizeLabel = isDir ? '-' : formatFileSize(entry.size);
        const mtimeLabel = formatFileMtime(entry.mtime);
        const badges = [];
        if (entry.is_git) {
          badges.push('<span class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 shrink-0">Git</span>');
        }
        if (entry.is_symlink) {
          badges.push('<span class="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/70 text-slate-300 shrink-0">Link</span>');
        }

        row.innerHTML = `
          <div class="flex items-center gap-2.5 flex-1 min-w-0">
            ${getFileEntryIconHtml(entry)}
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-mono ${isDir ? 'text-slate-100 font-medium' : 'text-slate-200'} truncate">${escapeHtml(entry.name)}</span>
                ${badges.join('')}
              </div>
              <div class="sm:hidden text-[10px] text-slate-500 font-mono mt-0.5">${escapeHtml(isDir ? '目录' : sizeLabel)} · ${escapeHtml(mtimeLabel)}</div>
            </div>
          </div>
          <span class="hidden sm:inline-block w-20 text-right text-[11px] font-mono text-slate-400 shrink-0">${escapeHtml(sizeLabel)}</span>
          <span class="hidden sm:inline-block w-28 text-right text-[11px] font-mono text-slate-500 shrink-0">${escapeHtml(mtimeLabel)}</span>
          <div class="w-8 flex items-center justify-end shrink-0">
            ${
              isDir
                ? '<svg class="w-3.5 h-3.5 text-slate-600" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M8.25 4.5l7.5 7.5-7.5 7.5"/></svg>'
                : `<button type="button" data-fb-download="1" class="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-emerald-300 active:scale-95 transition" title="下载文件"><svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3"/></svg></button>`
            }
          </div>
        `;

        row.addEventListener('click', (e) => {
          const dlBtn = e.target && e.target.closest ? e.target.closest('[data-fb-download]') : null;
          if (dlBtn) {
            e.stopPropagation();
            downloadServerFile(entry.path, {
              name: entry.name,
              size: entry.size,
              workdir: fileBrowserState.current,
            });
            return;
          }
          if (isDir) {
            loadFileBrowser(entry.path);
          } else {
            loadFilePreview(entry.path, { workdir: fileBrowserState.current });
          }
        });

        frag.appendChild(row);
      }

      fbEls.list.innerHTML = '';
      fbEls.list.appendChild(frag);
      fbEls.list.scrollTop = 0;
    }

    async function loadFileBrowser(targetPath) {
      if (!fbEls.list) return;
      const seq = ++fileBrowserState.requestSeq;
      fbEls.list.innerHTML = '<div class="py-16 text-center text-xs text-slate-400">正在加载目录...</div>';

      try {
        const qs = new URLSearchParams();
        if (targetPath) qs.set('path', targetPath);
        if (fileBrowserState.showHidden) qs.set('show_hidden', 'true');
        const res = await apiFetch(`/api/fs/list?${qs.toString()}`, { credentials: 'same-origin' });
        if (seq !== fileBrowserState.requestSeq) return;
        if (res.status === 401) {
          closeFileBrowser();
          showAuthOverlay();
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          fbEls.list.innerHTML = `
            <div class="py-14 px-6 text-center space-y-2">
              <div class="text-sm font-medium text-rose-300">无法读取目录</div>
              <div class="text-xs text-slate-400 break-all">${escapeHtml(data.detail || `HTTP ${res.status}`)}</div>
            </div>
          `;
          return;
        }

        fileBrowserState.current = data.current || '';
        fileBrowserState.parent = data.parent || null;
        fileBrowserState.home = data.home || '';
        fileBrowserState.defaultWorkdir = data.default_workdir || '';
        fileBrowserState.shortcuts = data.shortcuts || [];
        fileBrowserState.entries = data.entries || [];
        fileBrowserState.dirCount = Number(data.dir_count || 0);
        fileBrowserState.fileCount = Number(data.file_count || 0);
        fileBrowserState.filterQuery = '';

        if (fbEls.pathInput) fbEls.pathInput.value = fileBrowserState.current;
        if (fbEls.filterInput) fbEls.filterInput.value = '';
        if (fbEls.btnUp) fbEls.btnUp.disabled = !fileBrowserState.parent;
        if (fbEls.stats) {
          fbEls.stats.textContent = `${fileBrowserState.dirCount} 目录 · ${fileBrowserState.fileCount} 文件`;
        }

        renderFileBrowserShortcuts();
        renderFileBrowserBreadcrumbs();
        renderFileBrowserSortButtons();
        renderFileBrowserList();
      } catch (err) {
        if (seq !== fileBrowserState.requestSeq) return;
        fbEls.list.innerHTML = `
          <div class="py-14 px-6 text-center space-y-2">
            <div class="text-sm font-medium text-rose-300">加载目录失败</div>
            <div class="text-xs text-slate-400">${escapeHtml((err && err.message) || '网络异常')}</div>
          </div>
        `;
      }
    }

    if (fbEls.btnOpen) {
      fbEls.btnOpen.addEventListener('click', () => openFileBrowser());
    }
    if (fbEls.btnClose) {
      fbEls.btnClose.addEventListener('click', closeFileBrowser);
    }
    if (fbEls.modal) {
      fbEls.modal.addEventListener('click', (e) => {
        if (e.target === fbEls.modal) closeFileBrowser();
      });
      fbEls.modal.querySelectorAll('.fb-sort-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          const nextSort = btn.dataset.fbSort || 'name';
          if (fileBrowserState.sortBy === nextSort) {
            fileBrowserState.sortDir = fileBrowserState.sortDir === 'asc' ? 'desc' : 'asc';
          } else {
            fileBrowserState.sortBy = nextSort;
            fileBrowserState.sortDir = nextSort === 'name' ? 'asc' : 'desc';
          }
          renderFileBrowserSortButtons();
          renderFileBrowserList();
        });
      });
    }
    if (fbEls.btnRefresh) {
      fbEls.btnRefresh.addEventListener('click', () => loadFileBrowser(fileBrowserState.current));
    }
    if (fbEls.btnUp) {
      fbEls.btnUp.addEventListener('click', () => {
        if (fileBrowserState.parent) loadFileBrowser(fileBrowserState.parent);
      });
    }
    if (fbEls.pathForm) {
      fbEls.pathForm.addEventListener('submit', (e) => {
        e.preventDefault();
        const target = (fbEls.pathInput && fbEls.pathInput.value || '').trim();
        if (target) loadFileBrowser(target);
      });
    }
    if (fbEls.filterInput) {
      fbEls.filterInput.addEventListener('input', () => {
        fileBrowserState.filterQuery = fbEls.filterInput.value || '';
        renderFileBrowserList();
      });
    }
    if (fbEls.btnHidden) {
      fbEls.btnHidden.addEventListener('click', () => {
        fileBrowserState.showHidden = !fileBrowserState.showHidden;
        loadFileBrowser(fileBrowserState.current);
      });
    }
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (els.filePreviewModal && !els.filePreviewModal.classList.contains('hidden')) {
        closeFilePreview();
        return;
      }
      if (fbEls.modal && !fbEls.modal.classList.contains('hidden')) {
        closeFileBrowser();
      }
    });
