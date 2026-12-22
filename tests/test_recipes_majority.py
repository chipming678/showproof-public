"""Majority recipes: docs, skill summary, suggest signals."""
import json
import re
from pathlib import Path

from showproof.claim import load_claim
from showproof.templates import suggest_claim

ROOT = Path(__file__).resolve().parent.parent
RECIPES = (ROOT / "docs" / "recipes.md").read_text(encoding="utf-8")
SKILL_DIR = ROOT / "skills" / "showproof"
CORE = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
# Skill is split core + per-task recipes; content pins read the bundle.
SKILL = CORE + "\n" + "\n".join(
    f.read_text(encoding="utf-8")
    for f in sorted((SKILL_DIR / "recipes").glob("*.md")))

HEADINGS = ("## 1. Code bugfix / feature",
            "## 2. Document / report",
            "## 3. Research with citations",
            "## 4. Everyday file / automation job",
            "## 5. Visual work: UI, animation, chart")


def test_recipes_cover_majority_work_with_traps():
    for heading in HEADINGS:
        assert heading in RECIPES
    # Each recipe states limits and its fake-done trap.
    assert RECIPES.count("Fake-done trap:") == 5
    assert RECIPES.count("It does not prove:") == 5
    assert RECIPES.count("PASS proves:") == 5


def test_recipe_skeletons_are_loadable_claims(tmp_path):
    blocks = re.findall(r"```json\n(.*?)```", RECIPES, re.S)
    assert len(blocks) == 7
    for i, block in enumerate(blocks):
        data = json.loads(block)
        assert data["checks"], i
        path = tmp_path / f"recipe{i}.claim.json"
        path.write_text(block, encoding="utf-8")
        claim = load_claim(str(path))
        assert len(claim.checks) == len(data["checks"])


def test_skill_summarises_recipes_leanly():
    # R3 plain skill: Step 5 routes to one recipe, Step 6 names
    # the majority shapes; docs/recipes.md is the long form.
    assert "## Step 5. Read one recipe" in CORE
    assert "Majority shapes:" in CORE
    assert "docs/recipes.md" in SKILL
    for word in ("code `file`+test+entry",
                 "document sections+numbers",
                 "research +`url`"):
        assert word in CORE


def test_suggest_research_files_pick_document(tmp_path):
    (tmp_path / "research-notes.md").write_text("# notes\n")
    (tmp_path / "sources.bib").write_text("@misc{x}\n")
    (tmp_path / "citations.md").write_text("# cites\n")
    label, claim, why = suggest_claim(str(tmp_path))
    assert label == "document"
    assert any("research/citation" in reason for reason in why)
    assert claim["checks"]


def test_visual_recipe_has_viewing_loop_and_bars():
    for phrase in ("screenshot-viewing loop (mandatory)",
                   "View the image yourself",
                   "safe margin", "Clipping", "Overlap",
                   "Contrast", "Spacing and hierarchy",
                   "Overflow", "subject travels",
                   "sampled frame", "chartjunk",
                   "labelled", "not_blank"):
        assert phrase.lower() in RECIPES.lower(), phrase
    # Skill carries the lean version and points at the detail.
    assert "## Visual work: look at it, then prove it" in SKILL
    assert "docs/recipes.md" in SKILL
    for phrase in ("viewing loop is mandatory", "safe",
                   "390px", "centre-frame", "greyscale"):
        assert phrase in SKILL, phrase


def test_suggest_visual_files_pick_web_and_video(tmp_path):
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "dashboard-screenshot.png").write_bytes(b"\x89PNG")
    (ui / "sales-chart.png").write_bytes(b"\x89PNG")
    label, claim, why = suggest_claim(str(ui))
    assert label == "web"
    assert any("visual" in reason for reason in why)
    assert claim["checks"]

    anim = tmp_path / "anim"
    anim.mkdir()
    (anim / "explainer-animation.mp4").write_bytes(b"\x00")
    (anim / "storyboard.json").write_text("{}")
    label, claim, why = suggest_claim(str(anim))
    assert label == "video"
    assert any("animation" in reason for reason in why)
    assert claim["checks"]


def test_visual_polish_round2_lessons():
    for phrase in ("Real capture, not a representation",
                   "Final polish pass", "One format per number",
                   "No dead space", "Typography hierarchy",
                   "Spacing rhythm", "Label collisions",
                   "Chart scale choice", "logarithmic scale",
                   "Narration honesty", "never hand-type",
                   "consistent_values", "densest"):
        assert phrase.lower() in RECIPES.lower(), phrase
    for phrase in ("Final polish pass", "one format per number",
                   "dead empty space", "densest frame",
                   "linear by default", "never narration",
                   "drawn representation", "never hand-type"):
        assert phrase.lower() in SKILL.lower(), phrase
    # Skeletons pin the real visual fields, not just not_blank.
    for field in ("viewports", "require_text", "no_console_errors",
                  "no_horizontal_overflow", "no_clipped_elements",
                  "no_overlap", "no_edge_clipping",
                  "safe_margin_px", "min_contrast_ratio",
                  "max_blank_region_ratio", '"chart"',
                  "min_fps"):
        assert field in RECIPES, field


def test_beauty_plus_proof_round3_lessons():
    # Proof is the floor: design rich first, polish after PASS,
    # never flatten a design to silence a proxy.
    for phrase in ("Proof is the floor, not the ceiling",
                   "Ambition brief", "palette", "typography",
                   "depth", "subject scale", "motion",
                   "compare the screenshot against the ambition",
                   "Polish pass after PASS",
                   "Never simplify the design just to pass a check",
                   "false positive", "calibration",
                   "roughly a third of the total visual time",
                   "cut scope", "richness bounds",
                   "min_color_diversity", "min_stdev",
                   "Numbers formatted for humans",
                   "grouped thousands", "hollow panel",
                   "redistribute meaningful content",
                   "densest moment"):
        assert phrase.lower() in RECIPES.lower(), phrase
    for phrase in ("Proof is the floor, not the ceiling",
                   "ambition brief", "design first, rich",
                   "Never simplify the design just to pass a check",
                   "false positive", "calibration",
                   "polish pass after PASS",
                   "roughly a third of the visual time",
                   "numbers formatted for humans",
                   "grouped thousands", "hollow panel",
                   "min_color_diversity", "min_stdev"):
        assert phrase.lower() in SKILL.lower(), phrase
    # Skeletons pin richness floors, not only defect gates.
    for field in ("min_color_diversity", "min_stdev",
                  "max_empty_band_ratio", "no_label_collisions"):
        assert RECIPES.count(field) >= 2, field
    assert "no_subtitle_intrusion" in RECIPES


def test_skill_core_is_slim_and_routes_to_recipes():
    # Token rule: repetition only. Core carries hard rules and
    # routing; task detail lives in exactly one recipe file.
    assert len(CORE.encode()) <= 9000
    for name in ("code", "document", "visual", "video",
                 "checks", "workflow", "commands"):
        # Core routes compactly: `recipes/`: code `code.md`, ...
        assert f"{name}.md`" in CORE
        assert (SKILL_DIR / "recipes" / f"{name}.md").is_file()
    for phrase in ("Never claim a task is done",
                   "delivery wording comes only after",
                   "Exactly one task recipe",
                   "## Step 5. Read one recipe"):
        assert phrase in CORE, phrase
