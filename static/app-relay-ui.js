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
          const urlInput = byId('relay-url-input');
          if (urlInput && st.relay_url && typeof VibeTransport !== 'undefined' && VibeTransport.getMode() === 'direct') {
            const pubHttp = String(st.relay_url).replace(/^wss:/i, 'https:').replace(/^ws:/i, 'http:').replace(/\/relay\/host\/?$/, '');
            if (pubHttp) urlInput.value = pubHttp;
          }

          const cRes = await apiFetch('/api/relay/clients', { credentials: 'same-origin' });
          if (!cRes.ok || !listEl) return;
          const cData = await cRes.json();
          const clients = Array.isArray(cData.clients) ? cData.clients : [];
          listEl.innerHTML = '';
          const activeClients = clients.filter((c) => !c.revoked);
          const revokedClients = clients.filter((c) => c.revoked);

          const buildRow = (cli) => {
            const row = document.createElement('div');
            row.className = 'flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border border-border/70 bg-bg/70';
            const rel = typeof formatRelativeTime === 'function' && cli.last_seen_at ? formatRelativeTime(cli.last_seen_at) : '';
            const statusText = cli.revoked
              ? `已吊销${rel ? ` · ${rel}` : ''}`
              : (cli.online ? '在线' : `离线${rel ? ` · ${rel}` : ''}`);
            const statusCls = cli.revoked ? 'text-rose-400' : (cli.online ? 'text-emerald-400' : 'text-slate-400');
            const titleText = cli.label ? `${escapeHtml(cli.label)}` : escapeHtml(cli.client_id);
            const subId = cli.label ? `<span class="font-mono text-[10px] text-slate-500 ml-1">${escapeHtml(cli.client_id)}</span>` : '';
            row.innerHTML = `
              <div class="min-w-0">
                <div class="text-[11px] text-slate-200 truncate">${titleText}${subId}</div>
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
                  if (typeof showToast === 'function') showToast(`已吊销客户端 ${cli.label || cli.client_id}`);
                  refreshHostRelayInfo();
                } else if (typeof showToast === 'function') {
                  showToast('吊销客户端失败', true);
                }
              });
              row.appendChild(btn);
            }
            return row;
          };

          if (!activeClients.length && !revokedClients.length) {
            listEl.innerHTML = '<div class="text-[11px] text-slate-500">暂无已连接客户端</div>';
            return;
          }
          if (!activeClients.length) {
            const empty = document.createElement('div');
            empty.className = 'text-[11px] text-slate-500';
            empty.textContent = '暂无活跃客户端';
            listEl.appendChild(empty);
          } else {
            activeClients.forEach((cli) => listEl.appendChild(buildRow(cli)));
          }

          if (revokedClients.length) {
            const details = document.createElement('details');
            details.className = 'rounded-lg border border-border/50 bg-bg/40 p-2';
            const summary = document.createElement('summary');
            summary.className = 'flex items-center justify-between gap-2 cursor-pointer text-[11px] text-slate-400 select-none list-none';
            summary.innerHTML = `<span>已吊销设备 (${revokedClients.length})</span>`;
            const purgeBtn = document.createElement('button');
            purgeBtn.type = 'button';
            purgeBtn.className = 'px-2 py-0.5 rounded border border-border bg-card hover:bg-rose-950/60 hover:text-rose-200 text-[10px] text-slate-300 transition';
            purgeBtn.textContent = '清空';
            purgeBtn.addEventListener('click', async (e) => {
              e.preventDefault();
              e.stopPropagation();
              const r = await apiFetch('/api/relay/clients/purge-revoked', { method: 'POST', credentials: 'same-origin' });
              if (r.ok) {
                if (typeof showToast === 'function') showToast('已清空所有已吊销设备记录');
                refreshHostRelayInfo();
              } else if (typeof showToast === 'function') {
                showToast('清空失败', true);
              }
            });
            summary.appendChild(purgeBtn);
            details.appendChild(summary);
            const inner = document.createElement('div');
            inner.className = 'mt-2 space-y-1.5';
            revokedClients.forEach((cli) => inner.appendChild(buildRow(cli)));
            details.appendChild(inner);
            listEl.appendChild(details);
          }
        } catch (_) {
          hostBox.classList.add('hidden');
        }
      }

      function bindEvents() {
        const btnDisconnect = byId('btn-relay-disconnect');
        const btnSettings = byId('btn-sidebar-settings') || byId('btn-settings');
        const btnShowPair = byId('btn-offline-show-pair');
        const pairBox = byId('offline-relay-pair-box');

        if (btnShowPair && pairBox) {
          btnShowPair.addEventListener('click', () => {
            pairBox.classList.remove('hidden');
            btnShowPair.classList.add('hidden');
          });
        }

        if (btnSettings) {
          btnSettings.addEventListener('click', () => {
            renderModeBadge();
            refreshHostRelayInfo();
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
