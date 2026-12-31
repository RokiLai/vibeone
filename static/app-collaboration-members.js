    // =========================================================================
    // Agent Collaboration Member Settings UI (Bilingual, Local Profiles)
    // =========================================================================
    const collabMembers = (() => {
      const drafts = new Map();
      const expanded = new Set();
      const choicesByName = new Map();
      let syncVersion = 0;
      let initialized = false;
      let hooks = { clearError: () => {}, rerender: () => {} };

      function projectsApi() {
        return typeof collabProjects !== 'undefined' ? collabProjects : null;
      }

      function defaultMember() {
        return {
          name: '',
          workdir: '',
          model: '',
          role: '',
          reuse: false,
          device_id: 'local',
          access: 'write',
          workspaces: [],
          reset: false,
        };
      }

      function normalizeMember(raw) {
        const src = raw && typeof raw === 'object' ? raw : {};
        const api = projectsApi();
        const dev = typeof src.device_id === 'string' && src.device_id.trim()
          ? src.device_id.trim()
          : 'local';
        return {
          name: typeof src.name === 'string' ? src.name : '',
          workdir: typeof src.workdir === 'string' ? src.workdir : '',
          model: typeof src.model === 'string' ? src.model : '',
          role: typeof src.role === 'string' ? src.role : '',
          reuse: Boolean(src.reuse),
          device_id: dev,
          access: api ? api.normalizeAccess(src.access) : (src.access === 'read' ? 'read' : 'write'),
          workspaces: api ? api.normalizeWorkspaces(src.workspaces) : [],
          reset: false,
        };
      }

      function ensureDraft(profile) {
        if (!drafts.has(profile)) drafts.set(profile, defaultMember());
        return drafts.get(profile);
      }

      function validModels(choice) {
        if (!choice || !Array.isArray(choice.models)) return [];
        const seen = new Set();
        const out = [];
        for (const m of choice.models) {
          if (!m || typeof m.id !== 'string') continue;
          const id = m.id.trim();
          if (!id || seen.has(id)) continue;
          seen.add(id);
          const name = typeof m.name === 'string' && m.name.trim() ? m.name.trim() : id;
          out.push({ id, name });
        }
        return out;
      }

      function modelLabel(choice, modelId) {
        const id = String(modelId || '').trim();
        if (!id) return '';
        const found = validModels(choice).find((m) => m.id === id);
        return found ? found.name : id;
      }

      function shortWorkdir(raw) {
        const clean = String(raw || '').trim();
        if (clean.length <= 28) return clean;
        const parts = clean.split('/').filter(Boolean);
        return parts.length >= 2 ? `…/${parts.slice(-2).join('/')}` : clean.slice(-28);
      }

      function renderSummaryHtml(choice, draft) {
        const esc = escapeHtml;
        const tags = [];
        const alias = String(draft.name || '').trim();
        const model = String(draft.model || '').trim();
        const role = String(draft.role || '').trim();
        const dir = String(draft.workdir || '').trim();
        if (alias) tags.push(`<span class="collab-member-tag" data-i18n-skip="1">${esc(alias)}</span>`);
        if (model) {
          tags.push(`<span class="collab-member-tag is-model" data-i18n-skip="1">${esc(modelLabel(choice, model))}</span>`);
        }
        if (role) tags.push(`<span class="collab-member-tag" data-i18n-skip="1">${esc(role)}</span>`);
        if (dir) {
          tags.push(`<span class="collab-member-tag is-dir" title="${esc(dir)}" data-i18n-skip="1">${esc(shortWorkdir(dir))}</span>`);
        }
        const api = projectsApi();
        if (api) tags.push(...api.renderSummaryTags(choice, draft));
        if (draft.reuse) tags.push('<span class="collab-member-tag is-reuse">复用上下文</span>');
        if (draft.reset) tags.push('<span class="collab-member-tag is-reset">待重置上下文</span>');
        return tags.join('');
      }

      function renderModelControl(profile, choice, draft, disabled) {
        const esc = escapeHtml;
        const dis = disabled ? ' disabled' : '';
        const models = validModels(choice);
        const cur = String(draft.model || '').trim();
        if (models.length) {
          const opts = [`<option value=""${!cur ? ' selected' : ''}>自动选择</option>`];
          let matched = !cur;
          for (const m of models) {
            const sel = cur === m.id;
            if (sel) matched = true;
            opts.push(`<option value="${esc(m.id)}"${sel ? ' selected' : ''} data-i18n-skip="1">${esc(m.name)}</option>`);
          }
          if (!matched) {
            opts.push(`<option value="${esc(cur)}" selected data-i18n-skip="1">${esc(cur)}</option>`);
          }
          return `<select class="collab-member-input" data-collab-member-field="model" data-profile="${esc(profile)}"${dis}>${opts.join('')}</select>`;
        }
        return `<input type="text" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" class="collab-member-input" data-collab-member-field="model" data-profile="${esc(profile)}" value="${esc(draft.model)}" placeholder="留空自动选择"${dis} />`;
      }

      function renderPanel(profile, choice, draft, disabled) {
        const esc = escapeHtml;
        const dis = disabled ? ' disabled' : '';
        const api = projectsApi();
        const accessHtml = api ? api.renderAccessField(profile, choice, draft, disabled, esc) : '';
        const workdirHtml = api
          ? api.renderWorkdirField(profile, choice, draft, disabled, esc)
          : (
            '<label class="collab-member-field collab-member-wide">' +
            '<span class="collab-member-label">工作目录</span>' +
            `<input type="text" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" class="collab-member-input" data-collab-member-field="workdir" list="projects-${esc(profile)}" data-profile="${esc(profile)}" value="${esc(draft.workdir)}" placeholder="留空继承主会话目录"${choice.device_id ? " readonly" : dis} />` +
            '</label>' +
            `<datalist id="projects-${esc(profile)}">${(choice.projects || []).map(path => `<option value="${esc(path)}"></option>`).join('')}</datalist>`
          );
        const projectsHtml = api ? api.renderSection(profile, choice, draft, disabled, esc) : '';
        return (
          `<div class="collab-member-panel" data-collab-member-panel="${esc(profile)}">` +
          '<div class="collab-member-grid">' +
          '<label class="collab-member-field">' +
          '<span class="collab-member-label">成员名称</span>' +
          `<input type="text" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" class="collab-member-input" data-collab-member-field="name" data-profile="${esc(profile)}" value="${esc(draft.name)}" placeholder="默认使用账号名"${dis} />` +
          '</label>' +
          '<label class="collab-member-field">' +
          '<span class="collab-member-label">角色分工</span>' +
          `<input type="text" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" class="collab-member-input" data-collab-member-field="role" data-profile="${esc(profile)}" value="${esc(draft.role)}" placeholder="如：前端开发、代码复核"${dis} />` +
          '</label>' +
          '<label class="collab-member-field">' +
          '<span class="collab-member-label">指定模型</span>' +
          renderModelControl(profile, choice, draft, disabled) +
          '</label>' +
          accessHtml +
          workdirHtml +
          projectsHtml +
          '<div class="collab-member-wide collab-member-flags">' +
          '<label class="collab-member-flag" title="连续委派任务时保留该成员的会话上下文">' +
          `<input type="checkbox" data-collab-member-field="reuse" data-profile="${esc(profile)}"${draft.reuse ? ' checked' : ''}${dis} class="w-3.5 h-3.5 rounded border-border bg-bg" />` +
          '<span>复用上下文</span>' +
          '</label>' +
          `<label class="collab-member-flag collab-member-reset-flag${draft.reset ? ' is-armed' : ''}" title="下次保存时清空该成员已复用的上下文">` +
          `<input type="checkbox" data-collab-member-field="reset" data-profile="${esc(profile)}"${draft.reset ? ' checked' : ''}${dis} class="w-3.5 h-3.5 rounded border-border bg-bg" />` +
          '<span>保存时重置上下文</span>' +
          '</label>' +
          '</div>' +
          '</div>' +
          '</div>'
        );
      }

      function syncChoiceDraft(choice, draft) {
        if (!choice || !draft) return;
        const api = projectsApi();
        if (api) {
          api.syncChoiceDraft(choice, draft);
          return;
        }
        if (choice.device_id) {
          draft.device_id = choice.device_id;
          draft.workdir = choice.workdir;
          if (!draft.name && choice.label) draft.name = choice.label.slice(0, 100);
        }
      }

      function renderCard(choice, checked, disabled) {
        const esc = escapeHtml;
        const profile = choice.name;
        const draft = ensureDraft(profile);
        syncChoiceDraft(choice, draft);
        const isOpen = checked && expanded.has(profile);
        const badge = choice.engine === 'codex'
          ? '<span data-i18n-skip="1" class="px-1.5 py-[1px] rounded bg-emerald-500/20 text-emerald-300 text-[10px] border border-emerald-500/30 shrink-0">Codex</span>'
          : '<span data-i18n-skip="1" class="px-1.5 py-[1px] rounded bg-blue-500/20 text-blue-300 text-[10px] border border-blue-500/30 shrink-0">Agy</span>';
        const busyCls = choice.busy ? 'text-amber-300' : 'text-emerald-300';
        const busyText = choice.busy ? '忙碌' : '空闲';
        const display = choice.label || (typeof profileDisplayName === 'function' ? profileDisplayName(profile) : profile);
        const summaryHtml = checked ? renderSummaryHtml(choice, draft) : '';
        const toggleBtn = checked
          ? `<button type="button" class="collab-member-toggle" data-collab-member-toggle="${esc(profile)}" aria-expanded="${isOpen ? 'true' : 'false'}"><span>${isOpen ? '收起' : '成员设置'}</span></button>`
          : '';
        return (
          `<div class="collab-member-card rounded-xl border transition ${checked ? 'border-blue-500/50 bg-blue-600/15' : 'border-border/70 bg-bg/80'}" data-collab-member-card="${esc(profile)}">` +
          '<div class="collab-member-head">' +
          '<label class="collab-member-check">' +
          `<input type="checkbox" data-collab-agent="${esc(profile)}" ${checked ? 'checked' : ''} ${disabled ? 'disabled' : ''} class="w-4 h-4 rounded border-border bg-bg shrink-0" />` +
          badge +
          `<span class="text-xs font-medium text-slate-100 truncate" data-i18n-skip="1">${esc(display)}</span>` +
          '</label>' +
          '<div class="collab-member-actions">' +
          `<span data-collab-busy="${esc(profile)}" data-busy="${choice.busy ? '1' : '0'}" class="text-[10px] ${busyCls} shrink-0">${busyText}</span>` +
          toggleBtn +
          '</div>' +
          '</div>' +
          (checked ? `<div class="collab-member-summary${summaryHtml ? '' : ' hidden'}" data-collab-member-summary="${esc(profile)}">${summaryHtml}</div>` : '') +
          (isOpen ? renderPanel(profile, choice, draft, disabled) : '') +
          '</div>'
        );
      }

      function sync(data, compact) {
        const hasMembers = Boolean(data && data.members && typeof data.members === 'object' && !Array.isArray(data.members));
        if (compact && !hasMembers) return;
        drafts.clear();
        if (hasMembers) {
          Object.entries(data.members).forEach(([profile, raw]) => {
            if (profile) drafts.set(profile, normalizeMember(raw));
          });
        }
        if (Array.isArray(data?.choices)) {
          data.choices.forEach((c) => {
            if (!c || !c.name) return;
            choicesByName.set(c.name, c);
            if (!drafts.has(c.name)) drafts.set(c.name, { ...defaultMember(), reuse: Boolean(c.reuse) });
            syncChoiceDraft(c, drafts.get(c.name));
          });
        }
        syncVersion += 1;
      }

      function resetState() {
        drafts.clear();
        expanded.clear();
        choicesByName.clear();
        syncVersion += 1;
      }

      function updateBusyBadges(container, choices) {
        choices.forEach((c) => {
          const el = container.querySelector(`[data-collab-busy="${CSS.escape(c.name)}"]`);
          if (!el) return;
          const next = c.busy ? '1' : '0';
          if (el.dataset.busy === next) return;
          el.dataset.busy = next;
          el.classList.toggle('text-amber-300', Boolean(c.busy));
          el.classList.toggle('text-emerald-300', !c.busy);
          el.textContent = c.busy ? '忙碌' : '空闲';
        });
      }

      function renderList(container, choices, draftAgents, disabled) {
        choicesByName.clear();
        const list = Array.isArray(choices) ? choices.filter((c) => c && c.name) : [];
        list.forEach((c) => choicesByName.set(c.name, c));
        if (!list.length) {
          if (container.dataset.memberKey !== 'empty') {
            container.dataset.memberKey = 'empty';
            container.innerHTML = '<div class="text-xs text-slate-400 px-3 py-2 rounded-xl border border-border/60 bg-bg/80">暂无其他已登录账号可供协作，请先在「设置 → 账号池」中登录。</div>';
          }
          return;
        }
        const api = projectsApi();
        const key = JSON.stringify({
          v: syncVersion,
          d: Boolean(disabled),
          c: list.map((c) => [
            c.name,
            c.label, c.engine || '',
            validModels(c).map((m) => `${m.id}\u0000${m.name}`),
            api ? api.choiceKey(c) : '',
            draftAgents.has(c.name) ? 1 : 0,
            (draftAgents.has(c.name) && expanded.has(c.name)) ? 1 : 0,
          ]),
        });
        if (container.dataset.memberKey === key) {
          updateBusyBadges(container, list);
          return;
        }
        container.dataset.memberKey = key;
        container.innerHTML = list.map((c) => renderCard(c, draftAgents.has(c.name), Boolean(disabled))).join('');
      }

      function buildPayload(selectedProfiles) {
        const out = {};
        const api = projectsApi();
        for (const profile of Array.isArray(selectedProfiles) ? selectedProfiles : []) {
          if (!profile) continue;
          const m = ensureDraft(profile);
          const choice = choicesByName.get(profile);
          if (choice) syncChoiceDraft(choice, m);
          const item = {
            name: String(m.name || '').trim(),
            workdir: String(m.workdir || '').trim(),
            model: String(m.model || '').trim(),
            role: String(m.role || '').trim(),
            reuse: Boolean(m.reuse),
            device_id: String(m.device_id || 'local').trim() || 'local',
          };
          if (api) api.applyPayload(item, choice, m);
          if (m.reset) item.reset = true;
          out[profile] = item;
        }
        return out;
      }

      function updateCardSummary(card, profile, draft) {
        if (!card) return;
        const sum = card.querySelector('[data-collab-member-summary]');
        if (!sum) return;
        const html = renderSummaryHtml(choicesByName.get(profile), draft);
        sum.innerHTML = html;
        sum.classList.toggle('hidden', !html);
      }

      function updateField(el) {
        if (!el || el.disabled) return false;
        const profile = el.getAttribute('data-profile') || '';
        const field = el.getAttribute('data-collab-member-field') || '';
        if (!profile || !field) return false;
        const draft = ensureDraft(profile);
        const choice = choicesByName.get(profile);
        const api = projectsApi();
        if (field === 'reuse' || field === 'reset') {
          draft[field] = Boolean(el.checked);
        } else if (field === 'access') {
          if (api) {
            const check = api.validateMemberField(choice, draft, field, el.value);
            if (!check.ok) return false;
            draft.access = check.value;
          } else {
            draft.access = el.value === 'read' ? 'read' : 'write';
          }
        } else if (field === 'name' || field === 'workdir' || field === 'model' || field === 'role') {
          if (api && field === 'workdir') {
            const check = api.validateMemberField(choice, draft, field, el.value);
            if (!check.ok) return false;
            draft.workdir = check.value;
          } else {
            draft[field] = String(el.value || '');
          }
        } else {
          return false;
        }
        const card = el.closest ? el.closest('[data-collab-member-card]') : null;
        if (card) {
          updateCardSummary(card, profile, draft);
          if (api && field === 'workdir') api.syncRemoteHighlight(card, choice, draft);
          if (field === 'reset') {
            const flag = el.closest('.collab-member-reset-flag');
            if (flag) flag.classList.toggle('is-armed', draft.reset);
          }
        }
        hooks.clearError();
        return true;
      }

      function init(opts) {
        hooks = Object.assign(hooks, opts || {});
        const api = projectsApi();
        if (api) {
          api.init({
            ensureDraft,
            getChoice: (profile) => choicesByName.get(profile),
            updateSummary: updateCardSummary,
            clearError: () => hooks.clearError(),
          });
        }
        if (initialized) return;
        initialized = true;
        document.addEventListener('click', (e) => {
          const btn = e.target && e.target.closest ? e.target.closest('[data-collab-member-toggle]') : null;
          if (!btn) return;
          e.preventDefault();
          const profile = btn.getAttribute('data-collab-member-toggle') || '';
          if (!profile) return;
          if (expanded.has(profile)) expanded.delete(profile);
          else expanded.add(profile);
          syncVersion += 1;
          hooks.rerender();
        });
        document.addEventListener('input', (e) => {
          const el = e.target && e.target.closest ? e.target.closest('[data-collab-member-field]') : null;
          if (el) updateField(el);
        });
        document.addEventListener('change', (e) => {
          const el = e.target && e.target.closest ? e.target.closest('[data-collab-member-field]') : null;
          if (el) updateField(el);
        });
      }

      return {
        init,
        sync,
        resetState,
        renderList,
        buildPayload,
        getDraft: (profile) => {
          const d = ensureDraft(profile);
          return Object.assign({}, d, {
            workspaces: Array.isArray(d.workspaces) ? d.workspaces.map((w) => Object.assign({}, w)) : [],
          });
        },
      };
    })();
