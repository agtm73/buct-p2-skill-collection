#!/usr/bin/env python3
"""Conservative repair of the contracted two-panel XRD SVG package.

Usage: python -X utf8 fix_figure.py PACKAGE_DIR OUTPUT_DIR
Only annotations/layout properties covered by data.json or the explicit journal
rules are changed. Experimental path geometry is never regenerated.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
# Decimal stoichiometries are explicit in the public task (for example
# LiNi0.5Mn1.5O4).  Keep the accepted grammar deliberately narrower than a
# general chemical parser so ordinary multi-word sample names are untouched.
FORMULA = re.compile(
    r"^(?:[A-Z][a-z]?(?:\d+(?:\.\d+)?)?)+"
    r"(?:[·](?:[A-Z][a-z]?(?:\d+(?:\.\d+)?)?)+)*$"
)
# Real element symbols (plus D for deuterium).  A token made of them followed by
# digits is a formula; sample codes such as "A-2" or "Vac2" are not.
ELEMENTS = frozenset(
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
    "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu "
    "Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr "
    "Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og D".split()
)
FORMULA_TOKEN = re.compile(r"[A-Za-z0-9.·]+")
NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def norm_text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def group_text(group: ET.Element) -> str:
    texts = [e for e in group.iter() if local(e.tag) == "text"]
    return "".join("".join(t.itertext()) for t in texts).strip()


def replace_group_text(group: ET.Element, value: str) -> None:
    """Replace text content without adding/removing text or tspan elements."""
    texts = [e for e in group.iter() if local(e.tag) == "text"]
    if not texts:
        return
    first = texts[0]
    for node in first.iter():
        node.text = None
        if node is not first and node.tail and node.tail.strip():
            node.tail = None
    for extra in texts[1:]:
        for node in extra.iter():
            node.text = None
    first.text = value


def is_formula_token(token: str) -> bool:
    return (
        bool(FORMULA.fullmatch(token))
        and any(c.isdigit() for c in token)
        and all(symbol in ELEMENTS for symbol in re.findall(r"[A-Z][a-z]?", token))
    )


def format_formula(value: str) -> str:
    value = value.strip()
    if is_formula_token(value):
        return value.translate(SUB)
    # Sample names often mix a formula with other words ("TiO2-rGO",
    # "α-Fe2O3 NPs").  Only whole alphanumeric tokens that are real formulas
    # are subscripted; codes such as "Sample A-2" are left untouched.
    return FORMULA_TOKEN.sub(
        lambda match: match.group(0).translate(SUB) if is_formula_token(match.group(0)) else match.group(0),
        value,
    )


def format_card(value: str) -> str:
    value = value.strip()
    match = re.match(r"^(\S+)(.*)$", value)
    if match:
        return format_formula(match.group(1)) + match.group(2)
    return value


def style_map(element: ET.Element) -> dict[str, str]:
    result = {}
    for item in element.get("style", "").split(";"):
        if ":" in item:
            key, value = item.split(":", 1)
            result[key.strip().lower()] = value.strip()
    return result


def presentation(element: ET.Element, prop: str, stop: ET.Element) -> str | None:
    current: ET.Element | None = element
    while current is not None:
        # Inline CSS has higher specificity than a presentation attribute.
        # Reading the attribute first both misdiagnoses correct labels and can
        # choose the wrong sample colour when both forms are present.
        value = style_map(current).get(prop)
        if value is not None:
            return value
        if prop in current.attrib:
            return current.get(prop)
        if current is stop:
            break
        # ElementTree has no parent pointers; callers normally pass the group itself
        # or a direct child. Group-level inheritance is handled by group_presentation.
        break
    return None


def group_presentation(group: ET.Element, prop: str) -> str | None:
    value = style_map(group).get(prop)
    if value is not None:
        return value
    return group.get(prop)


def effective(element: ET.Element, group: ET.Element, prop: str, parents: dict | None = None) -> str | None:
    own = presentation(element, prop, group)
    if own is not None:
        return own
    if parents is None:
        return group_presentation(group, prop)
    # CSS inheritance: the nearest ancestor with an inline style or a
    # presentation attribute wins, even when it is above the element's own
    # identified <g> (xtick_1, matplotlib.axis_1, axes_1, ...).
    node = parents.get(element)
    while node is not None:
        value = style_map(node).get(prop)
        if value is not None:
            return value
        if prop in node.attrib:
            return node.get(prop)
        node = parents.get(node)
    return None


def set_style_property(element: ET.Element, prop: str, value: str) -> None:
    # Presentation attributes take precedence over this element's style declaration
    # only when the declaration is absent, so update both consistently.
    if prop in element.attrib:
        element.set(prop, value)
    styles = style_map(element)
    if prop in styles:
        styles[prop] = value
        element.set("style", ";".join(f"{k}:{v}" for k, v in styles.items()))
    if prop not in element.attrib and prop not in styles:
        element.set(prop, value)


def drawable_elements(group: ET.Element) -> list[ET.Element]:
    kinds = {"path", "line", "polyline", "polygon", "rect", "circle", "ellipse", "text", "tspan"}
    return [e for e in group.iter() if local(e.tag) in kinds]


def canonical_color(group: ET.Element) -> str | None:
    for prop in ("stroke", "fill"):
        value = group_presentation(group, prop)
        if value and value.lower() not in {"none", "transparent", "inherit"}:
            return value
    for element in drawable_elements(group):
        for prop in (("fill", "stroke") if local(element.tag) in {"text", "tspan"} else ("stroke", "fill")):
            value = presentation(element, prop, group)
            if value and value.lower() not in {"none", "transparent", "inherit", "currentcolor"}:
                return value
    return None


def color_tuple(value: str | None) -> tuple | str | None:
    if not value:
        return None
    value = value.strip().lower()
    names = {"black": "#000000", "white": "#ffffff", "red": "#ff0000", "blue": "#0000ff",
             "green": "#008000", "orange": "#ffa500", "purple": "#800080", "gray": "#808080",
             "grey": "#808080", "cyan": "#00ffff", "magenta": "#ff00ff"}
    value = names.get(value, value)
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        value = "#" + "".join(c * 2 for c in value[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", value):
        return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
    match = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", value)
    if match:
        return tuple(int(x) for x in match.groups())
    return value


def same_color(a: str | None, b: str | None) -> bool:
    return color_tuple(a) == color_tuple(b)


def recolor(group: ET.Element, color: str) -> bool:
    changed = False
    for element in drawable_elements(group):
        kind = local(element.tag)
        props = ("fill",) if kind in {"text", "tspan"} else ("stroke",)
        for prop in props:
            old = effective(element, group, prop)
            if old and old.lower() in {"none", "transparent"}:
                continue
            if not same_color(old, color):
                set_style_property(element, prop, color)
                changed = True
    # Do not rewrite a contradictory but visually inert parent declaration when
    # every drawable already has the correct explicit colour.  Existing children
    # that inherit a bad group colour are handled above via effective(), so this
    # remains sufficient without inventing an issue for invisible XML metadata.
    return changed


FONT_SHORTHAND_SIZE = re.compile(r"(\d*\.?\d+)\s*(px|pt)\b")


def font_size(group: ET.Element, text: ET.Element, parents: dict | None = None) -> tuple[float, str] | None:
    """Effective font size of a text node: own style/attribute, else the
    nearest ancestor's (inline style outranks a presentation attribute).
    Accepts `font-size`, the presentation attribute and the CSS `font`
    shorthand (`font: 9.3px 'Arial'`)."""
    nodes = [text]
    if parents is not None:
        node = parents.get(text)
        while node is not None:
            nodes.append(node)
            node = parents.get(node)
    elif group is not text:
        nodes.append(group)
    for node in nodes:
        styles = style_map(node)
        value = styles.get("font-size") or node.get("font-size")
        size = parse_font_size(value) if value else None
        if size is not None:
            return size
        shorthand = styles.get("font", "")
        if shorthand:
            sizes = FONT_SHORTHAND_SIZE.findall(shorthand)
            if sizes:
                return parse_font_size("".join(sizes[-1]))
    return None


def parse_font_size(value: str) -> tuple[float, str] | None:
    match = re.fullmatch(r"\s*([0-9.]+)\s*([a-zA-Z]*)\s*", value)
    if not match:
        return None
    try:
        value = float(match.group(1))
        unit = (match.group(2) or "px").lower()
        # Matplotlib writes its point-based Text font size as an SVG `px`
        # number (7 pt in Python becomes `font-size: 7px`).  The task's
        # template uses that convention, so px and pt numerics are equivalent
        # here; applying CSS's 96 dpi conversion would enlarge every 7 px label
        # and miss the deliberately oversized 10 px panel captions.
        factors = {"px": 1.0, "pt": 1.0, "pc": 12.0, "in": 72.0,
                   "cm": 72.0 / 2.54, "mm": 72.0 / 25.4, "q": 72.0 / 101.6}
        if unit not in factors:
            return None
        return value * factors[unit], unit
    except ValueError:
        return None


def expected_tick_text(value: float) -> str:
    if abs(value) < 5e-10:
        value = 0.0
    nearest_integer = round(value)
    if math.isclose(value, nearest_integer, rel_tol=0, abs_tol=1e-6):
        value = float(nearest_integer)
    return f"{value:.10g}"


# Arial advance widths in em for a conservative text-box estimate.  Unknown
# characters fall back to a slightly narrow default so that a borderline
# layout is not reported as an overlap (任务书: 报了不存在的问题也算错).
_ARIAL_EM = {**{c: 0.556 for c in "0123456789"}, ".": 0.278, ",": 0.278, "(": 0.333,
             ")": 0.333, "-": 0.333, "+": 0.584, "#": 0.556, "%": 0.889, " ": 0.278,
             "/": 0.278, ":": 0.278, ";": 0.278, "'": 0.191, '"': 0.355, "°": 0.4}
for _c in "ILijl":
    _ARIAL_EM[_c] = 0.278
for _c in "MWmw":
    _ARIAL_EM[_c] = 0.85
for _c in "₀₁₂₃₄₅₆₇₈₉":
    _ARIAL_EM[_c] = 0.4
MOVABLE_PREFIXES = ("plabel-", "name-", "card-")


def text_width_em(content: str) -> float:
    total = 0.0
    for ch in content:
        if ch in _ARIAL_EM:
            total += _ARIAL_EM[ch]
        elif "\u4e00" <= ch <= "\u9fff":
            total += 1.0
        elif ch.isupper():
            total += 0.65
        elif ch.islower():
            total += 0.5
        else:
            total += 0.55
    return total * 0.9


def canvas_box(root: ET.Element) -> tuple[float, float, float, float] | None:
    view = root.get("viewBox")
    if view:
        parts = [float(v) for v in re.split(r"[,\s]+", view.strip()) if v]
        if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
            return parts[0], parts[1], parts[0] + parts[2], parts[1] + parts[3]
    return None


ROTATE = re.compile(r"\s*rotate\(\s*([-+0-9.eE]+)(?:\s+([-+0-9.eE]+)\s+([-+0-9.eE]+))?\s*\)")


def rotate_of(node: ET.Element, parents: dict) -> tuple[float, float, float]:
    """Nearest rotate() on the text or an ancestor: (angle, cx, cy).

    SVG: rotate(a) without a centre turns about the origin (0,0) of the current
    user space, not about the text anchor.
    """
    while node is not None:
        match = ROTATE.fullmatch(node.get("transform", "") or "")
        if match:
            return float(match.group(1)), float(match.group(2) or 0.0), float(match.group(3) or 0.0)
        node = parents.get(node)
    return 0.0, 0.0, 0.0


def text_chunks(group: ET.Element, text: ET.Element, parents: dict | None = None) -> list[tuple[float, float, str, ET.Element, str, float]]:
    """(pen_x, pen_y, content, node, anchor, offset) for every text run.

    Each <tspan> may reset the pen with x/y or move it with dx/dy, so a split
    label really occupies several lines; the pen advances by the estimated
    width of every run.  SVG anchors whole text chunks: a run that continues
    the previous one (no x) shares its anchor, so the anchor offset computed
    from the chunk's total width is returned separately and the run itself is
    treated as start-anchored.
    """
    raw: list[tuple[float, float, str, ET.Element, float, bool]] = []

    def first_number(node: ET.Element, name: str, default: float) -> float:
        value = node.get(name)
        if value is None:
            return default
        try:
            return float(re.split(r"[,\s]+", value.strip())[0])
        except ValueError:
            return default

    def advance(content: str, node: ET.Element) -> float:
        size = font_size(group, node, parents)
        return text_width_em(content) * (size[0] if size else 7.0)

    def walk(node: ET.Element, pen_x: float, pen_y: float, started: bool):
        explicit = node.get("x") is not None
        pen_x = first_number(node, "x", pen_x) + first_number(node, "dx", 0.0)
        pen_y = first_number(node, "y", pen_y) + first_number(node, "dy", 0.0)
        starts = explicit or not started
        if node.text:
            raw.append((pen_x, pen_y, node.text, node, advance(node.text, node), starts))
            pen_x += advance(node.text, node)
            started = True
        for child in node:
            pen_x, pen_y = walk(child, pen_x, pen_y, started)
            if child.tail:
                raw.append((pen_x, pen_y, child.tail, node, advance(child.tail, node), False))
                pen_x += advance(child.tail, node)
        return pen_x, pen_y

    walk(text, 0.0, 0.0, False)
    if not raw:
        return [(first_number(text, "x", 0.0), first_number(text, "y", 0.0), "", text, "start", 0.0)]

    def anchor_of(node: ET.Element) -> str:
        return (presentation(node, "text-anchor", node) or node.get("text-anchor")
                or presentation(text, "text-anchor", text) or text.get("text-anchor") or "start").strip()

    chunks = []
    index = 0
    while index < len(raw):
        end = index
        total = 0.0
        while end < len(raw) and (end == index or not raw[end][5]):
            total += raw[end][4]
            end += 1
        anchor = anchor_of(raw[index][3])
        offset = {"middle": -total / 2, "end": -total}.get(anchor, 0.0)
        # The first run is positioned by the anchor mapping itself; the
        # continuing runs only get the chunk's anchor offset.
        chunks.append((raw[index][0], raw[index][1], raw[index][2], raw[index][3], anchor, 0.0))
        for run in raw[index + 1:end]:
            chunks.append((run[0], run[1], run[2], run[3], "start", offset))
        index = end
    return chunks


def text_box(group: ET.Element, text: ET.Element, parents: dict,
             width_scale: float = 1.0, gap: float = 0.0) -> tuple[float, float, float, float] | None:
    # x/y may be lists for per-glyph positioning; such text is not measured.
    for name in ("x", "y"):
        value = text.get(name)
        if value is not None:
            try:
                float(value)
            except ValueError:
                return None
    # The width table is deliberately narrow for detection (no false alarms);
    # repair validation passes a wider scale so the moved text is really clear.
    corners = []
    for pen_x, pen_y, content, node, anchor, offset in text_chunks(group, text, parents):
        size = font_size(group, node, parents)
        size = size[0] if size else 7.0
        width = text_width_em(content) * size * width_scale
        pen_x += offset * width_scale
        x0 = {"middle": pen_x - width / 2, "end": pen_x - width}.get(anchor, pen_x)
        corners += [(x0 - gap, pen_y - 0.9 * size - gap), (x0 + width + gap, pen_y - 0.9 * size - gap),
                    (x0 + width + gap, pen_y + 0.25 * size + gap), (x0 - gap, pen_y + 0.25 * size + gap)]
    angle, cx, cy = rotate_of(text, parents)
    if angle:
        rad = math.radians(angle)
        corners = [(cx + (px - cx) * math.cos(rad) - (py - cy) * math.sin(rad),
                    cy + (px - cx) * math.sin(rad) + (py - cy) * math.cos(rad)) for px, py in corners]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    return min(xs), min(ys), max(xs), max(ys)


def shrink(box, fraction=0.1):
    x0, y0, x1, y1 = box
    dx, dy = (x1 - x0) * fraction, (y1 - y0) * fraction
    return x0 + dx, y0 + dy, x1 - dx, y1 - dy


def subscript_rendered_ok(group: ET.Element, expected: str, desired: str) -> bool:
    """True when every digit that `desired` would subscript is already inside a
    baseline-shift="sub" tspan (and no other digit is), i.e. the SVG already
    typesets the formula correctly with real subscripts."""
    if len(expected) != len(desired):
        return False
    chars: list[tuple[str, bool]] = []

    def walk(node: ET.Element, flag: bool) -> None:
        shift = (presentation(node, "baseline-shift", node) or "").lower()
        flag = flag or shift in {"sub", "subscript"}
        if node.text:
            chars.extend((c, flag) for c in node.text)
        for child in node:
            walk(child, flag)
            if child.tail:
                chars.extend((c, flag) for c in child.tail)

    for text in [e for e in group.iter() if local(e.tag) == "text"]:
        walk(text, False)
    plain = "".join(c for c, _ in chars)
    if plain != expected:
        return False
    return all(flag == (expected[i].isdigit() and desired[i] != expected[i])
               for i, (_, flag) in enumerate(chars) if expected[i].isdigit())


def boxes_overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def line_segments(group: ET.Element) -> list[tuple[float, float, float, float]]:
    segments = []
    for element in group.iter():
        tag = local(element.tag)
        if tag == "line":
            try:
                segments.append((float(element.get("x1")), float(element.get("y1")),
                                 float(element.get("x2")), float(element.get("y2"))))
            except (TypeError, ValueError):
                continue
        elif tag == "path":
            d = element.get("d", "")
            if re.search(r"[^MmLl0-9eE+\-.,\s]", d):
                continue  # curves/arc commands: geometry not reduced to segments
            points = [(float(a), float(b)) for a, b in re.findall(r"[MmLl]\s*([-+0-9.eE]+)[, ]+([-+0-9.eE]+)", d)]
            segments.extend((p[0], p[1], q[0], q[1]) for p, q in zip(points, points[1:]))
    return segments


def segment_hits_box(segment, box) -> bool:
    # Liang-Barsky clipping of one segment against the box.
    x0, y0, x1, y1 = segment
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - box[0]), (dx, box[2] - x0), (-dy, y0 - box[1]), (dy, box[3] - y0)):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return t0 <= t1


class Repair:
    def __init__(self, root: ET.Element, data: dict):
        self.root = root
        self.data = data
        self.groups = {e.get("id"): e for e in root.iter() if e.get("id")}
        self.parents = {child: parent for parent in root.iter() for child in parent}
        self.issues: dict[str, dict[str, object]] = {}

    def record(self, element: str, problem: str, fix: str) -> None:
        if element not in self.issues:
            self.issues[element] = {"element": element, "problem": [], "fix": []}
        self.issues[element]["problem"].append(problem)
        self.issues[element]["fix"].append(fix)

    def text_check(self, element_id: str, expected: str, kind: str) -> None:
        group = self.groups.get(element_id)
        if group is None:
            return
        desired = format_card(expected) if kind == "card" else (format_formula(expected) if kind in {"name", "legend"} else expected)
        actual = group_text(group)
        if kind == "panel":
            # 分图编号按 (a)、(b) 顺序，id 即决定应有文字；逐字比较，不做宽窄归一。
            content_bad = actual.strip() != expected
        else:
            content_bad = norm_text(actual) != norm_text(expected)
        # Normalisation is for comparing content, not for inventing a chemical
        # subscript problem.  Multi-word names with equivalent whitespace and an
        # already subscripted decimal formula must remain untouched.
        formula_bad = (kind in {"name", "legend", "card"} and desired != expected
                       and actual != desired and norm_text(actual) == norm_text(expected))
        if formula_bad and subscript_rendered_ok(group, expected, desired):
            # The digits are already typeset as <tspan baseline-shift="sub">;
            # that is a correct rendering, not a missing subscript.
            formula_bad = False
        if content_bad or formula_bad:
            replace_group_text(group, desired)
            if kind == "panel":
                self.record(element_id, f"分图编号与模板要求不一致（原值：{actual!r}）", f"改为 {desired}")
            elif content_bad:
                self.record(element_id, f"文字与 data.json 不一致（原值：{actual!r}）", f"按 data.json 修正为 {desired!r}")
            else:
                self.record(element_id, "化学式计量数未使用下标", "仅将化学式计量数改为下标，卡片编号保持基线")

    def panel_clip_bounds(self, panel: str) -> tuple[float, float] | None:
        """Read the axes x-extent from the template's existing curve clipPath."""
        for i in range(1, len(self.data.get("samples", [])) + 1):
            curve = self.groups.get(f"curve-{panel}{i}")
            if curve is None:
                continue
            for path in curve.iter():
                match = re.fullmatch(r"url\(#([^)]+)\)", path.get("clip-path", ""))
                if not match:
                    continue
                clip = self.groups.get(match.group(1))
                if clip is None:
                    continue
                rect = next((e for e in clip.iter() if local(e.tag) == "rect"), None)
                if rect is not None and rect.get("x") and rect.get("width"):
                    x, width = float(rect.get("x")), float(rect.get("width"))
                    if width > 0:
                        return x, width
        return None

    def ticks_check(self, panel: str, limits: list[float]) -> None:
        if len(limits) != 2:
            return
        pattern = re.compile(rf"^xtick-{re.escape(panel)}(\d+)$")
        indexed = []
        for element_id, group in self.groups.items():
            match = pattern.match(element_id)
            if match:
                indexed.append((int(match.group(1)), element_id, group))
        indexed.sort()
        if len(indexed) < 2:
            return
        lo, hi = map(float, limits)
        clip_bounds = self.panel_clip_bounds(panel)
        for index, (_, element_id, group) in enumerate(indexed):
            texts = [e for e in group.iter() if local(e.tag) == "text"]
            x = float(texts[0].get("x")) if texts and texts[0].get("x") else None
            if clip_bounds is not None and x is not None:
                # Tick labels need not span the full x_range (public panel b is
                # 29..32 inside 28.5..32.5).  Map each actual SVG tick x through
                # the axes clip rectangle instead of inventing equal fractions.
                clip_x, clip_width = clip_bounds
                expected = lo + (hi - lo) * (x - clip_x) / clip_width
            else:
                # Minimal synthetic/legacy packages without clipPaths retain the
                # former endpoint-spanning fallback; official templates use above.
                expected = lo + (hi - lo) * index / (len(indexed) - 1)
            actual = norm_text(group_text(group))
            try:
                valid = NUMBER.fullmatch(actual) is not None and math.isclose(float(actual), expected, rel_tol=0, abs_tol=1e-6)
            except ValueError:
                valid = False
            if not valid:
                value = expected_tick_text(expected)
                replace_group_text(group, value)
                self.record(element_id, f"横轴刻度与 data.json 的 x_range 及实际 SVG 坐标不一致（原值：{actual!r}）", f"修正为 {value}")

    def colors_check(self) -> None:
        samples = self.data.get("samples", [])
        for i, _sample in enumerate(samples, 1):
            anchor = self.groups.get(f"curve-a{i}")
            if anchor is None or len(anchor) == 0:
                anchor = self.groups.get(f"curve-b{i}")
            if anchor is None:
                continue
            color = canonical_color(anchor)
            if not color:
                continue
            for prefix in (f"curve-b{i}", f"leghandle-{i}", f"sticks-{i}", f"name-{i}", f"legend-{i}", f"card-{i}"):
                group = self.groups.get(prefix)
                if group is None:
                    continue
                if recolor(group, color):
                    self.record(prefix, "颜色与同一样品在分图 (a) 中的曲线不一致", f"统一为同一样品曲线颜色 {color}，不改变几何坐标")

    def fonts_check(self) -> None:
        # Attribute each text node to its nearest identified owner.  Iterating
        # every ancestor group (figure_1, axes_1, ...) revisited the same text
        # dozens of times and produced a non-element `figure_1` issue.
        for text in [e for e in self.root.iter() if local(e.tag) == "text"]:
            owner = self.parents.get(text)
            while owner is not None and not owner.get("id"):
                owner = self.parents.get(owner)
            if owner is None:
                continue
            element_id = owner.get("id")
            group = owner
            nodes = [text] + [e for e in text.iter() if local(e.tag) == "tspan" and ("font-size" in e.attrib or "font-size" in style_map(e))]
            for node in nodes:
                size = font_size(group, node, self.parents)
                if size is None:
                    continue
                value, _unit = size
                if 6.0 <= value <= 8.0:
                    continue
                # Only the offending node itself may use the chemical-subscript
                # exception.  The presence of a small subscript must not exempt a
                # too-small base <text>; inline CSS baseline-shift is equivalent
                # to the presentation attribute.  PDF numbers never qualify.
                shift = (presentation(node, "baseline-shift", node) or "").lower()
                smaller_chemical = (
                    value < 6.0 and local(node.tag) == "tspan"
                    and shift in {"sub", "subscript"}
                    and not re.search(r"PDF|#|-", "".join(node.itertext()), re.I)
                    and not element_id.startswith("card-")
                )
                if smaller_chemical:
                    continue
                # Explicitly set only offending text nodes, not every descendant.
                set_style_property(node, "font-size", "7pt")
                self.record(element_id, f"文字字号 {value:g} 不在 6–8 pt 要求内", "将该文字设为 7 pt；保留文字内容和位置")

    def card_baseline_check(self) -> None:
        for element_id, group in self.groups.items():
            if not element_id.startswith("card-"):
                continue
            for text in [e for e in group.iter() if local(e.tag) == "text"]:
                for tspan in [e for e in text.iter() if local(e.tag) == "tspan"]:
                    content = "".join(tspan.itertext())
                    styles = style_map(tspan)
                    shift = (presentation(tspan, "baseline-shift", tspan) or "").lower()
                    if shift in {"sub", "subscript"} and re.search(r"PDF|#|\d+-\d+", content, re.I):
                        # Inline CSS outranks a presentation attribute, so update both.
                        set_style_property(tspan, "baseline-shift", "baseline")
                        if "font-size" in tspan.attrib:
                            del tspan.attrib["font-size"]
                        styles = style_map(tspan)
                        styles.pop("font-size", None)
                        if styles:
                            tspan.set("style", ";".join(f"{k}:{v}" for k, v in styles.items()))
                        else:
                            tspan.attrib.pop("style", None)
                        self.record(element_id, "PDF 卡片编号被设为下标", "恢复卡片编号基线并继承正文字号")

    def layout_items(self):
        """Every text with its owning element id and current box."""
        items = []
        for text in [e for e in self.root.iter() if local(e.tag) == "text"]:
            owner = self.parents.get(text)
            while owner is not None and not owner.get("id"):
                owner = self.parents.get(owner)
            if owner is None:
                continue
            box = text_box(owner, text, self.parents)
            if box is not None:
                items.append((owner.get("id"), text, box))
        return items

    def layout_conflicts(self, items, canvas):
        """Return (text-text, text-line, out-of-canvas) conflicts for the current layout."""
        pairs, hits, outside = [], [], []
        for index, (element_id, text, box) in enumerate(items):
            true_box = text_box(self.groups.get(element_id, self.root), text, self.parents, 1 / 0.9) if element_id in self.groups else box
            if canvas and (true_box[0] < canvas[0] or true_box[1] < canvas[1] or true_box[2] > canvas[2] or true_box[3] > canvas[3]):
                outside.append((element_id, text))
            for other_id, _other, other_box in items[index + 1:]:
                if boxes_overlap(shrink(box), shrink(other_box)):
                    pairs.append((element_id, text, other_id))
            for group_id, group in self.groups.items():
                if not group_id.startswith(("curve-", "sticks-", "leghandle-")):
                    continue
                inner = shrink(box, 0.15)
                if any(segment_hits_box(segment, inner) for segment in line_segments(group)):
                    hits.append((element_id, text, group_id))
        return pairs, hits, outside

    def layout_check(self) -> None:
        """任务书: 文字不能压在曲线或卡片竖线上，不能互相重叠，不能超出画布.

        Only labels whose position is not tied to data (peak labels, sample
        names, card names) are moved, by the smallest shift that clears every
        conflict; ticks, axis titles and panel captions keep their places.
        """
        canvas = canvas_box(self.root)
        moved: set[str] = set()
        for _ in range(6):
            items = self.layout_items()
            pairs, hits, outside = self.layout_conflicts(items, canvas)
            if not pairs and not hits and not outside:
                return
            progress = False
            candidates = []
            for element_id, text, other_id in pairs:
                candidates.append((element_id, text, f"与 {other_id} 文字重叠"))
            for element_id, text, group_id in hits:
                candidates.append((element_id, text, f"压在 {group_id} 的曲线或竖线上"))
            for element_id, text in outside:
                candidates.append((element_id, text, "超出画布"))
            for element_id, text, why in candidates:
                if element_id not in self.groups or not element_id.startswith(MOVABLE_PREFIXES):
                    continue
                original = (float(text.get("x", 0)), float(text.get("y", 0)))
                preferred = -1.0 if element_id.startswith(("plabel-", "name-")) else 1.0
                # x/y are expressed in the rotated user space when the text (or an
                # ancestor) carries rotate(a cx cy).  Rotating the wanted shift by
                # -a before writing x/y makes the rendered box move by exactly
                # (dx, dy); the transform itself is left untouched.
                _angle, _cx, _cy = rotate_of(text, self.parents)
                _rad = math.radians(-_angle)
                _cos, _sin = math.cos(_rad), math.sin(_rad)

                def place(dx: float, dy: float) -> None:
                    text.set("x", f"{original[0] + _cos * dx - _sin * dy:g}")
                    text.set("y", f"{original[1] + _sin * dx + _cos * dy:g}")

                def conflicts(box):
                    if canvas and (box[0] < canvas[0] or box[1] < canvas[1] or box[2] > canvas[2] or box[3] > canvas[3]):
                        return True
                    for other_id, _other, other_box in items:
                        if other_id != element_id and boxes_overlap(box, other_box):
                            return True
                    for group_id, group in self.groups.items():
                        if group_id.startswith(("curve-", "sticks-", "leghandle-")) and any(
                                segment_hits_box(s, box) for s in line_segments(group)):
                            return True
                    return False

                def candidate_box():
                    return text_box(self.groups[element_id], text, self.parents, 1.1, 1.0)

                shifts = []
                if why == "超出画布" and canvas:
                    # Bring the box just inside the canvas first, then test it.
                    # A 0.5 pt inward pad keeps the edge inside after the x/y
                    # values are written with limited precision, and a second,
                    # further-inward variant survives a curve right at the edge.
                    box = candidate_box()
                    dx = dy = 0.0
                    if box[2] > canvas[2]:
                        dx = canvas[2] - box[2] - 0.5
                    elif box[0] < canvas[0]:
                        dx = canvas[0] - box[0] + 0.5
                    if box[3] > canvas[3]:
                        dy = canvas[3] - box[3] - 0.5
                    elif box[1] < canvas[1]:
                        dy = canvas[1] - box[1] + 0.5
                    shifts.append((dx, dy))
                    for step in [0.5 * k for k in range(1, 13)]:
                        shifts.append((dx, dy + preferred * step))
                        shifts.append((dx, dy - preferred * step))
                    if dx:
                        inward = 1.0 if dx > 0 else -1.0  # same sign as dx = further inside
                        for extra in (1.0, 2.0, 4.0, 8.0, 16.0):
                            shifts.append((dx + inward * extra, dy))
                            for step in [0.5 * k for k in range(1, 7)]:
                                shifts.append((dx + inward * extra, dy + preferred * step))
                for step in [0.5 * k for k in range(1, 25)]:
                    shifts.append((0.0, preferred * step))
                for dx in (1.0, -1.0, 2.0, -2.0, 3.0, -3.0, 4.0, -4.0, 6.0, -6.0):
                    for step in [0.5 * k for k in range(1, 13)]:
                        shifts.append((dx, preferred * step))
                for step in [0.5 * k for k in range(1, 25)]:
                    shifts.append((0.0, -preferred * step))
                for step in [0.5 * k for k in range(1, 25)]:
                    shifts.append((-step, 0.0))
                    shifts.append((step, 0.0))
                resolved = None
                seen = set()
                for dx, dy in shifts:
                    if (dx, dy) in seen:
                        continue
                    seen.add((dx, dy))
                    place(dx, dy)
                    if not conflicts(candidate_box()):
                        resolved = (dx, dy)
                        break
                if resolved is None:
                    place(0.0, 0.0)
                    # The conflict is real (detected above); say so instead of
                    # silently leaving it unreported.
                    if f"{element_id}:{why}" not in moved:
                        moved.add(f"{element_id}:{why}")
                        self.record(element_id, f"文字{why}", "未找到不与其他元素冲突的位移，未移动；需人工调整版面")
                    continue
                progress = True
                new_box = text_box(self.groups[element_id], text, self.parents)
                items = [(oid, ot, new_box if oid == element_id else ob) for oid, ot, ob in items]
                key = f"{element_id}:{why}"
                if key not in moved:
                    moved.add(key)
                    direction = []
                    if resolved[1]:
                        direction.append(f"{'上' if resolved[1] < 0 else '下'}移 {abs(resolved[1]):g} pt")
                    if resolved[0]:
                        direction.append(f"{'左' if resolved[0] < 0 else '右'}移 {abs(resolved[0]):g} pt")
                    self.record(element_id, f"文字{why}", f"将文字{'、'.join(direction)}，内容与字号不变")
            if not progress:
                for element_id, _text, why in candidates:
                    if not element_id.startswith(MOVABLE_PREFIXES):
                        self.record(element_id, f"文字{why}", "该文字位置与数据绑定，未自动移动；需人工调整版面")
                return

    def run(self) -> list[dict]:
        samples = self.data.get("samples", [])
        for i, sample in enumerate(samples, 1):
            name = str(sample.get("name", ""))
            self.text_check(f"name-{i}", name, "name")
            self.text_check(f"legend-{i}", name, "legend")
            for j, peak in enumerate(sample.get("peaks", []), 1):
                self.text_check(f"plabel-{i}-{j}", f"{float(peak):.1f}", "peak")
            card = sample.get("card")
            if isinstance(card, dict) and card.get("name") is not None:
                self.text_check(f"card-{i}", str(card["name"]), "card")
        for panel_id, label in (("panel-a", "(a)"), ("panel-b", "(b)")):
            # 任务书：分图编号按 (a)、(b) 顺序；id 决定应有文字，与 data.json 无关。
            self.text_check(panel_id, label, "panel")
        for panel in ("a", "b"):
            panel_data = self.data.get("panels", {}).get(panel, {})
            if isinstance(panel_data, dict) and "x_range" in panel_data:
                self.ticks_check(panel, panel_data["x_range"])
        self.colors_check()
        self.card_baseline_check()
        self.fonts_check()
        self.layout_check()
        ordered = []
        for item in self.issues.values():
            ordered.append({"element": item["element"], "problem": "；".join(item["problem"]), "fix": "；".join(item["fix"])})
        return ordered


