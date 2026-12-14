    function setSettingsView(view) {
      const next = view === 'archived' ? 'archived' : (view === 'security' ? 'security' : (view === 'muse' ? 'muse' : 'main'));
      state.settingsView = next;
      const isMain = next === 'main';
      const isArchived = next === 'archived';
      const isSecurity = next === 'security';
      const isMuse = next === 'muse';
      if (els.btnSettingsBack) els.btnSettingsBack.classList.toggle('hidden', isMain);
      if (els.settingsMainView) els.settingsMainView.classList.toggle('hidden', !isMain);
      if (els.settingsArchivedView) els.settingsArchivedView.classList.toggle('hidden', !isArchived);
      if (els.settingsSecurityView) els.settingsSecurityView.classList.toggle('hidden', !isSecurity);
      const museView = $('settings-muse-view');
      if (museView) museView.classList.toggle('hidden', !isMuse);
      if (els.settingsModalTitle) {
        els.settingsModalTitle.textContent = isArchived
          ? '已归档会话'
          : (isSecurity ? '密钥与远程连接' : (isMuse ? 'Muse 远程连接' : '设置'));
      }
      if (els.settingsModalSubtitle) {
        els.settingsModalSubtitle.textContent = isArchived
          ? '点击可查看会话，或恢复到左侧列表'
          : (isSecurity ? '公网直连 Passkey 与远程中继' : (isMuse ? '自助生成专属 Base URL 与 API Key' : '会话管理、推送通知与账号安全'));
      }
      if (isArchived) {
        if (els.archivedSearch) els.archivedSearch.value = '';
        renderArchivedSessionsList();
      } else if (isSecurity) {
        refreshPasskeyBindStatus();
        if (typeof VibeRelayUi !== 'undefined') {
          VibeRelayUi.renderModeBadge();
          VibeRelayUi.refreshHostRelayInfo();
        }
      } else if (isMuse && typeof VibeMuseSettings !== 'undefined') {
        VibeMuseSettings.refresh();
      }
    }

    function openSettingsModal(view = 'main') {
      if (!els.settingsModal) return;
      updateArchivedBadge();
      updatePushUi();
      refreshPasskeyBindStatus();
      if (typeof VibeMuseSettings !== 'undefined') VibeMuseSettings.syncEntryVisibility();
      setSettingsView(view);
      els.settingsModal.classList.remove('hidden');
      if (typeof VibeRelayUi !== 'undefined') {
        VibeRelayUi.renderModeBadge();
        VibeRelayUi.refreshHostRelayInfo();
      }
    }

    function closeSettingsModal() {
      if (!els.settingsModal) return;
      els.settingsModal.classList.add('hidden');
      state.settingsView = 'main';
    }

    els.btnSidebarSettings?.addEventListener('click', () => openSettingsModal('main'));
    els.btnSettingsArchived?.addEventListener('click', () => setSettingsView('archived'));
    els.btnSettingsSecurity?.addEventListener('click', () => setSettingsView('security'));
    $('btn-settings-muse')?.addEventListener('click', () => setSettingsView('muse'));
    els.btnSettingsBack?.addEventListener('click', () => setSettingsView('main'));
    els.archivedSearch?.addEventListener('input', scheduleArchivedSearch);
    $('btn-settings-close')?.addEventListener('click', closeSettingsModal);
    els.settingsModal?.addEventListener('click', (e) => {
      if (e.target === els.settingsModal) closeSettingsModal();
    });

    $('btn-logout').addEventListener('click', async () => {
      closeSettingsModal();
      closeSidebar();
      state.manualClose = true;
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
      clearWsTimers();
      const isRelay = typeof VibeTransport !== 'undefined' && VibeTransport.getMode() === 'relay';
      if (isRelay) {
        if (state.ws) {
          try { state.ws.close(); } catch (_) {}
          state.ws = null;
        }
        if (typeof VibeRelay !== 'undefined') VibeRelay.clearCredentials();
        VibeTransport.resetConfig();
        if (typeof VibeRelayUi !== 'undefined') VibeRelayUi.renderModeBadge();
        if (typeof VibeRelayAuth !== 'undefined') VibeRelayAuth.refreshRelayPasskeyAvailability();
        showOfflineOverlay('已退出中继连接，请使用 Passkey 或手机扫码重新连接。', { rejected: true });
        return;
      }
      await apiFetch('/api/logout', { method: 'POST', credentials: 'same-origin' });
      if (state.ws) {
        try { state.ws.close(); } catch (_) {}
        state.ws = null;
      }
      showAuthOverlay();
    });

