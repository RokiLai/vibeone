    // =========================================================================
    // Lazy Mermaid Diagram Renderer (dark theme, source toggle, lightbox zoom)
    // =========================================================================
    const _mermaidSvgCache = new Map();
    const _MERMAID_CACHE_MAX = 60;
    let _mermaidLoadPromise = null;
    let _mermaidSeq = 0;

    function _ensureMermaidLoaded() {
      if (window.mermaid && typeof window.mermaid.render === 'function') {
        return Promise.resolve(window.mermaid);
      }
      if (_mermaidLoadPromise) return _mermaidLoadPromise;
      _mermaidLoadPromise = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = '/vendor/mermaid.min.js';
        script.async = true;
        script.onload = () => {
          if (!window.mermaid || typeof window.mermaid.initialize !== 'function') {
            _mermaidLoadPromise = null;
            reject(new Error('Mermaid unavailable'));
            return;
          }
          try {
            window.mermaid.initialize({
              startOnLoad: false,
              securityLevel: 'strict',
              theme: 'dark',
              fontFamily: 'ui-sans-serif, system-ui, -apple-system, sans-serif',
              flowchart: { useMaxWidth: true, htmlLabels: false, curve: 'basis' },
              sequence: { useMaxWidth: true },
              themeVariables: {
                darkMode: true,
                background: '#0f1623',
                primaryColor: '#1d4ed8',
                primaryTextColor: '#e2e8f0',
                primaryBorderColor: '#3b82f6',
                lineColor: '#64748b',
                secondaryColor: '#1e293b',
                tertiaryColor: '#111827',
              },
            });
          } catch (_) {}
          resolve(window.mermaid);
        };
        script.onerror = () => {
          _mermaidLoadPromise = null;
          reject(new Error('Failed to load mermaid.min.js'));
        };
        document.head.appendChild(script);
      });
      return _mermaidLoadPromise;
    }

    function _cacheMermaidSvg(key, svg) {
      if (_mermaidSvgCache.size >= _MERMAID_CACHE_MAX) {
        const oldest = _mermaidSvgCache.keys().next().value;
        if (oldest !== undefined) _mermaidSvgCache.delete(oldest);
      }
      _mermaidSvgCache.set(key, svg);
    }

    function _svgElToDataUrl(svgEl) {
      const clone = svgEl.cloneNode(true);
      clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
      clone.setAttribute('xmlns:xlink', 'http://www.w3.org/1999/xlink');
      const vb = svgEl.viewBox && svgEl.viewBox.baseVal;
      const rect = svgEl.getBoundingClientRect();
      const w = Math.ceil((vb && vb.width) || rect.width || 800);
      const h = Math.ceil((vb && vb.height) || rect.height || 600);
      clone.setAttribute('width', String(w));
      clone.setAttribute('height', String(h));
      clone.style.maxWidth = 'none';
      clone.style.background = '#0f1623';
      const xml = typeof XMLSerializer !== 'undefined'
        ? new XMLSerializer().serializeToString(clone)
        : clone.outerHTML;
      const encoded = encodeURIComponent(xml)
        .replace(/'/g, '%27')
        .replace(/"/g, '%22');
      return `data:image/svg+xml;charset=utf-8,${encoded}`;
    }

    function _mountMermaidSvg(wrap, pre, stage, svgHtml, toggleBtn, zoomBtn) {
      if (!stage || !stage.isConnected) return;
      stage.innerHTML = svgHtml;
      const svgEl = stage.querySelector('svg');
      if (svgEl) {
        svgEl.style.maxWidth = '100%';
        svgEl.style.height = 'auto';
        svgEl.style.display = 'block';
        svgEl.style.margin = '0 auto';
      }
      stage.classList.remove('hidden');
      pre.classList.add('hidden');
      if (toggleBtn) {
        toggleBtn.classList.remove('hidden');
        toggleBtn.textContent = '源码';
        toggleBtn.dataset.view = 'diagram';
      }
      if (zoomBtn) {
        zoomBtn.classList.remove('hidden');
        zoomBtn.dataset.svgReady = '1';
      }
      wrap.dataset.mermaidDone = '1';
      if (typeof isSessionOpenPinBottomActive === 'function' && isSessionOpenPinBottomActive()) {
        scrollToBottom(true);
      }
    }

    function decorateMarkdownMermaid(container, opts = {}) {
      if (!container || typeof container.querySelectorAll !== 'function') return;
      const streaming = Boolean(opts && opts.streaming);

      container.querySelectorAll('.code-wrap').forEach((wrap) => {
        const codeEl = wrap.querySelector('pre > code');
        if (!codeEl) return;
        const cls = String(codeEl.className || '');
        if (!/\blanguage-mermaid\b/i.test(cls)) return;
        const pre = codeEl.parentElement;
        const header = wrap.querySelector('.code-header');
        if (!pre || !header) return;

        const src = String(codeEl.textContent || '').trim();
        if (!src) return;

        let stage = wrap.querySelector('.mermaid-stage');
        if (!stage) {
          stage = document.createElement('div');
          stage.className = 'mermaid-stage hidden p-3 overflow-x-auto bg-[#0d131f]';
          wrap.insertBefore(stage, pre);
        }

        let actions = header.querySelector('.mermaid-actions');
        if (!actions) {
          actions = document.createElement('div');
          actions.className = 'mermaid-actions flex items-center gap-1.5';
          const copyBtn = header.querySelector('button');
          if (copyBtn) header.insertBefore(actions, copyBtn);
          else header.appendChild(actions);
        }

        let toggleBtn = actions.querySelector('.btn-mermaid-toggle');
        if (!toggleBtn) {
          toggleBtn = document.createElement('button');
          toggleBtn.type = 'button';
          toggleBtn.className = 'btn-mermaid-toggle hidden px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] active:scale-95';
          toggleBtn.textContent = '源码';
          toggleBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            const showCode = toggleBtn.dataset.view !== 'code';
            toggleBtn.dataset.view = showCode ? 'code' : 'diagram';
            toggleBtn.textContent = showCode ? '图表' : '源码';
            stage.classList.toggle('hidden', showCode);
            pre.classList.toggle('hidden', !showCode);
          });
          actions.appendChild(toggleBtn);
        }

        let zoomBtn = actions.querySelector('.btn-mermaid-zoom');
        if (!zoomBtn) {
          zoomBtn = document.createElement('button');
          zoomBtn.type = 'button';
          zoomBtn.className = 'btn-mermaid-zoom hidden px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] active:scale-95';
          zoomBtn.textContent = '放大';
          zoomBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            const svgEl = stage.querySelector('svg');
            if (!svgEl || typeof openImageModal !== 'function') return;
            openImageModal([_svgElToDataUrl(svgEl)], 0);
          });
          actions.appendChild(zoomBtn);
        }

        const cached = _mermaidSvgCache.get(src);
        if (cached) {
          _mountMermaidSvg(wrap, pre, stage, cached, toggleBtn, zoomBtn);
          return;
        }
        if (streaming || wrap.dataset.mermaidRendering === src) return;

        wrap.dataset.mermaidRendering = src;
        stage.classList.remove('hidden');
        stage.innerHTML = '<div class="text-xs text-slate-400 py-3 text-center">正在渲染图表...</div>';

        _ensureMermaidLoaded()
          .then((m) => {
            const id = `vibe-mmd-${++_mermaidSeq}`;
            return m.render(id, src);
          })
          .then((res) => {
            const svg = res && typeof res.svg === 'string' ? res.svg : '';
            if (!svg) throw new Error('Empty SVG');
            _cacheMermaidSvg(src, svg);
            if (wrap.dataset.mermaidRendering === src && stage.isConnected) {
              _mountMermaidSvg(wrap, pre, stage, svg, toggleBtn, zoomBtn);
            }
          })
          .catch(() => {
            if (!stage.isConnected) return;
            stage.classList.add('hidden');
            stage.innerHTML = '';
            pre.classList.remove('hidden');
            delete wrap.dataset.mermaidRendering;
          });
      });
    }
