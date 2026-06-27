"""Paths and global settings.

Coordinate conventions used across the whole project
====================================================
- "points"  : logical screen coordinates, origin at TOP-LEFT of the main
              display. This is what CGEvent (mouse/keyboard) expects.
- "pixels"  : screenshot pixel coordinates. On Retina screens
              pixels = points * scale  (scale is usually 2.0).

Every box is stored as [x, y, w, h]. Anything persisted into a flow file
is stored in *normalized* form (0..1 relative to screen size in points),
so flows survive resolution / scaling changes.
"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
DATA_DIR = BASE_DIR / "data"
SHOTS_DIR = DATA_DIR / "screenshots"    # full-screen captures used by the recorder UI
TEMPLATES_DIR = DATA_DIR / "templates"  # cropped fallback images per step
RUNS_DIR = DATA_DIR / "runs"            # failure screenshots from runs

for _d in (SHOTS_DIR, TEMPLATES_DIR, RUNS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# --- locating ----------------------------------------------------------
OCR_LANGUAGES = ["zh-Hans", "zh-Hant", "en-US"]
TEXT_MATCH_THRESHOLD = 0.72      # min fuzzy score to accept a text match
TEMPLATE_MATCH_THRESHOLD = 0.84  # min normalized correlation for image fallback
GRAD_TEMPLATE_MATCH_THRESHOLD = 0.58  # gradient channel (抗选中态/反色)，分布更分散所以阈值更低
LOCATE_TIMEOUT_DEFAULT = 15.0    # seconds to keep retrying a locate
LOCATE_POLL_BASE = 1.0           # base interval between locate attempts (jittered)

# --- humanization ------------------------------------------------------
# All actual values are sampled from log-normal distributions around these.
THINK_PAUSE_MEDIAN = 0.65        # "reading the screen" pause before each step
THINK_PAUSE_SPREAD = 0.45
CLICK_DWELL = (0.055, 0.130)     # mouse button held down, uniform range (s)
KEY_DELAY_MEDIAN = 0.11          # delay between typed characters
KEY_DELAY_SPREAD = 0.5
MOVE_SPEED_MIN_S = 0.28          # clamp for a single mouse travel
MOVE_SPEED_MAX_S = 1.40

# --- safety ------------------------------------------------------------
FAILSAFE_CORNER_PX = 6           # cursor yanked into TOP-RIGHT corner => abort
START_DELAY_DEFAULT = 3.0        # countdown before a run touches the mouse
