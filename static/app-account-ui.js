// Standalone Multi-Device Account UI (login, invite, resend countdown, verify, sessions, local entry)
(function initAccountUi(global) {
  const ERROR_CODE_TEXT = {
    invalid_input: '输入信息无效，请检查邮箱、邀请码或验证码',
    invalid_code: '验证码错误，请重新输入',
    expired: '验证码已过期，请重新发送',
    rate_limited: '请求过于频繁，请稍后再试',
    unauthorized: '登录状态已失效，请重新登录',
    unavailable: '账号服务暂不可用，请稍后重试',
    not_found: '未找到对应记录或会话',
  };

  function normalizeLang(lang) {
    return String(lang || 'zh').toLowerCase().startsWith('en') ? 'en' : 'zh';
  }

  function createTranslator(lang) {
    const resolved = normalizeLang(lang);
    return function t(zh, vars) {
      const dict = global.__VIBEONE_ACCOUNT_ZH_TO_EN || global.__VIBEONE_ZH_TO_EN || {};
      let out = resolved === 'en' ? (dict[zh] || zh) : zh;
      if (vars) {
        Object.keys(vars).forEach((k) => { out = out.replace(`{${k}}`, String(vars[k])); });
      }
      return out;
    };
  }

  function formatUtcSeconds(sec) {
    const n = Number(sec);
    if (!Number.isFinite(n) || n <= 0) return '-';
    const d = new Date(n * 1000);
    const pad = (v) => String(v).padStart(2, '0');
    return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} UTC`;
  }

  function isValidEmail(email) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email);
  }

  function mapErrorMessage(err, t) {
    const code = err && typeof err.code === 'string' ? err.code : '';
    return code && ERROR_CODE_TEXT[code] ? t(ERROR_CODE_TEXT[code]) : t('操作失败，请稍后重试');
  }

  function mountAccountUi(root, api, lang, onLocal) {
    if (!root) throw new Error('mountAccountUi requires a root element');
    if (!api || typeof api.me !== 'function' || typeof api.requestCode !== 'function'
        || typeof api.verify !== 'function' || typeof api.revoke !== 'function') {
      throw new Error('mountAccountUi requires a valid account api');
    }

    const doc = root.ownerDocument || global.document;
    const resolvedLang = normalizeLang(lang);
    const t = createTranslator(resolvedLang);

    const state = {
      view: 'loading',
      email: '',
      invite: '',
      code: '',
      challengeId: '',
      countdown: 0,
      sending: false,
      verifying: false,
      refreshing: false,
      revokingId: '',
      accountEmail: '',
      sessions: [],
      error: '',
      notice: '',
    };

    let destroyed = false;
    let timerId = null;
    let activeListeners = [];
    let sendBtnEl = null;

    function el(tag, attrs, text) {
      const node = doc.createElement(tag);
      if (attrs) {
        Object.keys(attrs).forEach((k) => {
          const v = attrs[k];
          if (v === undefined || v === null || v === false) return;
          if (k === 'className') node.className = v;
          else if (k === 'disabled') {
            node.disabled = Boolean(v);
            if (v) node.setAttribute('disabled', 'disabled');
          } else if (k === 'value') node.value = String(v);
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

    function clearListeners() {
      activeListeners.forEach(({ node, event, handler }) => {
        if (node && typeof node.removeEventListener === 'function') {
          node.removeEventListener(event, handler);
        }
      });
      activeListeners = [];
    }

    function clearCountdown() {
      if (timerId !== null) {
        global.clearInterval(timerId);
        timerId = null;
      }
      state.countdown = 0;
    }

    function getSendButtonLabel() {
      if (state.sending) return t('发送中...');
      if (state.countdown > 0) return t('{n} 秒后可重发', { n: state.countdown });
      return state.challengeId ? t('重新发送') : t('发送验证码');
    }

    function syncSendButton() {
      if (!sendBtnEl) return;
      const disabled = state.sending || state.verifying || state.countdown > 0;
      sendBtnEl.textContent = getSendButtonLabel();
      sendBtnEl.disabled = disabled;
      if (disabled) sendBtnEl.setAttribute('disabled', 'disabled');
      else if (typeof sendBtnEl.removeAttribute === 'function') sendBtnEl.removeAttribute('disabled');
    }

    function startCountdown(seconds) {
      clearCountdown();
      const total = Math.max(0, Math.ceil(Number(seconds) || 0));
      if (total <= 0) return;
      state.countdown = total;
      timerId = global.setInterval(() => {
        if (destroyed) {
          clearCountdown();
          return;
        }
        state.countdown = Math.max(0, state.countdown - 1);
        if (state.countdown <= 0) clearCountdown();
        syncSendButton();
      }, 1000);
    }

    function clearRoot() {
      sendBtnEl = null;
      clearListeners();
      while (root.firstChild) root.removeChild(root.firstChild);
    }

    function resetToLogin(notice, error) {
      clearCountdown();
      state.email = '';
      state.invite = '';
      state.accountEmail = '';
      state.sessions = [];
      state.challengeId = '';
      state.code = '';
      state.view = 'login';
      state.notice = notice || '';
      state.error = error || '';
    }

    function appendBanner(container) {
      if (state.error) {
        container.appendChild(el('div', {
          'data-role': 'error-banner',
          role: 'alert',
          className: 'rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200',
        }, state.error));
      }
      if (state.notice) {
        container.appendChild(el('div', {
          'data-role': 'notice-banner',
          role: 'status',
          className: 'rounded-lg border border-emerald-500/35 bg-emerald-950/40 px-3 py-2 text-xs text-emerald-200',
        }, state.notice));
      }
    }

    function appendLocalEntry(container) {
      if (typeof onLocal !== 'function') return;
      const wrap = el('div', { 'data-role': 'local-entry', className: 'pt-3 mt-3 border-t border-border/60 flex flex-col gap-2' });
      wrap.appendChild(el('div', { className: 'text-[11px] text-slate-400 text-center' }, t('或使用本地模式直接连接本机服务')));
      const btn = el('button', {
        type: 'button',
        'data-role': 'local-btn',
        className: 'w-full px-3 py-2 rounded-lg border border-border bg-bg/80 hover:bg-slate-800 text-xs text-slate-200 transition',
      }, t('继续本地使用'));
      listen(btn, 'click', () => { if (!destroyed) onLocal(); });
      wrap.appendChild(btn);
      container.appendChild(wrap);
    }

    async function handleSendCode() {
      if (destroyed || state.sending || state.verifying || state.countdown > 0) return;
      const email = state.email.trim();
      const invite = state.invite.trim();
      if (!isValidEmail(email)) {
        state.error = t('请输入有效的邮箱地址');
        state.notice = '';
        render();
        return;
      }
      state.sending = true;
      state.error = '';
      state.notice = '';
      render();
      try {
        const res = await api.requestCode(email, invite);
        if (destroyed) return;
        state.challengeId = String((res && res.challenge_id) || '');
        state.notice = t('验证码已发送，请查收邮箱');
        startCountdown(res && res.retry_after);
      } catch (err) {
        if (destroyed) return;
        state.error = mapErrorMessage(err, t);
        if (err && err.code === 'rate_limited' && Number(err.retry_after) > 0) {
          startCountdown(err.retry_after);
        }
      } finally {
        if (!destroyed) {
          state.sending = false;
          render();
        }
      }
    }

    async function handleVerify(ev) {
      if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
      if (destroyed || state.sending || state.verifying) return;
      const code = state.code.trim();
      if (!state.challengeId) {
        state.error = t('请先发送验证码');
        state.notice = '';
        render();
        return;
      }
      if (!code) {
        state.error = t('请输入验证码');
        state.notice = '';
        render();
        return;
      }
      state.verifying = true;
      state.error = '';
      state.notice = '';
      render();
      try {
        const res = await api.verify(state.challengeId, code);
        if (destroyed) return;
        clearCountdown();
        state.challengeId = '';
        state.code = '';
        state.accountEmail = String((res && res.email) || state.email.trim());
        state.sessions = Array.isArray(res && res.sessions) ? res.sessions.slice() : [];
        state.view = 'account';
      } catch (err) {
        if (destroyed) return;
        if (err && err.code === 'expired') state.challengeId = '';
        state.error = mapErrorMessage(err, t);
      } finally {
        if (!destroyed) {
          state.verifying = false;
          render();
        }
      }
    }

    async function handleRefresh() {
      if (destroyed || state.refreshing || state.revokingId) return;
      state.refreshing = true;
      state.error = '';
      render();
      try {
        const res = await api.me();
        if (destroyed) return;
        if (res && res.email) {
          state.accountEmail = String(res.email);
          state.sessions = Array.isArray(res.sessions) ? res.sessions.slice() : [];
          state.view = 'account';
        } else {
          resetToLogin('', '');
        }
      } catch (err) {
        if (destroyed) return;
        if (err && err.code === 'unauthorized') resetToLogin('', mapErrorMessage(err, t));
        else state.error = mapErrorMessage(err, t);
      } finally {
        if (!destroyed) {
          state.refreshing = false;
          render();
        }
      }
    }

    async function handleRevoke(session) {
      if (destroyed || !session || state.refreshing || state.revokingId) return;
      state.revokingId = session.session_id;
      state.error = '';
      state.notice = '';
      render();
      try {
        await api.revoke(session.session_id);
        if (destroyed) return;
        if (session.current) {
          resetToLogin(t('已退出当前设备'), '');
        } else {
          state.sessions = state.sessions.filter((s) => s.session_id !== session.session_id);
          state.notice = t('已退出该设备');
        }
      } catch (err) {
        if (destroyed) return;
        if (err && err.code === 'unauthorized') resetToLogin('', mapErrorMessage(err, t));
        else state.error = mapErrorMessage(err, t);
      } finally {
        if (!destroyed) {
          state.revokingId = '';
          render();
        }
      }
    }

    function makeField(labelText, inputAttrs, onInput) {
      const wrap = el('label', { className: 'flex flex-col gap-1 text-xs text-slate-300' });
      wrap.appendChild(el('span', null, labelText));
      const input = el('input', Object.assign({
        className: 'w-full px-3 py-2 rounded-lg border border-border bg-bg text-sm text-slate-100',
      }, inputAttrs));
      listen(input, 'input', (e) => onInput((e && e.target ? e.target.value : input.value) || ''));
      wrap.appendChild(input);
      return wrap;
    }

    function renderLoginView(card) {
      card.appendChild(el('h2', { 'data-role': 'title', className: 'text-base font-semibold text-slate-100' }, t('账号登录')));
      card.appendChild(el('p', { className: 'text-xs text-slate-400' }, t('使用邮箱验证码登录，同步与管理多端设备')));
      appendBanner(card);

      const form = el('form', { 'data-role': 'login-form', className: 'flex flex-col gap-3' });
      listen(form, 'submit', handleVerify);
      form.appendChild(makeField(t('邮箱地址'), {
        type: 'email', autocomplete: 'username', 'data-role': 'email-input', placeholder: t('输入邮箱地址...'), value: state.email,
      }, (v) => { state.email = v; }));
      form.appendChild(makeField(t('邀请码（首次注册填写）'), {
        type: 'text', autocomplete: 'off', 'data-1p-ignore': '', 'data-lpignore': 'true', 'data-form-type': 'other', 'data-role': 'invite-input', placeholder: t('如有邀请码请填写'), value: state.invite,
      }, (v) => { state.invite = v; }));

      const sendBtn = el('button', {
        type: 'button',
        'data-role': 'send-code-btn',
        disabled: state.sending || state.verifying || state.countdown > 0,
        className: 'w-full px-3 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-xs font-medium text-white transition',
      }, getSendButtonLabel());
      sendBtnEl = sendBtn;
      listen(sendBtn, 'click', handleSendCode);
      form.appendChild(sendBtn);

      if (state.challengeId) {
        const verifyBox = el('div', { 'data-role': 'verify-section', className: 'flex flex-col gap-2 pt-2 border-t border-border/60' });
        verifyBox.appendChild(makeField(t('验证码'), {
          type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', 'data-role': 'code-input', placeholder: t('输入验证码...'), value: state.code,
        }, (v) => { state.code = v; }));
        const verifyBtn = el('button', {
          type: 'submit',
          'data-role': 'verify-btn',
          disabled: state.sending || state.verifying,
          className: 'w-full px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-xs font-medium text-white transition',
        }, state.verifying ? t('验证中...') : t('验证并登录'));
        listen(verifyBtn, 'click', handleVerify);
        verifyBox.appendChild(verifyBtn);
        form.appendChild(verifyBox);
      }

      card.appendChild(form);
      appendLocalEntry(card);
    }

    function renderAccountView(card) {
      const header = el('div', { className: 'flex items-center justify-between gap-2' });
      const titleBox = el('div', { className: 'min-w-0' });
      titleBox.appendChild(el('div', { className: 'text-[11px] text-slate-400' }, t('当前账号')));
      titleBox.appendChild(el('div', { 'data-role': 'account-email', className: 'text-sm font-semibold text-slate-100 truncate' }, state.accountEmail));
      header.appendChild(titleBox);

      const refreshBtn = el('button', {
        type: 'button',
        'data-role': 'refresh-btn',
        disabled: state.refreshing || Boolean(state.revokingId),
        className: 'px-2.5 py-1 rounded-lg border border-border bg-bg hover:bg-slate-800 disabled:opacity-50 text-xs text-slate-200',
      }, t('刷新'));
      listen(refreshBtn, 'click', handleRefresh);
      header.appendChild(refreshBtn);
      card.appendChild(header);

      appendBanner(card);
      card.appendChild(el('div', { className: 'text-xs font-medium text-slate-300' }, t('已登录设备')));

      const list = el('div', { 'data-role': 'session-list', className: 'flex flex-col gap-2' });
      if (!state.sessions.length) {
        list.appendChild(el('div', { 'data-role': 'empty-sessions', className: 'text-xs text-slate-500 py-2' }, t('暂无活跃会话')));
      } else {
        state.sessions.forEach((sess) => {
          const row = el('div', {
            'data-role': 'session-row',
            'data-session-id': sess.session_id,
            className: 'flex items-center justify-between gap-2 px-3 py-2 rounded-lg border border-border/70 bg-bg/70',
          });
          const info = el('div', { className: 'min-w-0 flex flex-col gap-0.5' });
          const top = el('div', { className: 'flex items-center gap-2' });
          top.appendChild(el('span', { 'data-role': 'session-id', className: 'font-mono text-xs text-slate-200 truncate' }, sess.session_id));
          top.appendChild(el('span', {
            'data-role': 'session-badge',
            className: sess.current
              ? 'px-1.5 py-0.5 rounded text-[10px] bg-emerald-500/15 text-emerald-300'
              : 'px-1.5 py-0.5 rounded text-[10px] bg-slate-700/60 text-slate-300',
          }, sess.current ? t('当前设备') : t('其他设备')));
          info.appendChild(top);
          info.appendChild(el('div', { 'data-role': 'session-created', className: 'text-[10px] text-slate-400' }, `${t('登录时间')}: ${formatUtcSeconds(sess.created_at)}`));
          row.appendChild(info);

          const isRevoking = state.revokingId === sess.session_id;
          const revokeBtn = el('button', {
            type: 'button',
            'data-role': 'revoke-btn',
            'data-session-id': sess.session_id,
            disabled: state.refreshing || Boolean(state.revokingId),
            className: 'px-2.5 py-1 rounded-lg border border-rose-500/35 bg-rose-950/40 hover:bg-rose-950/70 disabled:opacity-50 text-xs text-rose-300 shrink-0',
          }, isRevoking ? t('退出中...') : (sess.current ? t('退出当前设备') : t('退出此端')));
          listen(revokeBtn, 'click', () => handleRevoke(sess));
          row.appendChild(revokeBtn);
          list.appendChild(row);
        });
      }

      card.appendChild(list);
      appendLocalEntry(card);
    }

    function render() {
      if (destroyed) return;
      clearRoot();
      const card = el('section', {
        'data-account-ui': 'true',
        'data-lang': resolvedLang,
        'data-view': state.view,
        className: 'w-full max-w-md mx-auto rounded-2xl border border-border bg-card p-5 flex flex-col gap-3',
      });
      if (state.view === 'loading') {
        card.appendChild(el('div', { 'data-role': 'loading', className: 'text-xs text-slate-400 py-4 text-center' }, t('正在检查登录状态...')));
      } else if (state.view === 'account') {
        renderAccountView(card);
      } else {
        renderLoginView(card);
      }
      root.appendChild(card);
    }

    render();

    Promise.resolve()
      .then(() => api.me())
      .then((res) => {
        if (destroyed) return;
        if (res && res.email) {
          state.accountEmail = String(res.email);
          state.sessions = Array.isArray(res.sessions) ? res.sessions.slice() : [];
          state.view = 'account';
        } else {
          state.view = 'login';
        }
        render();
      })
      .catch((err) => {
        if (destroyed) return;
        state.view = 'login';
        if (!err || err.code !== 'unauthorized') state.error = mapErrorMessage(err, t);
        render();
      });

    return function cleanup() {
      if (destroyed) return;
      destroyed = true;
      clearCountdown();
      clearRoot();
    };
  }

  global.mountAccountUi = mountAccountUi;
})(typeof window !== 'undefined' ? window : globalThis);
