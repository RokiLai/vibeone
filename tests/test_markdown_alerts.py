import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ALERTS_JS = BASE_DIR / "static" / "app-chat-alerts.js"
MARKED_JS = BASE_DIR / "vendor" / "marked.min.js"


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    if os.path.isfile(jsc):
        return jsc
    return shutil.which("jsc") or ""


class MarkdownAlertsTest(unittest.TestCase):
    def test_alerts_file_registered_and_under_line_limit(self):
        manifest = json.loads((BASE_DIR / "static" / "manifest-scripts.json").read_text(encoding="utf-8"))
        scripts = manifest["app_scripts"]
        self.assertIn("app-chat-alerts.js", scripts)
        self.assertLess(scripts.index("app-chat-alerts.js"), scripts.index("app-chat-markdown.js"))
        for rel in ("static/app-chat-alerts.js", "static/app-chat-markdown.js", "static/app.css"):
            lines = (BASE_DIR / rel).read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 500, f"{rel} exceeded 500 lines ({len(lines)})")

    def test_decorate_markdown_alerts_behavior_in_jsc(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        alerts_src = ALERTS_JS.read_text(encoding="utf-8")
        marked_src = MARKED_JS.read_text(encoding="utf-8")

        harness = r"""
        const window = globalThis;
        class ClassList {
          constructor() { this._set = new Set(); }
          add(...names) { names.forEach((n) => this._set.add(n)); }
          contains(name) { return this._set.has(name); }
          toArray() { return Array.from(this._set); }
        }
        class Node {
          constructor(nodeType) {
            this.nodeType = nodeType;
            this.parentNode = null;
            this.childNodes = [];
          }
          get firstChild() { return this.childNodes[0] || null; }
          get firstElementChild() { return this.childNodes.find((n) => n.nodeType === 1) || null; }
          get nextSibling() {
            if (!this.parentNode) return null;
            const idx = this.parentNode.childNodes.indexOf(this);
            return idx >= 0 ? (this.parentNode.childNodes[idx + 1] || null) : null;
          }
          appendChild(child) {
            if (child.parentNode) child.parentNode.removeChild(child);
            child.parentNode = this;
            this.childNodes.push(child);
            return child;
          }
          insertBefore(child, ref) {
            if (!ref) return this.appendChild(child);
            if (child.parentNode) child.parentNode.removeChild(child);
            const idx = this.childNodes.indexOf(ref);
            child.parentNode = this;
            if (idx < 0) this.childNodes.push(child);
            else this.childNodes.splice(idx, 0, child);
            return child;
          }
          removeChild(child) {
            const idx = this.childNodes.indexOf(child);
            if (idx >= 0) {
              this.childNodes.splice(idx, 1);
              child.parentNode = null;
            }
            return child;
          }
        }
        class TextNode extends Node {
          constructor(val) { super(3); this.nodeValue = String(val); }
        }
        class Element extends Node {
          constructor(tag) {
            super(1);
            this.tagName = String(tag).toUpperCase();
            this.classList = new ClassList();
            this.className = '';
            this.innerHTML = '';
          }
          querySelectorAll(sel) {
            const want = String(sel).toUpperCase();
            const out = [];
            const walk = (n) => {
              for (const c of n.childNodes) {
                if (c.nodeType === 1) {
                  if (c.tagName === want) out.push(c);
                  walk(c);
                }
              }
            };
            walk(this);
            return out;
          }
        }
        const document = {
          createElement: (tag) => new Element(tag),
        };
        const el = (tag, ...children) => {
          const e = new Element(tag);
          for (const c of children) {
            e.appendChild(typeof c === 'string' ? new TextNode(c) : c);
          }
          return e;
        };
        """ + "\n" + marked_src + "\n" + alerts_src + "\n" + r"""
        // Verify marked with breaks:true produces expected <p>[!NOTE]<br>...</p>
        marked.setOptions({ gfm: true, breaks: true });
        const renderedSample = marked.parse('> [!NOTE]\n> Hello world');
        if (!renderedSample.includes('<p>[!NOTE]<br>Hello world</p>')) {
          throw new Error('Unexpected marked output: ' + renderedSample);
        }

        // 1. Single-paragraph with <br> (marked breaks:true)
        const c1 = el('div',
          el('blockquote', el('p', '[!NOTE]', el('br'), 'Body text'))
        );
        decorateMarkdownAlerts(c1);
        decorateMarkdownAlerts(c1); // idempotent
        const bq1 = c1.firstElementChild;
        if (!bq1.classList.contains('md-alert') || !bq1.classList.contains('md-alert-note')) {
          throw new Error('Expected md-alert-note classes');
        }
        if (bq1.childNodes.length !== 2 || bq1.childNodes[0].className !== 'md-alert-title') {
          throw new Error('Expected title + paragraph');
        }
        if (!bq1.childNodes[0].innerHTML.includes('<span>Note</span>')) {
          throw new Error('Expected Note title');
        }
        if (bq1.childNodes[1].firstChild.nodeValue !== 'Body text') {
          throw new Error('Expected stripped body text, got: ' + bq1.childNodes[1].firstChild.nodeValue);
        }

        // 2. Multi-paragraph (> [!TIP]\n>\n> Second para)
        const c2 = el('div',
          el('blockquote', el('p', '[!tip]'), el('p', 'Helpful tip'))
        );
        decorateMarkdownAlerts(c2);
        const bq2 = c2.firstElementChild;
        if (!bq2.classList.contains('md-alert-tip') || bq2.childNodes.length !== 2) {
          throw new Error('Expected empty [!tip] paragraph removed');
        }
        if (!bq2.childNodes[0].innerHTML.includes('<span>Tip</span>')) {
          throw new Error('Expected Tip title');
        }

        // 3. Raw newline in single text node + all remaining types
        for (const [tag, cls, label] of [
          ['IMPORTANT', 'md-alert-important', 'Important'],
          ['WARNING', 'md-alert-warning', 'Warning'],
          ['CAUTION', 'md-alert-caution', 'Caution'],
        ]) {
          const cx = el('div', el('blockquote', el('p', `[!${tag}]\nLine 1`)));
          decorateMarkdownAlerts(cx);
          const bqx = cx.firstElementChild;
          if (!bqx.classList.contains(cls) || !bqx.childNodes[0].innerHTML.includes(`<span>${label}</span>`)) {
            throw new Error(`Failed alert type ${tag}`);
          }
          if (bqx.childNodes[1].firstChild.nodeValue !== 'Line 1') {
            throw new Error(`Failed newline strip for ${tag}`);
          }
        }

        // 4. Streaming partial (> [!NOTE] with no body yet)
        const c4 = el('div', el('blockquote', el('p', '[!NOTE]')));
        decorateMarkdownAlerts(c4);
        const bq4 = c4.firstElementChild;
        if (!bq4.classList.contains('md-alert-note') || bq4.childNodes.length !== 1) {
          throw new Error('Expected streaming partial alert to render title only');
        }

        // 5. Normal blockquote & inline [!NOTE] remain untouched
        const c5 = el('div',
          el('blockquote', el('p', 'Plain quote')),
          el('blockquote', el('p', '[!NOTE] ', el('strong', 'inline')))
        );
        decorateMarkdownAlerts(c5);
        for (const bq of c5.childNodes) {
          if (bq.classList.contains('md-alert')) {
            throw new Error('Non-alert blockquote should remain untouched');
          }
        }

        print('OK');
        """

        proc = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"jsc failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
