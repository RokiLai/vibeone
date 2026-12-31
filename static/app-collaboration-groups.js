    // =========================================================================
    // Agent Collaboration task grouping helpers (pure, reusable)
    // =========================================================================
    const COLLAB_UNGROUPED_KEY = '__ungrouped__';
    const COLLAB_STAGE_RE = /^\s*[\[(【（]?\s*(P\s?\d+[A-Z]?|Phase\s*\d+[A-Z]?|阶段\s*\d+[A-Z]?)\s*[\]\)】）]?(?=[\s:：·\-–—.、]|$)/i;
    const COLLAB_FAILED_STATES = ['failed', 'timed_out', 'interrupted'];

    function _collabNormStage(raw) {
      const m = String(raw).replace(/\s+/g, '').match(/^(?:P|Phase|阶段)(\d+[A-Za-z]?)$/i);
      return m ? 'P' + m[1].toUpperCase() : String(raw).toUpperCase();
    }

    function resolveCollabTaskGroup(task) {
      const t = task || {};
      const gid = String(t.group_id || '').trim();
      const gtitle = String(t.group_title || '').trim();
      const project = String(t.project || '').trim();
      if (gid || gtitle) {
        return {
          key: (project ? project + '::' : '') + (gid || gtitle),
          groupId: gid, groupTitle: gtitle, project, label: gtitle || gid,
          ungrouped: false, inferred: false,
        };
      }
      const m = COLLAB_STAGE_RE.exec(String(t.title || ''));
      if (m) {
        const id = _collabNormStage(m[1]);
        return {
          key: (project ? project + '::' : '') + id,
          groupId: id, groupTitle: '', project, label: id, ungrouped: false, inferred: true,
        };
      }
      return { key: COLLAB_UNGROUPED_KEY, groupId: '', groupTitle: '', project: '', label: '未分组', ungrouped: true, inferred: true };
    }

    function _collabTaskStamp(t) {
      return Number(t.updated || t.created || 0);
    }

    function formatCollabDuration(sec) {
      const s = Math.max(0, Math.floor(Number(sec) || 0));
      if (s < 60) return s + 's';
      if (s < 3600) return Math.floor(s / 60) + 'm';
      return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
    }

    function groupCollabTasks(tasks) {
      const map = new Map();
      const now = Date.now() / 1000;
      for (const t of Array.isArray(tasks) ? tasks : []) {
        const info = resolveCollabTaskGroup(t);
        if (!map.has(info.key)) map.set(info.key, Object.assign({}, info, { tasks: [] }));
        map.get(info.key).tasks.push(t);
      }
      const groups = Array.from(map.values());
      for (const g of groups) {
        const list = g.tasks;
        const agents = new Set(), models = new Set();
        list.forEach((t) => {
          const prof = typeof collabAgentProfile === 'function' ? collabAgentProfile(t.agent) : String(t.agent || '');
          agents.add(t.member_name || (typeof profileDisplayName === 'function' ? profileDisplayName(prof) : prof));
          if (t.model) models.add(String(t.model));
        });
        const active = list.filter(collabIsActiveTask).length;
        const submitted = list.filter((t) => t.status === 'submitted').length;
        const start = Math.min(...list.map((t) => Number(t.created) || Infinity));
        const end = active ? now : Math.max(...list.map(_collabTaskStamp));
        g.latest = Math.max(...list.map(_collabTaskStamp));
        g.stats = {
          total: list.length,
          completed: list.filter((t) => t.status === 'completed').length,
          active, submitted,
          failed: list.filter((t) => COLLAB_FAILED_STATES.includes(t.status)).length,
          revisions: list.reduce((n, t) => n + Number(t.revisions || 0), 0),
          agents: Array.from(agents), models: Array.from(models),
          durationSec: Number.isFinite(start) ? Math.max(0, end - start) : 0,
          defaultOpen: active > 0 || submitted > 0,
        };
      }
      const multiple = groups.length > 1;
      groups.sort((a, b) => (multiple && a.ungrouped !== b.ungrouped) ? (a.ungrouped ? 1 : -1) : b.latest - a.latest);
      return groups;
    }

    function renderCollabSummaryBar(tasks) {
      const list = Array.isArray(tasks) ? tasks : [];
      const n = (fn) => list.filter(fn).length;
      const pill = (cls, label, v) => `<span class="collab-summary-pill ${cls}"><span>${label}</span> <b>${v}</b></span>`;
      const failed = n((t) => COLLAB_FAILED_STATES.includes(t.status));
      return '<div class="collab-summary-bar">' +
        pill('is-active', '进行中', n(collabIsActiveTask)) +
        pill('is-submitted', '待验收', n((t) => t.status === 'submitted')) +
        pill('is-done', '已验收', n((t) => t.status === 'completed')) +
        (failed > 0 ? pill('is-failed', '失败', failed) : '') + '</div>';
    }

    function renderCollabGroupedTasks(tasks, owner, openReworkTid, openStateMap, focusedTid) {
      const esc = escapeHtml;
      return groupCollabTasks(tasks).map((g) => {
        const s = g.stats;
        let open = s.defaultOpen;
        if (focusedTid && g.tasks.some((t) => t.task_id === focusedTid)) open = true;
        if (openStateMap && openStateMap.has(g.key)) open = Boolean(openStateMap.get(g.key));
        const meta = [
          s.agents.length ? `<span data-i18n-skip="1">${esc(s.agents.join(', '))}</span>` : '',
          s.models.length ? `<span data-i18n-skip="1">${esc(s.models.join(', '))}</span>` : '',
          s.revisions > 0 ? `<span>↺ ${s.revisions}</span>` : '',
          s.durationSec > 0 ? `<span>${formatCollabDuration(s.durationSec)}</span>` : '',
        ].filter(Boolean).join('');
        const title = g.groupTitle || (g.groupId ? '' : g.label);
        return `<details class="collab-group-card${g.ungrouped ? ' is-ungrouped' : ''}" data-collab-group-key="${esc(g.key)}" data-render-open="${open}"${open ? ' open' : ''}>` +
          '<summary class="collab-group-head">' +
          (g.groupId ? `<span class="collab-group-id" data-i18n-skip="1">${esc(g.groupId)}</span>` : '') +
          (g.groupTitle ? `<span class="collab-group-title" data-i18n-skip="1">${esc(g.groupTitle)}</span>`
            : title ? `<span class="collab-group-title">${esc(title)}</span>` : '') +
          (g.project ? `<span class="collab-group-project" data-i18n-skip="1">${esc(g.project)}</span>` : '') +
          `<span class="collab-group-progress">${s.completed}/${s.total}</span>` +
          (meta ? `<span class="collab-group-meta">${meta}</span>` : '') +
          '</summary><div class="collab-group-body space-y-2">' +
          g.tasks.map((t) => renderCollabTaskCard(t, owner, openReworkTid)).join('') + '</div></details>';
      }).join('');
    }
