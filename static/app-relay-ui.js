    // =========================================================================
    // Settings Panel UI: E2EE Relay Pairing, Mode Switch & Client Revocation
    // =========================================================================
    const VibeRelayUi = (() => {
      function byId(id) {
        return typeof document !== 'undefined' ? document.getElementById(id) : null;
      }

      function renderModeBadge() {
        const badge = byId('relay-mode-badge');
        const urlInput = byId('relay-url-input');
        if (!badge || typeof VibeTransport === 'undefined') return;

        const cfg = VibeTransport.getConfig();
        const isRelay = cfg.mode === 'relay';
        badge.textContent = isRelay ? `加密中继 (${cfg.deviceId || '已配对'})` : '本地直连 (Direct)';
        badge.className = isRelay
          ? 'px-2 py-0.5 rounded-full text-[11px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/35'
          : 'px-2 py-0.5 rounded-full text-[11px] bg-slate-700/60 text-slate-300 border border-border';
        if (urlInput && !urlInput.value) {
          urlInput.value = cfg.relayUrl || (typeof location !== 'undefined' ? location.origin : '');
        }
      }

      let bindingBusy = false;
      let bindingTimer;
      async function refreshBinding(hostBox, action = 'status', target = '') {
        if (bindingBusy) return;
        bindingBusy = true;
        clearTimeout(bindingTimer);
        const t = text => document.documentElement.lang === 'en'
          ? window.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN[text] || text : text;
        let card = byId('host-account-binding');
        if (!card) {
          card = document.createElement('section');
          card.id = 'host-account-binding';
          card.className = 'space-y-2 border-b border-border pb-3 text-xs text-slate-300';
          card.dataset.i18nSkip = '1';
          const endpointBox = byId('host-relay-endpoint');
          if (endpointBox) endpointBox.after(card);
          else hostBox.prepend(card);
        }
        function add(tag, text, cls = '') {
          const node = document.createElement(tag);
          node.className = cls;
          node.textContent = text;
          card.append(node);
          return node;
        }
        function button(label, name, handler, primary = false) {
          const btn = add('button', t(label), 'rounded-lg px-3 py-2 mr-2 font-medium ' +
            (primary ? 'bg-blue-600 text-white' : 'border border-border bg-bg'));
          btn.type = 'button';
          btn.dataset.bindingAction = name;
          btn.onclick = handler;
        }
        const run = (name, id) => refreshBinding(hostBox, name, id);
        card.querySelectorAll('button').forEach(b => b.disabled = true);
        try {
          const res = await window.fetch('/api/relay/binding/' + action, {
            method: 'POST', credentials: 'same-origin', cache: 'no-store',
            headers: {'Content-Type':'application/json'}, body: JSON.stringify({target}),
          });
          if (!res.ok) throw Error();
          const data = await res.json();
          if (data.code) {
            bindingTimer = setTimeout(() => {
              if (!byId('settings-modal')?.classList.contains('hidden')) run('status', data.request_id);
            }, 2000);
            if (card.dataset.pending === data.request_id) {
              card.firstElementChild.textContent = t('工作设备绑定') + ' · ' + t(data.connected ? '在线' : '离线');
              card.querySelectorAll('button').forEach(b => b.disabled = false);
              return;
            }
          }
          card.dataset.pending = data.request_id || '';
          card.replaceChildren();
          if (data.unbound_locally) {
            add('p', t('本机已解绑，请在手机上检查并移除旧设备。'));
            button('刷新设备', 'status', () => run('status'));
            return;
          }
          add('div', t('工作设备绑定') + ' · ' + t(data.connected ? '在线' : '离线'), 'font-medium text-white');
          if (data.bound) {
            add('p', data.email, 'break-all text-emerald-300');
            add('p', t('同一账号登录的手机或浏览器均可直接连接本机。'), 'text-slate-400');
            button('解绑', 'unbind', () => {
              if (window.confirm(t('确认解除本机与该账号的绑定？'))) run('unbind', data.binding_id);
            });
          } else if (data.code) {
            add('p', t('用手机在「设置 → Relay 账号中心 → 添加设备」中扫码或输入授权码。请勿分享给他人。'));
            if (data.svg) {
              const img = add('img', '', 'mx-auto rounded-lg');
              img.width = img.height = 220;
              img.alt = t('工作设备绑定');
              img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(data.svg);
            }
            add('div', data.code, 'font-mono text-lg text-center select-all text-emerald-300');
            add('p', t('有效期至') + ' ' + new Date(data.expires_at * 1000).toLocaleTimeString(), 'text-center');
            button('重新生成', 'start', () => run('start', data.request_id));
            button('取消', 'cancel', () => run('cancel', data.request_id));
          } else {
            add('p', t('绑定后，登录同一账号的手机或浏览器即可远程访问本机工作台。'));
            button('绑定账号', 'start', () => run('start'), true);
          }
        } catch (_) {
          delete card.dataset.pending;
          card.replaceChildren();
          add('p', t('绑定操作失败，请刷新并检查中继连接。'));
          button('刷新设备', 'status', () => run('status'));
        } finally {
          bindingBusy = false;
        }
      }

      function renderReadOnlyRelayInfo(hostBox, st) {
        const t = text => document.documentElement.lang === 'en'
          ? window.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN[text] || text : text;
        const rawUrl = String(st?.relay_url || '').trim();
        const pubUrl = String(st?.public_url || '').trim();
        const isLocalRelay = /^wss?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::|\/|$)/i.test(rawUrl);
        const displayUrl = (isLocalRelay && pubUrl ? pubUrl : rawUrl)
          .replace(/^wss:/i, 'https:').replace(/^ws:/i, 'http:').replace(/\/relay\/host\/?$/, '')
          || 'https://vibeone.rokilai.online';
        let box = byId('host-relay-endpoint');
        if (!box) {
          box = document.createElement('section');
          box.id = 'host-relay-endpoint';
          box.className = 'space-y-1 border-b border-border pb-3 text-xs text-slate-300';
          box.dataset.i18nSkip = '1';
          hostBox.prepend(box);
        }
        box.replaceChildren();
        const title = document.createElement('div');
        title.className = 'font-medium text-white';
        title.textContent = t('中继服务地址');
        const val = document.createElement('div');
        val.className = 'font-mono text-[11px] text-emerald-300 break-all select-all';
        val.textContent = displayUrl.replace(/^https?:\/\//i, '');
        const hint = document.createElement('p');
        hint.className = 'text-[11px] text-slate-400';
        hint.textContent = t('如需自建中继服务，请修改 .env 中的 VIBEONE_RELAY_URL 后重启服务。');
        box.append(title, val, hint);
      }

      async function refreshHostRelayInfo() {
        const hostBox = byId('relay-host-box');
        const codeEl = byId('relay-host-pair-code');
        const devEl = byId('relay-host-device-id');
        const listEl = byId('relay-clients-list');
        if (!hostBox || document.body.dataset.vibeoneRelay === '1') return;
        const isLoopbackDirect = typeof VibeTransport !== 'undefined' && VibeTransport.getMode() === 'direct'
          && ['127.0.0.1','localhost','[::1]'].includes(location.hostname);
        try {
          const res = await apiFetch('/api/relay/status', { credentials: 'same-origin' });
          if (!res.ok) {
            hostBox.classList.add('hidden');
            return;
          }
          const st = await res.json();
          if (!st.enabled) {
            hostBox.classList.remove('hidden');
            byId('host-relay-endpoint')?.remove();
            const note = byId('relay-disabled-note') || document.createElement('p');
            note.id = 'relay-disabled-note';
            note.textContent = '本机已禁用中继服务，如需启用请检查 .env 中的 VIBEONE_RELAY_URL。';
            hostBox.prepend(note);
            return;
          }
          byId('relay-disabled-note')?.remove();
          hostBox.classList.remove('hidden');
          if (isLoopbackDirect) {
            renderReadOnlyRelayInfo(hostBox, st);
            refreshBinding(hostBox);
          }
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
        renderModeBadge();
        installRelayImageHydrator();
      }

      function isRelayProtectedAssetSrc(rawSrc) {
        const s = String(rawSrc || '');
        return s.startsWith('/uploads/') || s.startsWith('/api/fs/file/raw') || s.startsWith('/relay/muse/uploads/');
      }

      function hydrateSingleImage(img) {
        if (!img || img.tagName !== 'IMG') return;
        if (typeof VibeTransport === 'undefined' || VibeTransport.getMode() !== 'relay') return;
        const rawSrc = img.dataset.relayOrigSrc || img.getAttribute('src') || '';
        if (!isRelayProtectedAssetSrc(rawSrc)) return;
        if (img.dataset.relayHydrated === rawSrc) return;
        img.dataset.relayOrigSrc = rawSrc;
        img.dataset.relayHydrated = rawSrc;
        if (rawSrc.startsWith('/relay/muse/uploads/') && typeof VibeRelayMuse !== 'undefined' && VibeRelayMuse.resolveAssetUrl) {
          const resolved = VibeRelayMuse.resolveAssetUrl(rawSrc);
          if (resolved) img.src = resolved;
          return;
        }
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

      if (typeof document !== 'undefined') {
        bindEvents();
      }

      return { renderModeBadge, refreshHostRelayInfo };
    })();
