    // =========================================================================
    // Direct Public-Domain Passkey QR Bind (Host -> Phone Scan -> Passkey Login)
    // =========================================================================
    const VibeDirectPasskeyQr = (() => {
      const STORAGE_KEY = 'vibeone_direct_public_url_v1';
      let pendingDirectBindToken = '';
      let directQrPollTimer = null;

      function byId(id) {
        return typeof document !== 'undefined' ? document.getElementById(id) : null;
      }

      function stopDirectQrLoginPolling() {
        if (directQrPollTimer) {
          clearInterval(directQrPollTimer);
          directQrPollTimer = null;
        }
      }

      async function startDirectQrLogin() {
        stopDirectQrLoginPolling();
        const box = byId('direct-login-qr-box');
        const imgBox = byId('direct-login-qr-img');
        const statusEl = byId('direct-login-qr-status');
        if (!box || !imgBox) return;
        try {
          const label = (navigator.platform || 'Browser').slice(0, 40);
          const res = await apiFetch('/api/auth/qr/session', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ label }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok || !data.qr_token || !data.poll_secret) {
            throw new Error(data.detail || '生成登录二维码失败');
          }
          imgBox.innerHTML = data.svg || '';
          if (statusEl) statusEl.textContent = '请用已登录的 VibeOne 点击「扫一扫」确认登录（2分钟内有效）';
          box.classList.remove('hidden');

          directQrPollTimer = setInterval(async () => {
            try {
              const pRes = await apiFetch(`/api/auth/qr/session/${encodeURIComponent(data.qr_token)}/claim`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin',
                body: JSON.stringify({ poll_secret: data.poll_secret }),
              });
              const pData = await pRes.json().catch(() => ({}));
              if (pRes.status === 403 || pData.status === 'expired') {
                stopDirectQrLoginPolling();
                if (statusEl) statusEl.textContent = '二维码已过期，请重新点击「已登录设备扫码登录」';
                return;
              }
              if (pRes.ok && pData.ok && pData.status === 'approved') {
                stopDirectQrLoginPolling();
                box.classList.add('hidden');
                if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
              }
            } catch (_) {}
          }, 2000);
        } catch (err) {
          if (typeof showAuthOverlay === 'function') {
            showAuthOverlay(err?.message || '生成扫码登录失败');
          }
        }
      }

      async function generateBindQr() {
        const input = byId('direct-public-url-input');
        const btn = byId('btn-direct-passkey-bind-qr');
        const box = byId('direct-passkey-qr-box');
        const img = byId('direct-passkey-qr-img');
        const urlEl = byId('direct-passkey-qr-url');
        let pubUrl = (input?.value || '').trim();
        if (!pubUrl) {
          try { pubUrl = (localStorage.getItem(STORAGE_KEY) || '').trim(); } catch (_) {}
        }
        if (!pubUrl && typeof location !== 'undefined' && !/^(localhost|127\.0\.0\.1)$/i.test(location.hostname)) {
          pubUrl = location.origin;
        }
        if (!pubUrl) {
          if (typeof showToast === 'function') showToast('请先输入公网直连地址（如 https://agy.rokilai.online）', true);
          if (input) input.focus();
          return;
        }
        try { localStorage.setItem(STORAGE_KEY, pubUrl); } catch (_) {}
        if (btn) btn.disabled = true;
        try {
          const res = await apiFetch('/api/auth/passkey/bind-qr', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ public_url: pubUrl }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok || !data.svg) throw new Error(data.detail || '生成绑定二维码失败');
          if (img) img.innerHTML = data.svg;
          if (urlEl) urlEl.textContent = data.bind_url || '';
          if (box) box.classList.remove('hidden');
        } catch (err) {
          if (typeof showToast === 'function') showToast(err?.message || '生成绑定二维码失败', true);
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      async function completeDirectBind(bindToken) {
        const btn = byId('btn-direct-passkey-bind-now');
        const card = byId('direct-passkey-bind-card');
        if (typeof supportsPasskey !== 'function' || !supportsPasskey()) {
          if (typeof showAuthOverlay === 'function') showAuthOverlay('当前环境不支持 Passkey（需 HTTPS 域名）');
          return;
        }
        if (btn) btn.disabled = true;
        try {
          const optRes = await apiFetch('/api/auth/passkey/register/options', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ bind_token: bindToken }),
          });
          const opts = await optRes.json().catch(() => ({}));
          if (!optRes.ok) throw new Error(opts.detail || '绑定二维码已过期，请在本机重新生成');
          opts.challenge = b64urlToBuf(opts.challenge);
          opts.user.id = b64urlToBuf(opts.user.id);
          if (Array.isArray(opts.excludeCredentials)) {
            opts.excludeCredentials = opts.excludeCredentials.map((c) => ({ ...c, id: b64urlToBuf(c.id) }));
          }
          const cred = await navigator.credentials.create({ publicKey: opts });
          if (!cred) return;

          const verRes = await apiFetch('/api/auth/passkey/register/verify', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({
              id: cred.id,
              attestationObject: bufToB64url(cred.response.attestationObject),
              clientDataJSON: bufToB64url(cred.response.clientDataJSON),
              label: navigator.platform || 'Public Passkey',
              bind_token: bindToken,
            }),
          });
          const verData = await verRes.json().catch(() => ({}));
          if (!verRes.ok) throw new Error(verData.detail || '创建 Passkey 失败');

          const params = new URLSearchParams(location.search || '');
          params.delete('direct_bind');
          const qs = params.toString();
          const clean = `${location.pathname}${qs ? `?${qs}` : ''}${location.hash || ''}`;
          if (typeof history !== 'undefined' && history.replaceState) history.replaceState(null, '', clean);
          if (card) card.classList.add('hidden');
          pendingDirectBindToken = '';
          if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
        } catch (err) {
          if (err && err.name === 'NotAllowedError') return;
          if (typeof showAuthOverlay === 'function') showAuthOverlay(err?.message || '绑定 Passkey 失败');
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      function resolvePublicUrl() {
        const input = byId('direct-public-url-input');
        let pubUrl = (input?.value || '').trim();
        if (!pubUrl) {
          try { pubUrl = (localStorage.getItem(STORAGE_KEY) || '').trim(); } catch (_) {}
        }
        if (!pubUrl && typeof location !== 'undefined' && !/^(localhost|127\.0\.0\.1)$/i.test(location.hostname)) {
          pubUrl = location.origin;
        }
        return pubUrl.replace(/\/+$/, '');
      }

      async function bindHere() {
        const input = byId('direct-public-url-input');
        const btn = byId('btn-direct-passkey-bind-here');
        const pubUrl = resolvePublicUrl();
        if (!pubUrl) {
          if (typeof showToast === 'function') showToast('请先输入公网直连地址（如 https://agy.rokilai.online）', true);
          if (input) input.focus();
          return;
        }
        try { localStorage.setItem(STORAGE_KEY, pubUrl); } catch (_) {}
        if (btn) btn.disabled = true;
        try {
          const curOrigin = typeof location !== 'undefined' ? location.origin.replace(/\/+$/, '') : '';
          if (curOrigin !== pubUrl) {
            const res = await apiFetch('/api/auth/passkey/bind-qr', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              credentials: 'same-origin',
              body: JSON.stringify({ public_url: pubUrl }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok || !data.bind_url) throw new Error(data.detail || '生成绑定链接失败');
            const win = typeof window !== 'undefined' ? window.open(data.bind_url, '_blank', 'noopener') : null;
            if (!win && typeof location !== 'undefined') location.href = data.bind_url;
            if (typeof showToast === 'function') showToast('已打开公网直连绑定页面，请在新页面点击创建 Passkey');
            return;
          }
          if (typeof supportsPasskey !== 'function' || !supportsPasskey()) {
            if (typeof showToast === 'function') showToast('当前环境不支持 Passkey（需 HTTPS 域名）', true);
            return;
          }
          const optRes = await apiFetch('/api/auth/passkey/register/options', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({}),
          });
          const opts = await optRes.json().catch(() => ({}));
          if (!optRes.ok) throw new Error(opts.detail || '获取 Passkey 注册参数失败');
          opts.challenge = b64urlToBuf(opts.challenge);
          opts.user.id = b64urlToBuf(opts.user.id);
          if (Array.isArray(opts.excludeCredentials)) {
            opts.excludeCredentials = opts.excludeCredentials.map((c) => ({ ...c, id: b64urlToBuf(c.id) }));
          }
          const cred = await navigator.credentials.create({ publicKey: opts });
          if (!cred) return;
          const verRes = await apiFetch('/api/auth/passkey/register/verify', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({
              id: cred.id,
              attestationObject: bufToB64url(cred.response.attestationObject),
              clientDataJSON: bufToB64url(cred.response.clientDataJSON),
              label: navigator.platform || 'Public Passkey',
            }),
          });
          const verData = await verRes.json().catch(() => ({}));
          if (!verRes.ok) throw new Error(verData.detail || '绑定 Passkey 失败');
          if (typeof showToast === 'function') showToast('公网直连 Passkey 绑定成功！');
        } catch (err) {
          if (err && err.name === 'NotAllowedError') return;
          if (err && err.name === 'InvalidStateError') {
            if (typeof showToast === 'function') showToast('当前设备已绑定过此 Passkey');
            return;
          }
          if (typeof showToast === 'function') showToast(err?.message || '绑定 Passkey 失败', true);
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      function initBindFromUrlIfPresent() {
        if (typeof location === 'undefined' || typeof URLSearchParams === 'undefined') return false;
        const tok = (new URLSearchParams(location.search || '').get('direct_bind') || '').trim();
        if (!tok) return false;
        pendingDirectBindToken = tok;
        const card = byId('direct-passkey-bind-card');
        if (card) card.classList.remove('hidden');
        if (typeof showAuthOverlay === 'function') showAuthOverlay('');
        return true;
      }

      function bindEvents() {
        const input = byId('direct-public-url-input');
        const btnQr = byId('btn-direct-passkey-bind-qr');
        const btnHere = byId('btn-direct-passkey-bind-here');
        const btnNow = byId('btn-direct-passkey-bind-now');
        const btnDirectQrLogin = byId('btn-direct-qr-login');
        if (input && !input.value) {
          try { input.value = localStorage.getItem(STORAGE_KEY) || ''; } catch (_) {}
          if (!input.value && typeof location !== 'undefined' && !/^(localhost|127\.0\.0\.1)$/i.test(location.hostname)) {
            input.value = location.origin;
          }
        }
        if (btnQr) btnQr.addEventListener('click', generateBindQr);
        if (btnHere) btnHere.addEventListener('click', bindHere);
        if (btnDirectQrLogin) btnDirectQrLogin.addEventListener('click', startDirectQrLogin);
        if (btnNow) {
          btnNow.addEventListener('click', () => {
            if (pendingDirectBindToken) completeDirectBind(pendingDirectBindToken);
          });
        }
      }

      if (typeof document !== 'undefined') bindEvents();

      return {
        generateBindQr,
        bindHere,
        initBindFromUrlIfPresent,
        startDirectQrLogin,
        stopDirectQrLoginPolling,
      };
    })();
