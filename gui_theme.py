"""Theme for the Video Auto-Downloader GUI: palette, fonts and ttk styles.

`apply_theme` switches ttk to the `clam` theme, the only stock theme on Windows
that honours custom colours, and configures a small set of named styles.
"""

from tkinter import ttk, font as tkfont
from typing import Iterable, NamedTuple

# Every text pair (ink or ink_muted on canvas or surface, surface on signal,
# danger on canvas or surface) reaches at least 4.5:1. A test enforces it.
PALETTE = {
    "canvas": "#E9EDF0",     # window and dialog background
    "surface": "#FFFFFF",    # entries and the transcript
    "ink": "#18212B",        # text
    "ink_muted": "#56616D",  # hints and field labels
    "rule": "#C3CBD3",       # borders
    "signal": "#0B6A72",     # primary buttons, focus ring, accents
    "danger": "#A3261C",     # problem line and Stop text
}


# Interaction shades. White text stays at 4.5:1 or better on each filled one.
_SIGNAL_HOVER = "#0E7A83"
_SIGNAL_PRESSED = "#09575E"
_DANGER_HOVER = "#B92E23"
_DANGER_PRESSED = "#8A1F17"
_HOVER = "#DDE4E9"      # resting button under the pointer
_PRESSED = "#C3CBD3"    # resting button while pressed
_DISABLED = "#E3E8EB"   # any button that can't be used


def _luminance(color: str) -> float:
    """Relative luminance of a #RRGGBB colour, per WCAG 2.x."""
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    ]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear))


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 2.x contrast ratio between two #RRGGBB colours, from 1 to 21."""
    lighter, darker = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def resolve_font(candidates: Iterable[str], available: Iterable[str]) -> str:
    """Return the first family from candidates that is in available.

    When none is installed, the last candidate stands in as the fallback. A Tk
    named font such as "TkDefaultFont" resolves to its family when Tk is
    running, and so does any other name that is not installed.
    """
    candidates = list(candidates)
    for family in candidates:
        if family in available:
            return family
    fallback = candidates[-1] if candidates else "TkDefaultFont"
    return _named_family(fallback) or _named_family("TkDefaultFont") or fallback


def _named_family(font_name: str):
    """Family of a Tk named font, or None when it is not one or Tk isn't running."""
    try:
        if font_name in tkfont.names():
            return tkfont.nametofont(font_name).actual("family")
    except Exception:  # noqa: BLE001 - no Tk interpreter is available
        pass
    return None


class Theme(NamedTuple):
    """Spacing and fonts for the layout code."""
    pad: int          # PAD in pixels, scaled with tk scaling
    body: tkfont.Font
    heading: tkfont.Font
    status: tkfont.Font
    mono: tkfont.Font


PAD = 8  # one spacing unit at 96 dpi; rows are half a unit apart
_BASE_SCALING = 96 / 72  # tk scaling at 100%

# role: (families in order of preference, size in points, weight, Tk fallback)
_FONT_SPECS = {
    "body": (("Segoe UI Variable Text", "Segoe UI"), 10, "normal", "TkDefaultFont"),
    "heading": (("Segoe UI Variable Display", "Segoe UI Semibold"), 10, "bold", "TkDefaultFont"),
    "status": (("Bahnschrift SemiBold", "Segoe UI Semibold"), 12, "normal", "TkDefaultFont"),
    "mono": (("Cascadia Mono", "Consolas"), 9, "normal", "TkFixedFont"),
}


def _px(at_96_dpi: float, scale: float) -> int:
    """Scale a pixel count meant for 96 dpi."""
    return max(1, round(at_96_dpi * scale))


def _font(root, name, candidates, size, weight, fallback, families):
    """Create (or reuse) a named font that uses the first installed family."""
    default = tkfont.nametofont(fallback, root).actual("family")
    family = resolve_font(list(candidates) + [default], families)
    options = dict(family=family, size=size, weight=weight)
    if name in tkfont.names(root):
        # Another window of the same app already applied the theme.
        font = tkfont.nametofont(name, root)
        font.configure(**options)
        return font
    return tkfont.Font(root=root, name=name, **options)


def apply_theme(root) -> Theme:
    """Restyle every ttk widget under root and return the theme's values."""
    scale = float(root.tk.call("tk", "scaling")) / _BASE_SCALING
    style = ttk.Style(root)
    style.theme_use("clam")

    families = set(tkfont.families(root))
    fonts = {
        role: _font(root, f"Vad{role.capitalize()}", *spec, families)
        for role, spec in _FONT_SPECS.items()
    }
    _style_widgets(root, style, fonts, scale)
    return Theme(_px(PAD, scale), fonts["body"], fonts["heading"], fonts["status"], fonts["mono"])


