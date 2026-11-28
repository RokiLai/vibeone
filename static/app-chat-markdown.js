    // =========================================================================
    // Markdown Renderer with Highlight.js & Code Copy Buttons
    // =========================================================================
    const SAFE_MARKDOWN_URI_RE =
      /^(?:(?:(?:f|ht)tps?|file|mailto|tel|callto|sms|cid|xmpp):|[^a-z]|[a-z+.\-]+(?:[^a-z+.\-:]|$))/i;

    function parseLineRangeFragment(frag) {
      if (!frag) return { lineStart: null, lineEnd: null };
      const cleaned = String(frag).replace(/^#/, '').trim();
      const m = cleaned.match(/^L?(\d+)(?:C\d+)?(?:-L?(\d+)(?:C\d+)?)?$/i);
      if (!m) return { lineStart: null, lineEnd: null };
      const start = parseInt(m[1], 10);
      const end = m[2] ? parseInt(m[2], 10) : start;
      if (!Number.isFinite(start) || start < 1) return { lineStart: null, lineEnd: null };
      return {
        lineStart: start,
        lineEnd: Number.isFinite(end) && end >= start ? end : start,
      };
    }

    function parseLocalFileHref(rawHref) {
      const href = String(rawHref || '').trim();
      if (!href || href.startsWith('#') || href.startsWith('//')) return null;

      // Ignore external web URLs and non-file URI schemes
      if (/^(https?|mailto|tel|sms|data|javascript|vbscript|blob):/i.test(href)) {
        return null;
      }

      let isFileUri = false;
      let rest = href;
      if (/^file:\/\//i.test(href)) {
        isFileUri = true;
        rest = href.replace(/^file:\/\/localhost(?=\/)/i, '').replace(/^file:\/\//i, '');
      } else if (/^[a-z][a-z0-9+.-]*:/i.test(href)) {
        // Other custom schemes like conversation://, vscode://, etc.
        return null;
      }

      // Split hash (#L10-L20) and query (?...)
      let hash = '';
      const hashIdx = rest.indexOf('#');
      if (hashIdx >= 0) {
        hash = rest.slice(hashIdx + 1);
        rest = rest.slice(0, hashIdx);
      }
      const queryIdx = rest.indexOf('?');
      if (queryIdx >= 0) {
        rest = rest.slice(0, queryIdx);
      }

      let decodedPath = rest;
      try {
        decodedPath = decodeURIComponent(rest);
      } catch (_) {}

      let { lineStart, lineEnd } = parseLineRangeFragment(hash);

      // Also support trailing :line, :line:col, :line-end suffixes on path
      if (!lineStart) {
        const colonRange = decodedPath.match(/^(.*):(\d+)(?::\d+)?(?:-(\d+))?$/);
        if (colonRange && colonRange[1] && !colonRange[1].endsWith('/')) {
          const s = parseInt(colonRange[2], 10);
          const e = colonRange[3] ? parseInt(colonRange[3], 10) : s;
          if (Number.isFinite(s) && s >= 1) {
            decodedPath = colonRange[1];
            lineStart = s;
            lineEnd = Number.isFinite(e) && e >= s ? e : s;
          }
        }
      }

      decodedPath = decodedPath.trim();
      if (!decodedPath) return null;

      // Do not hijack VibeOne's own HTTP routes when written as root-relative paths
      if (
        !isFileUri &&
        /^\/(?:api|uploads|static|vendor|ws|sw\.js|manifest\.json|favicon|icon|apple-touch-icon)(?:\/|$)/i.test(decodedPath)
      ) {
        return null;
      }

      return { path: decodedPath, lineStart, lineEnd };
    }

    function decorateMarkdownLinks(container) {
      container.querySelectorAll('a[href]').forEach((a) => {
        const rawHref = (a.getAttribute('href') || '').trim();
        if (!rawHref) return;
        if (/^https?:\/\//i.test(rawHref)) {
          a.setAttribute('target', '_blank');
          a.setAttribute('rel', 'noopener noreferrer');
          return;
        }
        const parsed = parseLocalFileHref(rawHref);
        if (!parsed) return;
        a.dataset.filePreviewPath = parsed.path;
        if (parsed.lineStart) a.dataset.fileLineStart = String(parsed.lineStart);
        if (parsed.lineEnd) a.dataset.fileLineEnd = String(parsed.lineEnd);
        a.classList.add('file-preview-link');
        a.setAttribute('role', 'button');
        a.setAttribute('href', '#file-preview');
        const rangeLabel = parsed.lineStart
          ? (parsed.lineEnd && parsed.lineEnd !== parsed.lineStart
              ? ` (L${parsed.lineStart}-L${parsed.lineEnd})`
              : ` (L${parsed.lineStart})`)
          : '';
        a.setAttribute('title', `预览文件: ${parsed.path}${rangeLabel}`);
      });
    }

    const _pendingCodeHighlights = [];
    let _codeHighlightRaf = null;

    function clearPendingCodeHighlights() {
      _pendingCodeHighlights.length = 0;
      if (_codeHighlightRaf !== null) {
        if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(_codeHighlightRaf);
        else clearTimeout(_codeHighlightRaf);
        _codeHighlightRaf = null;
      }
    }

    function _flushCodeHighlights() {
      _codeHighlightRaf = null;
      let budget = 4;
      while (budget > 0 && _pendingCodeHighlights.length > 0) {
        const codeEl = _pendingCodeHighlights.shift();
        if (!codeEl || !codeEl.isConnected || codeEl.dataset.hljsDone === '1') continue;
        try {
          hljs.highlightElement(codeEl);
          codeEl.dataset.hljsDone = '1';
        } catch (_) {}
        budget -= 1;
      }
      if (_pendingCodeHighlights.length > 0) {
        const schedule = typeof requestAnimationFrame === 'function'
          ? requestAnimationFrame
          : (fn) => setTimeout(fn, 16);
        _codeHighlightRaf = schedule(_flushCodeHighlights);
      }
    }

    function enqueueCodeHighlight(codeEl) {
      if (!codeEl || codeEl.dataset.hljsDone === '1') return;
      _pendingCodeHighlights.push(codeEl);
      if (_codeHighlightRaf === null) {
        const schedule = typeof requestAnimationFrame === 'function'
          ? requestAnimationFrame
          : (fn) => setTimeout(fn, 16);
        _codeHighlightRaf = schedule(_flushCodeHighlights);
      }
    }

    function highlightUnmarkedCodeIn(root) {
      const target = root || els.chatList;
      if (!target || typeof target.querySelectorAll !== 'function') return;
      target.querySelectorAll('pre code:not([data-hljs-done="1"])').forEach((el) => enqueueCodeHighlight(el));
    }

    function renderMarkdownInto(container, markdownText, opts = {}) {
      const deferHighlight = Boolean(opts && opts.deferHighlight);
      const skipHighlight = Boolean(opts && opts.skipHighlight);
      const rawHtml = marked.parse(markdownText || '');
      const safeHtml = window.DOMPurify
        ? window.DOMPurify.sanitize(rawHtml, {
            USE_PROFILES: { html: true },
            ALLOWED_URI_REGEXP: SAFE_MARKDOWN_URI_RE,
            FORBID_TAGS: ['style', 'form', 'input', 'textarea', 'select', 'button', 'iframe', 'object', 'embed'],
          })
        : escapeHtml(markdownText || '');
      container.innerHTML = safeHtml;
      if (container.dataset) container.dataset.renderedLen = String((markdownText || '').length);
      decorateMarkdownLinks(container);

      container.querySelectorAll('pre').forEach((pre) => {
        if (pre.parentElement && pre.parentElement.classList.contains('code-wrap')) return;
        const codeEl = pre.querySelector('code');
        let lang = '';
        if (codeEl) {
          const m = (codeEl.className || '').match(/language-([\w-]+)/);
          if (m) lang = m[1];
          if (skipHighlight) {
            // Streaming path: defer syntax highlighting until stream settles or turn_end
          } else if (deferHighlight) {
            enqueueCodeHighlight(codeEl);
          } else {
            try {
              hljs.highlightElement(codeEl);
              codeEl.dataset.hljsDone = '1';
            } catch (_) {}
          }
        }

        const rawCode = codeEl ? codeEl.textContent : pre.textContent;
        const wrap = document.createElement('div');
        wrap.className = 'code-wrap';

        const header = document.createElement('div');
        header.className = 'code-header';
        header.innerHTML = `<span class="uppercase tracking-wider font-mono">${escapeHtml(lang || 'code')}</span>`;

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] active:scale-95';
        copyBtn.textContent = '复制';
        copyBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          copyText(rawCode, copyBtn);
        });
        header.appendChild(copyBtn);

        pre.parentNode.insertBefore(wrap, pre);
        wrap.appendChild(header);
        wrap.appendChild(pre);
      });
    }

    // =========================================================================
    // Scrolling Helper (column-reverse: scrollTop=0 is BOTTOM, negative goes UP)
    // =========================================================================
    function getDistanceFromBottom() {
      return Math.abs(els.chatScroll.scrollTop);
    }

    function getDistanceFromTop() {
      const el = els.chatScroll;
      const scrollMax = Math.max(0, el.scrollHeight - el.clientHeight);
      return Math.max(0, scrollMax - Math.abs(el.scrollTop));
    }

    function isNearBottom() {
      return getDistanceFromBottom() < 90;
    }

    let _chatUserTouching = false;
    let _chatTouchStartY = 0;

    function scrollToBottom(force = false) {
      if (force) {
        if (Math.abs(els.chatScroll.scrollTop) >= 1) {
          els.chatScroll.scrollTop = 0;
        }
        state.lastScrollTop = 0;
        return;
      }
      if (!state.autoScroll || _chatUserTouching) return;
      // column-reverse natively pins scrollTop=0 at bottom; skip redundant writes
      // so iOS WKWebView touch/momentum scrolling is never cancelled mid-gesture.
      if (Math.abs(els.chatScroll.scrollTop) >= 1) {
        els.chatScroll.scrollTop = 0;
      }
      state.lastScrollTop = 0;
    }

    function withScrollAnchor(anchorEl, mutateFn) {
      if (!anchorEl || !anchorEl.isConnected) {
        mutateFn();
        return;
      }
      const beforeTop = anchorEl.getBoundingClientRect().top;
      mutateFn();
      const afterTop = anchorEl.getBoundingClientRect().top;
      const delta = afterTop - beforeTop;
      if (Math.abs(delta) > 0.5) {
        state.suppressAutoLoadUntil = Math.max(state.suppressAutoLoadUntil || 0, Date.now() + 300);
        els.chatScroll.scrollTop += delta;
        state.lastScrollTop = getDistanceFromBottom();
        const near = state.lastScrollTop < 90;
        state.autoScroll = near;
        els.btnScrollBottom.classList.toggle('hidden', near);
      }
    }

    function findVisibleChatAnchor() {
      const topEdge = els.chatScroll.getBoundingClientRect().top;
      for (const child of els.chatList.children) {
        const r = child.getBoundingClientRect();
        if (r.bottom > topEdge + 4) return child;
      }
      return null;
    }

    let _chatScrollRaf = null;
    let _lastNearBottom = null;

    function _handleChatScrollFrame() {
      _chatScrollRaf = null;
      const distBottom = getDistanceFromBottom();
      const scrollingUp = distBottom > state.lastScrollTop + 2;
      state.lastScrollTop = distBottom;
      const nearBtn = distBottom < 90;
      if (nearBtn !== _lastNearBottom) {
        _lastNearBottom = nearBtn;
        els.btnScrollBottom.classList.toggle('hidden', nearBtn);
      }
      const now = Date.now();
      const distTop = getDistanceFromTop();
      const prefetchThreshold = Math.max(700, Math.round(els.chatScroll.clientHeight * 1.1));
      if (
        scrollingUp &&
        distTop <= prefetchThreshold &&
        now >= state.suppressAutoLoadUntil &&
        now - state.lastOlderLoadAt >= 260 &&
        state.hasMoreItems &&
        !state.loadingOlderItems &&
        state.items.length > 0
      ) {
        loadOlderItems();
      }
    }

    if (typeof els.chatScroll.addEventListener === 'function') {
      els.chatScroll.addEventListener(
        'touchstart',
        (e) => {
          _chatUserTouching = true;
          _chatTouchStartY = e.touches && e.touches[0] ? e.touches[0].clientY : 0;
        },
        { passive: true }
      );
      els.chatScroll.addEventListener(
        'touchmove',
        (e) => {
          if (!_chatUserTouching || !e.touches || !e.touches[0]) return;
          // Dragging finger downward scrolls chat UP toward older messages
          if (e.touches[0].clientY - _chatTouchStartY > 6) {
            state.autoScroll = false;
          }
        },
        { passive: true }
      );
      const _endChatTouch = () => {
        _chatUserTouching = false;
        if (getDistanceFromBottom() < 24) state.autoScroll = true;
      };
      els.chatScroll.addEventListener('touchend', _endChatTouch, { passive: true });
      els.chatScroll.addEventListener('touchcancel', _endChatTouch, { passive: true });
      els.chatScroll.addEventListener(
        'wheel',
        (e) => {
          if (e && e.deltaY < 0) state.autoScroll = false;
        },
        { passive: true }
      );
    }

    els.chatScroll.addEventListener(
      'scroll',
      () => {
        const distBottom = getDistanceFromBottom();
        if (distBottom > state.lastScrollTop + 2 && distBottom > 8) {
          state.autoScroll = false;
        } else if (!_chatUserTouching && distBottom < 24) {
          state.autoScroll = true;
        } else if (distBottom >= 90) {
          state.autoScroll = false;
        }
        if (_chatScrollRaf !== null) return;
        const schedule =
          typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 16);
        _chatScrollRaf = schedule(_handleChatScrollFrame);
      },
      { passive: true }
    );

    els.btnScrollBottom.addEventListener('click', () => {
      state.autoScroll = true;
      _lastNearBottom = true;
      scrollToBottom(true);
      els.btnScrollBottom.classList.add('hidden');
    });

