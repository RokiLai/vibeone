    // =========================================================================
    // Cross-Mode QR Payload Parsing, Approval & Session Revocation
    // =========================================================================
    const VibeQrApprove = (() => {
      const DIRECT_TOKEN_RE = /^dqr_[A-Za-z0-9_-]{8,128}$/;
      const RELAY_TOKEN_RE = /^qr_[A-Za-z0-9_-]{8,128}$/;
      const RELAY_STATUS_CACHE_MS = 15000;

      let cachedRelayOrigins = null;
      let cachedRelayOriginsAt = 0;
      let pendingDirectApproveToken = '';
      let pendingRelayApproveToken = '';

      function byId(id) {
        return typeof document !== 'undefined' ? document.getElementById(id) : null;
      }

      function toHttpOrigin(raw) {
        const s = String(raw || '').trim();
        if (!s) return '';
        const normalized = s.replace(/^wss:/i, 'https:').replace(/^ws:/i, 'http:');
        try {
          const u = new URL(normalized);
          if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
          return u.origin.toLowerCase();
        } catch (_) {
          return '';
        }
      }

      function parseQrPayload(rawText) {
        const text = String(rawText || '').trim();
        if (!text) return null;
        let u;
        try {
          u = new URL(text);
        } catch (_) {
          return null;
        }
        if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
        const directTok = (u.searchParams.get('direct_login') || '').trim();
        if (DIRECT_TOKEN_RE.test(directTok)) {
          return { kind: 'direct_login', token: directTok, origin: u.origin };
        }
        const relayTok = (u.searchParams.get('relay_approve') || '').trim();
        if (RELAY_TOKEN_RE.test(relayTok)) {
          return { kind: 'relay_approve', token: relayTok, origin: u.origin };
        }
        return null;
      }

      async function getTrustedRelayOrigins() {
        const now = Date.now();
        if (cachedRelayOrigins && now - cachedRelayOriginsAt < RELAY_STATUS_CACHE_MS) {
          return cachedRelayOrigins;
        }
        const origins = new Set();
        if (typeof VibeTransport !== 'undefined') {
          const cfg = VibeTransport.getConfig();
          const cfgOrigin = toHttpOrigin(cfg.relayUrl);
          if (cfgOrigin) origins.add(cfgOrigin);
          if (cfg.mode === 'relay' && typeof location !== 'undefined') {
            const locOrigin = toHttpOrigin(location.origin);
            if (locOrigin) origins.add(locOrigin);
          }
        }
        try {
          const res = await apiFetch('/api/relay/status', { credentials: 'same-origin', cache: 'no-store' });
          if (res.ok) {
            const st = await res.json().catch(() => ({}));
            const pubOrigin = toHttpOrigin(st.public_url);
            const urlOrigin = toHttpOrigin(st.relay_url);
            if (pubOrigin) origins.add(pubOrigin);
            if (urlOrigin) origins.add(urlOrigin);
          }
        } catch (_) {}
        cachedRelayOrigins = origins;
        cachedRelayOriginsAt = now;
        return origins;
      }

      function showApproveDialog({ badgeText, descText, onConfirm }) {
        const modal = byId('qr-approve-modal');
        const badgeEl = byId('qr-approve-badge');
        const descEl = byId('qr-approve-desc');
        const errEl = byId('qr-approve-err');
        const btnOk = byId('btn-qr-approve-confirm');
        const btnCancel = byId('btn-qr-approve-cancel');
        if (!modal || !btnOk || !btnCancel) return Promise.resolve(false);
        if (badgeEl) badgeEl.textContent = badgeText;
        if (descEl) descEl.textContent = descText;
        if (errEl) {
          errEl.textContent = '';
          errEl.classList.add('hidden');
        }
        btnOk.disabled = false;
        btnOk.textContent = '允许登录';
        modal.classList.remove('hidden');

        return new Promise((resolve) => {
          const close = (ok) => {
            modal.classList.add('hidden');
            resolve(ok);
          };
          btnCancel.onclick = () => close(false);
          btnOk.onclick = async () => {
            btnOk.disabled = true;
            btnOk.textContent = '授权中...';
            if (errEl) errEl.classList.add('hidden');
            try {
              await onConfirm();
              close(true);
            } catch (err) {
              btnOk.disabled = false;
              btnOk.textContent = '允许登录';
              if (errEl) {
                errEl.textContent = err?.message || '扫码授权失败';
                errEl.classList.remove('hidden');
              }
            }
          };
        });
      }

      async function approveDirectLogin(token) {
        const tok = String(token || '').trim();
        if (!DIRECT_TOKEN_RE.test(tok)) return false;
        try {
          const res = await apiFetch(`/api/auth/qr/session/${encodeURIComponent(tok)}`, {
            credentials: 'same-origin',
            cache: 'no-store',
          });
          const info = await res.json().catch(() => ({}));
          if (!res.ok || info.status !== 'pending') {
            if (typeof showToast === 'function') showToast('扫码登录请求已过期或已处理', true);
            return false;
          }
          const devLabel = info.label || '浏览器';
          const devDesc = info.client_ip ? `${devLabel} · ${info.client_ip}` : devLabel;
          return await showApproveDialog({
            badgeText: '公网直连登录',
            descText: `允许新设备（${devDesc}）直接登录本机吗？`,
            onConfirm: async () => {
              const aprRes = await apiFetch(`/api/auth/qr/session/${encodeURIComponent(tok)}/approve`, {
                method: 'POST',
                credentials: 'same-origin',
              });
              const aprData = await aprRes.json().catch(() => ({}));
              if (!aprRes.ok) throw new Error(aprData.detail || '扫码授权失败');
              if (typeof showToast === 'function') showToast('已授权新设备登录！');
            },
          });
        } catch (err) {
          if (typeof showToast === 'function') showToast(err?.message || '扫码授权失败', true);
          return false;
        }
      }

      async function approveRelayLogin(token, scannedOrigin) {
        const tok = String(token || '').trim();
        if (!RELAY_TOKEN_RE.test(tok)) return false;
        try {
          const trustedOrigins = await getTrustedRelayOrigins();
          const normScanned = toHttpOrigin(scannedOrigin);
          if (normScanned && trustedOrigins.size > 0 && !trustedOrigins.has(normScanned)) {
            if (typeof showToast === 'function') showToast('二维码来源域名与当前中继不匹配，已拒绝授权', true);
            return false;
          }
          const res = await apiFetch(`/api/relay/qr/session/${encodeURIComponent(tok)}`, {
            credentials: 'same-origin',
            cache: 'no-store',
          });
          const info = await res.json().catch(() => ({}));
          if (!res.ok || info.status !== 'pending') {
            if (typeof showToast === 'function') showToast('扫码登录请求已过期或已处理', true);
            return false;
          }
          const devName = info.label || info.client_id || '浏览器';
          return await showApproveDialog({
            badgeText: '远程中继登录',
            descText: `允许新设备（${devName}）通过中继连接到你的本机吗？`,
            onConfirm: async () => {
              const aprRes = await apiFetch(`/api/relay/qr/session/${encodeURIComponent(tok)}/approve`, {
                method: 'POST',
                credentials: 'same-origin',
              });
              const aprData = await aprRes.json().catch(() => ({}));
              if (!aprRes.ok) throw new Error(aprData.detail || '扫码授权失败');
              if (typeof showToast === 'function') showToast('已授权新设备连接！');
            },
          });
        } catch (err) {
          if (typeof showToast === 'function') showToast(err?.message || '扫码授权失败', true);
          return false;
        }
      }

      async function checkPendingDirectLoginApprove() {
        if (typeof location === 'undefined' || typeof URLSearchParams === 'undefined') return false;
        const params = new URLSearchParams(location.search || '');
        const tok = (params.get('direct_login') || '').trim();
        if (!tok || !DIRECT_TOKEN_RE.test(tok) || pendingDirectApproveToken === tok) return false;
        pendingDirectApproveToken = tok;
        params.delete('direct_login');
        const qs = params.toString();
        const clean = `${location.pathname}${qs ? `?${qs}` : ''}${location.hash || ''}`;
        if (typeof history !== 'undefined' && history.replaceState) history.replaceState(null, '', clean);
        try {
          return await approveDirectLogin(tok);
        } finally {
          if (pendingDirectApproveToken === tok) pendingDirectApproveToken = '';
        }
      }

      async function checkPendingRelayApproveInDirectMode() {
        if (typeof VibeTransport !== 'undefined' && VibeTransport.getMode() === 'relay') return false;
        if (typeof location === 'undefined' || typeof URLSearchParams === 'undefined') return false;
        const params = new URLSearchParams(location.search || '');
        const tok = (params.get('relay_approve') || '').trim();
        if (!tok || !RELAY_TOKEN_RE.test(tok) || pendingRelayApproveToken === tok) return false;
        pendingRelayApproveToken = tok;
        params.delete('relay_approve');
        const qs = params.toString();
        const clean = `${location.pathname}${qs ? `?${qs}` : ''}${location.hash || ''}`;
        if (typeof history !== 'undefined' && history.replaceState) history.replaceState(null, '', clean);
        try {
          return await approveRelayLogin(tok, '');
        } finally {
          if (pendingRelayApproveToken === tok) pendingRelayApproveToken = '';
        }
      }

      async function revokeOtherDirectSessions() {
        const msg = '确定退出除当前设备外的其他所有直连登录会话吗？';
        if (typeof window !== 'undefined' && typeof window.confirm === 'function' && !window.confirm(msg)) {
          return;
        }
        try {
          const res = await apiFetch('/api/auth/sessions/revoke-others', {
            method: 'POST',
            credentials: 'same-origin',
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || '退出其他设备失败');
          const count = Number(data.revoked || 0);
          if (typeof showToast === 'function') {
            showToast(count > 0 ? `已退出其他 ${count} 台直连设备` : '当前没有其他活跃的直连设备');
          }
        } catch (err) {
          if (typeof showToast === 'function') showToast(err?.message || '退出其他设备失败', true);
        }
      }

      return {
        parseQrPayload,
        approveDirectLogin,
        approveRelayLogin,
        checkPendingDirectLoginApprove,
        checkPendingRelayApproveInDirectMode,
        revokeOtherDirectSessions,
      };
    })();
