    const QUOTE_FULL_MAX_LEN = 220;
    const QUOTE_SELECTION_MAX_LEN = 1200;
    const QUOTE_PREVIEW_MAX_LEN = 220;

    function stripMarkdownForQuote(rawText) {
      let s = String(rawText || '');
      // Strip fenced code block markers while keeping concise content
      s = s.replace(/```[\w-]*\n?/g, ' ');
      // Replace markdown links [label](url) -> label
      s = s.replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1');
      s = s.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1');
      // Strip headings, blockquote markers, horizontal rules, list bullets
      s = s.replace(/^\s{0,3}#{1,6}\s+/gm, '');
      s = s.replace(/^\s{0,3}>\s?/gm, '');
      s = s.replace(/^\s{0,3}(?:[-*+]|\d+\.)\s+/gm, '');
      // Strip inline formatting markers (bold/italic/code/strike)
      s = s.replace(/(\*\*|__|~~|`)/g, '');
      s = s.replace(/(^|\s)\*([^*\n]+)\*(?=\s|$|[.,!?;:，。！？；：])/g, '$1$2');
      return s.replace(/\s+/g, ' ').trim();
    }

    function normalizeSelectionForQuote(rawText, maxLen = QUOTE_SELECTION_MAX_LEN) {
      let s = String(rawText || '').replace(/\r\n/g, '\n');
      s = s.replace(/^\s*\n+|\n+\s*$/g, '');
      if (!s.trim()) return '';
      if (s.length > maxLen) {
        s = `${s.slice(0, maxLen).trimEnd()}…`;
      }
      return s;
    }

    function makeQuotePreviewText(rawText, maxLen = QUOTE_PREVIEW_MAX_LEN) {
      const cleaned = stripMarkdownForQuote(rawText);
      const base = cleaned || String(rawText || '').replace(/\s+/g, ' ').trim();
      if (!base) return '';
      return base.length > maxLen ? `${base.slice(0, maxLen).trim()}…` : base;
    }

    function parseUserMessageQuote(rawText) {
      const text = String(rawText || '').replace(/\r\n/g, '\n');
      const m = text.match(/^(?:>[ \t]?[^\n]*(?:\n|$))+/);
      if (!m) {
        return { quote: '', body: text };
      }
      const quoteLines = m[0]
        .split('\n')
        .map((line) => line.replace(/^>[ \t]?/, '').trim())
        .filter(Boolean);
      const quote = quoteLines.join('\n').trim();
      const body = text.slice(m[0].length).replace(/^\n+/, '');
      if (!quote) {
        return { quote: '', body: text };
      }
      return { quote, body };
    }

    function extractUserItemQuote(userItem) {
      const rawText = String(userItem?.text || '');
      const meta = userItem && typeof userItem.quote === 'object' && userItem.quote ? userItem.quote : null;
      const rawMetaText = meta ? String(meta.text || meta.excerpt || '').replace(/\r\n/g, '\n') : '';
      const metaText = meta && meta.is_selection ? rawMetaText.replace(/^\s*\n+|\n+\s*$/g, '') : rawMetaText.trim();
      if (metaText.trim()) {
        return {
          hasQuote: true,
          text: metaText,
          preview: makeQuotePreviewText(metaText),
          itemId: String(meta.item_id || '').trim(),
          isSelection: Boolean(meta.is_selection),
          body: rawText.trim(),
          structured: true,
        };
      }
      const parsed = parseUserMessageQuote(rawText.trim());
      if (parsed.quote) {
        const cleanQuote = stripMarkdownForQuote(parsed.quote) || parsed.quote;
        return {
          hasQuote: true,
          text: cleanQuote,
          preview: makeQuotePreviewText(cleanQuote),
          itemId: '',
          isSelection: false,
          body: parsed.body.trim(),
          structured: false,
        };
      }
      return {
        hasQuote: false,
        text: '',
        preview: '',
        itemId: '',
        isSelection: false,
        body: rawText,
        structured: false,
      };
    }

    function buildQuotedPromptPayload(rawBody, quotedReply) {
      const body = String(rawBody || '').trim();
      const isSelection = Boolean(quotedReply && quotedReply.isSelection);
      const rawQuote = quotedReply
        ? String(quotedReply.text || quotedReply.excerpt || '').replace(/\r\n/g, '\n')
        : '';
      const quoteText = isSelection ? rawQuote.replace(/^\s*\n+|\n+\s*$/g, '') : rawQuote.trim();
      if (!quoteText.trim()) {
        return { text: body, display_text: body, quote: null };
      }
      const tag = isSelection ? 'quoted_selection' : 'quoted_reply';
      const promptText = body
        ? `<${tag}>\n${quoteText}\n</${tag}>\n\n${body}`
        : `<${tag}>\n${quoteText}\n</${tag}>`;
      const quoteMeta = { text: quoteText };
      const itemId = String(quotedReply.itemId || '').trim();
      if (itemId) quoteMeta.item_id = itemId;
      if (isSelection) quoteMeta.is_selection = true;
      return {
        text: promptText,
        display_text: body,
        quote: quoteMeta,
      };
    }

    function renderQuotePreview() {
      const q = state.quotedReply;
      const preview = q ? (q.excerpt || makeQuotePreviewText(q.text)) : '';
      if (!q || !preview) {
        els.quotePreviewBar.classList.add('hidden');
        els.quotePreviewText.textContent = '';
        updateComposerActionButton();
        return;
      }
      els.quotePreviewLabel.textContent = q.label || (q.isSelection ? '引用选中内容' : '引用回复');
      els.quotePreviewText.textContent = preview;
      els.quotePreviewJump.classList.toggle('cursor-pointer', Boolean(q.itemId));
      els.quotePreviewBar.classList.remove('hidden');
      updateComposerActionButton();
    }

    function clearQuotedReply() {
      if (!state.quotedReply) return;
      state.quotedReply = null;
      renderQuotePreview();
    }

    function flashMessageNode(itemId, opts = {}) {
      if (!itemId) return false;
      const target = els.chatList.querySelector(`[data-item-id="${CSS.escape(itemId)}"]`);
      if (!target) {
        if (opts.notifyMissing) {
          showToast('原消息不在当前已加载范围，可向上滚动加载更多历史');
        }
        return false;
      }
      target.scrollIntoView({ behavior: 'smooth', block: 'center' });
      target.classList.remove('msg-highlight-flash');
      void target.offsetWidth;
      target.classList.add('msg-highlight-flash');
      return true;
    }

    function quoteTextInComposer(rawText, opts = {}) {
      const isSelection = Boolean(opts.isSelection);
      const text = isSelection
        ? normalizeSelectionForQuote(rawText, opts.maxLen || QUOTE_SELECTION_MAX_LEN)
        : (() => {
            const cleaned = stripMarkdownForQuote(rawText);
            if (!cleaned) return '';
            const maxLen = opts.maxLen || QUOTE_FULL_MAX_LEN;
            return cleaned.length > maxLen ? `${cleaned.slice(0, maxLen).trim()}…` : cleaned;
          })();
      if (!text) return;
      const excerpt = isSelection ? makeQuotePreviewText(text) : text;
      state.quotedReply = {
        text,
        excerpt,
        itemId: opts.itemId || '',
        isSelection,
        label: opts.label || (isSelection ? '引用选中内容' : '引用回复'),
      };
      renderQuotePreview();
      els.promptInput.focus();
      els.promptInput.setSelectionRange(els.promptInput.value.length, els.promptInput.value.length);
    }

    function editUserItemInComposer(userItem) {
      if (!userItem) return;
      const info = extractUserItemQuote(userItem);
      if (info.hasQuote) {
        state.quotedReply = {
          text: info.text,
          excerpt: info.preview,
          itemId: info.itemId,
          isSelection: info.isSelection,
          label: info.isSelection ? '引用选中内容' : '引用回复',
        };
        renderQuotePreview();
        els.promptInput.value = info.body.trim();
      } else {
        clearQuotedReply();
        els.promptInput.value = String(userItem.text || '').trim();
      }
      autoResizeInput();
      const imgs = Array.isArray(userItem.images) ? userItem.images : [];
      if (imgs.length) {
        state.uploadedImages = imgs.map((im) => ({ ...im }));
        renderImagePreviews();
      }
      els.promptInput.focus();
      els.promptInput.setSelectionRange(els.promptInput.value.length, els.promptInput.value.length);
    }

    function resendUserItem(userItem) {
      if (!userItem) {
        showToast('未找到对应的提问内容', true);
        return;
      }
      const info = extractUserItemQuote(userItem);
      const imgs = Array.isArray(userItem.images) ? userItem.images : [];
      if (!info.body.trim() && !info.hasQuote && !imgs.length) return;
      const payload = info.hasQuote
        ? buildQuotedPromptPayload(info.body, {
            text: info.text,
            excerpt: info.preview,
            itemId: info.itemId,
            isSelection: info.isSelection,
          })
        : { text: info.body.trim(), display_text: info.body.trim(), quote: null };
      const wsMsg = {
        type: 'prompt',
        text: payload.text,
        display_text: payload.display_text,
        images: imgs,
      };
      if (payload.quote) wsMsg.quote = payload.quote;
      if (sendWs(wsMsg)) {
        if (!state.isBusy) {
          state.pendingPinUserMsg = true;
        }
      }
    }

    function renderUserQuoteCardHtml(userItem) {
      const info = extractUserItemQuote(userItem);
      if (!info.hasQuote) return { quoteHtml: '', bodyDisplay: String(userItem?.text || ''), copyTextValue: String(userItem?.text || '').trim() };
      const quoteDisplay = info.isSelection ? info.text : (stripMarkdownForQuote(info.text) || info.text);
      const hasNewlines = quoteDisplay.includes('\n');
      const quoteExpandable = quoteDisplay.length > 72 || hasNewlines;
      const labelText = info.isSelection ? '引用选中内容' : '引用';
      const jumpBtnHtml = info.itemId
        ? `<button type="button" class="btn-quote-jump ml-auto inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] text-blue-100/80 hover:text-white hover:bg-white/10 transition" data-quote-item-id="${escapeHtml(info.itemId)}" title="跳转到原消息">定位原文</button>`
        : '';
      const preCls = info.isSelection && hasNewlines ? ' is-preformatted' : '';
      const quoteHtml = `<div class="user-quote-card${quoteExpandable ? ' is-expandable' : ''}"${quoteExpandable ? ' title="点击展开/收起完整引用"' : ''}>
          <span class="user-quote-bar"></span>
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-1 text-[10.5px] font-medium text-blue-100/75 mb-0.5 select-none">
              <svg class="w-2.5 h-2.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 15L3 9m0 0l6-6M3 9h12a6 6 0 010 12h-3"/></svg>
              <span>${labelText}</span>
              ${jumpBtnHtml}
            </div>
            <div class="user-quote-text${preCls}">${escapeHtml(quoteDisplay)}</div>
          </div>
        </div>`;
      const copyTextValue = info.body.trim() || quoteDisplay;
      return { quoteHtml, bodyDisplay: info.body.trim(), copyTextValue };
    }
