    // Keep navigation and the lead's draft intact while inspecting a worker.
    let openCollaborationChild;
    (() => {
      const root = '/api/collaboration/';
      const ref = () => ({ profile: state.currentProfile, session_id: state.currentSessionId });
      const offline = '设备不可用，请检查 Relay 连接与设备绑定';
      const buttonClass = 'rounded-lg bg-slate-800 text-xs text-blue-200 px-3 py-2';
      async function request(path, data) {
        const options = data ? {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
        } : {};
        const res = await apiFetch(root + path, options);
        if (!res.ok) throw new Error(offline);
        return res.json();
      }

      async function discover(btn) {
        const key = _collabSessionKey();
        const box = document.getElementById('collab-peers');
        const peer = btn.dataset.peer;
        if (peer && box.dataset.session !== key) return;
        btn.disabled = true;
        try {
          if (peer) {
            const enable = btn.dataset.enable === 'true';
            if (enable && !confirm('允许此设备在当前项目中通过当前账号执行任务？')) return;
            const access = btn.parentElement.querySelector('select')?.value || 'read';
            await request('devices/' + encodeURIComponent(peer) + '?enable=' + enable + '&access=' + access, ref());
          }
          if (key !== _collabSessionKey()) return;
          const result = await request('devices?' + new URLSearchParams(ref()));
          if (key !== _collabSessionKey() || !_collab.modalOpen) return;
          box.dataset.session = key;
          box.innerHTML = result.devices.map(d =>
            `<div class="flex items-center justify-between gap-2"><span>${escapeHtml(d.name)}</span>
              <span>${d.online ? '在线' : '离线'}</span>
              ${d.shared ? `<span>${d.access === 'read' ? '只读' : '可写'}</span>` :
                '<select aria-label="项目权限" class="bg-bg rounded-lg p-1"><option value="read">只读</option><option value="write">可写</option></select>'}
              <button type="button" class="${buttonClass}" data-peer="${escapeHtml(d.id)}"
                data-enable="${!d.shared}">${d.shared ? '撤销授权' : '授权此项目'}</button></div>`
          ).join('') || '暂无其他绑定设备';
          const names = new Set(result.choices.map(c => c.name));
          for (const name of _collab.draftAgents) {
            if (name.startsWith('peer-') && !names.has(name)) _collab.draftAgents.delete(name);
          }
          await fetchCollabStatus({ compact: false, keepDraft: true });
        } catch (_) {
          if (key === _collabSessionKey()) box.textContent = offline;
        } finally { btn.disabled = false; }
      }

      async function template(save) {
        const key = _collabSessionKey();
        try {
          if (save) {
            const members = await request('template', ref());
            if (key !== _collabSessionKey()) return;
            _collab.data.template = members;
            showToast('已保存成员模板');
          } else {
            const data = _collab.data;
            const names = data.choices.filter(c => Object.hasOwn(data.template || {}, c.name)).map(c => c.name);
            if (!names.length) throw new Error();
            _collab.draftAgents = new Set(names);
            collabMembers.sync({ members: data.template, choices: data.choices }, false);
            renderCollabModal();
          }
        } catch (_) {
          if (key === _collabSessionKey()) _setCollabError('请先保存成员设置并检查可用账号');
        }
      }

      openCollaborationChild = (group, child) => {
        closeSidebar();
        closeCollabModal();
        if (child.remote) {
          preview(child, { profile: group.parent_profile, session_id: group.parent_id });
        } else if (child.session_id) {
          navigateToProfileSession(child.profile, child.session_id, { title: child.title, workdir: child.workdir });
        }
      };

      function preview(task, owner = ref()) {
        document.querySelector('dialog.collab-split')?.close();
        const key = _collabSessionKey();
        const modal = document.createElement('dialog');
        modal.className = 'collab-preview bg-surface text-slate-200 rounded-2xl border border-border';
        modal.style.cssText = 'width:min(95vw,680px);margin:auto;padding:16px;max-height:90dvh';
        modal.innerHTML = `<div class="flex items-center gap-2">
          <button class="${buttonClass}" data-back>返回主会话</button>
          <b class="flex-1 truncate">${escapeHtml(task.title)}</b>
          <button class="${buttonClass}" data-detach hidden>转为独立会话</button>
          <button class="${buttonClass}" data-enter hidden>人工介入</button></div>
          <div class="text-xs text-slate-400 my-2 break-all">${escapeHtml(task.workdir || '')}</div>
          <div data-feed class="overflow-y-auto space-y-3 text-sm" style="height:65dvh"></div>`;
        document.body.appendChild(modal);
        const feed = modal.querySelector('[data-feed]');
        const enter = modal.querySelector('[data-enter]');
        const params = new URLSearchParams(owner);
        let timer;
        let generation = 0;
        modal.onclose = () => { clearTimeout(timer); modal.remove(); };
        function leave() {
          modal.close();
          modal.onclose();
          closeCollabModal();
        }
        modal.querySelector('[data-back]').onclick = leave;
        const detach = modal.querySelector('[data-detach]');
        detach.onclick = async () => {
          if (key !== _collabSessionKey() || !confirm('解除此子会话与所有关联任务的绑定？历史消息会保留。')) return;
          try {
            await request('tasks/' + encodeURIComponent(task.task_id) + '/detach', ref());
            if (key === _collabSessionKey()) {
              leave();
              loadSidebarSessions(true);
              fetchCollabStatus();
            }
          } catch (_) { showToast('会话仍有未结束的任务', true); }
        };
        enter.onclick = () => {
          leave();
          navigateToProfileSession(task.agent.replace(/^local\//, ''), task.session_id,
                                   { title: task.title, workdir: task.workdir });
        };
        if (window.matchMedia('(min-width: 1120px)').matches) {
          closeCollabModal();
          modal.classList.add('collab-split');
          modal.show();
        } else modal.showModal();
        const pages = [];
        async function refresh(end) {
          clearTimeout(timer);
          const gen = ++generation;
          if (key !== _collabSessionKey()) return modal.close();
          const url = 'tasks/' + encodeURIComponent(task.task_id) + '/items?' + params;
          try {
            const data = await request(url + (end ? '&end=' + end : ''));
            if (gen !== generation || !modal.open) return;
            if (key !== _collabSessionKey()) return modal.close();
            const active = data.offline || !data.status || COLLAB_STATUS_META[data.status]?.active;
            enter.hidden = !task.session_id || Boolean(active);
            detach.hidden = enter.hidden || data.status === 'submitted';
            const follow = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 50;
            const old = feed.scrollHeight;
            if (!end && !data.offline) pages.length = 0;
            const messages = (data.items || []).map(item =>
              `<article class="rounded-xl bg-bg p-3"><b class="text-xs text-blue-300">${escapeHtml(item.type || '')}</b>
                <pre style="white-space:pre-wrap;overflow-wrap:anywhere;font:inherit">${escapeHtml(item.text || JSON.stringify(item, null, 2))}</pre></article>`
            ).join('');
            if (messages) pages.unshift(messages);
            feed.innerHTML = (data.before ? `<button data-before class="${buttonClass}">加载更早消息</button>` : '') +
              (data.offline ? `<p>${offline}</p>` : '') + (pages.join('') || escapeHtml(data.summary || '等待执行记录'));
            const earlier = feed.querySelector('[data-before]');
            if (earlier) earlier.onclick = () => refresh(data.before);
            if (end) feed.scrollTop += feed.scrollHeight - old;
            else if (follow) feed.scrollTop = feed.scrollHeight;
            if (!end && active) timer = setTimeout(() => refresh(), 3000);
          } catch (_) {
            if (modal.open && gen === generation) feed.textContent = offline;
          }
        }
        refresh();
      }

      document.addEventListener('click', e => {
        if (e.target.closest('#collab-save-template')) return template(true);
        if (e.target.closest('#collab-use-template')) return template(false);
        const button = e.target.closest('#collab-discover, #collab-peers [data-peer]');
        if (button) return discover(button);
        if (e.target.closest('button, textarea, input, a')) return;
        const card = e.target.closest('[data-view-task]');
        if (!card) return;
        const task = _collab.data?.tasks?.find(t => t.task_id === card.dataset.viewTask);
        if (!task) return;
        if (!task.remote && task.session_id) {
          closeCollabModal();
          if (typeof navigateToProfileSession === 'function') {
            navigateToProfileSession(task.agent.replace(/^local\//, ''), task.session_id,
                                     { title: task.title, workdir: task.workdir });
          }
          return;
        }
        preview(task);
      });
      document.addEventListener('keydown', e => {
        if ((e.key === 'Enter' || e.key === ' ') && e.target.matches?.('[data-view-task]')) {
          e.preventDefault();
          e.target.click();
        }
      });
    })();
