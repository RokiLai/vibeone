// Standalone Passkey Account Panel (register, login, recover, one-time recovery code, session center)
(function initAccountPanel(global) {
  'use strict';

  const STYLE_ID = 'vibeone-account-panel-style';
  const ERROR_CODE_TEXT = Object.freeze({
    invalid_input: '输入信息无效，请检查邮箱或填写内容',
    invalid_invite: '邀请码无效或与该邮箱不匹配',
    invalid_recovery: '恢复码无效或已失效，请核对后重试',
    invalid_credential: 'Passkey 验证失败，请确认使用正确的密钥',
    expired: '操作已过期，请重新发起',
    unauthorized: '登录状态已失效，请重新登录',
    rate_limited: '请求过于频繁，请稍后再试',
    not_found: '未找到对应的账号或会话',
    unavailable: '账号服务暂不可用，请稍后重试',
    cancelled: '已取消 Passkey 操作',
    unsupported: '当前浏览器或设备不支持 Passkey',
  });

  const PANEL_CSS = [
    '.vap-panel{box-sizing:border-box;width:100%;max-width:440px;margin:0 auto;padding:16px;border-radius:16px;border:1px solid #232f46;background:#111723;color:#e5ecf6;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Segoe UI",Roboto,sans-serif;display:flex;flex-direction:column;gap:12px}.vap-panel *,.vap-panel *::before,.vap-panel *::after{box-sizing:border-box}',
    '.vap-header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}.vap-title-wrap{min-width:0;display:flex;flex-direction:column;gap:2px}.vap-title{margin:0;font-size:17px;font-weight:650;line-height:1.3;color:#f8fafc}.vap-subtitle{margin:0;font-size:12px;line-height:1.4;color:#94a3b8}.vap-close{flex-shrink:0;width:36px;height:36px;border-radius:10px;border:1px solid #232f46;background:#171f30;color:#cbd5e1;font-size:18px;line-height:1;cursor:pointer;display:inline-flex;align-items:center;justify-content:center}.vap-close:hover:not(:disabled){background:#232f46;color:#f8fafc}.vap-close:disabled{opacity:.4;cursor:not-allowed}',
    '.vap-tabs{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;padding:4px;border-radius:12px;border:1px solid #232f46;background:#0b0f17}.vap-tab{min-height:38px;padding:6px 8px;border-radius:8px;border:1px solid transparent;background:transparent;color:#94a3b8;font-size:13px;font-weight:500;cursor:pointer}.vap-tab[aria-selected="true"]{background:#171f30;border-color:#2c3b57;color:#f8fafc;font-weight:600}.vap-tab:disabled{opacity:.5;cursor:not-allowed}',
    '.vap-banner{border-radius:10px;padding:10px 12px;font-size:12px;line-height:1.45;word-break:break-word}.vap-banner-error{border:1px solid rgba(244,63,94,.42);background:rgba(136,19,55,.38);color:#fecdd3}.vap-banner-notice{border:1px solid rgba(16,185,129,.38);background:rgba(6,78,59,.35);color:#a7f3d0}.vap-banner-warn{border:1px solid rgba(245,158,11,.42);background:rgba(120,53,15,.35);color:#fde68a}',
    '.vap-hint{margin:0;font-size:12px;line-height:1.45;color:#94a3b8}.vap-form{display:flex;flex-direction:column;gap:12px}.vap-field{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#cbd5e1}.vap-input{width:100%;min-height:44px;padding:10px 12px;border-radius:10px;border:1px solid #232f46;background:#0b0f17;color:#f8fafc;font-size:16px;outline:none}.vap-input:focus{border-color:#38bdf8}.vap-input:disabled{opacity:.6}',
    '.vap-btn{min-height:44px;padding:10px 14px;border-radius:10px;border:1px solid transparent;font-size:14px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px}.vap-btn:disabled{opacity:.5;cursor:not-allowed}.vap-btn-primary{width:100%;background:#0284c7;color:#fff}.vap-btn-primary:hover:not(:disabled){background:#0369a1}.vap-btn-secondary{background:#171f30;border-color:#232f46;color:#e2e8f0;font-size:12px;min-height:36px;padding:6px 10px}.vap-btn-secondary:hover:not(:disabled){background:#232f46}.vap-btn-danger{background:rgba(136,19,55,.4);border-color:rgba(244,63,94,.4);color:#fda4af;font-size:12px;min-height:36px;padding:6px 10px;flex-shrink:0}.vap-btn-danger:hover:not(:disabled){background:rgba(136,19,55,.72)}.vap-btn-sm{min-height:28px;padding:3px 8px;font-size:11px;border-radius:8px}',
    '.vap-code-box{padding:14px 12px;border-radius:12px;border:1px dashed rgba(245,158,11,.55);background:#0b0f17;font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:15px;letter-spacing:.04em;color:#fef08a;text-align:center;word-break:break-all;user-select:all;-webkit-user-select:all}.vap-check-row{display:flex;align-items:flex-start;gap:10px;font-size:13px;line-height:1.45;color:#e2e8f0;cursor:pointer}.vap-check-row input{margin-top:3px;width:18px;height:18px;flex-shrink:0;accent-color:#10b981}',
    '.vap-account-card{padding:12px;border-radius:12px;border:1px solid #232f46;background:#171f30;display:flex;flex-direction:column;gap:8px}.vap-account-compact{padding:8px 12px}.vap-account-top{display:flex;align-items:center;justify-content:space-between;gap:10px}.vap-email-wrap{min-width:0;display:flex;flex-direction:column;gap:4px}.vap-email{font-size:14px;font-weight:600;color:#f8fafc;overflow-wrap:anywhere}.vap-badge-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px}.vap-badge{display:inline-flex;align-items:center;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:500}.vap-badge-muted{background:rgba(148,163,184,.16);color:#cbd5e1}.vap-badge-warn{background:rgba(245,158,11,.16);color:#fcd34d}.vap-badge-current{background:rgba(16,185,129,.18);color:#6ee7b7}',
    '.vap-section-label{font-size:12px;font-weight:600;color:#cbd5e1}.vap-sessions{display:flex;flex-direction:column;gap:8px}.vap-sessions-fold{border-top:1px solid #1e293b;padding-top:10px}.vap-sessions-fold>summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;font-size:12px;font-weight:600;color:#cbd5e1;padding:6px 4px;border-radius:8px;user-select:none}.vap-sessions-fold>summary:hover{background:rgba(148,163,184,.08)}.vap-sessions-fold>summary::-webkit-details-marker{display:none}.vap-sessions-fold>summary::after{content:"";width:6px;height:6px;border-right:1.8px solid #64748b;border-bottom:1.8px solid #64748b;transform:rotate(-45deg);transition:transform .16s ease;margin-right:4px;flex-shrink:0}.vap-sessions-fold[open]>summary{color:#f8fafc;margin-bottom:8px}.vap-sessions-fold[open]>summary::after{transform:rotate(45deg);border-color:#94a3b8}.vap-device-group{border-radius:12px;border:1px solid #232f46;background:#0b0f17;overflow:hidden}.vap-device-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 10px}.vap-device-row+.vap-device-row{border-top:1px solid rgba(51,65,85,.5)}.vap-session-row{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 12px;border-radius:12px;border:1px solid #232f46;background:#0b0f17}.vap-session-info{min-width:0;flex:1;display:flex;flex-direction:column;gap:2px}.vap-session-id{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:12px;color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.vap-session-meta{font-size:11px;color:#94a3b8}.vap-actions-nowrap{display:flex;flex-wrap:nowrap;align-items:center;gap:6px;flex-shrink:0}.vap-loading{padding:24px 8px;text-align:center;font-size:13px;color:#94a3b8}.vap-empty{padding:12px;text-align:center;font-size:12px;color:#94a3b8;border:1px dashed #232f46;border-radius:10px}',
  ].join('\n');

  const normalizeLang = (lang) => (String(lang || 'zh').toLowerCase().startsWith('en') ? 'en' : 'zh');
  const isValidEmail = (email) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email);

  function createTranslator(lang) {
    const resolved = normalizeLang(lang);
    return function t(zh) {
      if (resolved !== 'en') return zh;
      const dict = global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN || {};
      return Object.prototype.hasOwnProperty.call(dict, zh) ? dict[zh] : zh;
    };
  }

  function formatUtcSeconds(sec) {
    const n = Number(sec);
    if (!Number.isFinite(n) || n <= 0) return '-';
    const d = new Date(n * 1000);
    const pad = (v) => String(v).padStart(2, '0');
    return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} UTC`;
  }

  function mapErrorMessage(err, t) {
    const code = err && typeof err.code === 'string' ? err.code : '';
    return code && Object.prototype.hasOwnProperty.call(ERROR_CODE_TEXT, code)
      ? t(ERROR_CODE_TEXT[code])
      : t('操作失败，请稍后重试');
  }

  function ensureStyles(doc) {
    if (!doc || typeof doc.createElement !== 'function') return;
    if (typeof doc.getElementById === 'function' && doc.getElementById(STYLE_ID)) return;
    const head = doc.head || doc.documentElement || null;
    if (!head || typeof head.appendChild !== 'function') return;
    const style = doc.createElement('style');
    style.id = STYLE_ID;
    style.setAttribute('id', STYLE_ID);
    style.textContent = PANEL_CSS;
    head.appendChild(style);
  }

  function mountAccountPanel(root, api, lang, onClose) {
    if (!root) throw new Error('mountAccountPanel requires a root element');
    if (!api || ['register', 'login', 'recover', 'me', 'revoke'].some((m) => typeof api[m] !== 'function')) {
      throw new Error('mountAccountPanel requires a valid passkey account api');
    }

    const doc = root.ownerDocument || global.document;
    const resolvedLang = normalizeLang(lang);
    const t = createTranslator(resolvedLang);
    ensureStyles(doc);

    const state = {
      view: 'loading', tab: 'login', email: '', invite: '', recoveryInput: '',
      busy: false, revokingId: '', renamingId: '', renameVal: '', savingRename: false, sessionsOpen: false,
      accountEmail: '', emailVerified: false, sessions: [],
      recoveryCode: '', recoverySource: '', recoveryConfirmed: false, copied: false,
      error: '', notice: '',
    };

    let destroyed = false;
    let activeListeners = [];
    let devicesCleanup = null;

    function el(tag, attrs, text) {
      const node = doc.createElement(tag);
      if (attrs) {
        Object.keys(attrs).forEach((k) => {
          const v = attrs[k];
          if (v === undefined || v === null || v === false) return;
          if (k === 'className') node.className = v;
          else if (k === 'disabled') { node.disabled = true; node.setAttribute('disabled', 'disabled'); }
          else if (k === 'checked') { node.checked = true; node.setAttribute('checked', 'checked'); }
          else if (k === 'value') node.value = String(v);
          else node.setAttribute(k, String(v));
        });
      }
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    }

    function listen(node, event, handler) {
      node.addEventListener(event, handler);
      activeListeners.push({ node, event, handler });
    }

    function clearRoot() {
      global.VibeAccountQr?.stopPolling?.();
      if (devicesCleanup) { devicesCleanup(); devicesCleanup = null; }
      activeListeners.forEach(({ node, event, handler }) => {
        if (node && typeof node.removeEventListener === 'function') node.removeEventListener(event, handler);
      });
      activeListeners = [];
      while (root.firstChild) root.removeChild(root.firstChild);
    }

    function wipeSecrets() {
      state.invite = '';
      state.recoveryInput = '';
      state.recoveryCode = '';
      state.recoverySource = '';
      state.recoveryConfirmed = false;
      state.copied = false;
    }

    function applyAccountPayload(res) {
      state.accountEmail = String((res && res.email) || '');
      state.emailVerified = Boolean(res && res.email_verified);
      state.sessions = Array.isArray(res && res.sessions) ? res.sessions.slice() : [];
    }

    function resetToAuth(notice, error) {
      wipeSecrets();
      state.email = '';
      state.accountEmail = '';
      state.emailVerified = false;
      state.sessions = [];
      state.view = 'auth';
      state.tab = 'login';
      state.notice = notice || '';
      state.error = error || '';
    }

    function showError(msg) { state.error = msg; state.notice = ''; render(); }

    function handleClose() {
      if (destroyed) return;
      if (typeof onClose === 'function') { onClose(); return; }
      if (typeof root.closest === 'function') {
        const dlg = root.closest('dialog');
        if (dlg && typeof dlg.close === 'function') dlg.close();
      }
    }

    function appendHeader(card, titleText, subtitleText) {
      const header = el('div', { className: 'vap-header' });
      const titleWrap = el('div', { className: 'vap-title-wrap' });
      titleWrap.appendChild(el('h2', { 'data-role': 'title', className: 'vap-title' }, titleText));
      if (subtitleText) titleWrap.appendChild(el('p', { 'data-role': 'subtitle', className: 'vap-subtitle' }, subtitleText));
      header.appendChild(titleWrap);
      const closeBtn = el('button', {
        type: 'button', 'data-role': 'close-btn', 'aria-label': t('关闭'), title: t('关闭'),
        disabled: state.busy || state.view === 'recovery_code', className: 'vap-close',
      }, '×');
      listen(closeBtn, 'click', handleClose);
      header.appendChild(closeBtn);
      card.appendChild(header);
    }

    function appendBanners(card) {
      if (state.error) card.appendChild(el('div', { 'data-role': 'error-banner', role: 'alert', className: 'vap-banner vap-banner-error' }, state.error));
      if (state.notice) card.appendChild(el('div', { 'data-role': 'notice-banner', role: 'status', className: 'vap-banner vap-banner-notice' }, state.notice));
    }

    function makeField(labelText, inputAttrs, onInput) {
      const wrap = el('label', { className: 'vap-field' });
      wrap.appendChild(el('span', null, labelText));
      const input = el('input', Object.assign({ className: 'vap-input', disabled: state.busy }, inputAttrs));
      listen(input, 'input', (e) => onInput((e && e.target ? e.target.value : input.value) || ''));
      wrap.appendChild(input);
      return wrap;
    }

    async function handleAuthSubmit(ev) {
      if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
      if (destroyed || state.busy) return;
      const email = state.email.trim();
      const mode = state.tab;
      const invite = state.invite.trim();
      const recoveryInput = state.recoveryInput.trim();
      if (!isValidEmail(email)) return showError(t('请输入有效的邮箱地址'));
      if (mode === 'register' && !invite) return showError(t('请输入邀请码'));
      if (mode === 'recover' && !recoveryInput) return showError(t('请输入恢复码'));

      state.busy = true;
      state.error = '';
      state.notice = '';
      render();
      try {
        const res = mode === 'register'
          ? await api.register(email, invite)
          : (mode === 'recover' ? await api.recover(email, recoveryInput) : await api.login(email));
        if (destroyed) return;
        applyAccountPayload(res);
        global.VibeAccountWorkspace?.signedIn();
        state.email = '';
        wipeSecrets();
        const oneTimeCode = res && typeof res.recovery_code === 'string' ? res.recovery_code.trim() : '';
        if ((mode === 'register' || mode === 'recover') && oneTimeCode) {
          state.recoveryCode = oneTimeCode;
          state.recoverySource = mode;
          state.view = 'recovery_code';
        } else {
          state.view = 'account';
        }
      } catch (err) {
        if (!destroyed) state.error = mapErrorMessage(err, t);
      } finally {
        if (!destroyed) { state.busy = false; render(); }
      }
    }

    async function handleCopyRecoveryCode() {
      if (destroyed || !state.recoveryCode) return;
      const nav = global.navigator;
      try {
        if (nav && nav.clipboard && typeof nav.clipboard.writeText === 'function') {
          await nav.clipboard.writeText(state.recoveryCode);
          if (destroyed) return;
          state.copied = true;
          state.error = '';
          state.notice = t('已复制恢复码到剪贴板');
          render();
          return;
        }
      } catch (_) {}
      if (!destroyed) showError(t('无法自动复制，请手动选择并保存恢复码'));
    }

    function handleConfirmRecoverySaved() {
      if (destroyed || !state.recoveryConfirmed) return;
      wipeSecrets();
      state.error = '';
      state.notice = t('恢复码已确认保存');
      state.view = 'account';
      render();
    }

    async function handleRenameSession(sess) {
      const next = String(state.renameVal || '').trim();
      if (destroyed || !sess || !next || state.savingRename || state.revokingId || typeof api.renameSession !== 'function') return;
      state.savingRename = true; state.error = ''; state.notice = ''; render();
      try {
        const res = await api.renameSession(sess.session_id, next);
        if (destroyed) return;
        sess.label = (res && res.label) || next;
        state.renamingId = ''; state.renameVal = ''; state.notice = t('设备名称已更新');
      } catch (err) {
        if (destroyed) return;
        if (err && err.code === 'unauthorized') resetToAuth('', mapErrorMessage(err, t));
        else state.error = mapErrorMessage(err, t);
      } finally { if (!destroyed) { state.savingRename = false; render(); } }
    }

    async function handleRevoke(session) {
      if (destroyed || !session || state.revokingId) return;
      state.revokingId = session.session_id;
      state.error = '';
      state.notice = '';
      render();
      try {
        await api.revoke(session.session_id);
        if (destroyed) return;
        if (session.current) {
          global.VibeAccountWorkspace?.leave();
          resetToAuth(t('已退出当前设备'), '');
        }
        else {
          state.sessions = state.sessions.filter((s) => s.session_id !== session.session_id);
          state.notice = t('已撤销该设备会话');
        }
      } catch (err) {
        if (destroyed) return;
        if (err && err.code === 'unauthorized') resetToAuth('', mapErrorMessage(err, t));
        else state.error = mapErrorMessage(err, t);
      } finally {
        if (!destroyed) { state.revokingId = ''; render(); }
      }
    }

    function renderAuthView(card) {
      appendHeader(card, t('多设备账号'), t('Passkey 账号与会话管理'));
      const tabList = el('div', { 'data-role': 'auth-tabs', role: 'tablist', className: 'vap-tabs' });
      [['login', t('登录')], ['register', t('注册')], ['recover', t('恢复')]].forEach(([mode, label]) => {
        const tabBtn = el('button', {
          type: 'button', role: 'tab', 'data-role': `tab-${mode}`, 'data-tab': mode,
          'aria-selected': state.tab === mode ? 'true' : 'false', disabled: state.busy, className: 'vap-tab',
        }, label);
        listen(tabBtn, 'click', () => {
          if (destroyed || state.busy || state.tab === mode) return;
          state.tab = mode; state.invite = ''; state.recoveryInput = ''; state.error = ''; state.notice = '';
          render();
        });
        tabList.appendChild(tabBtn);
      });
      card.appendChild(tabList);
      appendBanners(card);

      const hints = {
        login: t('使用已绑定的 Passkey 登录账号，无需邮箱验证码。'),
        register: t('使用邮箱与定向邀请码注册，并在当前设备创建 Passkey。'),
        recover: t('恢复将创建新 Passkey，并立即使旧 Passkey、全部已有会话与旧恢复码失效。'),
      };
      card.appendChild(el('p', { 'data-role': 'auth-hint', className: state.tab === 'recover' ? 'vap-banner vap-banner-warn' : 'vap-hint' }, hints[state.tab]));

      const form = el('form', { 'data-role': 'auth-form', 'data-mode': state.tab, className: 'vap-form' });
      listen(form, 'submit', handleAuthSubmit);
      form.appendChild(makeField(t('邮箱地址'), {
        type: 'email', 'data-role': 'email-input', autocomplete: state.tab === 'login' ? 'username webauthn' : 'username',
        placeholder: t('输入邮箱地址...'), value: state.email,
      }, (v) => { state.email = v; }));

      if (state.tab === 'register') {
        form.appendChild(makeField(t('邀请码'), {
          type: 'text', 'data-role': 'invite-input', autocomplete: 'one-time-code', spellcheck: 'false',
          placeholder: t('输入定向邀请码...'), value: state.invite,
        }, (v) => { state.invite = v; }));
      } else if (state.tab === 'recover') {
        form.appendChild(makeField(t('恢复码'), {
          type: 'text', 'data-role': 'recovery-input', autocomplete: 'off', spellcheck: 'false',
          placeholder: t('输入一次性恢复码...'), value: state.recoveryInput,
        }, (v) => { state.recoveryInput = v; }));
      }

      const labels = {
        login: state.busy ? t('正在验证 Passkey...') : t('使用 Passkey 登录'),
        register: state.busy ? t('正在创建 Passkey...') : t('创建 Passkey 并注册'),
        recover: state.busy ? t('正在恢复账号...') : t('验证恢复码并重建 Passkey'),
      };
      const submitBtn = el('button', { type: 'submit', 'data-role': 'submit-btn', disabled: state.busy, className: 'vap-btn vap-btn-primary' }, labels[state.tab]);
      listen(submitBtn, 'click', handleAuthSubmit);
      form.appendChild(submitBtn);
      card.appendChild(form);
      if (state.tab === 'login' && global.VibeAccountQr?.mountQrLoginTrigger) {
        global.VibeAccountQr.mountQrLoginTrigger(card, t, (res) => {
          applyAccountPayload(res); state.view = 'account'; global.VibeAccountWorkspace?.signedIn(); render();
        });
      }
    }

    function renderRecoveryCodeView(card) {
      const lead = state.recoverySource === 'recover'
        ? t('账号已恢复，旧 Passkey 与旧会话已全部失效！请立即保存下方新恢复码。')
        : t('注册成功！请立即保存下方恢复码。');
      appendHeader(card, t('保存一次性恢复码'), lead);
      appendBanners(card);
      card.appendChild(el('div', { 'data-role': 'recovery-warning', role: 'alert', className: 'vap-banner vap-banner-warn' }, t('此恢复码仅显示这一次，离开此页后无法再次查看。')));
      card.appendChild(el('div', { 'data-role': 'recovery-code-value', className: 'vap-code-box' }, state.recoveryCode));

      const copyBtn = el('button', { type: 'button', 'data-role': 'copy-recovery-btn', className: 'vap-btn vap-btn-secondary' }, state.copied ? t('已复制') : t('复制恢复码'));
      listen(copyBtn, 'click', handleCopyRecoveryCode);
      card.appendChild(copyBtn);

      const checkRow = el('label', { className: 'vap-check-row' });
      const checkbox = el('input', { type: 'checkbox', 'data-role': 'recovery-confirm-checkbox', checked: state.recoveryConfirmed });
      checkRow.appendChild(checkbox);
      checkRow.appendChild(el('span', null, t('我已妥善保存此恢复码，知晓它不会再次显示')));
      card.appendChild(checkRow);

      const continueBtn = el('button', { type: 'button', 'data-role': 'recovery-continue-btn', disabled: !state.recoveryConfirmed, className: 'vap-btn vap-btn-primary' }, t('继续进入工作台'));
      listen(continueBtn, 'click', handleConfirmRecoverySaved);
      card.appendChild(continueBtn);

      listen(checkbox, 'change', (e) => {
        const checked = Boolean(e && e.target ? e.target.checked : checkbox.checked);
        state.recoveryConfirmed = checked;
        continueBtn.disabled = !checked;
        if (!checked) continueBtn.setAttribute('disabled', 'disabled');
        else if (typeof continueBtn.removeAttribute === 'function') continueBtn.removeAttribute('disabled');
      });
    }

    function renderAccountView(card) {
      appendHeader(card, t('多设备账号'), t('Passkey 账号与会话管理'));
      appendBanners(card);

      const infoCard = el('div', { className: 'vap-account-card vap-account-compact' });
      const emailRow = el('div', { className: 'vap-badge-row' });
      emailRow.appendChild(el('span', { 'data-role': 'account-email', className: 'vap-email' }, state.accountEmail));
      if (!state.emailVerified) {
        emailRow.appendChild(el('span', { 'data-role': 'email-unverified-badge', className: 'vap-badge vap-badge-warn' }, t('邮箱未验证')));
      }
      infoCard.appendChild(emailRow);
      card.appendChild(infoCard);

      if (typeof global.mountDevicesSection === 'function' && typeof global.createDevicesApi === 'function') {
        const slot = el('div', { 'data-role': 'devices-slot' });
        card.appendChild(slot);
        const current = state.sessions.find((session) => session.current);
        devicesCleanup = global.mountDevicesSection(slot, global.createDevicesApi(), resolvedLang, current?.session_id);
      }

      const fold = el('details', { className: 'vap-sessions-fold', open: state.sessionsOpen ? '' : false });
      listen(fold, 'toggle', () => { state.sessionsOpen = Boolean(fold.open); });
      fold.appendChild(el('summary', null, `${t('已登录设备')} (${state.sessions.length})`));
      const list = el('div', { 'data-role': 'session-list', className: state.sessions.length ? 'vap-device-group' : 'vap-sessions' });
      if (!state.sessions.length) {
        list.appendChild(el('div', { 'data-role': 'empty-sessions', className: 'vap-empty' }, t('暂无活跃会话')));
      } else {
        const canRename = typeof api.renameSession === 'function', locked = Boolean(state.revokingId || state.savingRename);
        state.sessions.forEach((sess) => {
          const row = el('div', { 'data-role': 'session-row', 'data-session-id': sess.session_id, className: 'vap-device-row' });
          const info = el('div', { className: 'vap-session-info' }), badgeRow = el('div', { className: 'vap-badge-row' });
          badgeRow.appendChild(el('span', { 'data-role': 'session-badge', className: sess.current ? 'vap-badge vap-badge-current' : 'vap-badge vap-badge-muted' }, sess.current ? t('当前设备') : t('其他设备')));
          badgeRow.appendChild(el('span', { 'data-role': 'session-id', className: 'vap-session-id', title: sess.session_id }, sess.label || sess.session_id));
          info.appendChild(badgeRow);
          info.appendChild(el('div', { 'data-role': 'session-created', className: 'vap-session-meta' }, formatUtcSeconds(sess.created_at)));
          if (state.renamingId === sess.session_id) {
            const inp = el('input', { type: 'text', 'data-role': 'session-rename-input', className: 'vap-input', value: state.renameVal, placeholder: t('输入设备名称'), disabled: locked });
            listen(inp, 'input', (e) => { state.renameVal = e.target.value; });
            info.appendChild(inp);
          }
          row.appendChild(info);
          const acts = el('div', { className: 'vap-actions-nowrap' });
          if (state.renamingId === sess.session_id) {
            const saveBtn = el('button', { type: 'button', 'data-role': 'session-rename-save', disabled: locked, className: 'vap-btn vap-btn-secondary vap-btn-sm' }, t('保存'));
            const cancelBtn = el('button', { type: 'button', 'data-role': 'session-rename-cancel', disabled: locked, className: 'vap-btn vap-btn-secondary vap-btn-sm' }, t('取消'));
            listen(saveBtn, 'click', () => handleRenameSession(sess));
            listen(cancelBtn, 'click', () => { state.renamingId = ''; state.renameVal = ''; render(); });
            acts.appendChild(saveBtn); acts.appendChild(cancelBtn);
          } else {
            if (canRename) {
              const renBtn = el('button', { type: 'button', 'data-role': 'session-rename-btn', 'data-session-id': sess.session_id, disabled: locked, className: 'vap-btn vap-btn-secondary vap-btn-sm' }, t('重命名'));
              listen(renBtn, 'click', () => { state.sessionsOpen = true; state.renamingId = sess.session_id; state.renameVal = sess.label || ''; state.error = ''; render(); });
              acts.appendChild(renBtn);
            }
            const revokeBtn = el('button', { type: 'button', 'data-role': 'revoke-btn', 'data-session-id': sess.session_id, disabled: locked, className: 'vap-btn vap-btn-danger vap-btn-sm' }, state.revokingId === sess.session_id ? (sess.current ? t('退出中...') : t('撤销中...')) : (sess.current ? t('退出当前设备') : t('撤销此端')));
            listen(revokeBtn, 'click', () => handleRevoke(sess)); acts.appendChild(revokeBtn);
          }
          row.appendChild(acts); list.appendChild(row);
        });
      }
      fold.appendChild(list); card.appendChild(fold);
    }

    function render() {
      if (destroyed) return;
      clearRoot();
      const card = el('section', {
        'data-account-panel': 'true', 'data-i18n-skip': '1', 'data-lang': resolvedLang, 'data-view': state.view, className: 'vap-panel',
      });
      if (state.view === 'loading') {
        appendHeader(card, t('多设备账号'), t('Passkey 账号与会话管理'));
        card.appendChild(el('div', { 'data-role': 'loading', className: 'vap-loading' }, t('正在检查登录状态...')));
      } else if (state.view === 'recovery_code') renderRecoveryCodeView(card);
      else if (state.view === 'account') renderAccountView(card);
      else renderAuthView(card);
      root.appendChild(card);
    }

    render();
    Promise.resolve()
      .then(() => api.me())
      .then((res) => {
        if (destroyed) return;
        if (res && res.email) { applyAccountPayload(res); state.view = 'account'; }
        else state.view = 'auth';
        render();
      })
      .catch((err) => {
        if (destroyed) return;
        state.view = 'auth';
        if (!err || err.code !== 'unauthorized') state.error = mapErrorMessage(err, t);
        render();
      });

    return function cleanup() {
      if (destroyed) return;
      destroyed = true;
      wipeSecrets();
      state.email = '';
      state.accountEmail = '';
      state.sessions = [];
      clearRoot();
    };
  }

  global.mountAccountPanel = mountAccountPanel;
  if (typeof module !== 'undefined' && module.exports) module.exports = { mountAccountPanel };
})(typeof window !== 'undefined' ? window : globalThis);
