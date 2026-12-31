    // =========================================================================
    // Unread Message Indicators (Sidebar, Profile Switcher, Header, Tab & PWA)
    // =========================================================================
    function formatUnreadBadgeCount(count) {
      const n = Math.max(0, Number(count) || 0);
      if (n <= 0) return '';
      return n > 99 ? '99+' : String(n);
    }

    function getSessionUnreadCount(s, isCurrent) {
      if (!s || isCurrent) return 0;
      return Math.max(0, Number(s.unread_count) || 0);
    }

    function buildDirUnreadBadgeHtml(count) {
      const label = formatUnreadBadgeCount(count);
      if (!label) return '';
      return `<span class="unread-badge unread-badge-sm" title="${count} 条未读消息">${label}</span>`;
    }

    function buildSessionUnreadBadgeHtml(count) {
      const label = formatUnreadBadgeCount(count);
      if (!label) return '';
      return `<span class="unread-badge" title="${count} 条未读消息">${label}</span>`;
    }

    function buildProfileUnreadBadgeHtml(count) {
      const label = formatUnreadBadgeCount(count);
      if (!label) return '';
      return `<span class="unread-badge unread-badge-sm ml-1" title="${count} 条未读消息">${label}</span>`;
    }

    function getCrossDeviceUnreadTotal() {
      if (typeof window !== 'undefined' && typeof window.VibeSidebarWorkspaces?.getRemoteUnreadTotal === 'function') {
        return Math.max(0, Number(window.VibeSidebarWorkspaces.getRemoteUnreadTotal()) || 0);
      }
      return 0;
    }

    function renderMobileSidebarUnreadBadge() {
      const btn = $('btn-sidebar-open');
      if (!btn) return;
      if (!btn.classList.contains('relative')) btn.classList.add('relative');
      let badge = $('sidebar-open-unread-badge');
      const total = Math.max(0, Number(state.unreadTotal) || 0) + getCrossDeviceUnreadTotal();
      if (total <= 0) {
        if (badge) {
          badge.classList.add('hidden');
          badge.hidden = true;
          badge.textContent = '';
        }
        return;
      }
      if (!badge) {
        badge = document.createElement('span');
        badge.id = 'sidebar-open-unread-badge';
        badge.className = 'unread-badge unread-badge-sm unread-badge-corner';
        btn.appendChild(badge);
      }
      badge.textContent = formatUnreadBadgeCount(total);
      badge.title = `${total} 条未读消息`;
      badge.hidden = false;
      badge.classList.remove('hidden');
    }

    function renderProfileToggleUnreadBadge() {
      const btn = $('btn-profile-toggle');
      if (!btn) return;
      const byProf = state.unreadByProfile || {};
      const curProf = state.currentProfile || '';
      let otherUnread = 0;
      Object.keys(byProf).forEach((prof) => {
        if (prof && prof !== curProf) {
          otherUnread += Math.max(0, Number(byProf[prof]) || 0);
        }
      });
      otherUnread += getCrossDeviceUnreadTotal();
      let badge = $('profile-toggle-unread-badge');
      if (otherUnread <= 0) {
        if (badge) {
          badge.classList.add('hidden');
          badge.hidden = true;
          badge.textContent = '';
        }
        return;
      }
      if (!badge) {
        badge = document.createElement('span');
        badge.id = 'profile-toggle-unread-badge';
        badge.className = 'unread-badge unread-badge-sm';
        const rightSpan = btn.lastElementChild;
        if (rightSpan) {
          rightSpan.insertBefore(badge, rightSpan.firstChild);
        } else {
          btn.appendChild(badge);
        }
      }
      badge.textContent = formatUnreadBadgeCount(otherUnread);
      badge.title = '其他账号有未读消息';
      badge.hidden = false;
      badge.classList.remove('hidden');
    }

    function updateDocumentAndAppBadge() {
      const total = Math.max(0, Number(state.unreadTotal) || 0) + getCrossDeviceUnreadTotal();
      if (typeof document !== 'undefined') {
        document.title = total > 0 ? `(${formatUnreadBadgeCount(total)}) VibeOne` : 'VibeOne';
      }
      if (typeof navigator !== 'undefined') {
        try {
          if (total > 0 && typeof navigator.setAppBadge === 'function') {
            Promise.resolve(navigator.setAppBadge(total)).catch(() => {});
          } else if (total <= 0 && typeof navigator.clearAppBadge === 'function') {
            Promise.resolve(navigator.clearAppBadge()).catch(() => {});
          }
        } catch (_) {}
      }
    }

    function applyUnreadSummary(summary) {
      if (!summary || typeof summary !== 'object') return;
      const byProfile = summary.by_profile && typeof summary.by_profile === 'object' ? summary.by_profile : {};
      const cleanByProfile = {};
      let computedTotal = 0;
      Object.keys(byProfile).forEach((prof) => {
        const n = Math.max(0, Number(byProfile[prof]) || 0);
        if (n > 0) {
          cleanByProfile[prof] = n;
          computedTotal += n;
        }
      });
      state.unreadByProfile = cleanByProfile;
      state.unreadTotal = Math.max(computedTotal, Math.max(0, Number(summary.total_unread) || 0));

      if (Array.isArray(state.profiles) && state.profiles.length) {
        state.profiles.forEach((p) => {
          if (p && p.name) {
            p.unread_count = cleanByProfile[p.name] || 0;
          }
        });
        if (typeof renderProfileList === 'function') renderProfileList();
      }
      renderProfileToggleUnreadBadge();
      renderMobileSidebarUnreadBadge();
      updateDocumentAndAppBadge();
    }

    function refreshAllUnreadBadges() {
      renderProfileToggleUnreadBadge();
      renderMobileSidebarUnreadBadge();
      updateDocumentAndAppBadge();
    }
    if (typeof window !== 'undefined') window.refreshAllUnreadBadges = refreshAllUnreadBadges;

    function clearLocalSessionUnread(sid, profile) {
      const cleanSid = String(sid || '').trim();
      if (!cleanSid) return;
      const prof = String(profile || state.currentProfile || '').trim();
      let removed = 0;
      if (Array.isArray(state.sessionsCache)) {
        const entry = state.sessionsCache.find((x) => x && x.session_id === cleanSid);
        if (entry && Number(entry.unread_count) > 0) {
          removed = Number(entry.unread_count) || 0;
          entry.unread_count = 0;
        }
      }
      if (prof && state.sessionsByProfile && state.sessionsByProfile.has(prof)) {
        const cached = state.sessionsByProfile.get(prof);
        if (cached && Array.isArray(cached.sessions)) {
          const entry = cached.sessions.find((x) => x && x.session_id === cleanSid);
          if (entry && Number(entry.unread_count) > 0) {
            if (!removed) removed = Number(entry.unread_count) || 0;
            entry.unread_count = 0;
          }
        }
      }
      if (removed > 0) {
        const nextByProf = { ...(state.unreadByProfile || {}) };
        if (prof && nextByProf[prof]) {
          const nextProfVal = Math.max(0, Number(nextByProf[prof]) - removed);
          if (nextProfVal > 0) nextByProf[prof] = nextProfVal;
          else delete nextByProf[prof];
        }
        applyUnreadSummary({
          total_unread: Math.max(0, (Number(state.unreadTotal) || 0) - removed),
          by_profile: nextByProf,
        });
      }
    }
