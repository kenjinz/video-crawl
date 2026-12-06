"""Tests for gui_theme: palette contrast, font fallback and the ttk styles.

The styles only exist inside a Tk interpreter, so these tests create a real
root. No root is created at import time: under pytest's output capture, a root
that outlives the collection step makes later interpreters start unreliably.
Each test is skipped instead on a host where Tk cannot start.
"""

import gc
import re
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import pytest

from gui_theme import PALETTE, apply_theme, contrast_ratio, resolve_font

TEXT_TOKENS = ("ink", "ink_muted", "signal", "danger")
BACKGROUND_TOKENS = ("canvas", "surface")
NAMED_STYLES = (
    "TFrame", "Panel.TLabelframe", "Panel.TLabelframe.Label",
    "TLabel", "Muted.TLabel", "Status.TLabel", "Problem.TLabel",
    "TEntry", "TCombobox", "TCheckbutton",
    "TButton", "Primary.TButton", "Danger.TButton",
)
TEXT_STYLES = NAMED_STYLES[2:]
BUTTON_STYLES = ("TButton", "Primary.TButton", "Danger.TButton")
ENTRY_STYLES = ("TEntry", "TCombobox")
BODY_CANDIDATES = ["Segoe UI Variable Text", "Segoe UI", "TkDefaultFont"]


def new_root():
    """A fresh Tk root, or a skipped test when Tk cannot start on this host.

    A start that fails right after another interpreter was torn down is retried,
    because that failure is spurious on Windows; Tk counts as unavailable only
    when every attempt fails.
    """
    for _ in range(4):
        try:
            return tk.Tk()
        except tk.TclError as failure:
            error = failure
    pytest.skip(f"Tk is unavailable: {error}")


@pytest.fixture
def root():
    """A fresh Tk root: apply_theme must work on any new interpreter."""
    root = new_root()
    yield root
    root.destroy()
    gc.collect()


@pytest.fixture
def style(root):
    """A ttk Style for a themed root, with the Theme kept alive for the test.

    The Theme owns the named fonts: once it is garbage-collected they are
    deleted and every style falls back to the default font.
    """
    theme = apply_theme(root)
    yield ttk.Style(root)
    del theme


def as_hex(root, colour):
    """Normalise any Tk colour (hex, name or inherited value) to #rrggbb."""
    if not colour:
        return ""
    red, green, blue = root.winfo_rgb(colour)
    return f"#{red >> 8:02x}{green >> 8:02x}{blue >> 8:02x}"


def style_colour(root, style, name, option):
    """The colour ttk resolves for name's option, as #rrggbb ('' when unset)."""
    return as_hex(root, style.lookup(name, option))


def test_contrast_ratio_matches_wcag_reference_values():
    assert contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21, abs=0.01)
    assert contrast_ratio("#FFFFFF", "#FFFFFF") == pytest.approx(1.0, abs=0.01)
    # #767676 on white is the well-known 4.54:1 minimum grey.
    assert contrast_ratio("#767676", "#FFFFFF") == pytest.approx(4.54, abs=0.01)
    assert contrast_ratio("#FFFFFF", "#767676") == pytest.approx(4.54, abs=0.01)


def test_palette_defines_every_token_as_a_hex_colour():
    tokens = {"canvas", "surface", "ink", "ink_muted", "rule", "signal", "danger"}
    assert tokens <= set(PALETTE)
    assert all(re.fullmatch(r"#[0-9A-Fa-f]{6}", value) for value in PALETTE.values())


@pytest.mark.parametrize("text", TEXT_TOKENS)
@pytest.mark.parametrize("background", BACKGROUND_TOKENS)
def test_every_palette_text_pair_reaches_aa_contrast(text, background):
    assert contrast_ratio(PALETTE[text], PALETTE[background]) >= 4.5


def test_resolve_font_picks_the_first_installed_family():
    installed = {"Segoe UI", "Arial"}
    assert resolve_font(BODY_CANDIDATES, installed) == "Segoe UI"
    installed.add("Segoe UI Variable Text")
    assert resolve_font(BODY_CANDIDATES, installed) == "Segoe UI Variable Text"


def test_resolve_font_falls_back_to_the_tk_default_font():
    candidates = ["Not Installed A", "Not Installed B", "TkDefaultFont"]
    assert resolve_font(candidates, set()) == "TkDefaultFont"


def test_resolve_font_matches_what_this_host_really_has_installed(root):
    installed = set(tkfont.families(root=root))
    candidates = ["Cascadia Mono", "Consolas", "TkFixedFont"]
    expected = next((family for family in candidates if family in installed), None)
    if expected is not None:
        assert resolve_font(candidates, installed) == expected


def test_apply_theme_uses_clam_and_configures_every_named_style(style):
    assert style.theme_use() == "clam"
    for name in NAMED_STYLES:
        assert style.configure(name), f"{name} is not configured by the theme"


@pytest.mark.parametrize("name", TEXT_STYLES)
def test_every_text_style_keeps_aa_contrast(root, style, name):
    foreground = style_colour(root, style, name, "foreground")
    background = (style_colour(root, style, name, "fieldbackground")
                  or style_colour(root, style, name, "background"))
    assert foreground and background, f"{name} has no text colours"
    assert contrast_ratio(foreground, background) >= 4.5, name


def test_palette_roles_reach_their_styles(root, style):
    signal = as_hex(root, PALETTE["signal"])
    danger = as_hex(root, PALETTE["danger"])
    assert style_colour(root, style, "Problem.TLabel", "foreground") == danger
    assert style_colour(root, style, "Danger.TButton", "foreground") == danger
    assert style_colour(root, style, "Primary.TButton", "background") == signal
    muted = as_hex(root, PALETTE["ink_muted"])
    assert style_colour(root, style, "Muted.TLabel", "foreground") == muted


def test_focus_indicator_is_visible_on_every_button_and_entry(root, style):
    signal = as_hex(root, PALETTE["signal"])
    for name in BUTTON_STYLES:
        # A primary button filled with signal needs a ring of another colour,
        # so the rule is a ring that stands out from the button's fill.
        ring = style_colour(root, style, name, "focuscolor")
        fill = style_colour(root, style, name, "background")
        assert ring and contrast_ratio(ring, fill) >= 3.0, name
    for name in ENTRY_STYLES:
        focus_borders = [
            as_hex(root, value)
            for option in ("bordercolor", "lightcolor")
            for states, value in style.map(name, option)
            if "focus" in states and "!focus" not in states
        ]
        assert signal in focus_borders, name

def style_font(root, style, name):
    """The real font a text style resolves to."""
    return tkfont.Font(root=root, font=style.lookup(name, "font") or "TkDefaultFont")


def test_type_scale_uses_point_sizes(root, style):
    assert style_font(root, style, "TLabel").actual("size") == 10
    heading = style_font(root, style, "Panel.TLabelframe.Label")
    assert (heading.actual("size"), heading.actual("weight")) == (10, "bold")
    assert style_font(root, style, "Status.TLabel").actual("size") == 12
