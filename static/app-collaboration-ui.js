    // =========================================================================
    // Agent Collaboration UI Rendering & AGY Request Collapsing
    // =========================================================================
    const COLLAB_STATUS_META = {
      disconnected: { label: '连接中断', cls: 'collab-badge-queued', active: true },
      approval: { label: '待确认', cls: 'collab-badge-approval', active: true },
      queued: { label: '排队中', cls: 'collab-badge-queued', active: true },
      running: { label: '执行中', cls: 'collab-badge-running', active: true },
      cancelling: { label: '正在停止', cls: 'collab-badge-queued', active: true },
      submitted: { label: '待验收', cls: 'collab-badge-submitted', active: false },
      completed: { label: '已验收', cls: 'collab-badge-completed', active: false },
      failed: { label: '失败', cls: 'collab-badge-failed', active: false },
      cancelled: { label: '已取消', cls: 'collab-badge-muted', active: false },
      timed_out: { label: '已超时', cls: 'collab-badge-failed', active: false },
      interrupted: { label: '已中断', cls: 'collab-badge-muted', active: false },
    };

    const COLLAB_MODE_LABELS = {
      off: '关闭',
      requested: '按需协作',
      auto: '自主协作',
      confirm: '委派前确认',
    };

    const COLLAB_STRATEGY_HINTS = {
      balanced: '兼顾交付质量、耗时和各账号额度。',
      save_lead: '默认将调研、实现、测试与复核委派给协作账号并按额度动态选模重试，主账号专注决策、整合与定向验收。',
      save_total: '减少重复阅读和调度开销，小任务优先由主账号完成。',
      speed: '优先并行处理互不依赖的任务，缩短等待时间。',
      quality: '复杂任务优先使用高推理强度，必要时安排独立复核。',
    };

    function renderCollabStrategy(mode, strategy, locked) {
      const wrap = document.getElementById('collab-strategy-wrap');
      const select = document.getElementById('collab-strategy');
      const hint = document.getElementById('collab-strategy-hint');
      if (!wrap || !select || !hint) return;
      wrap.classList.toggle('hidden', mode === 'off');
      select.disabled = locked || mode === 'off';
      select.value = strategy;
      hint.textContent = COLLAB_STRATEGY_HINTS[strategy];
    }

    function renderCollabAgentListFallback(agentList, choices, draftAgents, locked) {
      if (!choices.length) {
        agentList.innerHTML = '<div class="text-xs text-slate-400 px-3 py-2 rounded-xl border border-border/60 bg-bg/80">暂无其他已登录账号可供协作，请先在「设置 → 账号池」中登录。</div>';
        return;
      }
      agentList.innerHTML = choices.map((c) => {
        const checked = draftAgents.has(c.name);
        const badge = c.engine === 'codex'
          ? '<span class="px-1.5 py-[1px] rounded bg-emerald-500/20 text-emerald-300 text-[10px] border border-emerald-500/30 shrink-0">Codex</span>'
          : '<span class="px-1.5 py-[1px] rounded bg-blue-500/20 text-blue-300 text-[10px] border border-blue-500/30 shrink-0">Agy</span>';
        const busy = c.busy
          ? '<span class="text-[10px] text-amber-300 shrink-0">忙碌</span>'
          : '<span class="text-[10px] text-emerald-300 shrink-0">空闲</span>';
        const display = typeof profileDisplayName === 'function' ? profileDisplayName(c.name) : c.name;
        return `<label class="flex items-center justify-between gap-2 px-3 py-2 rounded-xl border cursor-pointer select-none transition ${checked ? 'border-blue-500/50 bg-blue-600/15' : 'border-border/70 bg-bg/80 hover:bg-card'}">` +
          `<span class="flex items-center gap-2 min-w-0"><input type="checkbox" data-collab-agent="${escapeHtml(c.name)}" ${checked ? 'checked' : ''} ${locked ? 'disabled' : ''} class="w-4 h-4 rounded border-border bg-bg" />${badge}<span class="text-xs font-medium text-slate-100 truncate">${escapeHtml(display)}</span></span>${busy}</label>`;
      }).join('');
    }

    const COLLAB_ERROR_MAP = {
      workspace_id: '请选择已授权的项目目录。',
      readonly: '此项目仅允许只读任务。',
      workdir: '请选择存在的项目目录，或输入绝对路径。',
      device: '设备不可用，请检查 Relay 连接与设备绑定',
      fixed: '当前由环境变量固定配置，无法在界面修改。',
      other: '另一会话正在占用协作通道，请先关闭该会话的协作或等待其任务结束。',
      busy: '当前会话或任务正在运行中，请等待结束后再修改协作设置。',
      accounts: '请选择至少一个执行账号',
      child: '协作子会话不能继续委派任务。',
      empty: '当前 Codex 会话未加载，请重新打开会话后再试。',
      unavailable: '本地协作服务暂不可用（端口可能被占用），请稍后重试。',
      resume: '刷新 Codex 会话凭证失败，请重试。',
      inactive: '协作服务未激活，请先开启协作。',
    };

    const COLLAB_OP_LABELS = {
      agents: '查询可用账号',
      tasks: '查询任务列表',
      quota: '查询账号额度',
      create: '派发委派任务',
      wait: '等待任务结果',
      result: '获取任务结果',
      details: '读取任务详情',
      messages: '提交返工指令',
      cancel: '取消委派任务',
      accept: '验收委派任务',
    };

    function collabAgentProfile(agentId) {
      const raw = String(agentId || '');
      return raw.startsWith('local/') ? raw.slice(6) : raw;
    }

    function collabFormatError(detail, fallback = '操作失败') {
      const key = String(detail || '').trim();
      return COLLAB_ERROR_MAP[key] || key || fallback;
    }

    function collabIsActiveTask(task) {
      return Boolean(task && COLLAB_STATUS_META[task.status] && COLLAB_STATUS_META[task.status].active);
    }

    function ensureCollabMounts() {
      const collabSlot = document.getElementById('composer-collab-slot');
      if (!document.getElementById('btn-collab') && (collabSlot || (els.btnModel && els.btnModel.parentNode))) {
        const btn = document.createElement('button');
        btn.id = 'btn-collab';
        btn.type = 'button';
        btn.className = collabSlot
          ? 'hidden composer-collab-btn'
          : 'hidden h-8 px-2.5 rounded-xl border border-border/80 bg-bg hover:bg-card active:scale-[0.98] inline-flex items-center gap-1 text-xs text-slate-300 transition shrink-0';
        btn.title = '会话协作设置与任务进度';
        btn.innerHTML =
          '<svg class="w-4 h-4 shrink-0 text-blue-400" fill="none" stroke="currentColor" stroke-width="1.9" viewBox="0 0 24 24">' +
          '<path stroke-linecap="round" stroke-linejoin="round" d="M18 18.72a9.094 9.094 0 003.741-.479 3 3 0 00-4.682-2.72m.94 3.198l.001.031c0 .225-.012.447-.037.666A11.944 11.944 0 0112 21c-2.17 0-4.207-.576-5.963-1.584A6.062 6.062 0 016 18.719m12 0a5.971 5.971 0 00-.941-3.197m0 0A5.995 5.995 0 0012 12.75a5.995 5.995 0 00-5.058 2.772m0 0a3 3 0 00-4.681 2.72 8.986 8.986 0 003.74.477m.94-3.197a5.971 5.971 0 00-.94 3.197M15 6.75a3 3 0 11-6 0 3 3 0 016 0zm6 3a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0zm-13.5 0a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0z"/>' +
          '</svg>' +
          '<span id="btn-collab-label" class="composer-collab-label">协作</span>' +
          '<span id="btn-collab-dot" class="collab-active-dot hidden" aria-hidden="true"></span>' +
          '<span id="btn-collab-badge" class="hidden px-1.5 py-0 rounded-full text-[10px] font-medium bg-blue-500/25 text-blue-200"></span>';
        if (collabSlot) collabSlot.appendChild(btn);
        else els.btnModel.insertAdjacentElement('afterend', btn);
      }
      const headerDir = document.getElementById('header-dir');
      if (!document.getElementById('collab-header-pill') && headerDir && headerDir.parentNode) {
        const pill = document.createElement('button');
        pill.id = 'collab-header-pill';
        pill.type = 'button';
        pill.dataset.collabOpenModal = '1';
        pill.className = 'hidden sm:hidden collab-header-pill text-[10px] px-1.5 py-0 rounded-full border shrink-0 inline-flex items-center gap-1 active:scale-95 transition';
        pill.title = '查看协作任务与子会话';
        headerDir.insertAdjacentElement('afterend', pill);
      }
    }

    function renderCollabHeaderPill(visible, isChild, approvals, activeCount, submittedCount) {
      const pill = document.getElementById('collab-header-pill');
      if (!pill) return;
      const show = Boolean(visible && !isChild && (approvals > 0 || activeCount > 0 || submittedCount > 0));
      pill.classList.toggle('hidden', !show);
      if (!show) return;
      pill.classList.remove('is-approval', 'is-running', 'is-submitted');
      if (approvals > 0) {
        pill.classList.add('is-approval');
        pill.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0"></span><span>${approvals} 待确认</span>`;
      } else if (activeCount > 0) {
        pill.classList.add('is-running');
        pill.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-blue-400 animate-soft-pulse shrink-0"></span><span>${activeCount} 协作中</span>`;
      } else {
        pill.classList.add('is-submitted');
        pill.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-purple-400 shrink-0"></span><span>${submittedCount} 待验收</span>`;
      }
    }

    function renderCollabModalTabs(activeTab, taskCount, isChild) {
      const bar = document.getElementById('collab-modal-tabs');
      const cfg = document.getElementById('collab-config-section');
      const tasksSec = document.getElementById('collab-tasks-section');
      const badge = document.getElementById('collab-tab-tasks-count');
      if (bar) bar.classList.toggle('hidden', isChild);
      if (badge) {
        badge.textContent = taskCount > 0 ? String(taskCount) : '';
        badge.classList.toggle('hidden', taskCount <= 0);
      }
      document.querySelectorAll('[data-collab-tab]').forEach((b) => {
        const on = b.getAttribute('data-collab-tab') === activeTab;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-selected', String(on));
      });
      if (cfg) cfg.classList.toggle('hidden', isChild || activeTab !== 'settings');
      if (tasksSec) tasksSec.classList.toggle('hidden', !isChild && activeTab !== 'tasks');
    }

    function renderCollabToolbarButton(data, visible) {
      const btn = document.getElementById('btn-collab');
      const label = document.getElementById('btn-collab-label');
      const dot = document.getElementById('btn-collab-dot');
      const badge = document.getElementById('btn-collab-badge');
      if (!btn) {
        renderCollabHeaderPill(false, false, 0, 0, 0);
        return;
      }
      btn.classList.toggle('hidden', !visible);
      if (!visible) {
        renderCollabHeaderPill(false, false, 0, 0, 0);
        return;
      }
      const tasks = Array.isArray(data?.tasks) ? data.tasks : [];
      const approvals = tasks.filter((t) => t.status === 'approval').length;
      const activeCount = tasks.filter(collabIsActiveTask).length;
      const submittedCount = tasks.filter((t) => t.status === 'submitted').length;
      const isOn = Boolean(data && data.mode && data.mode !== 'off');
      const count = approvals || activeCount || submittedCount;
      renderCollabHeaderPill(visible, Boolean(data?.child), approvals, activeCount, submittedCount);
      btn.classList.toggle('collab-pill-active', isOn && !approvals);
      btn.classList.toggle('collab-pill-warn', approvals > 0);
      if (label) {
        label.textContent = '协作';
      }
      if (dot) {
        dot.classList.toggle('hidden', !isOn || count > 0);
      }
      if (badge) {
        badge.textContent = count > 0 ? String(count) : '';
        badge.classList.toggle('hidden', count <= 0);
      }
    }

    function renderCollabTaskCard(t, owner, openReworkTid) {
      const meta = COLLAB_STATUS_META[t.status] || { label: t.status, cls: 'collab-badge-muted' };
      const prof = collabAgentProfile(t.agent);
      const profLabel = typeof profileDisplayName === 'function' ? profileDisplayName(prof) : prof;
      const canRevise = owner && (t.remote || t.session_id) && (t.status === 'submitted' || t.status === 'failed') && Number(t.revisions || 0) < 2;
      const actions = [];
      if (owner && t.status === 'approval') {
        actions.push(`<button type="button" data-collab-act="approve" data-tid="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-500 text-[11px] text-white font-medium active:scale-95 transition">批准委派</button>`);
      }
      if (owner && t.status === 'submitted') {
        actions.push(`<button type="button" data-collab-act="accept" data-tid="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-[11px] text-white font-medium active:scale-95 transition">验收通过</button>`);
      }
      if (canRevise) {
        actions.push(`<button type="button" data-collab-rework-toggle="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg border border-blue-500/40 bg-blue-500/10 hover:bg-blue-500/20 text-[11px] text-blue-200 active:scale-95 transition">要求返工</button>`);
      }
      if (owner && (t.status === 'approval' || t.status === 'queued' || t.status === 'running' || t.status === 'disconnected')) {
        actions.push(`<button type="button" data-collab-act="cancel" data-tid="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg border border-rose-500/40 text-[11px] text-rose-300 hover:bg-rose-950/50 active:scale-95 transition">停止任务</button>`);
      }

      let approvalHtml = '';
      if (t.status === 'approval') {
        const paths = Array.isArray(t.allowed_paths) && t.allowed_paths.length
          ? t.allowed_paths.map((p) => `<code class="px-1.5 py-0.5 rounded bg-bg border border-border/70 text-[10px] text-slate-200">${escapeHtml(p)}</code>`).join(' ')
          : '<span class="text-[11px] text-slate-400">只读任务</span>';
        const criteria = Array.isArray(t.criteria) && t.criteria.length
          ? `<div class="space-y-0.5"><div class="text-[10px] text-slate-400">验收标准</div><ul class="list-disc pl-4 text-[11px] text-slate-300 space-y-0.5">${t.criteria.map((c) => `<li>${escapeHtml(c)}</li>`).join('')}</ul></div>`
          : '';
        approvalHtml =
          '<div class="rounded-lg border border-amber-500/30 bg-amber-950/20 p-2.5 space-y-1.5">' +
          `<div class="text-[10px] text-amber-300">任务指令</div><div class="text-[11px] text-slate-200 whitespace-pre-wrap break-words">${escapeHtml(t.instruction || '')}</div>` +
          `<div class="space-y-1"><div class="text-[10px] text-slate-400">允许修改路径</div><div class="flex flex-wrap gap-1">${paths}</div></div>` +
          criteria +
          '</div>';
      }

      const reworkHtml = openReworkTid === t.task_id
        ? `<div class="pt-1.5 space-y-1.5" data-collab-rework-box="${escapeHtml(t.task_id)}">` +
          `<textarea rows="2" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" data-collab-rework-input="${escapeHtml(t.task_id)}" placeholder="输入返工要求..." class="w-full rounded-xl border border-border bg-bg px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-blue-500 focus:outline-none resize-none"></textarea>` +
          `<div class="flex justify-end"><button type="button" data-collab-rework-submit="${escapeHtml(t.task_id)}" class="px-3 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-xs text-white font-medium active:scale-95 transition">发送返工</button></div>` +
          '</div>'
        : '';

      const clickAttrs = t.remote || t.session_id
        ? ` data-view-task="${escapeHtml(t.task_id)}" role="button" tabindex="0"`
        : '';
      const clickCls = t.remote || t.session_id ? ' cursor-pointer hover:border-blue-500/45 hover:bg-card/60 transition' : '';
      const chevHtml = t.remote || t.session_id
        ? '<svg class="w-3.5 h-3.5 text-slate-500 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg>'
        : '';

      return (
        `<div data-link-detail="${escapeHtml(t.task_id)}"${clickAttrs} class="rounded-xl border border-border/80 bg-bg/60 p-3 space-y-2${clickCls}">` +
        '<div class="flex items-start justify-between gap-2">' +
        '<div class="min-w-0">' +
        `<div class="text-xs font-medium text-slate-100 break-words">${escapeHtml(t.title || t.task_id)}</div>` +
        `<div class="text-[11px] text-slate-400 mt-0.5 flex items-center flex-wrap gap-1.5"><span>${escapeHtml(t.member_name || profLabel)}</span>${t.model ? `<span class="px-1.5 py-0 rounded bg-slate-800/80 text-[10px] text-slate-300">${escapeHtml(t.model)}</span>` : ''}${t.revisions ? `<span>· R${Number(t.revisions)}</span>` : ''}</div>` +
        '</div>' +
        `<div class="flex items-center gap-1 shrink-0"><span class="collab-badge ${meta.cls}">${escapeHtml(meta.label)}</span>${chevHtml}</div>` +
        '</div>' +
        (t.workdir ? `<div class="text-[11px] text-slate-400 break-all"><span data-i18n-skip="1">${escapeHtml(t.workdir)}</span>${t.access === 'read' ? ' · <span>只读</span>' : ''}</div>` : '') +
        approvalHtml +
        (actions.length ? `<div class="flex items-center flex-wrap gap-1.5 pt-0.5">${actions.join('')}</div>` : '') +
        reworkHtml +
        '</div>'
      );
    }

    function parseAgyCollabJson(raw) {
      let text = String(raw || '').trim();
      if (!text) return null;
      if (text.startsWith('```json\n') && text.endsWith('\n```')) {
        text = text.slice(8, -4).trim();
      }
      if (!text.startsWith('{') || !text.endsWith('}') || text.length > 32000) return null;
      try {
        const obj = JSON.parse(text);
        if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return null;
        if (typeof obj.vibeone !== 'string' || !/^[a-f0-9]{12}$/.test(obj.vibeone)) return null;
        if (typeof obj.op !== 'string' || !Object.prototype.hasOwnProperty.call(COLLAB_OP_LABELS, obj.op)) return null;
        return { obj, rawText: text };
      } catch (_) {
        return null;
      }
    }

    function formatCollabReqMeta(obj) {
      const op = String(obj?.op || '');
      const opLabel = COLLAB_OP_LABELS[op] || op;
      const agentId = obj?.data?.agent || '';
      const prof = agentId ? collabAgentProfile(agentId) : '';
      const agentLabel = prof
        ? (typeof profileDisplayName === 'function' ? profileDisplayName(prof) : prof)
        : '';
      let extra = '';
      if (op === 'create') {
        const title = obj?.data?.title || '';
        const model = obj?.data?.model ? `[${obj.data.model}]` : '';
        extra = [model, title].filter(Boolean).join(' ');
      } else if (op === 'wait') {
        const ids = Array.isArray(obj?.data?.task_ids) ? obj.data.task_ids : [];
        extra = ids.length > 1 ? `${ids.length} 个任务` : (ids[0] ? String(ids[0]).slice(0, 8) : '');
      } else if (op === 'quota') {
        extra = obj?.profile || '';
      } else if (obj?.id) {
        extra = String(obj.id).slice(0, 8);
      }
      const previewParts = [opLabel];
      if (agentLabel) previewParts.push(agentLabel);
      if (extra) previewParts.push(String(extra));
      return {
        op,
        opLabel,
        agentLabel,
        extra: String(extra || ''),
        preview: previewParts.join(' · ').slice(0, 72),
      };
    }

    function _createCollabProcessGroup(isLive) {
      const group = document.createElement('details');
      group.className = 'process-group collab-process-group';
      group.dataset.live = isLive ? '1' : '0';
      group.open = false;
      group.innerHTML =
        '<summary>' +
        '<svg class="pg-chevron w-3.5 h-3.5 text-slate-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg>' +
        '<span class="pg-icon shrink-0 flex items-center"></span>' +
        '<span class="pg-title font-medium text-slate-300 shrink-0"></span>' +
        '<span class="pg-preview text-[11px] text-slate-500 truncate flex-1"></span>' +
        '</summary>' +
        '<div class="process-group-body"></div>';
      return group;
    }

    function _mergeCollabTimelineGroups() {
      if (!els.chatList) return;
      const isCollabNode = (el) => Boolean(el && el.dataset && el.dataset.collabReq === '1');
      const isProcessGroup = (el) => Boolean(el && el.tagName === 'DETAILS' && el.classList.contains('process-group'));
      const children = Array.from(els.chatList.children);
      let i = 0;
      while (i < children.length) {
        if (!isCollabNode(children[i]) && !isProcessGroup(children[i])) {
          i += 1;
          continue;
        }
        let j = i;
        let hasCollab = false;
        while (j < children.length && (isCollabNode(children[j]) || isProcessGroup(children[j]))) {
          if (isCollabNode(children[j]) || children[j].classList.contains('collab-process-group')) {
            hasCollab = true;
          }
          j += 1;
        }
        const run = children.slice(i, j);
        i = j;
        if (!hasCollab) continue;

        if (run.length === 1 && isProcessGroup(run[0])) {
          if (typeof updateProcessGroupSummary === 'function') updateProcessGroupSummary(run[0]);
          continue;
        }

        let targetGroup = run.find(isProcessGroup) || null;
        let anyLive = false;
        let keepOpen = false;
        run.forEach((el) => {
          if (isProcessGroup(el)) {
            if (el.dataset.live === '1') anyLive = true;
            if (el.dataset.userToggled === '1' && el.open) keepOpen = true;
          }
        });
        if (!anyLive && state.running) {
          let last = els.chatList.lastElementChild;
          if (last && last.id === 'muse-typing-indicator') last = last.previousElementSibling;
          if (last === run[run.length - 1]) anyLive = true;
        }

        if (!targetGroup) {
          targetGroup = _createCollabProcessGroup(anyLive);
          els.chatList.insertBefore(targetGroup, run[0]);
        } else {
          if (targetGroup !== run[0]) {
            els.chatList.insertBefore(targetGroup, run[0]);
          }
          targetGroup.dataset.live = anyLive ? '1' : '0';
          if (keepOpen) {
            targetGroup.dataset.userToggled = '1';
            targetGroup.open = true;
          } else if (targetGroup.dataset.userToggled !== '1') {
            targetGroup.open = false;
          }
        }

        const targetBody = targetGroup.querySelector('.process-group-body');
        if (!targetBody) continue;
        const orderedItems = [];
        run.forEach((el) => {
          if (isProcessGroup(el)) {
            const b = el.querySelector('.process-group-body');
            if (b) Array.from(b.children).forEach((ch) => orderedItems.push(ch));
          } else {
            orderedItems.push(el);
          }
        });
        orderedItems.forEach((ch) => targetBody.appendChild(ch));
        run.forEach((el) => {
          if (isProcessGroup(el) && el !== targetGroup) el.remove();
        });
        if (typeof updateProcessGroupSummary === 'function') updateProcessGroupSummary(targetGroup);
      }
    }

    function collapseAgyCollabMessages() {
      if (!els.chatList) return;
      const nodes = els.chatList.querySelectorAll('[data-item-type="assistant"][data-item-id]');
      nodes.forEach((node) => {
        const item = state.itemsById.get(node.dataset.itemId || '');
        const raw = String(item?.text || '');
        const body = node.querySelector('.md-body');
        if (!body) return;
        const parsed = parseAgyCollabJson(raw);
        if (!parsed) {
          if (node.dataset.collabReq === '1') {
            const old = node.querySelector('.collab-json-log');
            if (old) old.remove();
            node.classList.remove('collab-req-node');
            delete node.dataset.collabReq;
            delete node.dataset.collabOp;
            delete node.dataset.collabPreview;
            delete node.dataset.collabCollapsedLen;
            body.classList.remove('hidden');
            const parentGroup = node.closest('details.process-group');
            if (parentGroup && parentGroup.parentNode === els.chatList) {
              parentGroup.insertAdjacentElement('afterend', node);
              if (typeof updateProcessGroupSummary === 'function') updateProcessGroupSummary(parentGroup);
            }
          }
          return;
        }
        const meta = formatCollabReqMeta(parsed.obj);
        node.dataset.collabReq = '1';
        node.dataset.collabOp = meta.op;
        node.dataset.collabPreview = meta.preview;
        node.classList.add('collab-req-node');
        body.classList.add('hidden');
        if (node.dataset.collabCollapsedLen === String(raw.length) && node.querySelector('.collab-json-log')) {
          return;
        }
        node.dataset.collabCollapsedLen = String(raw.length);
        let details = node.querySelector('.collab-json-log');
        if (!details) {
          details = document.createElement('details');
          details.className = 'collab-json-log';
          body.insertAdjacentElement('beforebegin', details);
        }
        const pretty = JSON.stringify(parsed.obj, null, 2);
        details.innerHTML =
          '<summary>' +
          '<span class="flex items-center gap-1.5 min-w-0">' +
          '<svg class="collab-chevron w-3 h-3 text-slate-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg>' +
          '<span class="w-1.5 h-1.5 rounded-full bg-blue-400 shrink-0"></span>' +
          `<span class="font-medium text-slate-200 shrink-0">${escapeHtml(meta.opLabel)}</span>` +
          (meta.agentLabel ? `<span class="text-[10px] px-1.5 py-0 rounded bg-blue-500/20 text-blue-200 shrink-0">${escapeHtml(meta.agentLabel)}</span>` : '') +
          (meta.extra ? `<span class="text-slate-400 truncate">${escapeHtml(meta.extra)}</span>` : '') +
          '</span>' +
          '<span class="text-[10px] text-slate-500 shrink-0">JSON</span>' +
          '</summary>' +
          `<pre data-i18n-skip="1">${escapeHtml(pretty)}</pre>`;
        const parentGroup = node.closest('details.process-group');
        if (parentGroup && typeof updateProcessGroupSummary === 'function') {
          updateProcessGroupSummary(parentGroup);
        }
      });
      _mergeCollabTimelineGroups();
    }
