    const relayPage = document.body.dataset.vibeoneRelay === '1';
    if (relayPage) {
      ($('settings-security-section') || els.btnSettingsSecurity)?.classList.add('hidden');
      $('settings-account-section')?.classList.remove('hidden');
      $('settings-account-logout')?.classList.remove('hidden');
    } else {
      $('settings-muse-entry')?.remove();
      $('settings-muse-view')?.remove();
    }

    function setSettingsView(view) {
      if ((!relayPage && view === 'muse') || (relayPage && view === 'security')) view = 'main';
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
          : (isSecurity ? '工作设备绑定' : (isMuse ? 'Muse 远程连接' : '设置'));
      }
      if (els.settingsModalSubtitle) {
        els.settingsModalSubtitle.textContent = isArchived
          ? '点击可查看会话，或恢复到左侧列表'
          : (isSecurity ? '管理工作设备绑定与远程授权' : (isMuse ? '自助生成专属 Base URL 与 API Key' : '会话管理、推送通知与账号安全'));
      }
      if (isArchived) {
        renderArchivedSessionsList();
      } else if (isSecurity) {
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
      if (typeof VibeMuseSettings !== 'undefined') VibeMuseSettings.syncEntryVisibility();
      if (typeof window.VibeAccountEntry?.refreshSummary === 'function') window.VibeAccountEntry.refreshSummary();
      setSettingsView(view);
      els.settingsModal.classList.remove('hidden');
      if (typeof VibeRelayUi !== 'undefined') {
        VibeRelayUi.renderModeBadge();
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
    $('btn-settings-close')?.addEventListener('click', closeSettingsModal);
    els.settingsModal?.addEventListener('click', (e) => {
      if (e.target === els.settingsModal) closeSettingsModal();
    });

    $('btn-logout').addEventListener('click', async () => {
      if (!relayPage) return;
      closeSettingsModal();
      closeSidebar();
      if (window.VibeAccountWorkspace?.signedIn) return window.VibeAccountWorkspace.logout();
      state.manualClose = true;
      state.ws?.close();
      VibeRelay.clearCredentials();
      VibeTransport.resetConfig();
      location.reload();
    });
