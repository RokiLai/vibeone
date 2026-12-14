    // =========================================================================
    // Relay Passkey (WebAuthn) & Phone QR Device Approval
    // =========================================================================
    const VibeRelayAuth = (() => {
      const FIXED_RELAY_PUBLIC_URL = 'https://vibeone.rokilai.online';
      let qrPollTimer = null;
      let pendingBindGrant = '';
      let approvingQrToken = '';

      function byId(id) {
        return typeof document !== 'undefined' ? document.getElementById(id) : null;
      }

      function getRelayBase() {
        const inputVal = (byId('offline-relay-url')?.value || '').trim();
        const cfgUrl = typeof VibeTransport !== 'undefined' ? (VibeTransport.getConfig().relayUrl || '') : '';
        const raw = inputVal || cfgUrl || (typeof location !== 'undefined' ? location.origin : '');
        return typeof VibeRelay !== 'undefined' && VibeRelay.normalizeHttpBase
          ? VibeRelay.normalizeHttpBase(raw)
          : raw.replace(/\/+$/, '');
      }

      function canUsePasskey() {
        return Boolean(typeof window !== 'undefined' && window.PublicKeyCredential && navigator.credentials && window.isSecureContext);
      }

      function stopQrPolling() {
        if (qrPollTimer) {
          clearInterval(qrPollTimer);
          qrPollTimer = null;
        }
      }

      async function refreshRelayPasskeyAvailability() {
        const btn = byId('btn-offline-relay-passkey');
        if (!btn) return;
        if (!canUsePasskey()) {
          btn.classList.add('hidden');
          return;
        }
        try {
          const base = getRelayBase();
          const res = await window.fetch(`${base}/relay/passkey/status`, { cache: 'no-store' });
          if (res.ok) {
            const data = await res.json();
            btn.classList.toggle('hidden', !data.enabled);
          } else {
            btn.classList.add('hidden');
          }
        } catch (_) {
          btn.classList.add('hidden');
        }
      }

      function showDevicePicker(base, selectionToken, devices) {
        const box = byId('offline-relay-devices-box');
        const listEl = byId('offline-relay-devices-list');
        const errEl = byId('offline-relay-error');
        if (!box || !listEl) return;
        listEl.innerHTML = '';
        devices.forEach((dev) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'w-full flex items-center justify-between gap-2 px-3 py-2 rounded-xl border border-border/80 bg-surface hover:bg-card text-left transition';
          btn.innerHTML = `
            <div class="min-w-0">
              <div class="text-xs font-medium text-slate-100 truncate">${escapeHtml(dev.device_name || dev.device_id)}</div>
              <div class="font-mono text-[10px] text-slate-400 truncate">${escapeHtml(dev.device_id)}</div>
            </div>
            <span class="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 shrink-0">在线</span>
          `;
          btn.addEventListener('click', async () => {
            btn.disabled = true;
            if (errEl) errEl.classList.add('hidden');
            try {
              const selRes = await window.fetch(`${base}/relay/passkey/select-device`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ selection_token: selectionToken, device_id: dev.device_id }),
              });
              const selData = await selRes.json().catch(() => ({}));
              if (!selRes.ok) throw new Error(selData.detail || '选择设备失败');
              box.classList.add('hidden');
              await VibeRelay.pairWithCredentials({
                relayUrl: base,
                deviceId: selData.device_id,
                hostPubB64: selData.host_pub_b64,
                authTicket: selData.auth_ticket,
              });
              if (typeof VibeRelayUi !== 'undefined') VibeRelayUi.renderModeBadge();
              if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
            } catch (err) {
              if (errEl) {
                errEl.textContent = err?.message || '连接所选电脑失败';
                errEl.classList.remove('hidden');
              }
            } finally {
              btn.disabled = false;
            }
          });
          listEl.appendChild(btn);
        });
        box.classList.remove('hidden');
      }

      async function loginWithRelayPasskey() {
        if (!canUsePasskey()) return;
        const errEl = byId('offline-relay-error');
        const btn = byId('btn-offline-relay-passkey');
        const devBox = byId('offline-relay-devices-box');
        if (errEl) errEl.classList.add('hidden');
        if (devBox) devBox.classList.add('hidden');
        if (btn) btn.disabled = true;
        try {
          const base = getRelayBase();
          const optRes = await window.fetch(`${base}/relay/passkey/login/options`, { method: 'POST' });
          if (!optRes.ok) {
            const e = await optRes.json().catch(() => ({}));
            throw new Error(e.detail || '当前中继尚未绑定 Passkey');
          }
          const opts = await optRes.json();
          opts.challenge = b64urlToBuf(opts.challenge);
          if (Array.isArray(opts.allowCredentials)) {
            opts.allowCredentials = opts.allowCredentials.map((c) => ({ ...c, id: b64urlToBuf(c.id) }));
          }
          const assertion = await navigator.credentials.get({ publicKey: opts });
          if (!assertion) return;

          const verRes = await window.fetch(`${base}/relay/passkey/login/verify`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              id: assertion.id,
              authenticatorData: bufToB64url(assertion.response.authenticatorData),
              clientDataJSON: bufToB64url(assertion.response.clientDataJSON),
              signature: bufToB64url(assertion.response.signature),
            }),
          });
          const data = await verRes.json().catch(() => ({}));
          if (!verRes.ok) throw new Error(data.detail || 'Passkey 验证失败');
          if (typeof VibeRelayMuse !== 'undefined' && VibeRelayMuse.handlePasskeyLoginResult(data, base)) return;
          if (data.select_required && Array.isArray(data.devices) && data.devices.length > 1) {
            showDevicePicker(base, data.selection_token, data.devices);
            return;
          }

          await VibeRelay.pairWithCredentials({
            relayUrl: base,
            deviceId: data.device_id,
            hostPubB64: data.host_pub_b64,
            authTicket: data.auth_ticket,
          });
          if (typeof VibeRelayUi !== 'undefined') VibeRelayUi.renderModeBadge();
          if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
        } catch (err) {
          if (err && err.name === 'NotAllowedError') return;
          if (errEl) {
            errEl.textContent = err?.message || 'Passkey 连接失败';
            errEl.classList.remove('hidden');
          }
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      async function registerRelayPasskey() {
        const btn = byId('btn-relay-passkey-bind');
        if (btn) btn.disabled = true;
        try {
          const grantRes = await apiFetch('/api/relay/passkey/grant', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ public_url: FIXED_RELAY_PUBLIC_URL }),
          });
          const grantData = await grantRes.json().catch(() => ({}));
          if (!grantRes.ok || !grantData.grant_token) {
            throw new Error(grantData.detail || '无法获取本机 Passkey 绑定授权（请确认中继已连接）');
          }
          const originBase = typeof location !== 'undefined' ? location.origin : getRelayBase();
          if (originBase !== FIXED_RELAY_PUBLIC_URL) {
            const bindUrl = `${FIXED_RELAY_PUBLIC_URL}/?relay_bind=${encodeURIComponent(grantData.grant_token)}`;
            const win = typeof window !== 'undefined' ? window.open(bindUrl, '_blank', 'noopener') : null;
            if (!win && typeof location !== 'undefined') location.href = bindUrl;
            if (typeof showToast === 'function') showToast('已打开中继绑定页面，请在新页面点击创建 Passkey');
            return;
          }
          if (!canUsePasskey()) {
            if (typeof showToast === 'function') showToast('当前环境不支持 Passkey（需 HTTPS 域名）', true);
            return;
          }
          const optRes = await window.fetch(`${originBase}/relay/passkey/register/options`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ grant_token: grantData.grant_token }),
          });
          if (!optRes.ok) {
            throw new Error('请在中继公网域名页面打开设置来绑定中继 Passkey');
          }
          const opts = await optRes.json();
          opts.challenge = b64urlToBuf(opts.challenge);
          opts.user.id = b64urlToBuf(opts.user.id);
          if (Array.isArray(opts.excludeCredentials)) {
            opts.excludeCredentials = opts.excludeCredentials.map((c) => ({ ...c, id: b64urlToBuf(c.id) }));
          }
          const cred = await navigator.credentials.create({ publicKey: opts });
          if (!cred) return;

          const verRes = await window.fetch(`${originBase}/relay/passkey/register/verify`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              grant_token: grantData.grant_token,
              id: cred.id,
              attestationObject: bufToB64url(cred.response.attestationObject),
              clientDataJSON: bufToB64url(cred.response.clientDataJSON),
              label: navigator.platform || 'Relay Passkey',
            }),
          });
          const verData = await verRes.json().catch(() => ({}));
          if (!verRes.ok) throw new Error(verData.detail || '绑定中继 Passkey 失败');
          if (typeof showToast === 'function') showToast('中继 Passkey 绑定成功！其他设备可直接刷面容连接');
        } catch (err) {
          if (err && err.name === 'NotAllowedError') return;
          if (err && err.name === 'InvalidStateError') {
            if (typeof showToast === 'function') showToast('当前设备已绑定过中继 Passkey');
            return;
          }
          if (typeof showToast === 'function') showToast(err?.message || '绑定中继 Passkey 失败', true);
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      async function startQrLogin() {
        stopQrPolling();
        const box = byId('offline-relay-qr-box');
        const imgBox = byId('offline-relay-qr-img');
        const statusEl = byId('offline-relay-qr-status');
        const errEl = byId('offline-relay-error');
        if (!box || !imgBox) return;
        if (errEl) errEl.classList.add('hidden');
        try {
          const base = getRelayBase();
          const kp = await VibeCrypto.generateKeypair();
          const clientId = VibeRelay.randId('cli');
          const label = (navigator.platform || 'Browser').slice(0, 40);
          const res = await window.fetch(`${base}/relay/qr/session`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ client_id: clientId, public_key_b64: kp.publicKeyB64, label }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok || !data.qr_token) throw new Error(data.detail || '生成登录二维码失败');

          imgBox.innerHTML = data.svg || '';
          if (statusEl) statusEl.textContent = '请用已绑定的手机扫码并确认授权（2分钟内有效）';
          box.classList.remove('hidden');

          qrPollTimer = setInterval(async () => {
            try {
              const pRes = await window.fetch(`${base}/relay/qr/session/${encodeURIComponent(data.qr_token)}`, { cache: 'no-store' });
              if (!pRes.ok) return;
              const pData = await pRes.json();
              if (pData.status === 'expired') {
                stopQrPolling();
                if (statusEl) statusEl.textContent = '二维码已过期，请重新点击「手机扫码登录」';
                return;
              }
              if (pData.status === 'approved' && pData.device_id && pData.host_pub_b64) {
                stopQrPolling();
                box.classList.add('hidden');
                await VibeRelay.pairWithCredentials({
                  relayUrl: base,
                  deviceId: pData.device_id,
                  hostPubB64: pData.host_pub_b64,
                  keypair: kp,
                  clientId,
                });
                if (typeof VibeRelayUi !== 'undefined') VibeRelayUi.renderModeBadge();
                if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
              }
            } catch (_) {}
          }, 2000);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err?.message || '生成扫码登录失败';
            errEl.classList.remove('hidden');
          }
        }
      }

      async function checkPendingQrApprove() {
        if (typeof location === 'undefined' || typeof URLSearchParams === 'undefined') return false;
        const params = new URLSearchParams(location.search || '');
        const qrToken = (params.get('relay_approve') || '').trim();
        if (!qrToken || approvingQrToken === qrToken) return false;
        approvingQrToken = qrToken;

        const clearParam = () => {
          params.delete('relay_approve');
          const qs = params.toString();
          const clean = `${location.pathname}${qs ? `?${qs}` : ''}${location.hash || ''}`;
          if (typeof history !== 'undefined' && history.replaceState) history.replaceState(null, '', clean);
        };

        try {
          const base = getRelayBase();
          const infoRes = await window.fetch(`${base}/relay/qr/session/${encodeURIComponent(qrToken)}`, { cache: 'no-store' });
          const info = await infoRes.json().catch(() => ({}));
          if (!infoRes.ok || info.status !== 'pending') {
            clearParam();
            if (typeof showToast === 'function') showToast('扫码登录请求已过期或已处理', true);
            return false;
          }
          const modal = byId('relay-qr-approve-modal'), descEl = byId('relay-qr-approve-desc'), errEl = byId('relay-qr-approve-err');
          const btnOk = byId('btn-relay-qr-approve-confirm'), btnCancel = byId('btn-relay-qr-approve-cancel');
          if (!modal || !btnOk || !btnCancel) return false;
          if (descEl) descEl.textContent = `允许新设备（${info.label || info.client_id}）连接到你的本机吗？`;
          if (errEl) { errEl.textContent = ''; errEl.classList.add('hidden'); }
          btnOk.disabled = false; btnOk.textContent = '允许连接';
          modal.classList.remove('hidden');
          return await new Promise((resolve) => {
            const close = (ok) => { modal.classList.add('hidden'); clearParam(); resolve(ok); };
            btnCancel.onclick = () => close(false);
            btnOk.onclick = async () => {
              btnOk.disabled = true; btnOk.textContent = '授权中...';
              if (errEl) errEl.classList.add('hidden');
              try {
                const hostRes = await apiFetch('/api/relay/clients/approve', {
                  method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
                  body: JSON.stringify({ client_id: info.client_id, public_key_b64: info.public_key_b64, label: info.label || '' }),
                });
                const hostData = await hostRes.json().catch(() => ({}));
                if (!hostRes.ok) throw new Error(hostData.detail || '本机授权新设备失败');
                const relayRes = await window.fetch(`${base}/relay/qr/session/${encodeURIComponent(qrToken)}/approve`, {
                  method: 'POST', headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ device_id: hostData.device_id, host_pub_b64: hostData.host_pub_b64 }),
                });
                if (!relayRes.ok) throw new Error('通知新设备失败');
                if (typeof showToast === 'function') showToast('已授权新设备连接！');
                close(true);
              } catch (err) {
                btnOk.disabled = false; btnOk.textContent = '允许连接';
                if (errEl) { errEl.textContent = err?.message || '扫码授权失败'; errEl.classList.remove('hidden'); }
              }
            };
          });
        } catch (err) {
          if (typeof showToast === 'function') showToast(err?.message || '扫码授权失败', true);
          return false;
        } finally {
          if (approvingQrToken === qrToken) approvingQrToken = '';
        }
      }

      async function showHostBindQr() {
        const btn = byId('btn-relay-show-bind-qr');
        const box = byId('relay-host-bind-qr-box');
        const img = byId('relay-host-bind-qr-img');
        const urlEl = byId('relay-host-bind-qr-url');
        if (btn) btn.disabled = true;
        try {
          const res = await apiFetch('/api/relay/passkey/grant', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ public_url: FIXED_RELAY_PUBLIC_URL }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok || !data.svg) throw new Error(data.detail || '生成绑定二维码失败（请确认本机已连接中继）');
          if (img) img.innerHTML = data.svg;
          if (urlEl) urlEl.textContent = data.bind_url || '';
          if (box) box.classList.remove('hidden');
        } catch (err) {
          if (typeof showToast === 'function') showToast(err?.message || '生成绑定二维码失败', true);
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      async function completeBindFromGrant(grantToken) {
        const errEl = byId('offline-relay-error');
        const btn = byId('btn-offline-relay-bind-passkey');
        const card = byId('offline-relay-bind-card');
        if (!canUsePasskey()) {
          if (errEl) {
            errEl.textContent = '当前环境不支持 Passkey（请确认使用 HTTPS 域名打开）';
            errEl.classList.remove('hidden');
          }
          return;
        }
        if (errEl) errEl.classList.add('hidden');
        if (btn) btn.disabled = true;
        try {
          const base = typeof location !== 'undefined' ? location.origin : getRelayBase();
          const optRes = await window.fetch(`${base}/relay/passkey/register/options`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ grant_token: grantToken }),
          });
          const optData = await optRes.json().catch(() => ({}));
          if (!optRes.ok) throw new Error(optData.detail || '绑定二维码已过期，请在本机重新生成');
          optData.challenge = b64urlToBuf(optData.challenge);
          optData.user.id = b64urlToBuf(optData.user.id);
          if (Array.isArray(optData.excludeCredentials)) {
            optData.excludeCredentials = optData.excludeCredentials.map((c) => ({ ...c, id: b64urlToBuf(c.id) }));
          }
          const cred = await navigator.credentials.create({ publicKey: optData });
          if (!cred) return;

          const verRes = await window.fetch(`${base}/relay/passkey/register/verify`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              grant_token: grantToken,
              id: cred.id,
              attestationObject: bufToB64url(cred.response.attestationObject),
              clientDataJSON: bufToB64url(cred.response.clientDataJSON),
              label: navigator.platform || 'Mobile Passkey',
            }),
          });
          const verData = await verRes.json().catch(() => ({}));
          if (!verRes.ok) throw new Error(verData.detail || '创建 Passkey 失败');

          const params = new URLSearchParams(location.search || '');
          params.delete('relay_bind');
          const qs = params.toString();
          const clean = `${location.pathname}${qs ? `?${qs}` : ''}${location.hash || ''}`;
          if (typeof history !== 'undefined' && history.replaceState) history.replaceState(null, '', clean);
          if (card) card.classList.add('hidden');
          pendingBindGrant = '';

          if (verData.device_id && verData.host_pub_b64 && verData.auth_ticket) {
            await VibeRelay.pairWithCredentials({
              relayUrl: base,
              deviceId: verData.device_id,
              hostPubB64: verData.host_pub_b64,
              authTicket: verData.auth_ticket,
            });
            if (typeof VibeRelayUi !== 'undefined') VibeRelayUi.renderModeBadge();
            if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
          }
        } catch (err) {
          if (err && err.name === 'NotAllowedError') return;
          if (errEl) {
            errEl.textContent = err?.message || '绑定 Passkey 失败';
            errEl.classList.remove('hidden');
          }
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      function initBindFromUrlIfPresent() {
        if (typeof location === 'undefined' || typeof URLSearchParams === 'undefined') return false;
        const tok = (new URLSearchParams(location.search || '').get('relay_bind') || '').trim();
        if (!tok) return false;
        pendingBindGrant = tok;
        const card = byId('offline-relay-bind-card');
        if (card) card.classList.remove('hidden');
        if (typeof showOfflineOverlay === 'function') {
          showOfflineOverlay('点击下方按钮创建 Passkey 并绑定本机', { rejected: true });
        }
        return true;
      }

      function bindEvents() {
        const btnPkLogin = byId('btn-offline-relay-passkey');
        const btnPkBind = byId('btn-relay-passkey-bind');
        const btnShowBindQr = byId('btn-relay-show-bind-qr');
        const btnBindFromQr = byId('btn-offline-relay-bind-passkey');
        const btnQrLogin = byId('btn-offline-relay-qr');
        if (btnPkLogin) btnPkLogin.addEventListener('click', loginWithRelayPasskey);
        if (btnPkBind) btnPkBind.addEventListener('click', registerRelayPasskey);
        if (btnShowBindQr) btnShowBindQr.addEventListener('click', showHostBindQr);
        if (btnBindFromQr) {
          btnBindFromQr.addEventListener('click', () => {
            if (pendingBindGrant) completeBindFromGrant(pendingBindGrant);
          });
        }
        if (btnQrLogin) btnQrLogin.addEventListener('click', startQrLogin);
        refreshRelayPasskeyAvailability();
      }

      if (typeof document !== 'undefined') bindEvents();

      return {
        refreshRelayPasskeyAvailability,
        loginWithRelayPasskey,
        registerRelayPasskey,
        showHostBindQr,
        initBindFromUrlIfPresent,
        startQrLogin,
        stopQrPolling,
        checkPendingQrApprove,
      };
    })();