def _style_widgets(root, style, fonts, scale):
    """Configure the named styles on top of the clam theme."""
    def px(value):
        return _px(value, scale)

    names = ("canvas", "surface", "ink", "ink_muted", "rule", "signal", "danger")
    canvas, surface, ink, muted, rule, signal, danger = (PALETTE[name] for name in names)

    style.configure(
        ".", background=canvas, foreground=ink, font=fonts["body"],
        bordercolor=rule, lightcolor=rule, darkcolor=rule, troughcolor=rule,
        selectbackground=signal, selectforeground=surface,
        focuscolor=signal, focusthickness=2, focussolid=True,
    )
    style.map(
        ".",
        foreground=[("disabled", muted)],
        selectbackground=[("!focus", rule)],
        selectforeground=[("!focus", ink)],
    )

    # Frames and labels
    style.configure("TFrame", background=canvas)
    style.configure(
        "Panel.TLabelframe", background=canvas, relief="raised", borderwidth=1,
        bordercolor=rule, lightcolor=rule, darkcolor=rule,
        labelmargins=(0, 0, 0, px(4)),
    )
    style.configure(
        "Panel.TLabelframe.Label", background=canvas, foreground=ink, font=fonts["heading"])
    # A bordered panel without a heading, for panels whose content explains itself.
    style.configure(
        "Panel.TFrame", background=canvas, relief="solid", borderwidth=1,
        bordercolor=rule, lightcolor=rule, darkcolor=rule,
    )
    style.configure("TLabel", background=canvas, foreground=ink)
    style.configure("Title.TLabel", font=fonts["status"])
    style.configure("Status.TLabel", font=fonts["status"])
    style.configure("Muted.TLabel", foreground=muted)
    style.configure("Problem.TLabel", foreground=danger)

    # Inputs: a rule border that turns signal on focus, without changing size
    inset = (px(6), px(2))
    border_on_focus = [
        ("disabled", rule), ("focus", signal),
    ]
    style.configure(
        "TEntry", padding=inset, borderwidth=2, relief="flat",
        fieldbackground=surface, foreground=ink, insertcolor=ink,
        bordercolor=rule, lightcolor=surface, darkcolor=surface,
    )
    style.map(
        "TEntry",
        bordercolor=border_on_focus, lightcolor=border_on_focus, darkcolor=border_on_focus,
        fieldbackground=[("disabled", canvas)],
        foreground=[("disabled", muted)],
        insertcolor=[("disabled", muted)],
    )
    style.configure(
        "TCombobox", padding=inset, borderwidth=2, relief="flat", arrowsize=px(12),
        fieldbackground=surface, foreground=ink, insertcolor=ink, arrowcolor=ink,
        background=surface, bordercolor=rule, lightcolor=surface, darkcolor=surface,
    )
    style.map(
        "TCombobox",
        bordercolor=border_on_focus, lightcolor=border_on_focus, darkcolor=border_on_focus,
        background=[("active", _HOVER), ("pressed", _PRESSED)],
        fieldbackground=[("disabled", canvas)],
        foreground=[("disabled", muted)], arrowcolor=[("disabled", muted)],
        insertcolor=[("disabled", muted)],
    )
    for option, value in (
        ("background", surface), ("foreground", ink),
        ("selectBackground", signal), ("selectForeground", surface),
    ):
        root.option_add(f"*TCombobox*Listbox.{option}", value)
    # The focus ring surrounds the box and the label, as it does on Windows.
    style.layout("TCheckbutton", [
        ("Checkbutton.focus", {"sticky": "nswe", "children": [
            ("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("Checkbutton.indicator", {"side": "left", "sticky": ""}),
                ("Checkbutton.label", {"sticky": "nswe"}),
            ]}),
        ]}),
    ])
    style.configure(
        "TCheckbutton", padding=(px(3), px(1)), indicatormargin=(0, 0, px(6), 0),
        background=canvas, foreground=ink, focuscolor=signal,
        indicatorbackground=surface, indicatorforeground=signal,
        upperbordercolor=rule, lowerbordercolor=rule,
    )
    style.map(
        "TCheckbutton",
        foreground=[("disabled", muted)],
        indicatorbackground=[("disabled", canvas), ("pressed", _HOVER)],
        indicatorforeground=[("disabled", muted)],
        upperbordercolor=border_on_focus, lowerbordercolor=border_on_focus,
    )

    # Buttons: a 2-px focus ring inside a 1-px border. Primary is the only
    # filled one; Danger fills on hover and press. Focus never moves the border.
    button = dict(
        padding=(px(10), px(3)), borderwidth=1, relief="raised",
        focusthickness=2, focussolid=True,
    )
    outline = dict(bordercolor=rule, lightcolor=rule, darkcolor=rule)
    style.configure("TButton", background=surface, foreground=ink, **button, **outline)
    style.configure(
        "Primary.TButton", background=signal, foreground=surface, **button, focuscolor=surface,
        bordercolor=signal, lightcolor=signal, darkcolor=signal,
    )
    style.configure("Danger.TButton", background=surface, foreground=danger, **button, **outline)
    # style.map replaces a whole option, so each option is mapped once, with
    # the disabled state first: ttk uses the first entry that matches.
    off = dict(
        bordercolor=("disabled", rule), lightcolor=("disabled", rule),
        darkcolor=("disabled", rule),
    )
    edge = [("pressed", signal), ("active", muted)]
    style.map(
        "TButton",
        background=[("disabled", _DISABLED), ("pressed", _PRESSED), ("active", _HOVER)],
        foreground=[("disabled", muted)],
        bordercolor=[off["bordercolor"]] + edge,
        lightcolor=[off["lightcolor"]] + edge,
        darkcolor=[off["darkcolor"]] + edge,
    )
    style.map(
        "Primary.TButton",
        background=[("disabled", _DISABLED), ("pressed", _SIGNAL_PRESSED),
                    ("active", _SIGNAL_HOVER)],
        foreground=[("disabled", muted)],
        bordercolor=[off["bordercolor"]], lightcolor=[off["lightcolor"]],
        darkcolor=[off["darkcolor"]],
    )
    filled = [("pressed", _DANGER_PRESSED), ("active", _DANGER_HOVER)]
    style.map(
        "Danger.TButton",
        background=[("disabled", _DISABLED)] + filled,
        foreground=[("disabled", muted), ("pressed", surface), ("active", surface)],
        bordercolor=[off["bordercolor"]] + filled,
        lightcolor=[off["lightcolor"]] + filled,
        darkcolor=[off["darkcolor"]] + filled,
        focuscolor=[("disabled", muted), ("pressed", surface), ("active", surface)],
    )
