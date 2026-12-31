    // =========================================================================
    // Agent Collaboration Member Project Authorization UI (Local & Remote)
    // =========================================================================
    const collabProjects = (() => {
      let initialized = false;
      let hooks = {
        ensureDraft: () => null,
        getChoice: () => null,
        updateSummary: () => {},
        clearError: () => {},
      };

      function normalizeAccess(val) {
        return val === 'read' ? 'read' : 'write';
      }

      function normalizeWorkspaces(raw) {
        if (!Array.isArray(raw)) return [];
        const byDir = new Map();
        for (const item of raw) {
          if (!item || typeof item !== 'object') continue;
          const dir = typeof item.workdir === 'string' ? item.workdir.trim() : '';
          if (!dir) continue;
          byDir.set(dir, { workdir: dir, access: normalizeAccess(item.access) });
        }
        return Array.from(byDir.values());
      }

      function localProjects(choice) {
        if (!choice || !Array.isArray(choice.projects)) return [];
        const seen = new Set();
        const out = [];
        for (const p of choice.projects) {
          if (typeof p !== 'string') continue;
          const clean = p.trim();
          if (!clean || seen.has(clean)) continue;
          seen.add(clean);
          out.push(clean);
        }
        return out;
      }

      function remoteWorkspaces(choice) {
        if (!choice || !choice.device_id) return [];
        const raw = Array.isArray(choice.workspaces) ? choice.workspaces : [];
        const seen = new Set();
        const out = [];
        for (const item of raw) {
          if (!item || typeof item !== 'object') continue;
          const dir = typeof item.workdir === 'string' ? item.workdir.trim() : '';
          if (!dir || seen.has(dir)) continue;
          seen.add(dir);
          out.push({
            id: typeof item.id === 'string' ? item.id.trim() : '',
            workdir: dir,
            access: normalizeAccess(item.access),
          });
        }
        if (!out.length && typeof choice.workdir === 'string' && choice.workdir.trim()) {
          out.push({
            id: '',
            workdir: choice.workdir.trim(),
            access: normalizeAccess(choice.access),
          });
        }
        return out;
      }

      function isRemote(choice, draft) {
        if (choice && choice.device_id) return true;
        return Boolean(draft && draft.device_id && draft.device_id !== 'local');
      }

      function syncChoiceDraft(choice, draft) {
        if (!choice || !draft || !choice.device_id) return;
        draft.device_id = choice.device_id;
        if (!draft.name && typeof choice.label === 'string' && choice.label) {
          draft.name = choice.label.slice(0, 100);
        }
        const rws = remoteWorkspaces(choice);
        const cur = String(draft.workdir || '').trim();
        if (rws.length) {
          if (rws.some((w) => w.workdir === cur)) {
            draft.workdir = cur;
          } else {
            const preferred = typeof choice.workdir === 'string' ? choice.workdir.trim() : '';
            draft.workdir = (preferred && rws.some((w) => w.workdir === preferred))
              ? preferred
              : rws.length === 1 ? rws[0].workdir : '';
          }
        } else {
          draft.workdir = '';
        }
        draft.workspaces = [];
      }

      function choiceKey(choice) {
        if (!choice) return '';
        if (choice.device_id) {
          return [
            'r',
            choice.device_id,
            typeof choice.workdir === 'string' ? choice.workdir : '',
            remoteWorkspaces(choice).map((w) => `${w.id}\u0000${w.workdir}\u0000${w.access}`),
          ];
        }
        return ['l', localProjects(choice)];
      }

      function accessLabel(access) {
        return normalizeAccess(access) === 'read' ? '只读' : '读写';
      }

      function renderSummaryTags(choice, draft) {
        const tags = [];
        if (choice && choice.device_id) {
          const rws = remoteWorkspaces(choice);
          const cur = String(draft.workdir || '').trim();
          const matched = rws.find((w) => w.workdir === cur) || null;
          if (matched) {
            const cls = matched.access === 'read' ? ' is-reset' : ' is-reuse';
            tags.push(`<span class="collab-member-tag${cls}">${accessLabel(matched.access)}</span>`);
          }
          if (rws.length > 1) {
            tags.push(`<span class="collab-member-tag"><span>远端项目</span> <span data-i18n-skip="1">${rws.length}</span></span>`);
          }
          return tags;
        }
        if (normalizeAccess(draft.access) === 'read') {
          tags.push('<span class="collab-member-tag is-reset">默认只读</span>');
        }
        const extraCount = normalizeWorkspaces(draft.workspaces).length;
        if (extraCount > 0) {
          tags.push(`<span class="collab-member-tag"><span>额外项目</span> <span data-i18n-skip="1">+${extraCount}</span></span>`);
        }
        return tags;
      }

      function renderAccessField(profile, choice, draft, disabled, esc) {
        if (isRemote(choice, draft)) return '';
        const dis = disabled ? ' disabled' : '';
        const cur = normalizeAccess(draft.access);
        return (
          '<label class="collab-member-field" title="适用于继承的主会话目录及可选默认工作目录">' +
          '<span class="collab-member-label">默认目录权限</span>' +
          `<select class="collab-member-input" data-collab-member-field="access" data-profile="${esc(profile)}"${dis}>` +
          `<option value="write"${cur === 'write' ? ' selected' : ''}>读写</option>` +
          `<option value="read"${cur === 'read' ? ' selected' : ''}>只读</option>` +
          '</select>' +
          '</label>'
        );
      }

      function renderWorkdirField(profile, choice, draft, disabled, esc) {
        const dis = disabled ? ' disabled' : '';
        if (isRemote(choice, draft)) {
          const rws = remoteWorkspaces(choice);
          const cur = String(draft.workdir || '').trim();
          const opts = rws.length
            ? (rws.length > 1 && !choice.workdir ? '<option value="">委派时选择项目</option>' : '') + rws.map((w) =>
              `<option value="${esc(w.workdir)}"${w.workdir === cur ? ' selected' : ''} data-i18n-skip="1">${esc(w.workdir)}</option>`
            ).join('')
            : '<option value="" selected>暂无可用目录</option>';
          return (
            '<label class="collab-member-field collab-member-wide">' +
            '<span class="collab-member-label">工作目录</span>' +
            `<select class="collab-member-input" data-collab-member-field="workdir" data-profile="${esc(profile)}"${disabled || !rws.length ? ' disabled' : ''}>${opts}</select>` +
            '</label>'
          );
        }
        const projects = localProjects(choice);
        return (
          '<label class="collab-member-field collab-member-wide">' +
          '<span class="collab-member-label">工作目录</span>' +
          `<input type="text" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" class="collab-member-input" data-collab-member-field="workdir" list="projects-${esc(profile)}" data-profile="${esc(profile)}" value="${esc(draft.workdir)}" placeholder="留空继承主会话目录"${dis} />` +
          '</label>' +
          `<datalist id="projects-${esc(profile)}">${projects.map((p) => `<option value="${esc(p)}"></option>`).join('')}</datalist>`
        );
      }

      function renderLocalRowsHtml(profile, choice, draft, disabled, esc) {
        const dis = disabled ? ' disabled' : '';
        const list = Array.isArray(draft.workspaces) ? draft.workspaces : [];
        const used = new Set(list.map((w) => String(w?.workdir || '').trim()).filter(Boolean));
        const pickable = localProjects(choice).filter((p) => !used.has(p));
        const pickHtml = pickable.length
          ? `<select class="collab-member-input" data-collab-project-pick="${esc(profile)}"${dis}>` +
            '<option value="" selected>从已有项目快速添加...</option>' +
            pickable.map((p) => `<option value="${esc(p)}" data-i18n-skip="1">${esc(p)}</option>`).join('') +
            '</select>'
          : '';
        const rowsHtml = list.length
          ? list.map((ws, idx) => {
            const dir = typeof ws?.workdir === 'string' ? ws.workdir : '';
            const acc = normalizeAccess(ws?.access);
            return (
              `<div class="flex flex-wrap items-center gap-1.5 min-w-0" data-collab-project-row="${idx}">` +
              '<div class="flex-1 min-w-0">' +
              `<input type="text" autocomplete="off" data-1p-ignore data-lpignore="true" data-form-type="other" class="collab-member-input" data-collab-project-field="workdir" data-profile="${esc(profile)}" data-index="${idx}" list="projects-${esc(profile)}" value="${esc(dir)}" placeholder="输入或选择项目绝对路径"${dis} />` +
              '</div>' +
              '<div class="w-24 shrink-0">' +
              `<select class="collab-member-input" data-collab-project-field="access" data-profile="${esc(profile)}" data-index="${idx}" aria-label="项目权限"${dis}>` +
              `<option value="read"${acc === 'read' ? ' selected' : ''}>只读</option>` +
              `<option value="write"${acc === 'write' ? ' selected' : ''}>读写</option>` +
              '</select>' +
              '</div>' +
              `<button type="button" class="collab-member-toggle shrink-0" data-collab-project-remove="${esc(profile)}" data-index="${idx}"${dis}>移除</button>` +
              '</div>'
            );
          }).join('')
          : `<div class="text-[11px] text-slate-500" data-collab-projects-empty="${esc(profile)}">暂无额外授权项目</div>`;
        return (
          '<div class="flex items-center justify-between gap-2">' +
          '<span class="collab-member-label">额外授权项目</span>' +
          `<button type="button" class="collab-member-toggle shrink-0" data-collab-project-add="${esc(profile)}"${dis}>添加项目</button>` +
          '</div>' +
          '<div class="text-[11px] text-slate-400">显式授权该成员可额外访问的项目路径与读写权限</div>' +
          pickHtml +
          `<div class="space-y-1.5" data-collab-projects-list="${esc(profile)}">${rowsHtml}</div>`
        );
      }

      function renderRemoteSection(profile, choice, draft, esc) {
        const rws = remoteWorkspaces(choice);
        const cur = String(draft.workdir || '').trim();
        const rows = rws.length
          ? rws.map((w) => {
            const isDef = w.workdir === cur;
            const badgeCls = w.access === 'read' ? 'collab-badge-queued' : 'collab-badge-completed';
            return (
              `<div class="collab-member-head rounded-lg border border-border/70 bg-bg/80" data-collab-remote-ws="${esc(w.workdir)}" data-remote-id="${esc(w.id)}" data-remote-access="${esc(w.access)}">` +
              `<span class="collab-member-tag is-dir" title="${esc(w.workdir)}" data-i18n-skip="1">${esc(w.workdir)}</span>` +
              '<div class="collab-member-actions">' +
              `<span class="collab-badge collab-badge-running${isDef ? '' : ' hidden'}" data-collab-remote-default="1">默认</span>` +
              `<span class="collab-badge ${badgeCls}">${accessLabel(w.access)}</span>` +
              '</div>' +
              '</div>'
            );
          }).join('')
          : '<div class="text-[11px] text-slate-500">暂无可用目录</div>';
        return (
          `<div class="collab-member-field collab-member-wide space-y-1.5" data-collab-remote-workspaces="${esc(profile)}">` +
          '<span class="collab-member-label">远端已授权项目</span>' +
          '<div class="text-[11px] text-slate-400">由远端设备预授权，此处不可修改权限</div>' +
          `<div class="space-y-1">${rows}</div>` +
          '</div>'
        );
      }

      function renderSection(profile, choice, draft, disabled, esc) {
        if (isRemote(choice, draft)) {
          return renderRemoteSection(profile, choice, draft, esc);
        }
        return (
          `<div class="collab-member-field collab-member-wide space-y-1.5" data-collab-projects-section="${esc(profile)}">` +
          renderLocalRowsHtml(profile, choice, draft, disabled, esc) +
          '</div>'
        );
      }

      function syncRemoteHighlight(card, choice, draft) {
        if (!card || !choice || !choice.device_id) return;
        const cur = String(draft.workdir || '').trim();
        card.querySelectorAll('[data-collab-remote-ws]').forEach((row) => {
          const badge = row.querySelector('[data-collab-remote-default]');
          if (!badge) return;
          badge.classList.toggle('hidden', row.getAttribute('data-collab-remote-ws') !== cur);
        });
      }

      function validateMemberField(choice, draft, field, value) {
        if (field === 'access') {
          if (isRemote(choice, draft)) return { ok: false };
          return { ok: true, value: normalizeAccess(value) };
        }
        if (field === 'workdir' && isRemote(choice, draft)) {
          const rws = remoteWorkspaces(choice);
          const clean = String(value || '').trim();
          if (!(rws.length > 1 && !clean && !choice.workdir) && !rws.some((w) => w.workdir === clean)) return { ok: false };
          return { ok: true, value: clean };
        }
        return { ok: true, value: String(value || '') };
      }

      function applyPayload(item, choice, draft) {
        if (isRemote(choice, draft)) {
          if (choice && choice.device_id) syncChoiceDraft(choice, draft);
          const rws = remoteWorkspaces(choice);
          const cur = String(draft.workdir || '').trim();
          const matched = rws.find((w) => w.workdir === cur) || null;
          item.workdir = matched ? matched.workdir : cur;
          item.access = matched ? matched.access : normalizeAccess(draft.access);
          item.workspaces = [];
          return item;
        }
        item.access = normalizeAccess(draft.access);
        item.workspaces = normalizeWorkspaces(draft.workspaces);
        return item;
      }

      function rerenderLocalSection(card, profile, focusIndex) {
        if (!card) return;
        const section = card.querySelector('[data-collab-projects-section]');
        if (!section) return;
        const draft = hooks.ensureDraft(profile);
        if (!draft) return;
        const choice = hooks.getChoice(profile);
        const disabled = Boolean(card.querySelector('[data-collab-agent]')?.disabled);
        section.innerHTML = renderLocalRowsHtml(profile, choice, draft, disabled, escapeHtml);
        hooks.updateSummary(card, profile, draft);
        if (typeof focusIndex === 'number' && focusIndex >= 0) {
          const input = section.querySelector(`[data-collab-project-field="workdir"][data-index="${focusIndex}"]`);
          if (input && typeof input.focus === 'function') input.focus();
        }
      }

      function isCardDisabled(el) {
        if (!el || el.disabled) return true;
        const card = el.closest ? el.closest('[data-collab-member-card]') : null;
        return Boolean(card && card.querySelector('[data-collab-agent]')?.disabled);
      }

      function handleProjectField(el) {
        if (isCardDisabled(el)) return;
        const profile = el.getAttribute('data-profile') || '';
        const field = el.getAttribute('data-collab-project-field') || '';
        const idx = Number(el.getAttribute('data-index'));
        if (!profile || !Number.isInteger(idx) || idx < 0) return;
        const draft = hooks.ensureDraft(profile);
        const choice = hooks.getChoice(profile);
        if (!draft || isRemote(choice, draft)) return;
        if (!Array.isArray(draft.workspaces)) draft.workspaces = [];
        if (!draft.workspaces[idx]) return;
        if (field === 'workdir') {
          draft.workspaces[idx].workdir = String(el.value || '');
        } else if (field === 'access') {
          draft.workspaces[idx].access = normalizeAccess(el.value);
        } else {
          return;
        }
        const card = el.closest ? el.closest('[data-collab-member-card]') : null;
        hooks.updateSummary(card, profile, draft);
        hooks.clearError();
      }

      function init(opts) {
        hooks = Object.assign(hooks, opts || {});
        if (initialized) return;
        initialized = true;

        document.addEventListener('click', (e) => {
          const addBtn = e.target && e.target.closest ? e.target.closest('[data-collab-project-add]') : null;
          if (addBtn) {
            e.preventDefault();
            if (isCardDisabled(addBtn)) return;
            const profile = addBtn.getAttribute('data-collab-project-add') || '';
            const draft = hooks.ensureDraft(profile);
            const choice = hooks.getChoice(profile);
            if (!draft || isRemote(choice, draft)) return;
            if (!Array.isArray(draft.workspaces)) draft.workspaces = [];
            draft.workspaces.push({ workdir: '', access: 'read' });
            rerenderLocalSection(addBtn.closest('[data-collab-member-card]'), profile, draft.workspaces.length - 1);
            hooks.clearError();
            return;
          }
          const rmBtn = e.target && e.target.closest ? e.target.closest('[data-collab-project-remove]') : null;
          if (rmBtn) {
            e.preventDefault();
            if (isCardDisabled(rmBtn)) return;
            const profile = rmBtn.getAttribute('data-collab-project-remove') || '';
            const idx = Number(rmBtn.getAttribute('data-index'));
            const draft = hooks.ensureDraft(profile);
            const choice = hooks.getChoice(profile);
            if (!draft || isRemote(choice, draft) || !Number.isInteger(idx) || idx < 0) return;
            if (Array.isArray(draft.workspaces) && idx < draft.workspaces.length) {
              draft.workspaces.splice(idx, 1);
            }
            rerenderLocalSection(rmBtn.closest('[data-collab-member-card]'), profile, -1);
            hooks.clearError();
          }
        });

        document.addEventListener('input', (e) => {
          const el = e.target && e.target.closest ? e.target.closest('[data-collab-project-field]') : null;
          if (el) handleProjectField(el);
        });

        document.addEventListener('change', (e) => {
          const pick = e.target && e.target.closest ? e.target.closest('[data-collab-project-pick]') : null;
          if (pick) {
            if (isCardDisabled(pick)) return;
            const profile = pick.getAttribute('data-collab-project-pick') || '';
            const path = String(pick.value || '').trim();
            if (!profile || !path) return;
            const draft = hooks.ensureDraft(profile);
            const choice = hooks.getChoice(profile);
            if (!draft || isRemote(choice, draft)) return;
            if (!Array.isArray(draft.workspaces)) draft.workspaces = [];
            const exists = draft.workspaces.some((w) => String(w?.workdir || '').trim() === path);
            if (!exists) {
              const last = draft.workspaces[draft.workspaces.length - 1];
              if (last && !String(last.workdir || '').trim()) {
                last.workdir = path;
              } else {
                draft.workspaces.push({ workdir: path, access: 'read' });
              }
            }
            rerenderLocalSection(pick.closest('[data-collab-member-card]'), profile, -1);
            hooks.clearError();
            return;
          }
          const el = e.target && e.target.closest ? e.target.closest('[data-collab-project-field]') : null;
          if (el) handleProjectField(el);
        });
      }

      return {
        init,
        normalizeAccess,
        normalizeWorkspaces,
        remoteWorkspaces,
        isRemote,
        syncChoiceDraft,
        choiceKey,
        renderSummaryTags,
        renderAccessField,
        renderWorkdirField,
        renderSection,
        syncRemoteHighlight,
        validateMemberField,
        applyPayload,
      };
    })();
