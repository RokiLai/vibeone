    // =========================================================================
    // Self-Service Cloud Muse Settings Sub-view (Relay Mode)
    // =========================================================================
    const VibeMuseSettings = (() => {
      let currentBaseUrl = '';
      let lastGeneratedKey = '';
      let currentEnabled = false;
      let ready = false;
      let changing = false;
      const label = zh => document.documentElement.lang === 'en' ? window.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN[zh] : zh;
      const inAccount = () => document.body.dataset.vibeoneRelay === '1' && window.VibeAccountWorkspace?.signedIn;

      function clearKey() {
        lastGeneratedKey = '';
        $('muse-settings-key-box')?.classList.add('hidden');
        const node = $('muse-settings-key-text');
        if (node) node.textContent = '';
      }


      function fmtRelative(ts) {
        const sec = Math.max(0, Math.floor(Date.now() / 1000 - Number(ts || 0)));
        if (sec < 60) return '刚刚活跃';
        if (sec < 3600) return `${Math.floor(sec / 60)} 分钟前活跃`;
        if (sec < 86400) return `${Math.floor(sec / 3600)} 小时前活跃`;
        return `${Math.floor(sec / 86400)} 天前活跃`;
      }

      function syncEntryVisibility() {
        const entry = $('settings-muse-entry');
        if (!entry) return;
        const isRelay = inAccount();
        entry.classList.toggle('hidden', !isRelay);
        if (isRelay) {
          refresh();
        }
      }

      function applyStatus(st) {
        ready = Boolean(st?.authenticated);
        const enabled = ready && Boolean(st.enabled);
        currentEnabled = enabled;
        currentBaseUrl = (st && st.base_url) || '';
        const badge = $('settings-muse-badge');
        const pill = $('muse-settings-status-pill');
        const act = $('muse-settings-activity');
        const urlBox = $('muse-settings-url-box');
        const urlText = $('muse-settings-url-text');
        const btnRotate = $('btn-muse-rotate-key');
        const btnDisable = $('btn-muse-disable');

        if (badge) {
          badge.textContent = enabled ? '已开通' : '未开通';
          badge.className = enabled
            ? 'px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
            : 'px-2 py-0.5 rounded-full text-[10px] bg-slate-700/60 text-slate-300 border border-border';
        }
        if (pill) {
          pill.textContent = enabled ? '已开通' : '未开通';
          pill.className = enabled
            ? 'px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
            : 'px-2 py-0.5 rounded-full text-[10px] bg-slate-700/60 text-slate-300 border border-border';
        }
        if (act) {
          if (!enabled) {
            act.textContent = '开启后可生成个人专属 Base URL 和 API Key，不依赖电脑开机。';
          } else if (st && st.last_active_at > 0) {
            act.textContent = `Muse 已连通 · ${fmtRelative(st.last_active_at)}（版本 v${st.version || 0}）`;
          } else {
            act.textContent = `等待 Muse 首次连接（版本 v${(st && st.version) || 0}）`;
          }
        }
        if (urlBox) urlBox.classList.toggle('hidden', !enabled || !currentBaseUrl);
        if (urlText) urlText.textContent = enabled ? currentBaseUrl : '';
        if (!enabled) clearKey();
        if (!ready && act) act.textContent = label('请重新登录中继账号后再试。');
        if (btnRotate) btnRotate.disabled = !ready || changing;
        let chat = $('btn-muse-open-chat');
        if (btnRotate && !chat) {
          chat = document.createElement('button');
          chat.type = 'button';
          chat.id = 'btn-muse-open-chat';
          chat.textContent = label('进入 Muse 聊天');
          chat.className = btnRotate.className;
          chat.onclick = () => window.VibeAccountWorkspace.openMuse();
          btnRotate.before(chat);
        }
        if (chat) chat.classList.toggle('hidden', !enabled || window.VibeAccountWorkspace?.cloud);
        if (btnRotate) btnRotate.textContent = enabled ? '重置 API Key' : '开启并生成 API Key';
        if (btnDisable) btnDisable.classList.toggle('hidden', !enabled);
      }

      async function refresh() {
        clearKey();
        ready = false;
        if ($('btn-muse-rotate-key')) $('btn-muse-rotate-key').disabled = true;
        if (!inAccount()) return;
        const st = await VibeRelayMuse.checkStatus(true).catch(() => null);
        if (!changing) applyStatus(st);
      }

      async function copyText(text, okMsg) {
        try {
          await navigator.clipboard.writeText(text);
          showToast(okMsg);
        } catch (_) {
          showToast('复制失败，请手动选中复制', true);
        }
      }

      async function rotateKey() {
        if (!inAccount() || !ready || changing) return;
        const btn = $('btn-muse-rotate-key');
        if (currentEnabled && !window.confirm('重置后旧 API Key 将立即失效，需在 Muse 侧更新新 Key，确认继续？')) {
          return;
        }
        if (btn) btn.disabled = true;
        try {
          changing = true;
          const data = await VibeRelayMuse.changeSettings('key/rotate');
          if (!data.api_key) throw new Error('生成 API Key 失败');
          lastGeneratedKey = data.api_key;
          applyStatus(data);
          const keyBox = $('muse-settings-key-box');
          const keyText = $('muse-settings-key-text');
          if (keyText) keyText.textContent = lastGeneratedKey;
          if (keyBox) keyBox.classList.remove('hidden');
          if (window.VibeAccountWorkspace.credential && typeof loadProfiles === 'function') loadProfiles();
          showToast('已生成新的 Muse API Key');
        } catch (err) {
          showToast(label('请重新登录中继账号后再试。'), true);
        } finally {
          changing = false;
          if (btn) btn.disabled = false;
          if ($('btn-muse-rotate-key')) $('btn-muse-rotate-key').disabled = !ready;
        }
      }

      async function disableMuse() {
        if (!inAccount() || !ready || changing) return;
        if (!window.confirm('确定停用 Muse 接入吗？（历史会话会保留，之后可重新生成 Key 恢复）')) return;
        const btn = $('btn-muse-disable');
        if (btn) btn.disabled = true;
        try {
          changing = true;
          const data = await VibeRelayMuse.changeSettings('disable');
          applyStatus(data);
          if (window.VibeAccountWorkspace.credential && typeof loadProfiles === 'function') loadProfiles();
          showToast('已停用 Muse 接入');
        } catch (err) {
          showToast(label('请重新登录中继账号后再试。'), true);
        } finally {
          changing = false;
          if (btn) btn.disabled = false;
          if ($('btn-muse-rotate-key')) $('btn-muse-rotate-key').disabled = !ready;
        }
      }

      $('btn-muse-rotate-key')?.addEventListener('click', rotateKey);
      $('btn-muse-disable')?.addEventListener('click', disableMuse);
      $('btn-muse-copy-key')?.addEventListener('click', () => {
        if (lastGeneratedKey) copyText(lastGeneratedKey, '已复制 API Key，请填入 Muse 安全页面');
      });
      $('btn-muse-copy-guide')?.addEventListener('click', () => {
        if (!currentBaseUrl) return;
        const guide = [
          '请帮我对接我的 VibeOne Muse 服务：',
          `1. Base URL：${currentBaseUrl}`,
          '2. 信号方式：SSE（GET /signal/stream），同时支持轮询兜底（GET /signal）',
          '3. API Key：请发我安全链接，我在页面里填写。',
        ].join('\n');
        copyText(guide, '已复制接入说明（不含密钥），可直接发给 Muse');
      });

      const modal = $('settings-modal');
      if (modal) new MutationObserver(() => {
        if (modal.classList.contains('hidden')) clearKey();
      }).observe(modal, {attributes:true, attributeFilter:['class']});
      window.addEventListener('pagehide', clearKey);
      return { syncEntryVisibility, refresh };
    })();
