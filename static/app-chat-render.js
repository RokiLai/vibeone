    const _streamRenderJobs = new Map();

    function _syncAfterLiveContentChange() {
      if (typeof updateTurnSpacer === 'function') updateTurnSpacer();
      if (typeof syncScrollBottomBtn === 'function') syncScrollBottomBtn();
    }

    function clearStreamingMarkdownRenders() {
      _streamRenderJobs.forEach((job) => {
        if (job.timer) clearTimeout(job.timer);
        if (job.finalizeTimer) clearTimeout(job.finalizeTimer);
        if (job.rafId !== null) {
          if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(job.rafId);
          else clearTimeout(job.rafId);
        }
      });
      _streamRenderJobs.clear();
    }

    function flushStreamingMarkdownRenders(opts = {}) {
      const doHighlight = opts.highlight !== false;
      _streamRenderJobs.forEach((job, itemId) => {
        if (job.timer) {
          clearTimeout(job.timer);
          job.timer = null;
        }
        if (job.finalizeTimer) {
          clearTimeout(job.finalizeTimer);
          job.finalizeTimer = null;
        }
        if (job.rafId !== null) {
          if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(job.rafId);
          else clearTimeout(job.rafId);
          job.rafId = null;
        }
        if (!job.body || !job.body.isConnected) return;
        const cur = state.itemsById.get(itemId) || job.item;
        const fullText = String(cur?.text || '');
        if (job.dirty || job.renderedLen !== fullText.length) {
          job.dirty = false;
          job.renderedLen = fullText.length;
          renderMarkdownInto(job.body, fullText, { deferHighlight: doHighlight, skipHighlight: !doHighlight });
          _syncAfterLiveContentChange();
        } else if (doHighlight && typeof highlightUnmarkedCodeIn === 'function') {
          highlightUnmarkedCodeIn(job.body);
        }
      });
      _streamRenderJobs.clear();
    }

    function finishStreamingMarkdownRenders() {
      flushStreamingMarkdownRenders({ highlight: true });
    }

    function scheduleStreamingMarkdownRender(item, body) {
      if (!item || !body) return;
      const itemId = item.id;
      let job = _streamRenderJobs.get(itemId);
      if (!job) {
        const prevRendered = Number((body.dataset && body.dataset.renderedLen) || 0);
        job = {
          item,
          body,
          dirty: false,
          renderedLen: prevRendered,
          lastRenderAt: 0,
          minRenderGapMs: 0,
          timer: null,
          rafId: null,
          finalizeTimer: null,
        };
        _streamRenderJobs.set(itemId, job);
      }
      job.item = item;
      job.body = body;
      job.dirty = true;

      if (job.finalizeTimer) clearTimeout(job.finalizeTimer);
      job.finalizeTimer = setTimeout(() => {
        job.finalizeTimer = null;
        if (!job.body || !job.body.isConnected) {
          _streamRenderJobs.delete(itemId);
          return;
        }
        const cur = state.itemsById.get(itemId) || job.item;
        const fullText = String(cur?.text || '');
        if (job.dirty || job.renderedLen !== fullText.length) {
          if (job.timer) { clearTimeout(job.timer); job.timer = null; }
          if (job.rafId !== null) {
            if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(job.rafId);
            else clearTimeout(job.rafId);
            job.rafId = null;
          }
          job.dirty = false;
          job.renderedLen = fullText.length;
          renderMarkdownInto(job.body, fullText, { deferHighlight: true });
          _syncAfterLiveContentChange();
        } else if (typeof highlightUnmarkedCodeIn === 'function') {
          highlightUnmarkedCodeIn(job.body);
        }
        _streamRenderJobs.delete(itemId);
      }, 900);

      if (job.timer || job.rafId !== null) return;

      const scheduleRaf = () => {
        if (typeof requestAnimationFrame === 'function') {
          job.rafId = requestAnimationFrame(runFrame);
        } else {
          job.rafId = setTimeout(runFrame, 16);
        }
      };

      const runFrame = () => {
        job.rafId = null;
        if (!job.body || !job.body.isConnected) {
          _streamRenderJobs.delete(itemId);
          return;
        }
        const cur = state.itemsById.get(itemId) || job.item;
        const fullText = String(cur?.text || '');
        if (!job.dirty && job.renderedLen === fullText.length) {
          return;
        }

        if (
          typeof isSidebarOpen === 'function' &&
          typeof isDesktopSidebarLayout === 'function' &&
          !isDesktopSidebarLayout() &&
          isSidebarOpen()
        ) {
          job.timer = setTimeout(() => {
            job.timer = null;
            scheduleRaf();
          }, 120);
          return;
        }

        const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
        if (job.minRenderGapMs > 0 && job.lastRenderAt) {
          const sinceRender = now - job.lastRenderAt;
          if (sinceRender < job.minRenderGapMs) {
            job.timer = setTimeout(() => {
              job.timer = null;
              scheduleRaf();
            }, Math.max(8, Math.ceil(job.minRenderGapMs - sinceRender)));
            return;
          }
        }

        job.dirty = false;
        job.renderedLen = fullText.length;
        const renderStart = typeof performance !== 'undefined' ? performance.now() : Date.now();
        renderMarkdownInto(job.body, fullText, { skipHighlight: true });
        const renderEnd = typeof performance !== 'undefined' ? performance.now() : Date.now();
        const renderCost = renderEnd - renderStart;
        job.minRenderGapMs = renderCost > 10 ? Math.min(110, Math.round(renderCost * 2.2)) : 0;
        job.lastRenderAt = renderEnd;
        _syncAfterLiveContentChange();
      };

      scheduleRaf();
    }

    let _capturedQuoteSelection = '';
    let _capturedQuoteItemId = '';
    if (els.chatList && typeof els.chatList.addEventListener === 'function') {
      els.chatList.addEventListener('pointerdown', (e) => {
        const quoteBtn = e.target && e.target.closest ? e.target.closest('.btn-msg-quote') : null;
        if (!quoteBtn) return;
        _capturedQuoteSelection = '';
        _capturedQuoteItemId = '';
        const node = quoteBtn.closest('[data-item-id]');
        if (!node) return;
        const sel = window.getSelection ? window.getSelection() : null;
        if (!sel || sel.isCollapsed) return;
        const selectedText = String(sel).trim();
        if (!selectedText) return;
        const anchorInNode = sel.anchorNode && node.contains(sel.anchorNode);
        const focusInNode = sel.focusNode && node.contains(sel.focusNode);
        if (anchorInNode || focusInNode) {
          _capturedQuoteSelection = selectedText;
          _capturedQuoteItemId = node.dataset.itemId || '';
        }
      });

      els.chatList.addEventListener('click', (e) => {
        const target = e.target;
        if (!target || !target.closest) return;

        const imgBtn = target.closest('[data-img-idx]');
        if (imgBtn && els.chatList.contains(imgBtn)) {
          const node = imgBtn.closest('[data-item-id]');
          const cur = node ? state.itemsById.get(node.dataset.itemId) : null;
          const urls = (cur?.images || []).map((im) => im.url).filter(Boolean);
          if (urls.length) {
            e.preventDefault();
            e.stopPropagation();
            openImageModal(urls, Number(imgBtn.dataset.imgIdx) || 0);
          }
          return;
        }

        const quoteCard = target.closest('.user-quote-card.is-expandable');
        if (quoteCard && els.chatList.contains(quoteCard)) {
          const sel = window.getSelection ? String(window.getSelection()).trim() : '';
          if (!sel) quoteCard.classList.toggle('is-expanded');
          return;
        }

        const actionBtn = target.closest('.btn-msg-copy, .btn-msg-edit, .btn-msg-retry, .btn-msg-quote, .btn-continue-turn');
        if (!actionBtn || !els.chatList.contains(actionBtn)) return;
        if (actionBtn.classList.contains('btn-continue-turn')) {
          sendWs({ type: 'prompt', text: '继续', display_text: '继续', images: [] });
          return;
        }
        const node = actionBtn.closest('[data-item-id]');
        if (!node) return;
        const itemId = node.dataset.itemId || '';
        const itemType = node.dataset.itemType || '';
        const cur = state.itemsById.get(itemId);
        if (actionBtn.classList.contains('btn-msg-copy')) {
          copyText(cur?.text || '', actionBtn);
        } else if (actionBtn.classList.contains('btn-msg-edit')) {
          editUserItemInComposer(cur);
        } else if (actionBtn.classList.contains('btn-msg-retry')) {
          if (itemType === 'assistant') {
            resendUserItem(findPrecedingUserItem(node));
          } else {
            resendUserItem(cur);
          }
        } else if (actionBtn.classList.contains('btn-msg-quote')) {
          if (_capturedQuoteSelection && _capturedQuoteItemId === itemId) {
            quoteTextInComposer(_capturedQuoteSelection, {
              itemId,
              label: '引用选中内容',
              maxLen: 260,
            });
          } else {
            quoteTextInComposer(cur?.text || '', {
              itemId,
              label: '引用回复',
            });
          }
          _capturedQuoteSelection = '';
          _capturedQuoteItemId = '';
        }
      });
    }

    function renderAssistantImagesSlot(node, item) {
      const slot = node ? node.querySelector('.asst-images') : null;
      if (!slot) return;
      const imgList = Array.isArray(item?.images) ? item.images.filter((im) => im && im.url) : [];
      const isImgGen = item?.kind === 'image_generation';
      const status = String(item?.status || '');
      const failText = status === 'failed' ? String(item?.text || '').trim() : '';
      const sig = `${item?.kind || ''}|${status}|${imgList.map((im) => im.url).join(',')}|${failText}`;
      if (slot.dataset.imgSig === sig) return;
      slot.dataset.imgSig = sig;
      if (imgList.length) {
        slot.innerHTML = imgList
          .map(
            (im, idx) =>
              `<button type="button" data-img-idx="${idx}" class="block rounded-xl overflow-hidden border border-border/70 bg-black/20 hover:border-blue-400/60 active:opacity-85 transition focus:outline-none"><img src="${escapeHtml(im.url)}" alt="${escapeHtml(im.alt || '生成的图片')}" loading="lazy" decoding="async" class="max-w-full max-h-[420px] object-contain" /></button>`
          )
          .join('');
        slot.classList.remove('hidden');
      } else if (isImgGen && status === 'failed') {
        slot.innerHTML = `<div class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-rose-500/40 bg-rose-950/35 text-xs text-rose-200">${escapeHtml(failText || '图片生成失败')}</div>`;
        slot.classList.remove('hidden');
      } else if (isImgGen) {
        slot.innerHTML = `<div class="inline-flex items-center gap-2 px-3 py-2 rounded-xl border border-border/70 bg-card/70 text-xs text-slate-300 select-none"><span class="inline-block w-3.5 h-3.5 rounded-full border-2 border-slate-500 border-t-blue-400 animate-spin shrink-0"></span><span>正在生成图片...</span></div>`;
        slot.classList.remove('hidden');
      } else {
        slot.innerHTML = '';
        slot.classList.add('hidden');
      }
    }

    function createOrUpdateItemDom(item, opts = {}) {
      const bulk = Boolean(opts.bulk);
      const fresh = Boolean(opts.fresh);
      const container = opts.container || els.chatList;
      if (!bulk) els.emptyState.classList.add('hidden');
      let node = fresh ? null : document.querySelector(`[data-item-id="${CSS.escape(item.id)}"]`);

      if (item.type === 'user') {
        if (!node) {
          node = document.createElement('div');
          node.dataset.itemId = item.id;
          node.dataset.itemType = 'user';
          node.className = 'flex flex-col items-end gap-1';
          container.appendChild(node);
        }
        const imgList = item.images || [];
        const imgs = imgList
          .map(
            (im, idx) =>
              `<button type="button" data-img-idx="${idx}" class="block rounded-lg overflow-hidden active:opacity-80 focus:outline-none"><img src="${escapeHtml(im.url)}" alt="image" loading="lazy" decoding="async" class="max-h-40 rounded-lg border border-blue-400/30 object-cover" /></button>`
          )
          .join('');
        const textTrimmed = String(item.text || '').trim();
        const parsedMsg = parseUserMessageQuote(textTrimmed);
        const quoteDisplay = parsedMsg.quote ? (stripMarkdownForQuote(parsedMsg.quote) || parsedMsg.quote) : '';
        const bodyDisplay = parsedMsg.quote ? parsedMsg.body.trim() : (item.text || '');
        const quoteExpandable = quoteDisplay.length > 72;
        const quoteHtml = quoteDisplay
          ? `<div class="user-quote-card${quoteExpandable ? ' is-expandable' : ''}"${quoteExpandable ? ' title="点击展开/收起完整引用"' : ''}>
              <span class="user-quote-bar"></span>
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-1 text-[10.5px] font-medium text-blue-100/75 mb-0.5 select-none">
                  <svg class="w-2.5 h-2.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 15L3 9m0 0l6-6M3 9h12a6 6 0 010 12h-3"/></svg>
                  <span>引用</span>
                </div>
                <div class="user-quote-text">${escapeHtml(quoteDisplay)}</div>
              </div>
            </div>`
          : '';
        const clockStr = formatClockTime(item.ts);
        node.innerHTML = `
          <div class="max-w-[86%] min-w-0 rounded-2xl rounded-br-md bg-blue-600 text-white px-3.5 py-2.5 shadow-sm selectable-text space-y-2">
            ${imgs ? `<div class="flex flex-wrap gap-1.5">${imgs}</div>` : ''}
            ${quoteHtml}
            ${bodyDisplay ? '<div class="md-body md-body-user"></div>' : ''}
          </div>
          <div class="flex items-center gap-1 pr-0.5 select-none">
            ${clockStr ? `<span class="text-[10px] text-slate-500 mr-1">${escapeHtml(clockStr)}</span>` : ''}
            ${textTrimmed ? `<button type="button" class="btn-msg-copy ${MSG_ACTION_BTN_CLS}" title="复制消息">复制</button>` : ''}
            <button type="button" class="btn-msg-edit ${MSG_ACTION_BTN_CLS}" title="回填到输入框编辑">编辑</button>
            <button type="button" class="btn-msg-retry ${MSG_ACTION_BTN_CLS}" title="重新发送">重试</button>
          </div>`;
        if (bodyDisplay) {
          const userBody = node.querySelector('.md-body-user');
          if (userBody) {
            renderMarkdownInto(userBody, bodyDisplay, { deferHighlight: true });
          }
        }
      } else if (item.type === 'assistant') {
        if (!node) {
          node = document.createElement('div');
          node.dataset.itemId = item.id;
          node.dataset.itemType = 'assistant';
          node.className = 'rounded-2xl border border-border/80 bg-surface px-3.5 py-3 shadow-sm';
          const clockStr = formatClockTime(item.ts);
          node.innerHTML = `
            <div class="asst-images hidden mb-2.5 flex flex-wrap gap-2"></div>
            <div class="md-body selectable-text"></div>
            <div class="mt-2.5 pt-2 border-t border-border/50 flex items-center justify-between gap-2 select-none">
              <span class="text-[10px] text-slate-500">${escapeHtml(clockStr)}</span>
              <div class="flex items-center gap-1">
                <button type="button" class="btn-msg-copy ${MSG_ACTION_BTN_CLS}" title="复制回复全文">复制</button>
                <button type="button" class="btn-msg-quote ${MSG_ACTION_BTN_CLS}" title="引用此回复继续提问">引用</button>
                <button type="button" class="btn-msg-retry ${MSG_ACTION_BTN_CLS}" title="重新生成此回复">重试</button>
              </div>
            </div>`;
          container.appendChild(node);
        }
        renderAssistantImagesSlot(node, item);
        const body = node.querySelector('.md-body');
        const textTrimmed = String(item.text || '').trim();
        const hasImgs = Array.isArray(item.images) && item.images.some((im) => im && im.url);
        const isImgGen = item.kind === 'image_generation';
        const hideBody =
          (!textTrimmed && (isImgGen || hasImgs)) ||
          (isImgGen && item.status === 'failed' && !hasImgs);
        const copyBtn = node.querySelector('.btn-msg-copy');
        const quoteBtn = node.querySelector('.btn-msg-quote');
        if (copyBtn) copyBtn.classList.toggle('hidden', !textTrimmed);
        if (quoteBtn) quoteBtn.classList.toggle('hidden', !textTrimmed);
        if (body) {
          body.classList.toggle('hidden', Boolean(hideBody));
          if (hideBody) {
            body.innerHTML = '';
            if (body.dataset) body.dataset.renderedLen = '0';
          } else if (bulk) {
            renderMarkdownInto(body, item.text || '', { deferHighlight: true });
          } else {
            scheduleStreamingMarkdownRender(item, body);
          }
        }
      } else if (item.type === 'thought') {
        let group = node ? node.closest('details.process-group') : null;
        if (!node) {
          group = getOrCreateProcessGroup(!bulk, container);
          node = document.createElement('details');
          node.dataset.itemId = item.id;
          node.dataset.itemType = 'thought';
          node.dataset.bodyLazy = '1';
          node.className = 'tool-card';
          const isMuseStep = state.currentBackend === 'muse' || String(item.id || '').startsWith('muse_');
          node.innerHTML = `
            <summary>
              <svg class="chevron w-3.5 h-3.5 text-slate-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg>
              <span class="w-2 h-2 rounded-full ${isMuseStep ? 'bg-sky-400' : 'bg-purple-400'} shrink-0"></span>
              <span class="font-medium ${isMuseStep ? 'text-sky-200' : 'text-purple-200'}">${isMuseStep ? '执行进度' : '思考过程'}</span>
              <span class="thought-preview text-xs text-slate-400 truncate flex-1"></span>
            </summary>
            <div class="tool-body selectable-text"></div>`;
          node.addEventListener('toggle', () => {
            if (node.open && node.dataset.bodyLazy === '1') {
              hydrateThoughtBody(node, state.itemsById.get(item.id) || item);
            }
          });
          group.querySelector('.process-group-body').appendChild(node);
        }
        const preview = (item.text || '').replace(/\s+/g, ' ').slice(0, 70);
        node.querySelector('.thought-preview').textContent = preview;
        if (node.open) {
          hydrateThoughtBody(node, item);
        } else {
          node.dataset.bodyLazy = '1';
        }
        if (!bulk) updateProcessGroupSummary(group);
      } else if (item.type === 'tool') {
        let group = node ? node.closest('details.process-group') : null;
        if (!node) {
          group = getOrCreateProcessGroup(!bulk, container);
          node = document.createElement('details');
          node.dataset.itemId = item.id;
          node.dataset.itemType = 'tool';
          node.dataset.bodyLazy = '1';
          node.className = 'tool-card';
          node.innerHTML = `
            <summary></summary>
            <div class="tool-body selectable-text"></div>`;
          node.addEventListener('toggle', () => {
            if (node.open && node.dataset.bodyLazy === '1') {
              hydrateToolBody(node, state.itemsById.get(item.id) || item);
            }
          });
          group.querySelector('.process-group-body').appendChild(node);
        }
        const title = item.title || item.name || '工具调用';
        const summaryEl = node.querySelector('summary');
        if (summaryEl) {
          summaryEl.innerHTML = `
            <svg class="chevron w-3.5 h-3.5 text-slate-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"/></svg>
            ${statusBadgeHtml(item.status)}
            <span class="text-[11px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 shrink-0">${escapeHtml(toolKindLabel(item))}</span>
            <span class="truncate text-slate-200 font-mono text-xs flex-1">${escapeHtml(title)}</span>`;
        }
        if (node.open) {
          hydrateToolBody(node, item);
        } else {
          node.dataset.bodyLazy = '1';
        }
        if (!bulk) updateProcessGroupSummary(group);
      } else if (item.type === 'error') {
        const isEarlyStop = item.kind === 'early_stop';
        if (!node) {
          node = document.createElement('div');
          node.dataset.itemId = item.id;
          node.dataset.itemType = 'error';
          node.className = isEarlyStop
            ? 'rounded-xl border border-amber-500/45 bg-amber-950/35 px-3.5 py-2.5 text-xs text-amber-200 selectable-text flex items-center justify-between gap-2.5'
            : 'rounded-xl border border-rose-500/40 bg-rose-950/35 px-3.5 py-2.5 text-xs text-rose-200 selectable-text';
          container.appendChild(node);
        }
        if (isEarlyStop) {
          node.innerHTML = `
            <span class="min-w-0 leading-relaxed">⚠ ${escapeHtml(item.text || '')}</span>
            <button type="button" class="btn-continue-turn shrink-0 px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/35 border border-amber-400/40 text-amber-100 font-medium active:scale-95 transition">继续</button>
          `;
        } else {
          node.textContent = `错误: ${item.text || ''}`;
        }
      } else if (item.type === 'handoff' && typeof renderHandoffCardDom === 'function') {
        node = renderHandoffCardDom(node, item, container);
      }

      if (!bulk) {
        if (typeof keepTypingIndicatorAtBottom === 'function') keepTypingIndicatorAtBottom();
        if (item.type === 'user' && state.pendingPinUserMsg && node) {
          state.pendingPinUserMsg = false;
          if (typeof pinUserMessageToTop === 'function') pinUserMessageToTop(node);
        } else {
          _syncAfterLiveContentChange();
        }
      }
    }

