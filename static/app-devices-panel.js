// Embeddable Work Devices management section for the Relay Account Center
(function initDevicesPanel(global) {
  'use strict';

  const ERROR_TEXT = Object.freeze({
    invalid_input: '输入信息无效，请检查授权码或设备名称',
    unauthorized: '登录状态已失效，请重新登录',
    not_found: '授权码无效或已被使用',
    expired: '授权码已过期，请在设备上重新生成',
    already_bound: '该设备已被其他账号绑定',
    client_untrusted: '新控制端需在目标设备确认信任后方可远程操作',
    identity_changed: '设备身份发生变化，请重新绑定后再使用',
    rate_limited: '请求过于频繁，请稍后再试',
    unavailable: '设备服务暂不可用，请稍后重试',
  });

  function createT(lang) {
    const isEn = String(lang || 'zh').toLowerCase().startsWith('en');
    return (zh) => {
      if (!isEn) return zh;
      const dict = global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN || {};
      return Object.prototype.hasOwnProperty.call(dict, zh) ? dict[zh] : zh;
    };
  }

  function mapErr(err, t) {
    const code = err && typeof err.code === 'string' ? err.code : '';
    return code && ERROR_TEXT[code] ? t(ERROR_TEXT[code]) : t('设备服务暂不可用，请稍后重试');
  }

  function mountDevicesSection(root, api, lang, sessionId = '') {
    if (!root || !api) return () => {};
    const doc = root.ownerDocument || global.document;
    const t = createT(lang);
    const workspace = global.VibeAccountWorkspace;

    const state = {
      loading: true,
      busy: false,
      devices: [],
      showAdd: false,
      verifyHost: '',
      scannedHost: '',
      code: '',
      preview: null,
      renameId: '',
      renameVal: '',
      confirmUnbindId: '',
      error: '',
      notice: '',
    };

    let destroyed = false;
    let listeners = [];

    function el(tag, attrs, text) {
      const node = doc.createElement(tag);
      if (attrs) {
        Object.keys(attrs).forEach((k) => {
          const v = attrs[k];
          if (v === undefined || v === null || v === false) return;
          if (k === 'className') node.className = v;
          else if (k === 'disabled') { node.disabled = true; node.setAttribute('disabled', 'disabled'); }
          else if (k === 'value') node.value = String(v);
          else node.setAttribute(k, String(v));
        });
      }
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    }

    function on(node, ev, fn) {
      node.addEventListener(ev, fn);
      listeners.push({ node, ev, fn });
    }

    function clear() {
      listeners.forEach(({ node, ev, fn }) => node && node.removeEventListener(ev, fn));
      listeners = [];
      while (root.firstChild) root.removeChild(root.firstChild);
    }

    async function load() {
      state.loading = true;
      state.error = '';
      render();
      try {
        const res = await api.list();
        if (destroyed) return;
        state.devices = Array.isArray(res && res.devices) ? res.devices : [];
        const selected = await workspace?.land(state.devices, sessionId, () => destroyed);
        if (selected) await enterWorkspace(selected);
      } catch (err) {
        if (destroyed) return;
        state.error = mapErr(err, t);
      } finally {
        if (!destroyed) {
          state.loading = false;
          render();
        }
      }
    }

    async function enterWorkspace(device) {
      state.busy = true;
      state.error = '';
      state.notice = t('正在连接工作台…');
      render();
      try {
        // A cloud session ID is not a project session on the selected Host.
        if (typeof VIEW_STORAGE_KEY !== 'undefined') {
          for (const name of ['sessionStorage', 'localStorage']) {
            try {
              const store = global[name];
              if (JSON.parse(store.getItem(VIEW_STORAGE_KEY))?.profile === 'muse') {
                store.removeItem(VIEW_STORAGE_KEY);
              }
            } catch (_) {}
          }
        }
        await workspace.connect(device, api, () => destroyed);
      } catch (err) {
        state.error = ERROR_TEXT[err.code] ? mapErr(err, t) : t('连接失败，请确认目标电脑已上线并完成绑定，再刷新重试。');
      } finally {
        state.notice = '';
        state.busy = false;
        if (!destroyed) render();
      }
    }

    async function doPreview() {
      if (state.busy) return;
      state.busy = true;
      state.error = '';
      state.notice = '';
      render();
      try {
        const preview = await api.previewBind(state.code);
        if ([state.verifyHost, state.scannedHost].some(id => id && preview.host_id !== id)) {
          state.error = t('授权码与所选设备不匹配，请在目标电脑上重新获取。');
          return;
        }
        state.preview = preview;
      } catch (err) {
        state.preview = null;
        state.error = mapErr(err, t);
      } finally {
        if (!destroyed) { state.busy = false; render(); }
      }
    }

    async function doClaim() {
      if (state.busy) return;
      state.busy = true;
      state.error = '';
      render();
      try {
        const claimed = await api.claimBind(state.code);
        state.code = '';
        state.preview = null;
        state.showAdd = false;
        state.verifyHost = '';
        state.scannedHost = '';
        state.notice = t('设备已绑定');
        if (workspace && claimed?.device?.client_trusted && claimed.device.online) {
          state.notice = t('正在连接工作台…');
          render();
          // Allow the Host's two-second claim poll to persist the device token.
          await new Promise(resolve => setTimeout(resolve, 2500));
          if (destroyed) return;
          state.devices = [claimed.device, ...state.devices.filter(d => d.host_id !== claimed.device.host_id)];
          await enterWorkspace(claimed.device);
          return;
        }
        await load();
      } catch (err) {
        state.error = mapErr(err, t);
      } finally {
        if (!destroyed) { state.busy = false; render(); }
      }
    }

    async function doRename(bid) {
      if (state.busy) return;
      state.busy = true;
      state.error = '';
      render();
      try {
        const res = await api.rename(bid, state.renameVal);
        const updated = res && res.device;
        if (updated) {
          state.devices = state.devices.map((d) => (d.binding_id === bid ? updated : d));
        }
        state.renameId = '';
        state.renameVal = '';
        state.notice = t('设备名称已更新');
      } catch (err) {
        state.error = mapErr(err, t);
      } finally {
        if (!destroyed) { state.busy = false; render(); }
      }
    }

    async function doUnbind(bid) {
      if (state.busy) return;
      state.busy = true;
      state.error = '';
      render();
      try {
        await api.unbind(bid);
        workspace?.leave(bid);
        state.devices = state.devices.filter((d) => d.binding_id !== bid);
        state.confirmUnbindId = '';
        state.notice = t('已解绑设备（本地文件与会话已保留）');
      } catch (err) {
        state.error = mapErr(err, t);
      } finally {
        if (!destroyed) { state.busy = false; render(); }
      }
    }

    function renderAddCard() {
      const box = el('div', { className: 'vap-account-card', 'data-devices-add-box': '1' });
      if (state.verifyHost) box.appendChild(el('strong', { className: 'vap-session-id' }, state.verifyHost));
      box.appendChild(el('p', { className: 'vap-hint' }, t('在电脑打开 http://127.0.0.1:8766 → 设置 → 工作设备绑定 → 绑定账号，然后扫码或输入 12 位授权码。')));
      if (!state.preview && typeof VibeQrScanner !== 'undefined' && VibeQrScanner.scanBinding) {
        const scan = el('button', { type:'button', className:'vap-btn vap-btn-primary',
          disabled:state.busy, 'data-devices-scan':'1' }, t('扫码绑定电脑'));
        on(scan, 'click', () => VibeQrScanner.scanBinding((code, host) => {
          if (destroyed) return;
          state.code = code;
          state.scannedHost = host;
          return doPreview();
        }, t));
        box.appendChild(scan);
      }
      const input = el('input', {
        className: 'vap-input',
        type: 'text',
        autocomplete: 'off',
        'data-1p-ignore': '',
        'data-lpignore': 'true',
        'data-form-type': 'other',
        placeholder: t('授权码（如 XXXX-XXXX-XXXX）'),
        value: state.code,
        disabled: state.busy || Boolean(state.preview),
        'data-devices-code-input': '1',
      });
      on(input, 'input', (e) => { state.scannedHost = ''; state.code = e.target.value; });
      box.appendChild(input);

      if (state.preview) {
        const p = state.preview;
        const info = el('div', { className: 'vap-banner vap-banner-warn' });
        const count = Array.isArray(p.agents_summary) ? p.agents_summary.length : 0;
        info.appendChild(el('div', { className: 'vap-email' }, `${p.name} (${p.platform || 'host'})`));
        info.appendChild(el('div', { className: 'vap-session-meta' }, `${p.host_id} · ${count} Agents`));
        info.appendChild(el('div', { className: 'vap-session-meta' }, t('绑定后此账号可远程访问该工作设备，随时可在两端解绑。')));
        box.appendChild(info);

        const row = el('div', { className: 'vap-badge-row' });
        const confirmBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-primary', disabled: state.busy, 'data-devices-claim': '1',
        }, state.busy ? t('绑定中...') : t('确认绑定'));
        on(confirmBtn, 'click', doClaim);
        const cancelBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-secondary', disabled: state.busy,
        }, t('取消'));
        on(cancelBtn, 'click', () => { state.preview = null; state.error = ''; render(); });
        row.appendChild(confirmBtn);
        row.appendChild(cancelBtn);
        box.appendChild(row);
      } else {
        const lookBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-primary', disabled: state.busy, 'data-devices-preview': '1',
        }, state.busy ? t('查询中...') : t('查询设备'));
        on(lookBtn, 'click', doPreview);
        box.appendChild(lookBtn);
      }
      return box;
    }

    function renderDeviceRow(d) {
      const card = el('div', { className: 'vap-session-row', 'data-device-id': d.binding_id });
      const info = el('div', { className: 'vap-session-info' });

      const titleRow = el('div', { className: 'vap-badge-row' });
      titleRow.appendChild(el('div', { className: 'vap-session-id', title: d.host_id }, d.name));
      if (d.status === 'pending_verify') {
        titleRow.appendChild(el('span', { className: 'vap-badge vap-badge-warn' }, t('待验证')));
      } else if (d.online) {
        titleRow.appendChild(el('span', { className: 'vap-badge vap-badge-current' }, t('在线')));
      } else {
        titleRow.appendChild(el('span', { className: 'vap-badge vap-badge-muted' }, t('离线')));
      }
      info.appendChild(titleRow);
      const platMap = { darwin: 'macOS', linux: 'Linux', win32: 'Windows' };
      const plat = platMap[String(d.platform || '').toLowerCase()] || d.platform || 'Host';
      info.appendChild(el('div', { className: 'vap-session-meta', title: d.host_id }, plat));
      if (d.status === 'pending_verify') {
        const verify = el('button', { type: 'button', className: 'vap-btn vap-btn-primary',
          disabled: state.busy, 'data-device-verify': d.binding_id }, t('验证这台电脑'));
        on(verify, 'click', () => {
          toggleBinding(true, d.host_id);
          root.querySelector('[data-devices-code-input]').focus();
        });
        info.appendChild(verify);
      }

      const inWorkspace = Boolean(workspace && (workspace.credential || workspace.cloud));
      if (workspace && !inWorkspace && d.status === 'active' && d.online && d.client_trusted) {
        const current = workspace.credential?.bindingId === d.binding_id;
        const enter = el('button', { type: 'button', className: 'vap-btn vap-btn-primary',
          disabled: state.busy || current, 'data-device-connect': d.binding_id },
          current ? t('当前工作台') : t('进入工作台'));
        on(enter, 'click', () => enterWorkspace(d));
        info.appendChild(enter);
      }
      if (state.renameId === d.binding_id) {
        const inp = el('input', {
          className: 'vap-input', type: 'text', autocomplete: 'off',
          'data-1p-ignore': '', 'data-lpignore': 'true', 'data-form-type': 'other',
          value: state.renameVal,
          placeholder: t('输入新的设备名称'), 'data-device-rename-input': d.binding_id,
        });
        on(inp, 'input', (e) => { state.renameVal = e.target.value; });
        info.appendChild(inp);
      }
      card.appendChild(info);

      const acts = el('div', { className: 'vap-actions-nowrap' });
      if (state.renameId === d.binding_id) {
        const saveBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-secondary', disabled: state.busy, 'data-device-rename-save': d.binding_id,
        }, t('保存'));
        on(saveBtn, 'click', () => doRename(d.binding_id));
        const cancelBtn = el('button', { type: 'button', className: 'vap-btn vap-btn-secondary', disabled: state.busy }, t('取消'));
        on(cancelBtn, 'click', () => { state.renameId = ''; render(); });
        acts.appendChild(saveBtn);
        acts.appendChild(cancelBtn);
      } else {
        const renBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-secondary', disabled: state.busy, 'data-device-rename': d.binding_id,
        }, t('重命名'));
        on(renBtn, 'click', () => { state.renameId = d.binding_id; state.renameVal = d.name; state.confirmUnbindId = ''; render(); });
        acts.appendChild(renBtn);
      }

      if (state.confirmUnbindId === d.binding_id) {
        const okBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-danger', disabled: state.busy, 'data-device-unbind-confirm': d.binding_id,
        }, t('确认解绑'));
        on(okBtn, 'click', () => doUnbind(d.binding_id));
        acts.appendChild(okBtn);
      } else {
        const unBtn = el('button', {
          type: 'button', className: 'vap-btn vap-btn-danger', disabled: state.busy, 'data-device-unbind': d.binding_id,
        }, t('解绑'));
        on(unBtn, 'click', () => { state.confirmUnbindId = d.binding_id; state.renameId = ''; render(); });
        acts.appendChild(unBtn);
      }
      card.appendChild(acts);
      return card;
    }

    function toggleBinding(open, host = '') {
      state.showAdd = open;
      state.verifyHost = host;
      state.scannedHost = '';
      state.code = state.error = state.notice = '';
      state.preview = null;
      render();
    }

    function render() {
      clear();
      const wrap = el('div', { className: 'vap-sessions', 'data-devices-section': '1' });
      const head = el('div', { className: 'vap-account-top' });
      head.appendChild(el('div', { className: 'vap-section-label' }, t('工作设备')));
      const headBtns = el('div', { className: 'vap-badge-row' });
      const refBtn = el('button', { type: 'button', className: 'vap-btn vap-btn-secondary', disabled: state.loading || state.busy }, t('刷新设备'));
      on(refBtn, 'click', load);
      const addBtn = el('button', {
        type: 'button', className: 'vap-btn vap-btn-secondary', disabled: state.busy, 'data-devices-toggle-add': '1',
      }, state.showAdd ? t('收起') : t('添加设备'));
      on(addBtn, 'click', () => toggleBinding(!state.showAdd));
      headBtns.appendChild(refBtn);
      headBtns.appendChild(addBtn);
      head.appendChild(headBtns);
      wrap.appendChild(head);

      if (state.error) wrap.appendChild(el('div', { className: 'vap-banner vap-banner-error' }, state.error));
      if (state.notice) wrap.appendChild(el('div', { className: 'vap-banner vap-banner-notice' }, state.notice));
      if (state.showAdd) wrap.appendChild(renderAddCard());

      if (state.loading) {
        wrap.appendChild(el('div', { className: 'vap-loading' }, t('正在加载设备...')));
      } else if (!state.devices.length) {
        wrap.appendChild(el('div', { className: 'vap-empty' }, t('暂未绑定工作设备')));
      } else {
        state.devices.forEach((d) => wrap.appendChild(renderDeviceRow(d)));
      }
      root.appendChild(wrap);
    }

    load();
    return () => { destroyed = true; clear(); };
  }

  global.mountDevicesSection = mountDevicesSection;
})(typeof window !== 'undefined' ? window : globalThis);
