    // =========================================================================
    // Agent Collaboration UI Rendering & AGY Request Collapsing
    // =========================================================================
    const COLLAB_STATUS_META = {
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

    const COLLAB_ERROR_MAP = {
      fixed: '当前由环境变量固定配置，无法在界面修改。',
      other: '另一会话正在占用协作通道，请先关闭该会话的协作或等待其任务结束。',
      busy: '当前会话或任务正在运行中，请等待结束后再修改协作设置。',
      accounts: '请选择至少一个执行账号',
      child: '协作子会话不能继续委派任务。',
      empty: 'Codex 会话需先发送一条消息建立会话后，才能开启协作。',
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
      if (!document.getElementById('btn-collab') && els.btnModel && els.btnModel.parentNode) {
        const btn = document.createElement('button');
        btn.id = 'btn-collab';
        btn.type = 'button';
        btn.className = 'hidden h-8 px-2.5 rounded-xl border border-border/80 bg-bg hover:bg-card active:scale-[0.98] inline-flex items-center gap-1 text-xs text-slate-300 transition shrink-0';
        btn.title = '会话协作设置与任务进度';
        btn.innerHTML =
          '<svg class="w-3.5 h-3.5 shrink-0 text-blue-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">' +
          '<path stroke-linecap="round" stroke-linejoin="round" d="M18 18.72a9.094 9.094 0 003.741-.479 3 3 0 00-4.682-2.72m.94 3.198l.001.031c0 .225-.012.447-.037.666A11.944 11.944 0 0112 21c-2.17 0-4.207-.576-5.963-1.584A6.062 6.062 0 016 18.719m12 0a5.971 5.971 0 00-.941-3.197m0 0A5.995 5.995 0 0012 12.75a5.995 5.995 0 00-5.058 2.772m0 0a3 3 0 00-4.681 2.72 8.986 8.986 0 003.74.477m.94-3.197a5.971 5.971 0 00-.94 3.197M15 6.75a3 3 0 11-6 0 3 3 0 016 0zm6 3a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0zm-13.5 0a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0z"/>' +
          '</svg>' +
          '<span id="btn-collab-label">协作</span>' +
          '<span id="btn-collab-badge" class="hidden px-1.5 py-0 rounded-full text-[10px] font-medium bg-blue-500/25 text-blue-200"></span>';
        els.btnModel.insertAdjacentElement('afterend', btn);
      }

      if (!document.getElementById('collab-bar')) {
        const anchor = document.getElementById('composer-card');
        if (anchor && anchor.parentNode) {
          const bar = document.createElement('div');
          bar.id = 'collab-bar';
          bar.className = 'hidden collab-bar';
          anchor.parentNode.insertBefore(bar, anchor);
        }
      }
    }

    function renderCollabToolbarButton(data, visible) {
      const btn = document.getElementById('btn-collab');
      const label = document.getElementById('btn-collab-label');
      const badge = document.getElementById('btn-collab-badge');
      if (!btn) return;
      btn.classList.toggle('hidden', !visible);
      if (!visible) return;
      const tasks = Array.isArray(data?.tasks) ? data.tasks : [];
      const approvals = tasks.filter((t) => t.status === 'approval').length;
      const activeCount = tasks.filter(collabIsActiveTask).length;
      const submittedCount = tasks.filter((t) => t.status === 'submitted').length;
      const isOn = Boolean(data && data.mode && data.mode !== 'off');
      btn.classList.toggle('collab-pill-active', isOn && !approvals);
      btn.classList.toggle('collab-pill-warn', approvals > 0);
      if (label) {
        label.textContent = isOn ? (COLLAB_MODE_LABELS[data.mode] || '协作') : '协作';
      }
      if (badge) {
        const count = approvals || activeCount || submittedCount;
        badge.textContent = count > 0 ? String(count) : '';
        badge.classList.toggle('hidden', count <= 0);
      }
    }

    function renderCollabBar(data, collapsed) {
      const bar = document.getElementById('collab-bar');
      if (!bar) return;
      if (!data) {
        bar.classList.add('hidden');
        bar.innerHTML = '';
        return;
      }
      if (data.child && data.parent) {
        const pTitle = data.parent.title || data.parent.session_id || '';
        const pName = typeof profileDisplayName === 'function' ? profileDisplayName(data.parent.profile) : data.parent.profile;
        bar.classList.remove('hidden');
        bar.innerHTML =
          '<div class="collab-bar-head">' +
          '<div class="flex items-center gap-1.5 min-w-0 text-blue-200">' +
          '<span class="collab-badge collab-badge-running">当前为协作子会话</span>' +
          `<span class="text-slate-300 truncate">${escapeHtml(pName)} · ${escapeHtml(pTitle)}</span>` +
          '</div>' +
          '<button type="button" data-collab-goto-parent="1" class="px-2 py-0.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-[11px] text-white shrink-0 active:scale-95 transition">返回主会话</button>' +
          '</div>';
        return;
      }
      const tasks = Array.isArray(data.tasks) ? data.tasks : [];
      const interesting = tasks.filter((t) => collabIsActiveTask(t) || t.status === 'submitted');
      if (!interesting.length) {
        bar.classList.add('hidden');
        bar.innerHTML = '';
        return;
      }
      const listHtml = collapsed
        ? ''
        : '<div class="collab-bar-list">' +
          interesting
            .slice(0, 5)
            .map((t) => {
              const meta = COLLAB_STATUS_META[t.status] || { label: t.status, cls: 'collab-badge-muted' };
              const prof = collabAgentProfile(t.agent);
              const profLabel = typeof profileDisplayName === 'function' ? profileDisplayName(prof) : prof;
              const btns = [];
              if (t.status === 'approval') {
                btns.push(`<button type="button" data-collab-act="approve" data-tid="${escapeHtml(t.task_id)}" class="px-2 py-0.5 rounded-md bg-amber-600 hover:bg-amber-500 text-[10px] text-white font-medium active:scale-95 transition">批准委派</button>`);
              }
              if (t.session_id) {
                btns.push(`<button type="button" data-collab-open-child="${escapeHtml(t.session_id)}" data-agent="${escapeHtml(prof)}" data-title="${escapeHtml(t.title || '')}" class="px-2 py-0.5 rounded-md border border-border bg-bg hover:bg-card text-[10px] text-slate-200 active:scale-95 transition">查看会话</button>`);
              }
              if (t.status === 'submitted') {
                btns.push(`<button type="button" data-collab-act="accept" data-tid="${escapeHtml(t.task_id)}" class="px-2 py-0.5 rounded-md bg-emerald-600 hover:bg-emerald-500 text-[10px] text-white font-medium active:scale-95 transition">验收通过</button>`);
              }
              if (t.status === 'approval' || t.status === 'queued' || t.status === 'running') {
                btns.push(`<button type="button" data-collab-act="cancel" data-tid="${escapeHtml(t.task_id)}" class="px-2 py-0.5 rounded-md border border-rose-500/40 text-[10px] text-rose-300 hover:bg-rose-950/50 active:scale-95 transition">停止任务</button>`);
              }
              return (
                '<div class="collab-task-row">' +
                '<div class="flex items-center justify-between gap-2">' +
                '<div class="flex items-center gap-1.5 min-w-0">' +
                `<span class="text-[11px] font-medium text-blue-300 shrink-0">${escapeHtml(profLabel)}</span>` +
                `<span class="text-xs text-slate-200 truncate">${escapeHtml(t.title || t.task_id)}</span>` +
                '</div>' +
                `<span class="collab-badge ${meta.cls}">${escapeHtml(meta.label)}</span>` +
                '</div>' +
                (btns.length ? `<div class="flex items-center flex-wrap gap-1.5">${btns.join('')}</div>` : '') +
                '</div>'
              );
            })
            .join('') +
          '</div>';
      bar.classList.remove('hidden');
      bar.innerHTML =
        '<div class="collab-bar-head">' +
        '<div class="flex items-center gap-1.5 min-w-0 text-blue-200 font-medium">' +
        '<span class="w-1.5 h-1.5 rounded-full bg-blue-400 animate-soft-pulse shrink-0"></span>' +
        '<span>Agent 协作</span>' +
        `<span class="text-slate-400 font-normal">(${interesting.length})</span>` +
        '</div>' +
        '<div class="flex items-center gap-1.5 shrink-0">' +
        `<button type="button" data-collab-bar-toggle="1" class="px-1.5 py-0.5 rounded-md text-[10px] text-slate-300 hover:bg-card transition">${collapsed ? '展开' : '收起'}</button>` +
        '<button type="button" data-collab-open-modal="1" class="px-2 py-0.5 rounded-md border border-border bg-bg hover:bg-card text-[10px] text-slate-200 transition">管理</button>' +
        '</div>' +
        '</div>' +
        listHtml;
    }

    function renderCollabTaskCard(t, owner, openReworkTid) {
      const meta = COLLAB_STATUS_META[t.status] || { label: t.status, cls: 'collab-badge-muted' };
      const prof = collabAgentProfile(t.agent);
      const profLabel = typeof profileDisplayName === 'function' ? profileDisplayName(prof) : prof;
      const canRevise = owner && t.session_id && (t.status === 'submitted' || t.status === 'failed') && Number(t.revisions || 0) < 2;
      const actions = [];
      if (owner && t.status === 'approval') {
        actions.push(`<button type="button" data-collab-act="approve" data-tid="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-500 text-[11px] text-white font-medium active:scale-95 transition">批准委派</button>`);
      }
      if (t.session_id) {
        actions.push(`<button type="button" data-collab-open-child="${escapeHtml(t.session_id)}" data-agent="${escapeHtml(prof)}" data-title="${escapeHtml(t.title || '')}" class="px-2.5 py-1 rounded-lg border border-border bg-bg hover:bg-card text-[11px] text-slate-200 active:scale-95 transition">查看会话</button>`);
      }
      if (owner && t.status === 'submitted') {
        actions.push(`<button type="button" data-collab-act="accept" data-tid="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-[11px] text-white font-medium active:scale-95 transition">验收通过</button>`);
      }
      if (canRevise) {
        actions.push(`<button type="button" data-collab-rework-toggle="${escapeHtml(t.task_id)}" class="px-2.5 py-1 rounded-lg border border-blue-500/40 bg-blue-500/10 hover:bg-blue-500/20 text-[11px] text-blue-200 active:scale-95 transition">要求返工</button>`);
      }
      if (owner && (t.status === 'approval' || t.status === 'queued' || t.status === 'running')) {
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

      const summaryHtml = t.summary
        ? '<div class="rounded-lg border border-border/60 bg-bg/70 p-2 space-y-1">' +
          `<div class="flex items-center justify-between text-[10px] text-slate-400"><span>执行摘要</span>${t.truncated ? '<span class="text-amber-300">已截断</span>' : ''}</div>` +
          `<div class="text-[11px] text-slate-300 whitespace-pre-wrap break-words max-h-36 overflow-y-auto">${escapeHtml(t.summary)}</div>` +
          '</div>'
        : '';

      const reworkHtml = openReworkTid === t.task_id
        ? `<div class="pt-1.5 space-y-1.5" data-collab-rework-box="${escapeHtml(t.task_id)}">` +
          `<textarea rows="2" data-collab-rework-input="${escapeHtml(t.task_id)}" placeholder="输入返工要求..." class="w-full rounded-xl border border-border bg-bg px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-blue-500 focus:outline-none resize-none"></textarea>` +
          `<div class="flex justify-end"><button type="button" data-collab-rework-submit="${escapeHtml(t.task_id)}" class="px-3 py-1 rounded-lg bg-blue-600 hover:bg-blue-500 text-xs text-white font-medium active:scale-95 transition">发送返工</button></div>` +
          '</div>'
        : '';

      return (
        '<div class="rounded-xl border border-border/80 bg-bg/60 p-3 space-y-2">' +
        '<div class="flex items-start justify-between gap-2">' +
        '<div class="min-w-0">' +
        `<div class="text-xs font-medium text-slate-100 break-words">${escapeHtml(t.title || t.task_id)}</div>` +
        `<div class="text-[11px] text-slate-400 mt-0.5 flex items-center gap-1.5"><span>${escapeHtml(profLabel)}</span>${t.revisions ? `<span>· R${Number(t.revisions)}</span>` : ''}</div>` +
        '</div>' +
        `<span class="collab-badge ${meta.cls}">${escapeHtml(meta.label)}</span>` +
        '</div>' +
        approvalHtml +
        summaryHtml +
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
          const old = node.querySelector('.collab-json-log');
          if (old) {
            old.remove();
            body.classList.remove('hidden');
          }
          delete node.dataset.collabCollapsedLen;
          return;
        }
        if (node.dataset.collabCollapsedLen === String(raw.length) && node.querySelector('.collab-json-log')) {
          body.classList.add('hidden');
          return;
        }
        node.dataset.collabCollapsedLen = String(raw.length);
        body.classList.add('hidden');
        let details = node.querySelector('.collab-json-log');
        if (!details) {
          details = document.createElement('details');
          details.className = 'collab-json-log';
          body.insertAdjacentElement('beforebegin', details);
        }
        const opLabel = COLLAB_OP_LABELS[parsed.obj.op] || parsed.obj.op;
        const extra = parsed.obj.data?.title || parsed.obj.profile || (parsed.obj.id ? parsed.obj.id.slice(0, 8) : '');
        const pretty = JSON.stringify(parsed.obj, null, 2);
        details.innerHTML =
          '<summary>' +
          '<span class="flex items-center gap-1.5 min-w-0">' +
          '<span class="text-[10px] px-1.5 py-0 rounded bg-blue-500/20 text-blue-200 shrink-0">协作请求</span>' +
          `<span class="font-medium text-slate-200 shrink-0">${escapeHtml(opLabel)}</span>` +
          (extra ? `<span class="text-slate-400 truncate">${escapeHtml(String(extra))}</span>` : '') +
          '</span>' +
          '<span class="text-[10px] text-slate-400 shrink-0">JSON</span>' +
          '</summary>' +
          `<pre data-i18n-skip="1">${escapeHtml(pretty)}</pre>`;
      });
    }