def svg_aspect(root: ET.Element) -> float:
    def length_px(value: str | None) -> float | None:
        if not value:
            return None
        match = re.fullmatch(
            r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*",
            value,
        )
        if not match:
            return None
        number = float(match.group(1))
        unit = (match.group(2) or "px").lower()
        # Root physical lengths use normal SVG/CSS units.  This is intentionally
        # separate from font_size(): the public Matplotlib template's font `px`
        # numeric denotes points, whereas a root 2in is 192 CSS px and 72pt is
        # 96 CSS px.  Percentages need an external viewport and are not guessed.
        factors = {
            "px": 1.0, "pt": 96.0 / 72.0, "pc": 16.0, "in": 96.0,
            "cm": 96.0 / 2.54, "mm": 96.0 / 25.4, "q": 96.0 / 101.6,
        }
        if unit not in factors:
            return None
        return number * factors[unit]

    width, height = length_px(root.get("width")), length_px(root.get("height"))
    if width and height and width > 0 and height > 0:
        return height / width
    viewbox = root.get("viewBox", "").replace(",", " ").split()
    if len(viewbox) == 4:
        w, h = float(viewbox[2]), float(viewbox[3])
        if w > 0 and h > 0:
            return h / w
    return 0.65


def export_png(svg_path: Path, png_path: Path, source_package: Path, root: ET.Element, width_cm: float, dpi: int = 300) -> str:
    """Render the repaired SVG itself, then enforce physical dimensions and DPI metadata."""
    target_w = max(1, round(width_cm / 2.54 * dpi))
    target_h = max(1, round(target_w * svg_aspect(root)))
    tool = source_package / "tools" / "svg2png.py"
    errors = []
    reference_succeeded = False
    # Never let an output from an earlier run authenticate a missing/failed export.
    png_path.unlink(missing_ok=True)
    if tool.is_file():
        try:
            proc = subprocess.run([sys.executable, str(tool), str(svg_path), str(png_path), str(dpi)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=55, check=False)
            if proc.returncode != 0:
                errors.append(f"reference exporter exited {proc.returncode}: " + proc.stderr.decode("utf-8", "replace")[-500:])
                png_path.unlink(missing_ok=True)
            else:
                reference_succeeded = True
        except Exception as exc:
            errors.append(str(exc))
            png_path.unlink(missing_ok=True)
    try:
        from PIL import Image
        if reference_succeeded and png_path.is_file():
            with Image.open(png_path) as image:
                # Re-rendering below is preferable to resampling if the reference tool
                # chose different physical dimensions; otherwise just normalize metadata.
                if image.size == (target_w, target_h):
                    image.save(png_path, dpi=(dpi, dpi))
                    return "input tools/svg2png.py"
        errors.append("reference exporter dimensions differ or output missing")
    except Exception as exc:
        errors.append(str(exc))
    try:
        import fitz
        from PIL import Image
        document = fitz.open("svg", svg_path.read_bytes())
        pdf = fitz.open("pdf", document.convert_to_pdf())
        page = pdf[0]
        matrix = fitz.Matrix(target_w / page.rect.width, target_h / page.rect.height)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        mode = "RGB" if pix.n == 3 else "RGBA"
        image = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
        if image.mode != "RGB":
            image = image.convert("RGB")
        if image.size != (target_w, target_h):
            image = image.resize((target_w, target_h), Image.Resampling.LANCZOS)
        image.save(png_path, dpi=(dpi, dpi))
        return "PyMuPDF fallback"
    except Exception as exc:
        errors.append(str(exc))
        raise RuntimeError("SVG to PNG export failed: " + " | ".join(errors)) from exc


def inspect_input_png(path: Path, width_cm: float) -> tuple[str, str] | None:
    try:
        from PIL import Image
        with Image.open(path) as image:
            dpi = image.info.get("dpi")
            if not dpi:
                return "figure.png 缺少有效 dpi 元数据", "从修复后的 figure.svg 以 300 dpi 重新导出并写入 dpi 元数据"
            xdpi = float(dpi[0])
            expected = width_cm / 2.54 * xdpi
            if xdpi < 299.5:
                return f"PNG 分辨率为 {xdpi:g} dpi，低于 300 dpi", "从修复后的 figure.svg 以 300 dpi 重新导出"
            if abs(image.width - expected) > max(1.0, expected * 0.002):
                return f"PNG 像素宽度与 dpi、width_cm={width_cm:g} 不一致", "按 width_cm 和 300 dpi 从修复后的 figure.svg 重新导出"
    except Exception as exc:
        return f"输入 PNG 无法检查（{exc}）", "从修复后的 figure.svg 以 300 dpi 重新导出"
    return None


def write_result(out: Path, status: str, issues: list[dict], **extra: object) -> None:
    payload = {"status": status, "issue_count": len(issues), "outputs": ["figure.svg", "figure.png", "issues.json"]}
    payload.update(extra)
    (out / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: python -X utf8 fix_figure.py PACKAGE_DIR OUTPUT_DIR", file=sys.stderr)
        return 2
    source, out = Path(argv[1]), Path(argv[2])
    out.mkdir(parents=True, exist_ok=True)
    issues: list[dict] = []
    try:
        data = json.loads((source / "data.json").read_text(encoding="utf-8"))
        tree = ET.parse(source / "figure.svg")
        root = tree.getroot()
        original_ids = [e.get("id") for e in root.iter() if e.get("id")]
        repair = Repair(root, data)
        issues = repair.run()
        after_ids = [e.get("id") for e in root.iter() if e.get("id")]
        if original_ids != after_ids:
            raise RuntimeError("internal safeguard: element id sequence changed")
        png_problem = inspect_input_png(source / "figure.png", float(data["width_cm"]))
        if png_problem:
            issues.append({"element": "figure.png", "problem": png_problem[0], "fix": png_problem[1]})
        tree.write(out / "figure.svg", encoding="utf-8", xml_declaration=True, short_empty_elements=True)
        # Reparse the actual output: the PNG must be rendered from the final byte stream.
        final_root = ET.parse(out / "figure.svg").getroot()
        exporter = export_png(out / "figure.svg", out / "figure.png", source, final_root, float(data["width_cm"]))
        (out / "issues.json").write_text(json.dumps(issues, ensure_ascii=False, indent=2), encoding="utf-8")
        write_result(out, "success", issues, exporter=exporter)
        return 0
    except Exception as exc:
        # A fatal input/runtime error is not an SVG element defect.  Keep the
        # issues schema truthful and put diagnostics only in result.json/stderr;
        # the former synthetic element id `input` violated section 6.5.
        issues = []
        (out / "issues.json").write_text(json.dumps(issues, ensure_ascii=False, indent=2), encoding="utf-8")
        write_result(out, "failed", issues, error=f"{type(exc).__name__}: {exc}")
        print(f"fix_figure.py: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
