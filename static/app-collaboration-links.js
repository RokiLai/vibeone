    // Navigation, sidebar branches and per-turn cards share one authenticated snapshot.
    const collabLinks = (() => {
      let links = [], group = [], parent = null, pendingDetail = '', key = '', focused = '';
      const esc = escapeHtml;
      const profile = t => collabAgentProfile(t.agent);
      const name = p => esc(profileDisplayName(p));
      const live = () => links.some(t => collabIsActiveTask(t) || t.status === 'submitted');
      const icon = '<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="5" cy="4" r="2.4"/><circle cx="15" cy="10" r="2.4"/><circle cx="5" cy="16" r="2.4"/><path d="M5 6.5v7M5 7q0 3 4 3h3.5"/></svg>';

      function tint(p) {
        const id = profileDisplayName(p);
        const hue = Array.from(id).reduce((h, c) => (h * 37 + c.codePointAt(0)) % 360, 0);
        return `--agent:hsl(${hue} 77% 73%)`;
      }

      function status(t) {
        const meta = COLLAB_STATUS_META[t.status] || COLLAB_STATUS_META.interrupted;
        const rework = t.revised && meta.active;
        return `<span class="collab-badge ${rework ? 'collab-badge-approval' : meta.cls}">${rework ? '<span>返工</span>' : ''}<span>${meta.label}</span></span>`;
      }

      function linkButton(t, kind, content) {
        const sid = t.session_id || '';
        const selected = sid === state.currentSessionId;
        const attrs = t.remote && t.parent === state.currentSessionId ? `data-link-show="${esc(t.task_id)}"` : selected ? 'aria-current="page"' : sid ? `data-link-go="${esc(t.task_id)}"` : 'disabled';
        return `<button type="button" class="cl-link ${kind}" style="${tint(profile(t))}" ${attrs}
          title="${esc(t.title)}"><i aria-hidden="true"></i><b data-i18n-skip="1">${name(profile(t))}</b>${content}</button>`;
      }

      function top() {
        let nav = document.getElementById('collab-links');
        if (state.viewMode === 'home' || !state.currentSessionId || !parent || !group.length) { nav?.remove(); return; }
        const root = {agent: parent.profile, session_id: parent.session_id, title: parent.title, task_id: 'parent'};
        if (root.session_id === state.currentSessionId) { nav?.remove(); return; }
        if (!nav) {
          nav = document.createElement('nav');
          nav.id = 'collab-links';
          document.querySelector('#header-dir')?.closest('header')?.after(nav);
        }
        nav.dataset.role = 'child';
        const first = linkButton(root, 'cl-parent', '<span>返回主控</span>');
        if (nav._html !== first) {
          nav.dataset.key = key;
          nav._html = first;
          nav.innerHTML = first;
        }
      }

      function branch(t, mini) {
        const title = `<span class="cl-title" data-i18n-skip="1">${esc(t.title)}</span>`;
        const action = mini || !_collab.data?.tasks?.some(row => row.task_id === t.task_id) ? '' :
          `<button type="button" class="cl-detail" data-link-show="${esc(t.task_id)}">任务详情</button>`;
        const clock = mini ? '' : `<time data-start="${Number(t.created)}" data-end="${collabIsActiveTask(t) ? 0 : Number(t.updated)}"></time>`;
        return `<div class="cl-branch" data-phase="${esc(t.status)}" style="${tint(profile(t))}">
          ${linkButton(t, 'cl-worker', title)}${status(t)}${clock}${action}</div>`;
      }

      function groupLabel(tasks) {
        const gs = groupCollabTasks(tasks);
        if (gs.length !== 1 || gs[0].ungrouped) return '';
        const text = [gs[0].groupId, gs[0].groupTitle].filter(Boolean).join(' · ') || gs[0].label;
        return `<span class="cl-group-label" data-i18n-skip="1">· ${esc(text)}</span>`;
      }

      function groupHead(g) {
        const id = g.groupId ? `<span class="cl-sub-id" data-i18n-skip="1">${esc(g.groupId)}</span>` : '';
        const title = g.groupTitle ? `<span class="cl-title" data-i18n-skip="1">${esc(g.groupTitle)}</span>`
          : g.groupId ? '' : `<span class="cl-title">${esc(g.label)}</span>`;
        return id + title + `<span class="cl-count">${g.stats.completed} / ${g.stats.total}</span>`;
      }

      function branches(box, tasks, mini) {
        const groups = groupCollabTasks(tasks);
        if (mini && (groups.length > 1 || tasks.some(t => t.group_id || t.group_title))) {
          const prev = new Map(Array.from(box.querySelectorAll(':scope > .cl-subtree'))
            .map(d => [d.dataset.key, d]));
          return groups.map(g => {
            const def = g.stats.defaultOpen, old = prev.get(g.key);
            const open = old && old.dataset.def === String(def) ? old.open : def;
            return `<details class="cl-subtree" data-key="${esc(g.key)}" data-def="${def}"${open ? ' open' : ''}>` +
              `<summary>${groupHead(g)}</summary>${g.tasks.map(t => branch(t, mini)).join('')}</details>`;
          }).join('');
        }
        if (!mini && groups.length > 1) {
          return groups.map(g => `<div class="cl-card-group-hdr">${groupHead(g)}</div>` +
            g.tasks.map(t => branch(t, mini)).join('')).join('');
        }
        return tasks.map(t => branch(t, mini)).join('');
      }

      function tree(anchor, tasks, mini) {
        let box = anchor.nextElementSibling;
        const cls = mini ? 'cl-tree' : 'cl-card';
        const done = tasks.filter(t => t.status === 'completed').length;
        const finished = done === tasks.length;
        const fresh = !box?.classList.contains(cls);
        if (fresh) {
          box = document.createElement('details');
          box.className = cls;
          if (!mini) box.dataset.ephemeralCard = 'collaboration';
          anchor.after(box);
        }
        const owner = mini ? '' : `<b data-i18n-skip="1" style="${tint(parent.profile)}">${name(parent.profile)}</b>`;
        const html = `<summary>${icon}<span>Agent 协作</span>${mini ? '' : groupLabel(tasks)}${owner}
          <span class="cl-count">${finished ? '✓ ' : ''}${done} / ${tasks.length} <span>已验收</span></span></summary>` +
          branches(box, tasks, mini);
        if (box._html !== html) {
          if (fresh || box._finished !== finished) box.open = !finished;
          box._finished = finished;
          box._html = html;
          box.innerHTML = html;
        }
        return box;
      }

      function syncSidebar() {
        const list = els.sidebarSessions;
        if (!list || key !== _collabSessionKey()) return;
        const keep = new Set();
        if (typeof isSidebarCollabFolderMode === 'function' && isSidebarCollabFolderMode()) {
          list.querySelectorAll('.cl-tree').forEach(n => n.remove());
          return;
        }
        const byParent = new Map();
        for (const t of links) {
          if (!byParent.has(t.parent)) byParent.set(t.parent, []);
          byParent.get(t.parent).push(t);
        }
        for (const btn of list.querySelectorAll('[data-sb-action="open-session"]')) {
          const tasks = byParent.get(btn.dataset.sid);
          if (tasks && btn.parentElement.querySelector('[data-sb-action="remove-session"]')) {
            keep.add(tree(btn.parentElement, tasks, true));
          }
        }
        list.querySelectorAll('.cl-tree').forEach(n => { if (!keep.has(n)) n.remove(); });
      }

      function syncLiveBar() {
        document.querySelectorAll('.cl-card').forEach(n => n.remove());
        let bar = document.getElementById('collab-live-bar');
        const composer = document.getElementById('composer-card');
        if (state.viewMode === 'home' || !state.currentSessionId || !composer || key !== _collabSessionKey() || parent?.session_id !== state.currentSessionId) {
          bar?.remove();
          return;
        }
        const pending = group.filter(t => collabIsActiveTask(t) || t.status === 'submitted');
        if (!pending.length) {
          bar?.remove();
          return;
        }
        const approvals = pending.filter(t => t.status === 'approval');
        const actives = pending.filter(collabIsActiveTask);
        const submitted = pending.filter(t => t.status === 'submitted');
        const focusTask = approvals[0] || actives[0] || submitted[0];
        const gInfo = resolveCollabTaskGroup(focusTask);
        const grpTasks = group.filter(t => resolveCollabTaskGroup(t).key === gInfo.key);
        const doneCount = grpTasks.filter(t => t.status === 'completed').length;
        const tone = approvals.length ? 'is-warn' : actives.length ? 'is-active' : 'is-submitted';
        const dotCls = approvals.length ? 'is-submitted' : actives.length ? 'is-active' : 'is-submitted';
        const chip = !gInfo.ungrouped
          ? `<span class="cl-live-grp" data-i18n-skip="1">${esc(gInfo.groupId || gInfo.label)}</span>`
          : '';
        let msg = '';
        if (approvals.length) {
          msg = `<span class="cl-live-msg">${approvals.length} <span>项委派待确认</span></span>`;
        } else if (actives.length) {
          const workers = Array.from(new Set(actives.map(t => profileDisplayName(profile(t))))).join(', ');
          const stateLabel = actives.some(t => t.status === 'running') ? '执行中' : '排队中';
          msg = `<span class="cl-live-msg"><b data-i18n-skip="1">${esc(workers)}</b> <span>${stateLabel}</span></span>`;
        } else {
          msg = `<span class="cl-live-msg">${submitted.length} <span>项待验收</span></span>`;
        }
        const startTs = actives.length ? Math.min(...actives.map(t => Number(t.created) || Date.now() / 1000)) : 0;
        const clock = startTs ? `<time data-start="${startTs}" data-end="0"></time>` : '';
        const html = `<span class="cl-opt-dot ${dotCls}"></span>${chip}${msg}` +
          `<span class="cl-live-right"><span class="cl-live-cnt">${doneCount}/${grpTasks.length}</span>${clock}` +
          '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg></span>';
        if (!bar) {
          bar = document.createElement('button');
          bar.id = 'collab-live-bar';
          bar.type = 'button';
          composer.before(bar);
        }
        bar.className = `cl-live-bar ${tone}`;
        bar.dataset.linkShow = focusTask.task_id;
        if (bar._html !== html) {
          bar._html = html;
          bar.innerHTML = html;
        }
        tick();
      }

      function tick() {
        if (document.hidden) return;
        for (const el of document.querySelectorAll('#collab-live-bar time')) {
          const seconds = Math.max(0, Math.floor((Number(el.dataset.end) || Date.now() / 1000) - Number(el.dataset.start)));
          const label = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
          if (el.textContent !== label) el.textContent = label;
        }
      }

      function render(data) {
        key = _collabSessionKey();
        links = data?.links || [];
        parent = data?.child ? data.parent : {session_id: state.currentSessionId, profile: state.currentProfile, title: ''};
        group = links.filter(t => t.parent === parent?.session_id);
        if (!data) clearDetail();
        top();
        syncSidebar();
        syncLiveBar();
      }

      function handle(target) {
        const button = target.closest('[data-link-go],[data-link-show]');
        if (!button) return false;
        if (key !== _collabSessionKey()) return true;
        if (button.dataset.linkShow) {
          pendingDetail = button.dataset.linkShow;
          openCollabModal();
          return true;
        }
        const id = button.dataset.linkGo;
        const t = id === 'parent' ? parent : links.find(l => l.task_id === id);
        if (t?.session_id) {
          closeSidebar();
          navigateToProfileSession(t.profile || profile(t), t.session_id, { title: t.title, workdir: t.workdir });
        }
        return true;
      }

      function clearDetail() {
        focused = pendingDetail = '';
      }

      function focusDetail(list) {
        if (!pendingDetail) return;
        const card = Array.from(list.querySelectorAll('[data-link-detail]'))
          .find(el => el.dataset.linkDetail === pendingDetail);
        if (!card) return;
        if (focused !== pendingDetail) {
          const holder = card.closest('details.collab-group-card');
          if (holder) {
            holder.open = true;
            holder.dataset.renderOpen = 'true';
            _collab.groupOpenState.set(holder.dataset.collabGroupKey, true);
          }
        }
        if (focused !== pendingDetail && !_collab.compact) {
          card.scrollIntoView({ block: 'nearest' });
          focused = pendingDetail;
        }
        card.classList.add('cl-focused');
      }

      function init() {
        if (els.sidebarSessions) {
          const observer = new MutationObserver(() => { if (links.length) syncSidebar(); });
          observer.observe(els.sidebarSessions, { childList: true });
        }
        setInterval(tick, 1000);
      }

      return { init, render, handle, live, focusDetail, clearDetail, detail: () => pendingDetail };
    })();
