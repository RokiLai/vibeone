    // =========================================================================
    // Directory-less General Chat Session Helpers
    // =========================================================================
    const _GENERAL_CHAT_ICON_PATH =
      'M8.625 9.75a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H8.25m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H12m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0h-.375m-13.5 3.01c0 1.6 1.123 2.994 2.707 3.227 1.087.16 2.185.283 3.293.369V21l4.184-4.183a1.14 1.14 0 01.778-.332 48.294 48.294 0 005.83-.498c1.585-.233 2.708-1.626 2.708-3.228V6.741c0-1.602-1.123-2.995-2.707-3.228A48.394 48.394 0 0012 3c-2.392 0-4.744.175-7.043.513C3.373 3.746 2.25 5.14 2.25 6.741v6.018z';
    const _FOLDER_ICON_PATH =
      'M2.25 12.75V12A2.25 2.25 0 014.5 9.75h15A2.25 2.25 0 0121.75 12v.75m-8.69-6.44l-2.12-2.12a1.5 1.5 0 00-1.061-.44H4.5A2.25 2.25 0 002.25 6v12a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9a2.25 2.25 0 00-2.25-2.25h-5.379a1.5 1.5 0 01-1.06-.44z';

    function isGeneralWorkdir(cwd) {
      if (!cwd || !state.generalWorkdir) return false;
      return normalizeDirKey(cwd) === normalizeDirKey(state.generalWorkdir);
    }

    function getWorkdirDisplayName(cwd) {
      if (isGeneralWorkdir(cwd)) return '通用对话';
      return basenamePath(cwd);
    }

    function getSidebarGroupIconSvg(grp, colorClass) {
      const iconPath = grp && grp.isGeneral ? _GENERAL_CHAT_ICON_PATH : _FOLDER_ICON_PATH;
      return `<svg class="w-3.5 h-3.5 shrink-0 ${colorClass}" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="${iconPath}"/></svg>`;
    }

    function applyHeaderWorkdirState(workdir, isGeneralHint) {
      const isGeneral =
        typeof isGeneralHint === 'boolean' ? isGeneralHint : isGeneralWorkdir(workdir);
      const dirName = isGeneral ? '通用对话' : basenamePath(workdir);
      if (els.headerDirLabel) {
        els.headerDirLabel.textContent = dirName;
        els.headerDirLabel.classList.toggle('font-mono', !isGeneral);
      }
      if (els.headerDir) {
        els.headerDir.title = isGeneral ? '通用对话（无工作目录）' : `当前目录: ${workdir || ''}`;
        els.headerDir.classList.toggle('text-sky-300/90', isGeneral);
        els.headerDir.classList.toggle('text-emerald-300/90', !isGeneral);
      }
      if (els.headerDirIcon) {
        els.headerDirIcon.classList.toggle('text-sky-400', isGeneral);
        els.headerDirIcon.classList.toggle('text-emerald-400', !isGeneral);
        const pathEl = els.headerDirIcon.querySelector('path');
        if (pathEl) {
          pathEl.setAttribute('d', isGeneral ? _GENERAL_CHAT_ICON_PATH : _FOLDER_ICON_PATH);
        }
      }
      if (els.btnDiff) {
        els.btnDiff.classList.toggle('hidden', isGeneral);
      }
      const headerNewBtn = $('btn-header-new');
      if (headerNewBtn) {
        headerNewBtn.title = isGeneral ? '新建通用对话' : `在 ${dirName} 新建会话`;
      }
    }

    let _generalSessionReqAt = 0;
    function requestNewGeneralSession() {
      const now = Date.now();
      if (now - _generalSessionReqAt < 600) return;
      _generalSessionReqAt = now;
      closeSidebar();
      if (els.dirModal && !els.dirModal.classList.contains('hidden')) closeDirModal();
      showToast('正在创建新的通用对话...');
      if (typeof clearQueuedPrompts === 'function') clearQueuedPrompts();
      sendWs({ type: 'new_session', general: true });
    }

    // =========================================================================
    // Remote Typing / Thinking Indicator (inside #chat-list right below latest
    // message; skipped by getOrCreateProcessGroup so it never splits groups)
    // =========================================================================
    function renderTypingIndicator(text) {
      const clean = typeof text === 'string' ? text.trim() : '';
      state.typingText = clean;
      const list = els.chatList;
      if (!list) return;
      let el = document.getElementById('muse-typing-indicator');
      if (!clean) {
        if (el) el.remove();
        return;
      }
      if (!el) {
        el = document.createElement('div');
        el.id = 'muse-typing-indicator';
        el.className = 'muse-typing-row';
        el.innerHTML =
          '<span class="muse-typing-dots" aria-hidden="true">' +
          '<span class="muse-typing-dot"></span>' +
          '<span class="muse-typing-dot"></span>' +
          '<span class="muse-typing-dot"></span>' +
          '</span>' +
          '<span class="muse-typing-text truncate"></span>';
        list.appendChild(el);
      } else if (el.parentElement !== list || list.lastElementChild !== el) {
        list.appendChild(el);
      }
      const lbl = el.querySelector('.muse-typing-text');
      if (lbl) lbl.textContent = clean;
      if (els.emptyState) els.emptyState.classList.add('hidden');
    }

    function keepTypingIndicatorAtBottom() {
      const el = document.getElementById('muse-typing-indicator');
      if (el && els.chatList && el.parentElement === els.chatList && els.chatList.lastElementChild !== el) {
        els.chatList.appendChild(el);
      }
    }
