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
    v = " ".join(x for x in v.split(" ") if x)
    if v.count("{bar}") != 1 or len(v) > MAX or re.search(r"[{}\x00-\x1f\x7f-\x9f\u2028\u2029]", v.replace("{bar}", "")):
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
    return re.compile("(?s)^" + lead + r"([0-9]+\.[0-9]+)" + (r"\s*" + re.escape(post) if post else "") + r"\Z")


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


def tag(nm, at, tpl=None):
    """The name The Crate gives a cue: nm, a space, then bar.beat at in the style tpl ("Drop (17.1)"); nm itself is
    never read, so it's what it was before the style could be picked, byte for byte."""
    return f"{nm} {(tpl or DEFAULT).replace('{bar}', at)}"


def unbar(name, tpl=None):
    """name without the bar tag() put on its end, in the song's own style or (25.1) (only exactly that tag: a name of
    yours that merely ends in a number or a dash stays whole)."""
    for t in dict.fromkeys((DEFAULT, tpl or DEFAULT)):
        pre, _, post = t.partition("{bar}")
        m = re.search(" " + re.escape(pre) + r"[0-9]+\.[0-9]+" + re.escape(post) + r"\Z", name)
        if m:
            return name[:m.start()]
    return name


def forms(name, at, tpl=None):
    """Every name a cue named name at bar at may have on a deck: with and without the bar (the switch may have been
    flipped since), in the song's own style tpl and in (25.1). With the default style, exactly the names known
    before the style could be picked."""
    out = {name}
    if at:
        for t in dict.fromkeys((DEFAULT, tpl or DEFAULT)):
            suf = " " + t.replace("{bar}", at)
            out.add(name[:-len(suf)] if name.endswith(suf) else name + suf)
    return out
