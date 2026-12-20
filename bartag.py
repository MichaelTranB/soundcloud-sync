"""The bar number at the end of a cue's name ("Drop (25.1)"), in the style picked in Options ("Bar number in cue
names"): written and read here only (cueeditor.js has the same for the page: barTpl, addBar, splitBar).

A style is a template with {bar} where the bar.beat goes. (25.1), / 25.1 and - 25.1 are always read back as a bar
(so a switch of style never adds a second one); 25.1 alone, and your own style, only while it is the one picked,
so a name of yours ending in a number ("A/B 17.1") stays yours.
"""
import json, os, re

STYLES = {"paren": "({bar})", "slash": "/ {bar}", "dash": "- {bar}", "space": "{bar}"}
DEFAULT = STYLES["paren"]  # (every cue named before the style could be picked)
STRICT = (STYLES["paren"], STYLES["slash"], STYLES["dash"])  # always read as a bar
OPTS = "dj-settings.json"  # (dj.py's OPTS)
MAX = 16  # a style of your own: at most this long, with {bar} once


def custom(v):
    """A style of your own, tidied (one line, {bar} once, nothing else in braces), or None when it can't be one."""
    if not isinstance(v, str):
        return None
    v = " ".join(v.split())
    if v.count("{bar}") != 1 or len(v) > MAX or re.search(r"[{}]", v.replace("{bar}", "")):
        return None
    return v


def template(style, own=""):
    """The template of a style ("paren", "slash", "dash", "space" or "custom" with own); an unknown one: (25.1)."""
    if style == "custom":
        return custom(own) or DEFAULT
    return STYLES.get(style, DEFAULT)


def chosen(dir):
    """The template picked in Options (dj-settings.json's barStyle and barCustom)."""
    try:
        with open(os.path.join(dir, OPTS), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    got = got if isinstance(got, dict) else {}
    return template(got.get("barStyle"), got.get("barCustom") or "")


def _pattern(tpl):
    pre, _, post = tpl.partition("{bar}")
    pre, post = pre.strip(), post.strip()
    lead = r"(?:(.*?)\s*)?" + re.escape(pre) + r"\s*" if pre else r"(?:(.*?)\s+)?"
    return re.compile("^" + lead + r"(\d+\.\d+)" + (r"\s*" + re.escape(post) if post else "") + "$")


def split(name, tpl=None):
    """(the name without its bar, the bar.beat) of a name ending in one, in any style read as a bar; else (name, "")."""
    name = name or ""
    for t in dict.fromkeys(STRICT + ((tpl,) if tpl else ())):
        m = _pattern(t).match(name)
        if m:
            return (m.group(1) or "").rstrip(), m.group(2)
    return name, ""


def strip(name, tpl=None):
    """The name without the bar at its end (split())."""
    return split(name, tpl)[0]


def add(name, at, tpl=None):
    """The name with bar.beat at on its end in the style tpl (DEFAULT when None), any bar it ended in replaced."""
    tpl = tpl or DEFAULT
    base, tag = strip(name, tpl), tpl.replace("{bar}", at)
    return f"{base} {tag}" if base else tag


def forms(name, at, tpl=None):
    """Every name a cue named name at bar at may have on a deck: without the bar, and with it in each style."""
    base = strip(name, tpl)
    out = {name, base} if base else {name}
    if at:
        out |= {add(base, at, t) for t in dict.fromkeys(STRICT + ((tpl,) if tpl else ()))}
    return out
