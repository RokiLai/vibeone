    // =========================================================================
    // Settings Panel UI: E2EE Relay Pairing, Mode Switch & Client Revocation
    // =========================================================================
    const VibeRelayUi = (() => {
      function byId(id) {
        return typeof document !== 'undefined' ? document.getElementById(id) : null;
      }

      function renderModeBadge() {
        const badge = byId('relay-mode-badge');
        const btnDisconnect = byId('btn-relay-disconnect');
        const urlInput = byId('relay-url-input');
        if (!badge || typeof VibeTransport === 'undefined') return;

        const cfg = VibeTransport.getConfig();
        const isRelay = cfg.mode === 'relay';
        badge.textContent = isRelay ? `加密中继 (${cfg.deviceId || '已配对'})` : '本地直连 (Direct)';
        badge.className = isRelay
          ? 'px-2 py-0.5 rounded-full text-[11px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/35'
          : 'px-2 py-0.5 rounded-full text-[11px] bg-slate-700/60 text-slate-300 border border-border';
        if (btnDisconnect) btnDisconnect.classList.toggle('hidden', !isRelay);
        if (urlInput && !urlInput.value) {
          urlInput.value = cfg.relayUrl || (typeof location !== 'undefined' ? location.origin : '');
        }
      }

      async function refreshHostRelayInfo() {
        const hostBox = byId('relay-host-box');
        const codeEl = byId('relay-host-pair-code');
        const devEl = byId('relay-host-device-id');
        const listEl = byId('relay-clients-list');
        if (!hostBox) return;
        try {
          const res = await apiFetch('/api/relay/status', { credentials: 'same-origin' });
          if (!res.ok) {
            hostBox.classList.add('hidden');
            return;
          }
          const st = await res.json();
          if (!st.enabled) {
            hostBox.classList.add('hidden');
            return;
          }
          hostBox.classList.remove('hidden');
          if (devEl) devEl.textContent = st.device_id || '-';
          if (codeEl) codeEl.textContent = st.pair_code || (st.connected ? '生成中...' : '未连接中继');

          const cRes = await apiFetch('/api/relay/clients', { credentials: 'same-origin' });
          if (!cRes.ok || !listEl) return;
          const cData = await cRes.json();
          const clients = Array.isArray(cData.clients) ? cData.clients : [];
          listEl.innerHTML = '';
          if (!clients.length) {
            listEl.innerHTML = '<div class="text-[11px] text-slate-500">暂无已配对客户端</div>';
            return;
          }
          clients.forEach((cli) => {
            const row = document.createElement('div');
            row.className = 'flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border border-border/70 bg-bg/70';
            const statusText = cli.revoked ? '已吊销' : (cli.online ? '在线' : '离线');
            const statusCls = cli.revoked ? 'text-rose-400' : (cli.online ? 'text-emerald-400' : 'text-slate-400');
            row.innerHTML = `
              <div class="min-w-0">
                <div class="font-mono text-[11px] text-slate-200 truncate">${escapeHtml(cli.client_id)}</div>
                <div class="text-[10px] ${statusCls}">${statusText}</div>
              </div>
            `;
            if (!cli.revoked) {
              const btn = document.createElement('button');
              btn.type = 'button';
              btn.className = 'px-2 py-1 rounded-lg border border-rose-500/35 bg-rose-950/40 hover:bg-rose-950/70 text-[11px] text-rose-300 shrink-0';
              btn.textContent = '吊销';
              btn.addEventListener('click', async () => {
                const r = await apiFetch(`/api/relay/clients/${encodeURIComponent(cli.client_id)}/revoke`, {
                  method: 'POST',
                  credentials: 'same-origin',
                });
                if (r.ok) {
                  if (typeof showToast === 'function') showToast(`已吊销客户端 ${cli.client_id}`);
                  refreshHostRelayInfo();
                } else if (typeof showToast === 'function') {
                  showToast('吊销客户端失败', true);
                }
              });
              row.appendChild(btn);
            }
            listEl.appendChild(row);
          });
        } catch (_) {
          hostBox.classList.add('hidden');
        }
      }

      function bindEvents() {
        const btnPair = byId('btn-relay-pair');
        const btnDisconnect = byId('btn-relay-disconnect');
        const btnRefreshCode = byId('btn-relay-refresh-code');
        const btnSettings = byId('btn-settings');
        const offlineUrlInput = byId('offline-relay-url');
        const offlineCodeInput = byId('offline-relay-code');
        const btnOfflinePair = byId('btn-offline-relay-pair');
        const offlineErr = byId('offline-relay-error');

        if (offlineUrlInput && !offlineUrlInput.value && typeof location !== 'undefined') {
          offlineUrlInput.value = location.origin;
        }

        if (btnOfflinePair) {
          btnOfflinePair.addEventListener('click', async () => {
            const url = (offlineUrlInput?.value || (typeof location !== 'undefined' ? location.origin : '')).trim();
            const code = (offlineCodeInput?.value || '').trim();
            if (!url || !code) {
              if (offlineErr) {
                offlineErr.textContent = '请输入中继地址和配对码';
                offlineErr.classList.remove('hidden');
              }
              return;
            }
            btnOfflinePair.disabled = true;
            if (offlineErr) offlineErr.classList.add('hidden');
            try {
              await VibeRelay.pairWithCode(url, code);
              renderModeBadge();
              if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
            } catch (err) {
              if (offlineErr) {
                offlineErr.textContent = err?.message || '配对失败，请确认配对码未过期';
                offlineErr.classList.remove('hidden');
              }
            } finally {
              btnOfflinePair.disabled = false;
            }
          });
        }

        if (btnSettings) {
          btnSettings.addEventListener('click', () => {
            renderModeBadge();
            refreshHostRelayInfo();
          });
        }

        if (btnPair) {
          btnPair.addEventListener('click', async () => {
            const url = (byId('relay-url-input')?.value || '').trim();
            const code = (byId('relay-code-input')?.value || '').trim();
            if (!url || !code) {
              if (typeof showToast === 'function') showToast('请输入中继地址和配对码', true);
              return;
            }
            btnPair.disabled = true;
            try {
              await VibeRelay.pairWithCode(url, code);
              renderModeBadge();
              if (typeof showToast === 'function') showToast('中继配对成功，正在重连...');
              if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
            } catch (err) {
              if (typeof showToast === 'function') showToast(err?.message || '配对失败', true);
            } finally {
              btnPair.disabled = false;
            }
          });
        }

        if (btnDisconnect) {
          btnDisconnect.addEventListener('click', () => {
            if (typeof VibeRelay !== 'undefined') VibeRelay.disconnect();
            if (typeof VibeTransport !== 'undefined') VibeTransport.resetConfig();
            renderModeBadge();
            if (typeof showToast === 'function') showToast('已切回本地直连模式');
            if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
          });
        }

        if (btnRefreshCode) {
          btnRefreshCode.addEventListener('click', async () => {
            const res = await apiFetch('/api/relay/pair-code/refresh', {
              method: 'POST',
              credentials: 'same-origin',
            });
            if (res.ok) {
              setTimeout(refreshHostRelayInfo, 400);
              if (typeof showToast === 'function') showToast('已请求刷新配对码');
            } else if (typeof showToast === 'function') {
              showToast('刷新配对码失败', true);
            }
          });
        }

        renderModeBadge();
        installRelayImageHydrator();
      }

      function isRelayProtectedAssetSrc(rawSrc) {
        const s = String(rawSrc || '');
        return s.startsWith('/uploads/') || s.startsWith('/api/fs/file/raw');
      }

      function hydrateSingleImage(img) {
        if (!img || img.tagName !== 'IMG') return;
        if (typeof VibeTransport === 'undefined' || VibeTransport.getMode() !== 'relay') return;
        const rawSrc = img.dataset.relayOrigSrc || img.getAttribute('src') || '';
        if (!isRelayProtectedAssetSrc(rawSrc)) return;
        if (img.dataset.relayHydrated === rawSrc) return;
        img.dataset.relayOrigSrc = rawSrc;
        img.dataset.relayHydrated = rawSrc;
        VibeTransport.fetchAssetBlobUrl(rawSrc)
          .then((blobUrl) => {
            if (img.dataset.relayOrigSrc === rawSrc) img.src = blobUrl;
          })
          .catch(() => {
            delete img.dataset.relayHydrated;
          });
      }

      function installRelayImageHydrator() {
        if (typeof MutationObserver === 'undefined' || typeof document === 'undefined' || !document.body) return;
        const scan = (root) => {
          if (!root) return;
          if (root.tagName === 'IMG') hydrateSingleImage(root);
          else if (typeof root.querySelectorAll === 'function') {
            root.querySelectorAll('img').forEach(hydrateSingleImage);
          }
        };
        const obs = new MutationObserver((mutations) => {
          if (typeof VibeTransport === 'undefined' || VibeTransport.getMode() !== 'relay') return;
          mutations.forEach((m) => {
            if (m.type === 'attributes' && m.attributeName === 'src') {
              hydrateSingleImage(m.target);
            } else if (m.addedNodes && m.addedNodes.length) {
              m.addedNodes.forEach((n) => {
                if (n && n.nodeType === 1) scan(n);
              });
            }
          });
        });
        obs.observe(document.body, {
          childList: true,
          subtree: true,
          attributes: true,
          attributeFilter: ['src'],
        });
      }

      async function maybeAutoPairFromUrl() {
        if (typeof location === 'undefined' || typeof URLSearchParams === 'undefined') return false;
        const params = new URLSearchParams(location.search || '');
        const code = (params.get('relay_code') || '').trim();
        if (!code) return false;
        const relayUrl = (params.get('relay_url') || location.origin).trim();
        try {
          await VibeRelay.pairWithCode(relayUrl, code);
          renderModeBadge();
          params.delete('relay_code');
          params.delete('relay_url');
          const nextQs = params.toString();
          const cleanUrl = `${location.pathname}${nextQs ? `?${nextQs}` : ''}${location.hash || ''}`;
          if (typeof history !== 'undefined' && typeof history.replaceState === 'function') {
            history.replaceState(null, '', cleanUrl);
          }
          return true;
        } catch (_) {
          return false;
        }
      }

      if (typeof document !== 'undefined') {
        bindEvents();
      }

      return { renderModeBadge, refreshHostRelayInfo, maybeAutoPairFromUrl };
    })();
