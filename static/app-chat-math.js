    // =========================================================================
    // Math (KaTeX) Protection & Rendering for Markdown
    // =========================================================================
    function extractMarkdownMath(markdownText) {
      const src = String(markdownText || '');
      if (!src || (src.indexOf('$') < 0 && src.indexOf('\\(') < 0 && src.indexOf('\\[') < 0)) {
        return { text: src, slots: [] };
      }
      const slots = [];
      let out = '';
      let i = 0;
      const n = src.length;

      const pushMath = (expr, displayMode, raw) => {
        const idx = slots.length;
        slots.push({ expr: expr.trim(), displayMode, raw });
        out += `@@VIBEMATH${idx}@@`;
      };

      while (i < n) {
        // 1. Preserve fenced code blocks (``` or ~~~)
        if ((i === 0 || src[i - 1] === '\n') && (src.startsWith('```', i) || src.startsWith('~~~', i))) {
          const fence = src.slice(i, i + 3);
          const endFence = src.indexOf('\n' + fence, i + 3);
          if (endFence >= 0) {
            const lineEnd = src.indexOf('\n', endFence + 4);
            const stop = lineEnd >= 0 ? lineEnd + 1 : n;
            out += src.slice(i, stop);
            i = stop;
            continue;
          }
          out += src.slice(i);
          break;
        }

        // 2. Preserve inline code spans (`...`)
        if (src[i] === '`') {
          let ticks = 1;
          while (i + ticks < n && src[i + ticks] === '`') ticks += 1;
          const delim = '`'.repeat(ticks);
          const closeIdx = src.indexOf(delim, i + ticks);
          if (closeIdx >= 0) {
            out += src.slice(i, closeIdx + ticks);
            i = closeIdx + ticks;
            continue;
          }
        }

        // 3. Preserve escaped dollar (\$)
        if (src[i] === '\\' && i + 1 < n && src[i + 1] === '$') {
          out += '\\$';
          i += 2;
          continue;
        }

        // 4. Display math: $$...$$
        if (src[i] === '$' && src[i + 1] === '$') {
          const closeIdx = src.indexOf('$$', i + 2);
          if (closeIdx > i + 2) {
            const expr = src.slice(i + 2, closeIdx);
            pushMath(expr, true, src.slice(i, closeIdx + 2));
            i = closeIdx + 2;
            continue;
          }
        }

        // 5. Display math: \[...\]
        if (src[i] === '\\' && src[i + 1] === '[') {
          const closeIdx = src.indexOf('\\]', i + 2);
          if (closeIdx > i + 2) {
            const expr = src.slice(i + 2, closeIdx);
            pushMath(expr, true, src.slice(i, closeIdx + 2));
            i = closeIdx + 2;
            continue;
          }
        }

        // 6. Inline math: \(...\)
        if (src[i] === '\\' && src[i + 1] === '(') {
          const closeIdx = src.indexOf('\\)', i + 2);
          if (closeIdx > i + 2 && src.slice(i + 2, closeIdx).indexOf('\n') < 0) {
            const expr = src.slice(i + 2, closeIdx);
            pushMath(expr, false, src.slice(i, closeIdx + 2));
            i = closeIdx + 2;
            continue;
          }
        }

        // 7. Inline math: $...$ (single-line, no edge spaces, avoid currency like $5)
        if (src[i] === '$' && src[i + 1] !== '$' && src[i + 1] && !/\s/.test(src[i + 1])) {
          let j = i + 1;
          let found = -1;
          while (j < n) {
            if (src[j] === '\n') break;
            if (src[j] === '\\' && j + 1 < n) { j += 2; continue; }
            if (src[j] === '$') {
              if (j > i + 1 && !/\s/.test(src[j - 1]) && src[j + 1] !== '$' && !(src[j + 1] && /\d/.test(src[j + 1]))) {
                found = j;
              }
              break;
            }
            j += 1;
          }
          if (found > i + 1) {
            const expr = src.slice(i + 1, found);
            pushMath(expr, false, src.slice(i, found + 1));
            i = found + 1;
            continue;
          }
        }

        out += src[i];
        i += 1;
      }

      return { text: out, slots };
    }

    function restoreMarkdownMath(html, slots) {
      if (!slots || !slots.length) return html;
      const hasKatex = typeof katex !== 'undefined' && katex && typeof katex.renderToString === 'function';
      return html.replace(/@@VIBEMATH(\d+)@@/g, (_m, idxStr) => {
        const slot = slots[Number(idxStr)];
        if (!slot) return '';
        if (!hasKatex) return escapeHtml(slot.raw);
        try {
          return katex.renderToString(slot.expr, {
            displayMode: slot.displayMode,
            throwOnError: false,
            strict: 'ignore',
          });
        } catch (_) {
          return escapeHtml(slot.raw);
        }
      });
    }
