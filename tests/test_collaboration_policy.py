"""Session policy rendering and real browser settings flow."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

from vibeone.collaboration.binding import SessionBinding
from vibeone.collaboration.policy import DEFAULT_STRATEGY, OBJECTIVES, Strategy
from test_collaboration_links import browser, page


class CollaborationPolicyTests(unittest.TestCase):
    def test_only_selected_objective_across_modes_and_engines(self):
        self.assertEqual(DEFAULT_STRATEGY, "balanced")
        self.assertEqual(
            set(OBJECTIVES),
            {"balanced", "save_lead", "save_total", "speed", "quality"},
        )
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

    def test_save_lead_strengthened_for_both_bindings_and_isolated(self):
        save_lead_clauses = (
            "Conserve lead quota.",
            "current account is the lead regardless of engine",
            "investigation, design, coding, debugging, tests and review",
            "another worker where useful",
            "concise evidence reports",
            "decisions, contracts, integration and independent targeted verification",
            "avoid pulling full logs or duplicating worker work",
            "all available models, efforts and comparable quota pools without default bias",
            "conservative with AGY Claude pools even at high percentages",
            "targeted revisions in the original task context within limits",
            "after a terminal state, adjust or split scope and try other eligible models or accounts",
            "skipping exhausted resources",
            "no blind retries",
            "before falling back to lead execution",
        )
        self.assertEqual(
            OBJECTIVES["balanced"],
            "Balance quality, elapsed time and quota. Delegate substantial independent work.",
        )
        self.assertEqual(
            OBJECTIVES["save_total"],
            "Minimize combined usage. Prefer local execution when briefing, duplicated "
            "context and review outweigh the benefit. Batch related work.",
        )
        self.assertEqual(
            OBJECTIVES["speed"],
            "Minimize elapsed time. Parallelize independent work early and handle critical "
            "dependencies locally while workers run.",
        )
        self.assertEqual(
            OBJECTIVES["quality"],
            "Prioritize correctness. Use strong reasoning for risky work and consider an "
            "independent read-only review of critical changes.",
        )
        for acp in (False, True):
            d = SimpleNamespace(mode="auto", strategy="save_lead")
            save_skill = SessionBinding(d, 0, 1, acp=acp).skill
            for clause in save_lead_clauses:
                with self.subTest(acp=acp, clause=clause):
                    self.assertIn(clause, save_skill)
            for other in ("balanced", "save_total", "speed", "quality"):
                d.strategy = other
                other_skill = SessionBinding(d, 0, 1, acp=acp).skill
                for clause in save_lead_clauses:
                    with self.subTest(acp=acp, other=other, isolated_clause=clause):
                        self.assertNotIn(clause, other_skill)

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
  const saveLeadOpt = select.querySelector('option[value="save_lead"]');
  check(saveLeadOpt && saveLeadOpt.textContent==='节省主账号额度', 'save_lead option label');
  const hints = new Set();
  for (const option of select.options) {
    select.value=option.value;
    select.dispatchEvent(new Event('change',{bubbles:true}));
    hints.add(hint.textContent);
    if (option.value === 'save_lead') {
      check(hint.textContent.includes('调研') && hint.textContent.includes('动态选模') && hint.textContent.includes('定向验收'), 'save_lead hint content');
      check(window.__VIBEONE_ZH_TO_EN[hint.textContent].includes('targeted verification'), 'save_lead en hint');
    }
    check(window.__VIBEONE_ZH_TO_EN[option.textContent] &&
          window.__VIBEONE_ZH_TO_EN[hint.textContent], 'translation');
    await fetchCollabStatus({keepDraft:true});
    check(select.value===option.value, 'poll overwrote draft');
    await saveCollabSettings();
    check(posted.strategy===option.value && posted.mode==='auto' && posted.agents[0]==='agy', 'payload');
    closeCollabModal();
    await openCollabModal();
    check(select.value===option.value, 'restore');
    if (option.value === 'save_lead') {
      check(hint.textContent === COLLAB_STRATEGY_HINTS.save_lead, 'save_lead hint restored');
    }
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
