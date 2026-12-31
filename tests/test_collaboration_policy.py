"""Session policy rendering and real browser settings flow."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

from vibeone.collaboration.binding import SessionBinding
from vibeone.collaboration.policy import OBJECTIVES, Strategy
from test_collaboration_links import browser, page


class CollaborationPolicyTests(unittest.TestCase):
    def test_only_selected_objective_across_modes_and_engines(self):
        self.assertEqual(set(OBJECTIVES), set(get_args(Strategy)))
        for acp in (False, True):
            d = SimpleNamespace(mode="requested")
            binding = SessionBinding(d, 0, 1, acp=acp)
            for mode, permission in (("requested", "Only delegate"), ("auto", "proactively"),
                                     ("confirm", "user approval")):
                d.mode = mode
                for key, objective in OBJECTIVES.items():
                    with self.subTest(acp=acp, mode=mode, strategy=key):
                        d.strategy = key
                        guide = binding.skill
                        self.assertEqual([s for s in OBJECTIVES.values() if s in guide], [objective])
                        self.assertIn(permission, guide)
                        self.assertIn('explicitly set "model"', guide)
                        self.assertIn('proactively generate and set a concise, meaningful "group_title"', guide)
                        self.assertIn("remaining quota", guide)
                        self.assertIn("independently verify", guide)
                        self.assertIn("measured usage", guide)
                        self.assertNotIn("$POLICY", guide)
                        self.assertNotIn("$DECISIONS", guide)

    def test_unrecognized_storage_cannot_inject_instructions(self):
        d = SimpleNamespace(mode="auto")
        binding = SessionBinding(d, 0, 1)
        default = binding.skill
        for value in (None, [], "untrusted text"):
            d.strategy = value
            self.assertEqual(binding.skill, default)

    def test_browser_save_restore_and_lock(self):
        base = page().split("window.addEventListener('load',async()=>")[0]
        dictionary = (Path(__file__).resolve().parents[1] / "static/app-i18n-dict-collaboration.js").read_text()
        checks = """
window.addEventListener('load', async () => {
 try {
  await wait();
  let posted;
  apiFetch = async (url,opts) => {
    if (opts.method === 'POST') {
      posted = JSON.parse(opts.body);
      data = {...data,...posted};
    }
    return {ok:true,json:async()=>data};
  };
  await openCollabModal();
  const select = $('#collab-strategy');
  const hint = $('#collab-strategy-hint');
  check(select.value==='balanced' && !select.disabled, 'legacy default');
  check(select.options.length===5, 'strategy count');
  const hints = new Set();
  for (const option of select.options) {
    select.value=option.value;
    select.dispatchEvent(new Event('change',{bubbles:true}));
    hints.add(hint.textContent);
    check(window.__VIBEONE_ZH_TO_EN[option.textContent] &&
          window.__VIBEONE_ZH_TO_EN[hint.textContent], 'translation');
    await fetchCollabStatus({keepDraft:true});
    check(select.value===option.value, 'poll overwrote draft');
    await saveCollabSettings();
    check(posted.strategy===option.value && posted.mode==='auto' && posted.agents[0]==='agy', 'payload');
    closeCollabModal();
    await openCollabModal();
    check(select.value===option.value, 'restore');
  }
  check(hints.size===5, 'distinct hints');
  $('[data-collab-mode="off"]').click();
  check(select.disabled && $('#collab-strategy-wrap').classList.contains('hidden'), 'off');
  $('[data-collab-mode="confirm"]').click();
  check(select.value==='quality' && !select.disabled, 'mode independent');
  data.fixed=true;
  await fetchCollabStatus();
  check(select.disabled, 'fixed');
  document.body.dataset.result='pass';
 } catch(e) {document.body.dataset.error=e.message;}
});
</script>"""
        with tempfile.TemporaryDirectory() as folder:
            html = Path(folder) / "policy.html"
            html.write_text(base + dictionary + checks, encoding="utf-8")
            for width in (375, 1100):
                with self.subTest(width=width):
                    res = subprocess.run([
                        browser(), "--headless", "--use-mock-keychain", "--disable-background-networking", "--disable-gpu",
                        "--user-data-dir=" + folder, "--no-first-run", "--virtual-time-budget=500",
                        f"--window-size={width},820", "--dump-dom", html.as_uri(),
                    ], capture_output=True, text=True, timeout=20, check=True)
                    body = res.stdout.split("<body", 1)[-1].split(">", 1)[0]
                    self.assertIn('data-result="pass"', body)
                    self.assertNotIn("data-error", body)
