    // =========================================================================
    // PWA Web Push Notifications (iOS 16.4+ Home Screen PWA / Android / Desktop)
    // =========================================================================
    const pushState = {
      swReg: null,
      publicKey: '',
      subscribed: false,
      backendSupported: false,
      pendingDeepLinkSid: new URLSearchParams(location.search).get('session') || '',
      pendingDeepLinkProfile: new URLSearchParams(location.search).get('profile') || '',
    };

    function isRelayAccountPushMode() {
      return document.body?.dataset?.vibeoneRelay === '1' && Boolean(window.VibeAccountWorkspace);
    }

    function pushApiFetch(subpath, init) {
      if (isRelayAccountPushMode()) {
        return fetch(`/relay/v2/push${subpath}`, Object.assign({ credentials: 'same-origin' }, init || {}));
      }
      return apiFetch(`/api/push${subpath}`, Object.assign({ credentials: 'same-origin' }, init || {}));
    }

    async function handleOpenSessionDeepLink(targetSid, targetProfile, targetDeviceId = '', targetCloud = false) {
      if (isRelayAccountPushMode()) {
        if (targetCloud || targetProfile === 'muse') {
          await window.VibeAccountWorkspace.switchToMuse(targetSid || '');
          return;
        }
        const curDeviceId = window.VibeAccountWorkspace.credential?.deviceId || '';
        if (targetDeviceId && targetDeviceId !== curDeviceId && typeof window.createDevicesApi === 'function') {
          try {
            const res = await window.createDevicesApi().list();
            const devices = Array.isArray(res && res.devices) ? res.devices : [];
            const found = devices.find(d => (d.host_id === targetDeviceId || d.binding_id === targetDeviceId) && d.online);
            if (found) {
              await window.VibeAccountWorkspace.switchDevice(found.binding_id, targetProfile || '', targetSid || '');
              return;
            }
          } catch (_) {}
        }
      }
      if (targetProfile === 'muse' && !window.VibeAccountWorkspace) return;
      if (targetProfile && targetProfile !== state.currentProfile) {
        await switchProfile(targetProfile);
      }
      if (targetSid && targetSid !== state.currentSessionId) {
        state.switchingToProfile = '';
        state.switchingToSessionId = targetSid;
        if (!sendWs({ type: 'switch_session', session_id: targetSid })) {
          state.switchingToProfile = '';
          state.switchingToSessionId = '';
        }
      } else {
        requestSnapshotSync(true);
      }
    }

    function urlBase64ToUint8Array(base64String) {
      const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
      const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
      const rawData = atob(base64);
      const outputArray = new Uint8Array(rawData.length);
      for (let i = 0; i < rawData.length; i += 1) {
        outputArray[i] = rawData.charCodeAt(i);
      }
      return outputArray;
    }

    function updatePushUi() {
      const supportedBrowser = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
      if (!supportedBrowser) {
        els.pushToggleLabel.textContent = '仅主屏幕PWA支持推送';
        els.btnPushToggle.className = 'flex-1 min-w-0 px-3 py-2 rounded-xl border border-border/60 bg-bg text-slate-500 flex items-center justify-center gap-1.5 transition';
        els.btnPushTest.classList.add('hidden');
        return;
      }
      if (pushState.subscribed) {
        els.pushToggleLabel.textContent = '推送已开启';
        els.btnPushToggle.className = 'flex-1 min-w-0 px-3 py-2 rounded-xl border border-emerald-500/45 bg-emerald-500/15 hover:bg-emerald-500/20 text-emerald-300 flex items-center justify-center gap-1.5 transition';
        els.btnPushTest.classList.remove('hidden');
      } else {
        els.pushToggleLabel.textContent = Notification.permission === 'denied' ? '推送已被系统禁用' : '开启推送通知';
        els.btnPushToggle.className = 'flex-1 min-w-0 px-3 py-2 rounded-xl border border-border bg-bg hover:bg-card active:scale-[0.99] text-slate-300 flex items-center justify-center gap-1.5 transition';
        els.btnPushTest.classList.add('hidden');
      }
    }

    async function initWebPush() {
      updatePushUi();
      if (!('serviceWorker' in navigator)) return;
      try {
        pushState.swReg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
        navigator.serviceWorker.addEventListener('message', (ev) => {
          const data = ev.data || {};
          if (data.type === 'open_session') {
            handleOpenSessionDeepLink(
              data.session_id || '',
              data.profile || '',
              data.device_id || '',
              Boolean(data.cloud)
            );
          }
        });
      } catch (_) {
        return;
      }

      try {
        const res = await pushApiFetch('/config');
        if (res.ok) {
          const cfg = await res.json();
          pushState.backendSupported = Boolean(cfg.supported);
          pushState.publicKey = cfg.public_key || '';
        }
      } catch (_) {}

      if (pushState.swReg && 'PushManager' in window) {
        try {
          const existingSub = await pushState.swReg.pushManager.getSubscription();
          pushState.subscribed = Boolean(existingSub);
          if (existingSub && pushState.backendSupported) {
            // Re-sync subscription with server silently on boot
            const subJson = existingSub.toJSON();
            if (subJson?.endpoint && subJson?.keys) {
              pushApiFetch('/subscribe', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ endpoint: subJson.endpoint, keys: subJson.keys }),
              }).catch(() => {});
            }
          }
        } catch (_) {}
      }
      updatePushUi();
    }

    async function togglePushSubscription() {
      const supportedBrowser = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
      if (!supportedBrowser) {
        showToast('iOS 需先将本页「添加到主屏幕」，再从桌面图标打开后开启推送', true);
        return;
      }
      if (!pushState.backendSupported || !pushState.publicKey) {
        showToast('后端推送服务未就绪，请先重启后端服务', true);
        return;
      }
      if (!pushState.swReg) {
        pushState.swReg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
      }
      await navigator.serviceWorker.ready;

      if (pushState.subscribed) {
        try {
          const sub = await pushState.swReg.pushManager.getSubscription();
          if (sub) {
            const endpoint = sub.endpoint;
            await sub.unsubscribe();
            await pushApiFetch('/unsubscribe', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ endpoint }),
            });
          }
          pushState.subscribed = false;
          updatePushUi();
          showToast('已关闭推送通知');
        } catch (_) {
          showToast('关闭推送失败', true);
        }
        return;
      }

      try {
        const perm = await Notification.requestPermission();
        if (perm !== 'granted') {
          updatePushUi();
          showToast('未授予通知权限，请在系统设置中允许通知', true);
          return;
        }
        const prevSub = await pushState.swReg.pushManager.getSubscription();
        if (prevSub) {
          try { await prevSub.unsubscribe(); } catch (_) {}
        }
        const sub = await pushState.swReg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(pushState.publicKey),
        });
        const subJson = sub.toJSON();
        const res = await pushApiFetch('/subscribe', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ endpoint: subJson.endpoint, keys: subJson.keys }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          showToast(err.detail || '订阅推送失败', true);
          return;
        }
        pushState.subscribed = true;
        updatePushUi();
        showToast('推送通知已开启！可点「测试」验证');
      } catch (err) {
        showToast(`开启推送失败: ${err?.message || '请确认使用 HTTPS 访问'}`, true);
      }
    }

    els.btnPushToggle.addEventListener('click', togglePushSubscription);
    els.btnPushTest.addEventListener('click', async () => {
      try {
        const res = await pushApiFetch('/test', { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.sent > 0) {
          showToast('测试通知已发送，请查看系统通知栏');
        } else {
          showToast(data.detail || '发送失败，请重新开启推送订阅', true);
        }
      } catch (_) {
        showToast('测试推送请求失败', true);
      }
    });

    // =========================================================================
    function showOfflineOverlay(detail = '', opts = {}) {
      els.authOverlay.classList.add('hidden');
      const isPairedRelay = typeof VibeTransport !== 'undefined'
        && VibeTransport.getMode() === 'relay'
        && typeof VibeRelay !== 'undefined'
        && Boolean(VibeRelay.loadCredentials && VibeRelay.loadCredentials());
      const rejected = Boolean(opts && opts.rejected);
      if (els.offlineOverlay) {
        if (els.offlineDetail) {
          if (rejected) {
            els.offlineDetail.textContent = detail || '设备授权已失效，请重新登录中继账号。';
          } else if (isPairedRelay) {
            const devId = VibeTransport.getConfig().deviceId || '';
            els.offlineDetail.textContent = detail || `已连接本机${devId ? `（${devId}）` : ''}，正在等待本机上线或网络恢复，无需重新验证。`;
          } else {
            els.offlineDetail.textContent = detail || (
              navigator.onLine === false
                ? '当前设备已断网，恢复网络连接后将自动重连。'
                : '无法连接到 VibeOne 服务器，请检查网络或服务状态后重试。'
            );
          }
        }
        els.offlineOverlay.classList.remove('hidden');
      }
      if (els.connDot) {
        els.connDot.className = 'w-2 h-2 rounded-full bg-rose-500 shrink-0';
      }
    }

    function hideOfflineOverlay() {
      if (els.offlineOverlay) els.offlineOverlay.classList.add('hidden');
    }

    function showAuthOverlay(errorMsg = '') {
      if (window.VibeAccountWorkspace?.signedIn) return window.VibeAccountWorkspace.leave();
      showOfflineOverlay(errorMsg);
    }

    let _bootingAuth = false;
    async function checkAuthAndBoot() {
      if (_bootingAuth) return;
      if (window.VibeAccountWorkspace && !window.VibeAccountWorkspace.credential &&
          !VibeRelay.loadCredentials()) return;
      _bootingAuth = true;
      if (els.btnOfflineRetry) {
        els.btnOfflineRetry.disabled = true;
        els.btnOfflineRetry.textContent = '正在连接...';
      }
      try {
        const res = await apiFetch('/api/auth/check', { credentials: 'same-origin', cache: 'no-store' });
        if (res.ok) {
          state.booted = true;
          state.manualClose = false;
          hideOfflineOverlay();
          els.authOverlay.classList.add('hidden');
          connectWs();
          initWebPush();
          return;
        }
        if (res.status === 401 || res.status === 403) {
          showAuthOverlay();
          return;
        }
        showOfflineOverlay(`服务器暂时不可用（HTTP ${res.status}），请稍后重试。`);
      } catch (err) {
        showOfflineOverlay('', { rejected: Boolean(err && err.code === 'RELAY_CLIENT_REJECTED') });
      } finally {
        _bootingAuth = false;
        if (els.btnOfflineRetry) {
          els.btnOfflineRetry.disabled = false;
          els.btnOfflineRetry.textContent = '重新连接';
        }
      }
    }

    if (els.btnOfflineRetry) {
      els.btnOfflineRetry.addEventListener('click', () => {
        if (window.VibeAccountWorkspace && !window.VibeAccountWorkspace.credential) location.reload();
        else checkAuthAndBoot();
      });
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('vibeone:relay_host_online', () => {
        if (els.offlineOverlay && !els.offlineOverlay.classList.contains('hidden')) {
          checkAuthAndBoot();
        }
      });
      window.addEventListener('vibeone:relay_rejected', () => {
        showOfflineOverlay('', { rejected: true });
      });
    }
