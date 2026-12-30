#!/usr/bin/env python3
"""Deterministic academic-deck template adaptation with independent OOXML audit.

Stages:
  plan    read actual case/material/workorder and write work/content-plan.json
  run     plan + editable PPTX + audit + real render (when available) + result
  verify  independently re-read an existing output and write work/reread-audit.json

No input or pre-existing output is overwritten.  A non-empty output directory is
refused.  Rendering is reported as PASS only after real PDF and per-page PNG
export and structural raster checks; otherwise it is SKIP or FAIL.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import traceback
import zipfile
import time
from collections import Counter, OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from lxml import etree

EMU = 914400
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}
R_ATTRS = ("{%s}embed" % NS["r"], "{%s}link" % NS["r"], "{%s}id" % NS["r"])
PH_TITLE = {1, 3, 5}  # PP_PLACEHOLDER: TITLE, CENTER_TITLE, VERTICAL_TITLE
PH_FOOTER = {13, 14, 15, 16}  # SLIDE_NUMBER, HEADER, FOOTER, DATE
SCHEMA = "academic-template-adapter/1.0"


class PipelineError(RuntimeError):
    def __init__(self, code: str, message: str, detail: Any = None):
        super().__init__(message)
        self.code, self.message, self.detail = code, message, detail


def issue(code: str, message: str, severity: str = "error", **kw: Any) -> dict:
    row = OrderedDict(code=code, severity=severity, message=message)
    row.update(kw)
    return row


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def norm_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def deep_items(obj: Any, prefix: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            yield key, v
            yield from deep_items(v, key)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from deep_items(v, f"{prefix}[{i}]")


def norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower().split(".")[-1])


def find_values(obj: Any, names: Iterable[str]) -> list[Any]:
    wanted = {norm_key(x) for x in names}
    return [v for k, v in deep_items(obj) if norm_key(k) in wanted]


def first_value(objects: Iterable[Any], names: Iterable[str], default: Any = None) -> Any:
    for obj in objects:
        for value in find_values(obj, names):
            if value is not None and value != "":
                return value
    return default


def resolve_path(value: Any, bases: Iterable[Path]) -> Path | None:
    if not isinstance(value, str) or not value.strip() or "://" in value:
        return None
    p = Path(value).expanduser()
    if p.is_absolute():
        return p
    for base in bases:
        candidate = base / p
        if candidate.exists():
            return candidate
    return bases[0] / p if bases else p


def input_files(inp: Path, case: dict, material: Any, args: argparse.Namespace) -> tuple[Path, Path | None]:
    template = Path(args.template).expanduser() if args.template else inp / "target-template.pptx"
    starting = Path(args.starting_deck).expanduser() if args.starting_deck else inp / "starting-deck.pptx"
    if not template.exists():
        value = first_value([case, material], ["target_template", "target-template", "template_path", "template"])
        found = resolve_path(value, [inp, inp / "artifacts"])
        if found:
            template = found
    if not starting.exists():
        value = first_value([case, material], ["starting_deck", "starting-deck", "source_deck", "deck_path"])
        found = resolve_path(value, [inp, inp / "artifacts"])
        if found:
            starting = found
    return template, starting if starting.exists() else None


def load_inputs(args: argparse.Namespace) -> dict:
    inp = Path(args.input).expanduser().resolve()
    case_path = Path(args.case).expanduser() if args.case else inp / "case.json"
    if not case_path.exists():
        raise PipelineError("CASE_NOT_FOUND", f"Required case file is missing: {case_path.name}")
    case = read_json(case_path)
    if not isinstance(case, dict) or "case_id" not in case:
        raise PipelineError("CASE_ID_REQUIRED", "case.json must be an object containing case_id")
    material_path = inp / "material.json"
    material = read_json(material_path) if material_path.exists() else {}
    workorder_path = inp / "artifacts" / "slide-workorder.json"
    if not workorder_path.exists():
        candidate = first_value([case], ["slide_workorder", "workorder_path"])
        resolved = resolve_path(candidate, [inp])
        workorder_path = resolved if resolved and resolved.exists() else workorder_path
    workorder = read_json(workorder_path) if workorder_path.exists() else {}
    template, starting = input_files(inp, case, material, args)
    if not template.exists():
        raise PipelineError("TEMPLATE_NOT_FOUND", "target-template.pptx is required", template.name)
    mode = str(first_value([workorder, case], ["mode", "task_mode", "operation"], "adapt" if starting else "create")).lower()
    if mode in {"edit", "adapt", "migrate", "migration", "reformat", "template_adaptation"} and not starting:
        raise PipelineError("STARTING_DECK_REQUIRED", f"Mode {mode!r} requires starting-deck.pptx")
    constraints = extract_constraints(case, workorder)
    return OrderedDict(
        input=inp, case=case, material=material, workorder=workorder,
        case_path=case_path, material_path=material_path, workorder_path=workorder_path,
        template=template, starting=starting, mode=mode, constraints=constraints,
    )


def extract_constraints(case: dict, workorder: Any) -> dict:
    raw_count = first_value([workorder, case], ["slide_count", "slides_count", "page_count", "max_slides", "slide_limit"])
    declared_count = first_value([workorder, case], ["slide_count", "slides_count", "page_count"])
    exact = first_value([workorder, case], ["exact_slides", "exact_slide_count"])
    minimum = first_value([workorder, case], ["min_slides", "minimum_slides"])
    maximum = first_value([workorder, case], ["max_slides", "slide_limit"])

    def as_int(v: Any) -> int | None:
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            return int(v)
        if isinstance(v, str) and re.fullmatch(r"\s*\d+\s*", v):
            return int(v)
        return None

    if isinstance(raw_count, dict):
        exact = exact if exact is not None else raw_count.get("exact")
        minimum = minimum if minimum is not None else raw_count.get("min")
        maximum = maximum if maximum is not None else raw_count.get("max")
    elif as_int(raw_count) is not None:
        exact = raw_count if exact is None and maximum is None else exact
        maximum = raw_count if maximum is None else maximum
    if as_int(declared_count) is not None and exact is None:
        exact = declared_count
    exact_i, min_i, max_i = as_int(exact), as_int(minimum), as_int(maximum)
    if exact_i is not None:
        min_i = max_i = exact_i
    preservation = first_value([workorder, case], ["source_preservation", "retain_source", "full_source", "preserve_all"], "full")
    return OrderedDict(
        min_slides=min_i, max_slides=max_i, exact_slides=exact_i,
        audience=first_value([workorder, case], ["audience", "target_audience"], "unspecified"),
        duration_minutes=first_value([workorder, case], ["duration_minutes", "duration", "time_minutes"]),
        language=first_value([workorder, case], ["language", "lang"], "zh"),
        source_preservation=preservation,
        preserve_all=str(preservation).lower() not in {"false", "0", "selective", "allow_drop", "summary"},
    )


def split_long_text(text: str, max_chars: int = 520, max_paragraphs: int = 7) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n+", text or "") if p.strip()]
    if len(text) <= max_chars and len(paragraphs) <= max_paragraphs:
        return [text]
    units: list[str] = []
    for p in paragraphs:
        if len(p) <= max_chars:
            units.append(p)
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s*", p) if s.strip()]
        current = ""
        for sentence in sentences:
            while len(sentence) > max_chars:
                if current:
                    units.append(current)
                    current = ""
                units.append(sentence[:max_chars])
                sentence = sentence[max_chars:]
            if current and len(current) + len(sentence) + 1 > max_chars:
                units.append(current)
                current = sentence
            else:
                current = (current + " " + sentence).strip()
        if current:
            units.append(current)
    chunks, buf, count = [], [], 0
    for unit in units:
        if buf and (count + len(unit) > max_chars or len(buf) >= max_paragraphs):
            chunks.append("\n".join(buf))
            buf, count = [], 0
        buf.append(unit)
        count += len(unit) + 1
    if buf:
        chunks.append("\n".join(buf))
    return chunks or [text]


def shape_text(shape: Any) -> str:
    try:
        if shape.has_text_frame:
            return shape.text_frame.text.strip()
    except Exception:
        pass
    return "\n".join(t.strip() for t in shape.element.xpath(".//a:t/text()") if t.strip())


def ph_type(shape: Any) -> int | None:
    try:
        return int(shape.placeholder_format.type) if shape.is_placeholder else None
    except Exception:
        return None


def is_title(shape: Any) -> bool:
    typ = ph_type(shape)
    return typ in PH_TITLE


def is_footer(shape: Any, slide_h: int) -> bool:
    if ph_type(shape) in PH_FOOTER:
        return True
    return False


def source_slide_title(slide: Any, index: int) -> tuple[Any | None, str]:
    try:
        title = slide.shapes.title
        if title is not None and shape_text(title):
            return title, shape_text(title)
    except Exception:
        pass
    candidates = [s for s in slide.shapes if getattr(s, "has_text_frame", False) and shape_text(s) and not is_footer(s, 0)]
    candidates.sort(key=lambda s: (getattr(s, "top", 0), getattr(s, "left", 0)))
    if candidates:
        return candidates[0], shape_text(candidates[0])
    return None, f"Slide {index}"


def layout_inventory(prs: Any) -> list[dict]:
    rows = []
    for mi, master in enumerate(prs.slide_masters):
        for li, layout in enumerate(master.slide_layouts):
            placeholders = []
            for shape in layout.placeholders:
                placeholders.append({"idx": shape.placeholder_format.idx, "type": int(shape.placeholder_format.type),
                                     "name": shape.name, "has_text": bool(getattr(shape, "has_text_frame", False))})
            rows.append({"master_index": mi, "layout_index": li, "layout": layout, "name": layout.name,
                         "placeholders": placeholders})
    return rows


def choose_layout(inventory: list[dict], spec: dict, first: bool) -> tuple[dict, list[dict]]:
    warnings = []
    requested = spec.get("layout_name")
    if requested:
        matches = [x for x in inventory if x["name"].casefold() == str(requested).casefold()]
        if matches:
            chosen = matches[0]
            ts = {int(p["type"]) for p in chosen["placeholders"]}
            if not ts & PH_TITLE:
                warnings.append(issue("TITLE_PLACEHOLDER_MISSING", "Requested layout has no title placeholder; editable textbox fallback", "warning"))
            body_slots = [p for p in chosen["placeholders"] if int(p["type"]) not in PH_TITLE | PH_FOOTER]
            if not first and spec.get("has_body") and not body_slots:
                warnings.append(issue("BODY_PLACEHOLDER_MISSING", "Requested layout has no body placeholder; editable textbox fallback", "warning"))
            return chosen, warnings
        warnings.append(issue("LAYOUT_NOT_FOUND", f"Requested layout {requested!r}; deterministic fallback used", "warning"))
    if not inventory:
        raise PipelineError("TEMPLATE_HAS_NO_LAYOUT", "Target template has no slide layouts")

    def types(row: dict) -> set[int]:
        return {int(p["type"]) for p in row["placeholders"]}

    candidates = []
    for row in inventory:
        ts = types(row)
        has_title = bool(ts & PH_TITLE)
        bodies = [p for p in row["placeholders"] if int(p["type"]) not in PH_TITLE | PH_FOOTER]
        score = 0
        if first:
            score += 8 if 1 in ts or 3 in ts else 0
            score += 3 if any("title" in row["name"].lower() for p in [0]) else 0
        else:
            score += 8 if has_title else -10
            score += 4 if bodies else -6
            desired_bodies = min(2, max(1, spec.get("visual_count", 0)))
            score -= 3 * abs(len(bodies) - desired_bodies)
            score -= 8 if 3 in ts or 4 in ts else 0  # centered cover/subtitle layouts are not body pages
            score += 4 if "content" in row["name"].lower() else 0
            if "blank" in row["name"].lower():
                score -= 8
        candidates.append((score, -row["master_index"], -row["layout_index"], row))
    chosen = max(candidates, key=lambda x: x[:3])[3]
    if not types(chosen) & PH_TITLE:
        warnings.append(issue("TITLE_PLACEHOLDER_MISSING", "Selected layout has no title placeholder; editable textbox fallback", "warning"))
    if not first and spec.get("has_body") and not [p for p in chosen["placeholders"] if int(p["type"]) not in PH_TITLE | PH_FOOTER]:
        warnings.append(issue("BODY_PLACEHOLDER_MISSING", "Selected layout has no body placeholder; editable textbox fallback", "warning"))
    return chosen, warnings


def workorder_slide_rows(workorder: Any) -> list[dict]:
    if not isinstance(workorder, dict):
        return []
    for key in ("slides", "pages", "slide_plan"):
        value = workorder.get(key)
        if isinstance(value, list) and all(isinstance(x, dict) for x in value):
            return value
    return []


def layout_override_map(workorder: Any) -> dict[int, str]:
    result: dict[int, str] = {}
    if not isinstance(workorder, dict):
        return result
    raw = workorder.get("layout_overrides") or workorder.get("layout_map") or {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if str(k).isdigit() and isinstance(v, str):
                result[int(k)] = v
    for i, row in enumerate(workorder_slide_rows(workorder), 1):
        value = row.get("layout") or row.get("layout_name")
        source_index = row.get("source_slide") or row.get("source_index") or i
        if isinstance(value, str) and isinstance(source_index, int):
            result[source_index] = value
    return result


def build_adapt_plan(ctx: dict) -> tuple[list[dict], list[dict], list[dict]]:
    from pptx import Presentation
    prs = Presentation(str(ctx["starting"]))
    overrides = layout_override_map(ctx["workorder"])
    rows = workorder_slide_rows(ctx["workorder"])
    specs, objects, exceptions = [], [], []
    for si, slide in enumerate(prs.slides, 1):
        title_shape, title = source_slide_title(slide, si)
        candidates = [s for s in slide.shapes if getattr(s, "has_text_frame", False) and shape_text(s)
                      and not is_footer(s, prs.slide_height)
                      and (title_shape is None or s.shape_id != title_shape.shape_id)]
        primary = max(candidates, key=lambda s: (len(shape_text(s)), int(getattr(s, "is_placeholder", False))), default=None)
        primary_text = shape_text(primary) if primary is not None else ""
        chunks = split_long_text(primary_text) if primary_text else [""]
        visuals = [s for s in slide.shapes if s.shape_id not in {getattr(title_shape, "shape_id", -1), getattr(primary, "shape_id", -1)}
                   and not is_footer(s, prs.slide_height) and (s.shape_type in {13, 3, 6, 19} or s.element.xpath(".//c:chart | .//a:tbl | self::p:pic"))]
        source_notes = ""
        try:
            source_notes = slide.notes_slide.notes_text_frame.text.strip() if slide.has_notes_slide else ""
        except Exception:
            pass
        work_row = next((r for r in rows if r.get("source_slide") == si or r.get("source_index") == si), {})
        refs = list(dict.fromkeys(re.findall(r"(?i)(?:Figure|Fig\.|Table|图|表)[ \t]*[A-Za-z]?\d+(?:[-–][A-Za-z]?\d+)?", "\n".join(shape_text(s) for s in slide.shapes))))
        for ci, chunk in enumerate(chunks):
            continuation = ci > 0
            spec = OrderedDict(
                plan_index=len(specs) + 1, source_slide=si, continuation=continuation,
                chunk_index=ci, chunk_count=len(chunks),
                title=title + (("（续）" if ctx["constraints"]["language"] != "en" else " (cont.)") if continuation else ""),
                layout_name=overrides.get(si), primary_shape_id=getattr(primary, "shape_id", None),
                text_override=chunk if len(chunks) > 1 else None, include_nonprimary=not continuation,
                has_body=bool(chunk or primary_text), visual_count=len(visuals) if not continuation else 0,
                notes=(work_row.get("notes") or source_notes or "Explain this page against its mapped source; do not add unverified claims."),
                evidence=work_row.get("evidence") or ([f"starting-deck slide {si}"] + refs),
            )
            specs.append(spec)
    return specs, objects, exceptions


def material_text(material: Any, inp: Path) -> str:
    if isinstance(material, dict):
        for key in ("content", "text", "body", "source_text"):
            if isinstance(material.get(key), str):
                return material[key]
        for key in ("content_path", "source_content", "text_path"):
            p = resolve_path(material.get(key), [inp])
            if p and p.exists() and p.suffix.lower() in {".md", ".txt"}:
                return p.read_text(encoding="utf-8-sig")
    if isinstance(material, str):
        return material
    return ""


def build_create_plan(ctx: dict) -> list[dict]:
    rows = workorder_slide_rows(ctx["workorder"])
    if not rows and isinstance(ctx["material"], dict) and isinstance(ctx["material"].get("slides"), list):
        rows = ctx["material"]["slides"]
    if not rows:
        text = material_text(ctx["material"], ctx["input"])
        sections = re.split(r"(?m)^(?=#{1,3}\s+)", text) if text else []
        for i, section in enumerate([s for s in sections if s.strip()]):
            lines = section.strip().splitlines()
            heading = re.sub(r"^#{1,3}\s*", "", lines[0]).strip() if lines else f"Section {i+1}"
            body = "\n".join(lines[1:]).strip()
            rows.append({"title": heading, "content": body, "evidence": [f"source-content section {i+1}"]})
    specs = []
    for i, row in enumerate(rows, 1):
        content = row.get("content") or row.get("body") or "\n".join(row.get("bullets") or [])
        specs.append(OrderedDict(
            plan_index=i, source_slide=None, continuation=False, title=row.get("title") or f"Slide {i}",
            layout_name=row.get("layout") or row.get("layout_name"), primary_shape_id=None,
            text_override=None, include_nonprimary=True, has_body=bool(content), visual_count=len(row.get("images") or []),
            create=OrderedDict(content=content, bullets=row.get("bullets") or [], images=row.get("images") or [],
                               table=row.get("table"), caption=row.get("caption") or ""),
            notes=row.get("notes") or "Present only claims supported by the mapped material.",
            evidence=row.get("evidence") or ["material.json / slide-workorder.json"],
        ))
    return specs


def apply_page_limit(specs: list[dict], ctx: dict) -> tuple[list[dict], list[dict]]:
    constraints = ctx["constraints"]
    maximum, minimum = constraints["max_slides"], constraints["min_slides"]
    exceptions = []
    original = len(specs)
    if maximum is not None and maximum < 1:
        raise PipelineError("INVALID_SLIDE_LIMIT", "Slide limit must be positive")
    if maximum is not None and len(specs) > maximum:
        if maximum == 1:
            kept = specs[:1]
        else:
            middle = specs[1:-1][:maximum - 2]
            kept = [specs[0]] + middle + [specs[-1]]
        dropped = len(specs) - len(kept)
        severity = "error" if constraints["preserve_all"] else "warning"
        exceptions.append(issue("SLIDE_LIMIT_CONTENT_DROP", f"{dropped} planned pages omitted to satisfy limit {maximum}", severity,
                                original_pages=original, kept_pages=len(kept),
                                suggestion="Raise the limit or explicitly approve source selection; no text was silently compressed."))
        specs = kept
    if minimum is not None and len(specs) < minimum:
        exceptions.append(issue("SLIDE_COUNT_TOO_SMALL", f"Only {len(specs)} source-backed pages exist; minimum is {minimum}", "error",
                                suggestion="Provide more source content; blank padding is not allowed"))
    for i, spec in enumerate(specs, 1):
        spec["plan_index"] = i
    return specs, exceptions


def make_plan(ctx: dict) -> dict:
    if ctx["mode"] in {"edit", "adapt", "migrate", "migration", "reformat", "template_adaptation"}:
        specs, _, exceptions = build_adapt_plan(ctx)
    else:
        specs, exceptions = build_create_plan(ctx), []
    limited, limit_issues = apply_page_limit(specs, ctx)
    exceptions.extend(limit_issues)
    return OrderedDict(
        schema=SCHEMA + "/plan", case_id=ctx["case"]["case_id"], mode=ctx["mode"],
        constraints=ctx["constraints"], template=ctx["template"].name,
        starting_deck=ctx["starting"].name if ctx["starting"] else None,
        slides=limited, exceptions=exceptions,
        policy=OrderedDict(images="uniform-fit/no-new-crop", fonts="theme-inheritance", text="split-before-shrink; body minimum 14pt",
                           output="refuse-nonempty-output", render="real-export-only"),
    )


def validate_edited_plan(ctx: dict, plan: dict) -> None:
    """Permit presentation metadata edits, never silent migration text deletion."""
    if plan.get("case_id") != ctx["case"]["case_id"]:
        raise PipelineError("PLAN_CASE_MISMATCH", "Edited plan case_id does not match actual case.json")
    if ctx["mode"] not in {"edit", "adapt", "migrate", "migration", "reformat", "template_adaptation"}:
        return
    baseline = make_plan(ctx)
    immutable = ("source_slide", "continuation", "chunk_index", "chunk_count", "title", "primary_shape_id",
                 "text_override", "include_nonprimary", "has_body", "visual_count")
    actual_rows = [{k: row.get(k) for k in immutable} for row in plan.get("slides", [])]
    baseline_rows = [{k: row.get(k) for k in immutable} for row in baseline["slides"]]
    if actual_rows != baseline_rows or plan.get("constraints") != baseline["constraints"]:
        raise PipelineError("PLAN_SOURCE_INTEGRITY", "Migration text, page selection, source mapping, and constraints are immutable; edit only notes/evidence/layout_name")


def remove_template_slides(prs: Any) -> None:
    for slide_id in list(prs.slides._sldIdLst):
        r_id = slide_id.rId
        prs.slides._sldIdLst.remove(slide_id)
        prs.part.drop_rel(r_id)


def _set_text_property_typefaces(el: Any, role: str, size: float | None) -> None:
    from pptx.oxml.ns import qn
    prefix = "mj" if role == "title" else "mn"
    if size is not None:
        el.set("sz", str(int(round(size * 100))))
    for tag, suffix in (("a:latin", "lt"), ("a:ea", "ea"), ("a:cs", "cs")):
        child = el.find(qn(tag))
        if child is None:
            child = etree.SubElement(el, qn(tag))
        child.set("typeface", f"+{prefix}-{suffix}")
    # Explicit source font colors would defeat template theme inheritance.
    for color_tag in ("a:solidFill", "a:gradFill", "a:pattFill"):
        for child in list(el.findall(qn(color_tag))):
            el.remove(child)


def set_theme_typefaces(shape: Any, role: str = "body", size: float | None = None) -> None:
    """Materialize run/paragraph properties before applying declared typography.

    python-pptx commonly creates ``a:r`` without ``a:rPr``.  Merely updating
    existing properties therefore leaves the requested size/typeface unwritten.
    Every run/field receives rPr, every paragraph receives defRPr, and empty
    paragraphs receive endParaRPr so all generated text has explicit properties.
    """
    from pptx.oxml.ns import qn
    paragraphs = shape.element.xpath(".//a:p")
    for p in paragraphs:
        ppr = p.find(qn("a:pPr"))
        if ppr is None:
            ppr = etree.Element(qn("a:pPr"))
            p.insert(0, ppr)
        def_rpr = ppr.find(qn("a:defRPr"))
        if def_rpr is None:
            def_rpr = etree.Element(qn("a:defRPr"))
            ext_lst = ppr.find(qn("a:extLst"))
            ppr.insert(ppr.index(ext_lst) if ext_lst is not None else len(ppr), def_rpr)
        runs = list(p.findall(qn("a:r"))) + list(p.findall(qn("a:fld")))
        for run in runs:
            rpr = run.find(qn("a:rPr"))
            if rpr is None:
                rpr = etree.Element(qn("a:rPr"))
                run.insert(0, rpr)
        if not runs and p.find(qn("a:endParaRPr")) is None:
            etree.SubElement(p, qn("a:endParaRPr"))
    for el in shape.element.xpath(".//a:rPr | .//a:defRPr | .//a:endParaRPr"):
        _set_text_property_typefaces(el, role, size)


def copy_txbody(source: Any, target: Any, override: str | None, role: str, size: float) -> None:
    from pptx.oxml.ns import qn
    target_tx = target.element.find(qn("p:txBody"))
    source_tx = source.element.find(qn("p:txBody")) if source is not None else None
    if target_tx is None:
        raise PipelineError("TARGET_TEXT_BODY_MISSING", "Target placeholder is not text-capable")
    for p in list(target_tx.findall(qn("a:p"))):
        target_tx.remove(p)
    if override is None and source_tx is not None:
        paragraphs = [copy.deepcopy(p) for p in source_tx.findall(qn("a:p"))]
    else:
        paragraphs = []
        lines = (override or "").split("\n")
        for line in lines or [""]:
            p = etree.Element(qn("a:p"))
            r = etree.SubElement(p, qn("a:r"))
            rpr = etree.SubElement(r, qn("a:rPr"))
            rpr.set("lang", "zh-CN")
            t = etree.SubElement(r, qn("a:t"))
            t.text = line
            paragraphs.append(p)
        if not paragraphs:
            paragraphs.append(etree.Element(qn("a:p")))
    for p in paragraphs:
        target_tx.append(p)
    set_theme_typefaces(target, role, size)


def title_size(text: str) -> float:
    return 28 if len(text) <= 50 else 26 if len(text) <= 80 else 24 if len(text) <= 110 else 22


def add_textbox(slide: Any, left: int, top: int, width: int, height: int, text: str, role: str, size: float, name: str) -> Any:
    shape = slide.shapes.add_textbox(left, top, width, height)
    shape.name = name
    shape.text_frame.word_wrap = True
    shape.text_frame.text = text
    set_theme_typefaces(shape, role, size)
    return shape


def target_body_placeholders(slide: Any) -> list[Any]:
    result = []
    for shape in slide.placeholders:
        typ = ph_type(shape)
        if typ not in PH_TITLE | PH_FOOTER and getattr(shape, "has_text_frame", False):
            result.append(shape)
    return result


def content_rect(slide: Any, prs: Any, title: Any | None, body: Any | None) -> tuple[int, int, int, int]:
    w, h = prs.slide_width, prs.slide_height
    margin = int(w * 0.055)
    footer_h = int(0.43 * EMU)
    if body is not None:
        left, top, width = body.left, body.top, body.width
        bottom = min(body.top + body.height, h - footer_h)
        return left, top, width, max(int(0.6 * EMU), bottom - top)
    top = int(title.top + title.height + 0.16 * EMU) if title is not None else int(h * 0.16)
    return margin, top, w - 2 * margin, max(int(0.8 * EMU), h - footer_h - top)


def full_content_rect(prs: Any, title: Any | None) -> tuple[int, int, int, int]:
    """Full template slide canvas for mixed text/visual pages."""
    w, h = prs.slide_width, prs.slide_height
    left = int(w * .055)
    top = int(title.top + title.height + .16 * EMU) if title is not None else int(h * .15)
    bottom = h - int(.43 * EMU)
    return left, top, w - 2 * left, max(int(.8 * EMU), bottom - top)


def place_shape(shape: Any, rect: tuple[int, int, int, int], source_shape: Any | None = None) -> None:
    """Materialize the complete xfrm; partial setters zero inherited width/height."""
    left, top, width, height = rect
    shape.left, shape.top, shape.width, shape.height = left, top, width, height
    if source_shape is not None and getattr(shape, "has_table", False):
        sx = width / source_shape.width if source_shape.width else 1
        sy = height / source_shape.height if source_shape.height else 1
        for col in shape.element.xpath(".//a:tbl/a:tblGrid/a:gridCol"):
            col.set("w", str(max(1, int(int(col.get("w", 1)) * sx))))
        for row in shape.element.xpath(".//a:tbl/a:tr"):
            row.set("h", str(max(1, int(int(row.get("h", 1)) * sy))))


class PartCopier:
    """Clone internal OPC parts, including chart/workbook/media relationship graphs."""
    def __init__(self, package: Any):
        self.package = package
        self.memo: dict[str, Any] = {}
        self.allocated: set[str] = set()

    def partname(self, source: Any) -> Any:
        from pptx.opc.packuri import PackURI
        original = str(source.partname)
        folder, filename = posixpath.split(original)
        match = re.match(r"^(.*?)(\d+)(\.[^.]+)$", filename)
        if match:
            prefix, suffix = match.group(1), match.group(3)
        else:
            p = PurePosixPath(filename)
            prefix, suffix = p.stem + "-", p.suffix
        existing = {str(p.partname) for p in self.package.iter_parts()}
        n = 1
        while True:
            candidate = f"{folder}/{prefix}{n}{suffix}"
            if candidate not in existing and candidate not in self.allocated:
                self.allocated.add(candidate)
                return PackURI(candidate)
            n += 1

    def clone(self, source: Any) -> Any:
        from pptx.opc.package import Part
        key = str(source.partname)
        if key in self.memo:
            return self.memo[key]
        blob = source.blob  # may raise for a missing/corrupt media part
        target = Part(self.partname(source), source.content_type, self.package, blob)
        # Memoize before descending so cyclic relationship graphs cannot recurse forever.
        self.memo[key] = target
        rel_id_map: dict[str, str] = {}
        for rel in source.rels.values():
            if rel.is_external:
                new_rid = target.relate_to(rel.target_ref, rel.reltype, True)
            else:
                new_rid = target.relate_to(self.clone(rel.target_part), rel.reltype)
            rel_id_map[rel.rId] = new_rid
        # Relationship IDs are local to each OPC part.  Cloned chart/diagram XML
        # must use the IDs returned above, not the source part's r:id/r:embed.
        if rel_id_map and blob.lstrip().startswith(b"<"):
            try:
                root = etree.fromstring(blob)
                changed = False
                for el in root.iter():
                    for attr_name, old_rid in list(el.attrib.items()):
                        qname = etree.QName(attr_name)
                        if qname.namespace == NS["r"] and old_rid in rel_id_map:
                            el.set(attr_name, rel_id_map[old_rid])
                            changed = True
                if changed:
                    target._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            except etree.XMLSyntaxError:
                # Non-XML payloads can legitimately begin with '<'; leave them intact.
                pass
        return target


def copy_shape(source_slide: Any, target_slide: Any, source_shape: Any, copier: PartCopier) -> Any:
    element = copy.deepcopy(source_shape.element)
    for el in element.iter():
        for attr in R_ATTRS:
            old_rid = el.get(attr)
            if not old_rid:
                continue
            try:
                rel = source_slide.part.rels[old_rid]
            except KeyError as exc:
                raise PipelineError("BROKEN_SHAPE_RELATIONSHIP", f"Missing relationship {old_rid} on {source_shape.name}") from exc
            if rel.is_external:
                new_rid = target_slide.part.relate_to(rel.target_ref, rel.reltype, True)
            else:
                new_rid = target_slide.part.relate_to(copier.clone(rel.target_part), rel.reltype)
            el.set(attr, new_rid)
    target_slide.shapes._spTree.insert_element_before(element, "p:extLst")
    shape = next(s for s in target_slide.shapes if s.element is element)
    # Source shape ids can collide with target placeholder ids.
    shape.element.xpath(".//p:cNvPr")[0].set("id", str(target_slide.shapes._next_shape_id))
    return shape


def strip_placeholder(shape: Any) -> None:
    from pptx.oxml.ns import qn
    for ph in shape.element.xpath("./p:nvSpPr/p:nvPr/p:ph | ./p:nvPicPr/p:nvPr/p:ph | ./p:nvGraphicFramePr/p:nvPr/p:ph"):
        ph.getparent().remove(ph)


def fit_rect(source: tuple[int, int, int, int], cell: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    sl, st, sw, sh = source
    cl, ct, cw, ch = cell
    if sw <= 0 or sh <= 0:
        return cl, ct, max(1, cw), max(1, ch)
    scale = min(cw / sw, ch / sh)
    width, height = max(1, int(sw * scale)), max(1, int(sh * scale))
    return cl + (cw - width) // 2, ct + (ch - height) // 2, width, height


def visual_cells(rect: tuple[int, int, int, int], shapes: list[Any]) -> list[tuple[int, int, int, int]]:
    left, top, width, height = rect
    n = max(1, len(shapes))
    if n == 1:
        return [rect]
    columns = 2 if n <= 4 else 3
    rows = (n + columns - 1) // columns
    gap = int(0.14 * EMU)
    cell_w = (width - gap * (columns - 1)) // columns
    cell_h = (height - gap * (rows - 1)) // rows
    cells = []
    for i, shape in enumerate(shapes):
        row, col = divmod(i, columns)
        span = columns if i == 0 and shape.width > shape.height * 2 and n > 1 else 1
        if span > 1:
            # A wide first figure receives its own full-width row; remaining
            # figures flow through a deterministic compact grid below it.
            wide_h = min(int(height * 0.58), cell_h)
            cells.append((left, top, width, wide_h))
            remaining = n - 1
            rem_rows = (remaining + columns - 1) // columns
            rem_top = top + wide_h + gap
            rem_h = (height - wide_h - gap - gap * (rem_rows - 1)) // max(1, rem_rows)
            for j in range(1, n):
                rr, cc = divmod(j - 1, columns)
                cells.append((left + cc * (cell_w + gap), rem_top + rr * (rem_h + gap), cell_w, rem_h))
            return cells
        cells.append((left + col * (cell_w + gap), top + row * (cell_h + gap), cell_w, cell_h))
    return cells


def add_footer(slide: Any, prs: Any, spec: dict, number: int, total: int) -> None:
    from pptx.oxml.ns import qn
    h, w = prs.slide_height, prs.slide_width
    top = h - int(0.34 * EMU)
    evidence = "; ".join(str(x) for x in (spec.get("evidence") or [])[:3])
    if len(evidence) > 100:
        evidence = evidence[:97].rstrip(" ,;:") + "…"  # full anchors remain in notes/evidence-map
    footer = add_textbox(slide, int(w * 0.055), top, int(w * 0.78), int(0.22 * EMU),
                         "Source: " + (evidence or "mapped source material"), "footer", 9, "BUCT Footer")
    page = add_textbox(slide, int(w * 0.86), top, int(w * 0.085), int(0.22 * EMU), "", "footer", 9, "BUCT Page Number")
    p = page.text_frame.paragraphs[0]
    p.alignment = 3
    run = p.runs[0] if p.runs else p.add_run()
    run.text = str(number)
    r = run._r
    r.tag = qn("a:fld")
    r.set("type", "slidenum")
    r.set("id", "{00000000-0000-0000-0000-%012d}" % number)
    # add_textbox ran before this native field was created; materialize its rPr too.
    set_theme_typefaces(page, "footer", 9)
    # Footer text is intentionally editable; the page number is a native field.
    footer.text_frame.margin_bottom = 0


def add_notes(slide: Any, spec: dict, ctx: dict) -> None:
    lines = [str(spec.get("notes") or "").strip()]
    lines.append("Source mapping: " + ("starting-deck slide " + str(spec["source_slide"]) if spec.get("source_slide") else "material/workorder"))
    if spec.get("evidence"):
        lines.append("Evidence: " + "; ".join(str(x) for x in spec["evidence"]))
    lines.append(f"Audience: {ctx['constraints']['audience']}; duration (minutes): {ctx['constraints']['duration_minutes']}")
    slide.notes_slide.notes_text_frame.text = "\n".join(x for x in lines if x)


def object_kind(shape: Any) -> str:
    el = shape.element
    if el.xpath(".//c:chart"):
        return "chart"
    if el.xpath(".//a:tbl"):
        return "table"
    if el.tag.endswith("}pic"):
        return "picture"
    if el.tag.endswith("}grpSp"):
        return "group"
    if getattr(shape, "has_text_frame", False):
        return "text"
    return "native-shape"


def normalized_table_cells(table: list[list[Any]]) -> list[list[str]]:
    columns = max((len(row) for row in table), default=0)
    return [[str(table[r][c]) if c < len(table[r]) else "" for c in range(columns)]
            for r in range(len(table))]


def table_cells_text(cells: list[list[str]]) -> str:
    return "\n".join("\t".join(row) for row in cells)


def table_cells_sha256(cells: list[list[str]]) -> str:
    # JSON preserves cell boundaries, including empty cells and embedded newlines.
    canonical = json.dumps(cells, ensure_ascii=False, separators=(",", ":"))
    return text_hash(canonical)


def object_row(source_shape: Any, output_shape: Any, spec: dict, expected_text: str | None = None) -> dict:
    crop = {}
    if source_shape is not None and source_shape.element.tag.endswith("}pic"):
        for key in ("l", "t", "r", "b"):
            values = source_shape.element.xpath("./p:blipFill/a:srcRect/@" + key)
            crop[key] = int(values[0]) if values else 0
    return OrderedDict(
        source_slide=spec.get("source_slide"), source_shape_id=getattr(source_shape, "shape_id", None),
        source_shape_name=getattr(source_shape, "name", "created"), output_slide=spec["plan_index"],
        output_shape_id=output_shape.shape_id, output_shape_name=output_shape.name, kind=object_kind(output_shape),
        text_sha256=text_hash(shape_text(output_shape)), expected_text=expected_text,
        source_geometry=[int(source_shape.left), int(source_shape.top), int(source_shape.width), int(source_shape.height)] if source_shape is not None else None,
        output_geometry=[int(output_shape.left), int(output_shape.top), int(output_shape.width), int(output_shape.height)],
        aspect_ratio_preserved=(abs((source_shape.width / source_shape.height) - (output_shape.width / output_shape.height)) < 0.001
                                if source_shape is not None and source_shape.height and output_shape.height and object_kind(output_shape) in {"picture", "chart", "group"} else None),
        source_crop=crop, new_crop="none; uniform fit",
    )


def normalize_pptx_zip(path: Path) -> None:
    """Remove ZIP wall-clock metadata so identical inputs yield identical bytes."""
    with zipfile.ZipFile(path) as zf:
        rows = [(info, zf.read(info.filename)) for info in zf.infolist()]
    tmp = path.with_name(path.name + ".normalizing")
    with zipfile.ZipFile(tmp, "w") as out:
        for old, blob in sorted(rows, key=lambda row: row[0].filename):
            info = zipfile.ZipInfo(old.filename, (1980, 1, 1, 0, 0, 0))
            info.compress_type = old.compress_type
            info.external_attr = old.external_attr
            info.internal_attr = old.internal_attr
            info.create_system = 0
            out.writestr(info, blob)
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            break
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))  # Windows indexer/AV can briefly hold a new PPTX


def build_deck(ctx: dict, plan: dict, deck_path: Path) -> tuple[dict, list[dict]]:
    from pptx import Presentation
    from pptx.util import Pt
    prs = Presentation(str(ctx["template"]))
    inventory = layout_inventory(prs)
    if not inventory:
        raise PipelineError("TEMPLATE_HAS_NO_LAYOUT", "Target template contains no usable slideLayout")
    remove_template_slides(prs)
    source_prs = Presentation(str(ctx["starting"])) if ctx["starting"] else None
    copier = PartCopier(prs.part.package)
    object_rows: list[dict] = []
    exceptions = list(plan.get("exceptions") or [])
    # python-pptx may silently drop a relationship whose target is absent.
    # Scan the source package independently so a chart without its workbook can
    # never sail through as an apparently successful native chart.
    if ctx["starting"]:
        with zipfile.ZipFile(ctx["starting"]) as source_zip:
            source_names = set(source_zip.namelist())
            for rels_part in sorted(n for n in source_names if n.endswith(".rels")):
                base = part_from_rels_name(rels_part)
                for rel in rel_targets(source_zip, base):
                    if rel["external"] or rel["target"] in source_names:
                        continue
                    code = "CHART_SOURCE_INVALID" if rel["type"] in {"externalData", "package", "oleObject"} else "INVALID_FIGURE_SOURCE" if rel["type"] == "image" else "SOURCE_RESOURCE_BROKEN"
                    exceptions.append(issue(code, f"Source relationship target missing: {base} -> {rel['target']}", "error",
                                            source_part=base, target=rel["target"], relationship=rel["type"]))
    total = len(plan["slides"])
    for spec in plan["slides"]:
        first = spec["plan_index"] == 1 and not spec.get("source_slide")
        if source_prs is not None:
            first = spec["source_slide"] == 1 and not spec.get("continuation")
        layout_row, warnings = choose_layout(inventory, spec, first)
        for w in warnings:
            w["slide"] = spec["plan_index"]
        exceptions.extend(warnings)
        slide = prs.slides.add_slide(layout_row["layout"])
        source_slide = source_prs.slides[spec["source_slide"] - 1] if source_prs is not None else None
        source_title = None
        if source_slide is not None:
            source_title, _ = source_slide_title(source_slide, spec["source_slide"])
        title = slide.shapes.title
        current_title_size = title_size(spec["title"])
        if title is None:
            title = add_textbox(slide, int(prs.slide_width * .055), int(prs.slide_height * .055), int(prs.slide_width * .89), int(prs.slide_height * .12),
                                spec["title"], "title", current_title_size, "BUCT Title Fallback")
        elif source_title is not None and spec.get("text_override") is None and not spec.get("continuation"):
            copy_txbody(source_title, title, None, "title", current_title_size)
            if spec["title"] != shape_text(source_title):
                title.text_frame.text = spec["title"]
                set_theme_typefaces(title, "title", current_title_size)
        else:
            title.text_frame.text = spec["title"]
            set_theme_typefaces(title, "title", current_title_size)
        title.text_frame.word_wrap = True
        object_rows.append(object_row(source_title, title, spec, spec["title"]))
        bodies = target_body_placeholders(slide)
        body = bodies[0] if bodies else None
        source_primary = None
        if source_slide is not None and spec.get("primary_shape_id") is not None:
            source_primary = next((s for s in source_slide.shapes if s.shape_id == spec["primary_shape_id"]), None)
        if source_primary is None and spec.get("create"):
            rect = content_rect(slide, prs, title, body)
            if body is None:
                body = add_textbox(slide, *rect, "", "body", 18, "BUCT Body Fallback")
            text = spec["create"].get("content") or ""
            copy_txbody(None, body, text, "body", 18)
            object_rows.append(object_row(None, body, spec, text))
        elif source_primary is not None:
            rect = content_rect(slide, prs, title, body)
            if body is None:
                body = add_textbox(slide, *rect, "", "body", 18, "BUCT Body Fallback")
            copy_txbody(source_primary, body, spec.get("text_override"), "body", 18)
            object_rows.append(object_row(source_primary, body, spec, spec.get("text_override") if spec.get("text_override") is not None else shape_text(source_primary)))
        else:
            rect = content_rect(slide, prs, title, body)
        rect = content_rect(slide, prs, title, body)
        copied_shapes = []
        if source_slide is not None and spec.get("include_nonprimary"):
            skip = {getattr(source_title, "shape_id", -1), getattr(source_primary, "shape_id", -1)}
            for source_shape in source_slide.shapes:
                if source_shape.shape_id in skip or is_footer(source_shape, source_prs.slide_height):
                    continue
                try:
                    new_shape = copy_shape(source_slide, slide, source_shape, copier)
                    strip_placeholder(new_shape)
                    set_theme_typefaces(new_shape, "body")
                    copied_shapes.append((source_shape, new_shape))
                except Exception as exc:
                    code = "INVALID_FIGURE_SOURCE" if source_shape.element.tag.endswith("}pic") else "OBJECT_COPY_FAILED"
                    exceptions.append(issue(code, f"{source_shape.name}: {exc}", "error", slide=spec["plan_index"], source_shape_id=source_shape.shape_id))
        # Mixed pages use the full template canvas, not a half-width body slot.
        visuals = [(a, b) for a, b in copied_shapes if object_kind(b) in {"picture", "chart", "table", "group", "native-shape"}]
        if visuals:
            rect = full_content_rect(prs, title)
        if visuals and body is not None and shape_text(body):
            text_h = min(int(rect[3] * .38), int(1.75 * EMU))
            place_shape(body, (rect[0], rect[1], rect[2], text_h))
            visual_rect = (rect[0], rect[1] + text_h + int(.12 * EMU), rect[2], rect[3] - text_h - int(.12 * EMU))
        else:
            visual_rect = rect
        cells = visual_cells(visual_rect, [a for a, b in visuals])
        visual_ids = {id(b) for a, b in visuals}
        vi = 0
        for source_shape, new_shape in copied_shapes:
            if id(new_shape) in visual_ids:
                cell = cells[vi]
                vi += 1
                old_ratio = source_shape.width / source_shape.height if source_shape.height else 1
                left, top, width, height = fit_rect((source_shape.left, source_shape.top, source_shape.width, source_shape.height), cell)
                place_shape(new_shape, (left, top, width, height), source_shape)
                if new_shape.height:
                    new_ratio = new_shape.width / new_shape.height
                    if abs(old_ratio - new_ratio) > .001:
                        exceptions.append(issue("ASPECT_RATIO_CHANGED", new_shape.name, "error", slide=spec["plan_index"]))
            else:
                left, top, width, height = fit_rect((source_shape.left, source_shape.top, source_shape.width, source_shape.height), rect)
                place_shape(new_shape, (left, top, width, height), source_shape)
            object_rows.append(object_row(source_shape, new_shape, spec, shape_text(source_shape)))
        if spec.get("create"):
            create = spec["create"]
            images = create.get("images") or []
            if images and body is not None and shape_text(body):
                text_h = min(int(rect[3] * .36), int(1.6 * EMU))
                place_shape(body, (rect[0], rect[1], rect[2], text_h))
                image_rect = (rect[0], rect[1] + text_h + int(.12 * EMU), rect[2], rect[3] - text_h - int(.12 * EMU))
            else:
                image_rect = rect
            dummy = [type("Ratio", (), {"width": 4, "height": 3})() for _ in images]
            cells = visual_cells(image_rect, dummy)
            for i, item in enumerate(images):
                item = {"path": item} if isinstance(item, str) else item
                path = resolve_path(item.get("path") or item.get("file"), [ctx["input"], ctx["input"] / "artifacts"])
                try:
                    if not path or not path.exists():
                        raise FileNotFoundError(str(item.get("path") or item.get("file")))
                    picture = slide.shapes.add_picture(str(path), 0, 0)
                    cell = cells[i]
                    left, top, width, height = fit_rect((0, 0, picture.width, picture.height), cell)
                    picture.left, picture.top, picture.width, picture.height = left, top, width, height
                    row = object_row(None, picture, spec, None)
                    row["source_uri"] = item.get("path") or item.get("file")
                    row["caption"] = item.get("caption") or item.get("label") or ""
                    object_rows.append(row)
                except Exception as exc:
                    exceptions.append(issue("INVALID_FIGURE_SOURCE", str(exc), "error", slide=spec["plan_index"], source=item))
            table = create.get("table")
            if isinstance(table, list) and table and all(isinstance(r, list) for r in table):
                table_rect = rect
                if body is not None and shape_text(body):
                    text_h = min(int(rect[3] * .32), int(1.35 * EMU))
                    place_shape(body, (rect[0], rect[1], rect[2], text_h))
                    table_rect = (rect[0], rect[1] + text_h + int(.14 * EMU), rect[2], rect[3] - text_h - int(.14 * EMU))
                if images:
                    exceptions.append(issue("CREATE_MIXED_VISUAL_LAYOUT", "Table and images share a generated page; inspect actual render for slot competition", "warning", slide=spec["plan_index"]))
                rows_n, cols_n = len(table), max(len(r) for r in table)
                shape = slide.shapes.add_table(rows_n, cols_n, *table_rect)
                expected_cells = normalized_table_cells(table)
                for r in range(rows_n):
                    for c in range(cols_n):
                        shape.table.cell(r, c).text = expected_cells[r][c]
                set_theme_typefaces(shape, "body", 14)
                row = object_row(None, shape, spec, table_cells_text(expected_cells))
                row["expected_cells"] = expected_cells
                row["table_text_sha256"] = table_cells_sha256(expected_cells)
                row["table_hash_basis"] = "workorder create.table; UTF-8 JSON cell matrix"
                object_rows.append(row)
        add_footer(slide, prs, spec, spec["plan_index"], total)
        add_notes(slide, spec, ctx)
    # Synchronize evidence only after all slot adjustments and table row scaling.
    for row in object_rows:
        slide = prs.slides[row["output_slide"] - 1]
        shape = next((s for s in slide.shapes if s.shape_id == row["output_shape_id"]), None)
        if shape is not None:
            row["output_geometry"] = [int(shape.left), int(shape.top), int(shape.width), int(shape.height)]
            row["text_sha256"] = text_hash(shape_text(shape))
            if row.get("source_geometry") and row["kind"] in {"picture", "chart", "group"} and shape.height:
                sg = row["source_geometry"]
                row["aspect_ratio_preserved"] = abs((sg[2] / sg[3]) - (shape.width / shape.height)) < .001 if sg[3] else None
    deck_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(deck_path))
    normalize_pptx_zip(deck_path)
    evidence = OrderedDict(
        schema=SCHEMA + "/evidence", case_id=ctx["case"]["case_id"], deck=deck_path.name,
        template=ctx["template"].name, template_sha256=sha256(ctx["template"]),
        starting_deck=ctx["starting"].name if ctx["starting"] else None,
        starting_deck_sha256=sha256(ctx["starting"]) if ctx["starting"] else None,
        slides=plan["slides"], objects=object_rows,
    )
    return evidence, exceptions


# ------------------------- independent Open XML audit ----------------------

def rels_name(part: str) -> str:
    if not part:
        return "_rels/.rels"
    folder, name = posixpath.split(part)
    return f"{folder}/_rels/{name}.rels"


def part_from_rels_name(name: str) -> str:
    if name == "_rels/.rels":
        return ""
    folder, filename = posixpath.split(name)
    return posixpath.join(posixpath.dirname(folder), filename[:-5])


def rel_targets(zf: zipfile.ZipFile, part: str) -> list[dict]:
    name = rels_name(part)
    if name not in zf.namelist():
        return []
    root = etree.fromstring(zf.read(name))
    rows = []
    for rel in root.xpath("./pr:Relationship", namespaces=NS):
        target = rel.get("Target", "")
        external = rel.get("TargetMode") == "External"
        if not external:
            target = posixpath.normpath(posixpath.join(posixpath.dirname(part), target)).lstrip("/")
        rows.append({"id": rel.get("Id"), "type": rel.get("Type", "").rsplit("/", 1)[-1],
                     "target": target, "external": external})
    return rows


def one_rel(zf: zipfile.ZipFile, part: str, kind: str) -> str | None:
    return next((r["target"] for r in rel_targets(zf, part) if r["type"] == kind and not r["external"]), None)


def xml(zf: zipfile.ZipFile, name: str) -> Any:
    return etree.fromstring(zf.read(name))


def direct_geometry(el: Any) -> list[int] | None:
    paths = ["./p:spPr/a:xfrm", "./p:grpSpPr/a:xfrm", "./p:xfrm", "./p:blipFill/a:xfrm"]
    for path in paths:
        nodes = el.xpath(path, namespaces=NS)
        if not nodes:
            continue
        xfrm = nodes[0]
        off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
        if off is not None and ext is not None:
            return [int(off.get("x", 0)), int(off.get("y", 0)), int(ext.get("cx", 0)), int(ext.get("cy", 0))]
    return None


def placeholder_key(el: Any) -> tuple[str, str]:
    ph = el.xpath("./p:nvSpPr/p:nvPr/p:ph | ./p:nvPicPr/p:nvPr/p:ph | ./p:nvGraphicFramePr/p:nvPr/p:ph", namespaces=NS)
    if not ph:
        return "", ""
    return ph[0].get("idx", "0"), ph[0].get("type", "body")


def theme_info(zf: zipfile.ZipFile, theme: str | None) -> dict:
    if not theme or theme not in zf.namelist():
        return {"path": theme, "fonts": [], "colors": {}}
    root = xml(zf, theme)
    fonts = [x for x in root.xpath(".//a:fontScheme//a:latin/@typeface | .//a:fontScheme//a:ea/@typeface | .//a:fontScheme//a:cs/@typeface", namespaces=NS) if x]
    colors = {}
    for el in root.xpath(".//a:clrScheme/*", namespaces=NS):
        values = el.xpath("./a:srgbClr/@val | ./a:sysClr/@lastClr", namespaces=NS)
        if values:
            colors[etree.QName(el).localname] = values[0]
    return {"path": theme, "fonts": sorted(set(fonts)), "colors": colors,
            "font_scheme": root.xpath("string(.//a:fontScheme/@name)", namespaces=NS),
            "color_scheme": root.xpath("string(.//a:clrScheme/@name)", namespaces=NS)}


def installed_fonts() -> tuple[set[str], str]:
    names: set[str] = set()
    backend = "unavailable"
    if os.name == "nt":
        try:
            import winreg
            for hive, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
                               (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")):
                try:
                    with winreg.OpenKey(hive, path) as key:
                        for i in range(winreg.QueryInfoKey(key)[1]):
                            name, _, _ = winreg.EnumValue(key, i)
                            cleaned = re.sub(r"\s*\((?:TrueType|OpenType)\)\s*$", "", name, flags=re.I).strip()
                            for family in cleaned.split(" & "):
                                names.add(family.casefold())
                                names.add(re.sub(r"\s+(?:Regular|Bold|Italic|Bold Italic)$", "", family, flags=re.I).casefold())
                except OSError:
                    pass
            backend = "Windows font registry"
        except Exception:
            pass
    if shutil.which("fc-list"):
        proc = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=20)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                for name in line.split(","):
                    names.add(name.strip().casefold())
            backend = "fontconfig"
    return names, backend


def contrast_ratio(hex1: str, hex2: str) -> float | None:
    try:
        def lum(value: str) -> float:
            rgb = [int(value[i:i+2], 16) / 255 for i in (0, 2, 4)]
            linear = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in rgb]
            return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]
        a, b = lum(hex1), lum(hex2)
        return (max(a, b) + .05) / (min(a, b) + .05)
    except Exception:
        return None


def estimate_overflow(text: str, geometry: list[int] | None, size_pt: float) -> dict | None:
    if not text or not geometry or geometry[2] <= 0 or geometry[3] <= 0:
        return None
    width_in, height_in = geometry[2] / EMU, geometry[3] / EMU
    lines = 0
    for paragraph in text.splitlines() or [text]:
        cjk = len(re.findall(r"[\u3400-\u9fff]", paragraph))
        units = cjk + max(0, len(paragraph) - cjk) * .53
        per_line = max(1, width_in * 72 / max(size_pt, 8))
        lines += max(1, int(units / per_line) + 1)
    required = lines * size_pt * 1.22 / 72
    if required > height_in * 1.10:
        return {"required_in": round(required, 3), "available_in": round(height_in, 3), "estimated_lines": lines}
    return None


def _size_pt(props: Any) -> float | None:
    if props is None:
        return None
    value = props.get("sz")
    return int(value) / 100 if value and str(value).isdigit() else None


def _list_style_size(container: Any, level: int) -> float | None:
    if container is None:
        return None
    values = container.xpath(
        f"./p:txBody/a:lstStyle/a:lvl{level + 1}pPr/a:defRPr | "
        f"./a:txBody/a:lstStyle/a:lvl{level + 1}pPr/a:defRPr", namespaces=NS)
    return _size_pt(values[0]) if values else None


def effective_text_sizes(el: Any, key: tuple[str, str], role: str,
                         layout_phs: dict, master_phs: dict, master_root: Any) -> list[dict]:
    """Resolve each run's size through actual OOXML paragraph/list inheritance."""
    rows = []
    for paragraph in el.xpath(".//a:p", namespaces=NS):
        ppr = paragraph.find("a:pPr", NS)
        try:
            level = int(ppr.get("lvl", "0")) if ppr is not None else 0
        except ValueError:
            level = 0
        para_default = _size_pt(ppr.find("a:defRPr", NS)) if ppr is not None else None
        shape_default = _list_style_size(el, level)
        layout_default = _list_style_size(layout_phs.get(key), level) if key != ("", "") else None
        master_default = _list_style_size(master_phs.get(key), level) if key != ("", "") else None
        style_name = "titleStyle" if role == "title" else "bodyStyle" if key[1] in {"body", "object"} else "otherStyle"
        master_style = None
        if master_root is not None:
            values = master_root.xpath(f"./p:txStyles/p:{style_name}/a:lvl{level + 1}pPr/a:defRPr", namespaces=NS)
            master_style = _size_pt(values[0]) if values else None
        for run in paragraph.xpath("./a:r | ./a:fld", namespaces=NS):
            direct = _size_pt(run.find("a:rPr", NS))
            candidates = ((direct, "run_rPr"), (para_default, "paragraph_defRPr"),
                          (shape_default, "shape_list_style"), (layout_default, "layout_list_style"),
                          (master_default, "master_list_style"), (master_style, "master_text_style"),
                          (18.0, "OOXML_default"))
            value, basis = next((v, source) for v, source in candidates if v is not None)
            rows.append({"size_pt": value, "basis": basis})
    return rows


def audit_deck(ctx: dict, plan: dict, evidence: dict, deck: Path) -> dict:
    exceptions = []
    slide_rows, broken, theme_rows = [], [], []
    with zipfile.ZipFile(deck) as zf:
        bad_crc = zf.testzip()
        if bad_crc:
            exceptions.append(issue("ZIP_CRC_ERROR", bad_crc, "error"))
        names = set(zf.namelist())
        relationship_cache: dict[str, dict[str, dict]] = {}
        for name in sorted(n for n in names if n.endswith(".rels")):
            base = part_from_rels_name(name)
            rows = rel_targets(zf, base)
            relationship_cache[base] = {r["id"]: r for r in rows}
            for rel in rows:
                if not rel["external"] and rel["target"] not in names:
                    broken.append({"part": base, **rel})
                if rel["external"] and rel["type"] in {"image", "externalData", "oleObject", "package"}:
                    exceptions.append(issue("EXTERNAL_RESOURCE", f"{base}: external {rel['type']} {rel['target']}", "warning"))
        if broken:
            exceptions.append(issue("BROKEN_INTERNAL_RELATIONSHIP", f"{len(broken)} internal relationship targets missing", "error", relationships=broken))
        # Validate every relationship-namespaced XML attribute, not just the
        # slide's c:chart reference.  This catches cloned chart r:id/r:embed
        # values that still point at source-local or nonsequential IDs.
        xml_relationship_errors = []
        for part in sorted(n for n in names if n.endswith(".xml")):
            try:
                part_root = xml(zf, part)
            except Exception as exc:
                exceptions.append(issue("XML_PARSE_ERROR", f"{part}: {exc}", "error", part=part))
                continue
            for el in part_root.iter():
                for attr_name, ref_id in el.attrib.items():
                    qname = etree.QName(attr_name)
                    if qname.namespace != NS["r"]:
                        continue
                    rel = relationship_cache.get(part, {}).get(ref_id)
                    if rel is None:
                        row = {"part": part, "attribute": qname.localname, "id": ref_id,
                               "reason": "relationship ID is absent from this part's .rels"}
                        xml_relationship_errors.append(row)
                        exceptions.append(issue("XML_RELATIONSHIP_REFERENCE_BROKEN",
                                                f"{part}: r:{qname.localname}={ref_id} does not resolve", "error", **row))
                    elif not rel["external"] and rel["target"] not in names:
                        row = {"part": part, "attribute": qname.localname, "id": ref_id,
                               "reason": "relationship target is absent", "target": rel["target"]}
                        xml_relationship_errors.append(row)
                        exceptions.append(issue("XML_RELATIONSHIP_REFERENCE_BROKEN",
                                                f"{part}: r:{qname.localname}={ref_id} target is absent", "error", **row))
        presentation = "ppt/presentation.xml"
        proot = xml(zf, presentation)
        prels = {r["id"]: r["target"] for r in rel_targets(zf, presentation) if r["type"] == "slide"}
        slide_parts = [prels[x] for x in proot.xpath("./p:sldIdLst/p:sldId/@r:id", namespaces=NS) if x in prels]
        slide_w = int(proot.xpath("string(./p:sldSz/@cx)", namespaces=NS) or 0)
        slide_h = int(proot.xpath("string(./p:sldSz/@cy)", namespaces=NS) or 0)
        object_lookup = {(o["output_slide"], str(o["output_shape_id"])): o for o in evidence.get("objects", [])}
        mapped_object_ids = set(object_lookup)
        seen_objects = set()
        title_positions: dict[str, list[tuple[int, list[int]]]] = {}
        all_fonts = set()
        for index, slide_part in enumerate(slide_parts, 1):
            root = xml(zf, slide_part)
            layout = one_rel(zf, slide_part, "slideLayout")
            master = one_rel(zf, layout, "slideMaster") if layout else None
            theme = one_rel(zf, master, "theme") if master else None
            info = theme_info(zf, theme)
            theme_rows.append({"slide": index, **info})
            all_fonts.update(info["fonts"])
            layout_root = xml(zf, layout) if layout in names else None
            layout_name = layout_root.xpath("string(./p:cSld/@name)", namespaces=NS) if layout_root is not None else ""
            notes_part = one_rel(zf, slide_part, "notesSlide")
            notes = " ".join(xml(zf, notes_part).xpath(".//a:t/text()", namespaces=NS)) if notes_part in names else ""
            layout_phs, master_phs = {}, {}
            if layout_root is not None:
                for el in layout_root.xpath("./p:cSld/p:spTree/*", namespaces=NS):
                    key = placeholder_key(el)
                    if key != ("", ""):
                        layout_phs[key] = el
            master_root = xml(zf, master) if master in names else None
            if master_root is not None:
                for el in master_root.xpath("./p:cSld/p:spTree/*", namespaces=NS):
                    key = placeholder_key(el)
                    if key != ("", ""):
                        master_phs[key] = el
            shape_rows, text_shapes, pictures, tables, charts, native = [], 0, 0, 0, 0, 0
            meaningful_ids = []
            for el in root.xpath("./p:cSld/p:spTree/*", namespaces=NS):
                ids = el.xpath(".//p:cNvPr[1]/@id", namespaces=NS)
                if not ids:
                    continue
                sid = ids[0]
                name = el.xpath("string(.//p:cNvPr[1]/@name)", namespaces=NS)
                text = "\n".join(el.xpath(".//a:t/text()", namespaces=NS)).strip()
                typ = "picture" if etree.QName(el).localname == "pic" else "chart" if el.xpath(".//c:chart", namespaces=NS) else "table" if el.xpath(".//a:tbl", namespaces=NS) else "native"
                pictures += typ == "picture"
                tables += typ == "table"
                charts += typ == "chart"
                native += typ in {"table", "chart", "native"}
                text_shapes += bool(text)
                meaningful_ids.append(sid)
                geometry = direct_geometry(el)
                key = placeholder_key(el)
                if geometry is None and key in layout_phs:
                    geometry = direct_geometry(layout_phs[key])
                if geometry is None and key in master_phs:
                    geometry = direct_geometry(master_phs[key])
                if geometry and (geometry[0] < -1000 or geometry[1] < -1000 or geometry[0] + geometry[2] > slide_w + 1000 or geometry[1] + geometry[3] > slide_h + 1000):
                    exceptions.append(issue("OBJECT_OUTSIDE_SLIDE", f"Slide {index} {name}: {geometry}", "error", slide=index))
                if geometry and text and (geometry[2] <= 0 or geometry[3] <= 0):
                    exceptions.append(issue("ZERO_TEXT_GEOMETRY", f"Slide {index} {name}: {geometry}", "error", slide=index))
                if geometry and name not in {"BUCT Footer", "BUCT Page Number"}:
                    footer_top = slide_h - int(.34 * EMU)
                    if geometry[1] + geometry[3] > footer_top + int(.02 * EMU):
                        severity = "error" if typ in {"table", "picture", "chart"} else "warning"
                        exceptions.append(issue("FOOTER_COLLISION_RISK", f"Slide {index} {name} extends into footer zone", severity, slide=index, shape=name))
                role = "title" if key[1] in {"title", "ctrTitle"} else "body"
                explicit_sizes = [int(v) / 100 for v in el.xpath(".//a:rPr/@sz | .//a:defRPr/@sz | .//a:endParaRPr/@sz", namespaces=NS) if str(v).isdigit()]
                effective = effective_text_sizes(el, key, role, layout_phs, master_phs, master_root)
                effective_sizes = [row["size_pt"] for row in effective]
                # Overflow and accessibility use each run's resolved size.  The
                # 18pt fallback is the OOXML default, not a requested size that
                # may have failed to be written by the generator.
                size = max(effective_sizes or explicit_sizes or [18.0])
                minimum_size = min(effective_sizes or explicit_sizes) if (effective_sizes or explicit_sizes) else size
                threshold = 14 if key[1] in {"body", "object", "title", "ctrTitle"} else 12
                if text and name not in {"BUCT Footer", "BUCT Page Number"} and minimum_size < threshold:
                    exceptions.append(issue("FONT_SIZE_BELOW_ACCESSIBLE_MINIMUM",
                                            f"Slide {index} {name}: {minimum_size:g}pt below {threshold}pt policy", "warning",
                                            slide=index, shape=name, suggestion="Split, adjust slots, or edit content; do not shrink further"))
                if typ == "table":
                    row_count = len(el.xpath(".//a:tr", namespaces=NS))
                    declared_height = sum(int(v) for v in el.xpath(".//a:tr/@h", namespaces=NS) if str(v).isdigit())
                    if geometry and declared_height and abs(declared_height - geometry[3]) > max(1000, geometry[3] * .03):
                        exceptions.append(issue("TABLE_ROW_GEOMETRY_MISMATCH",
                                                f"Slide {index} {name}: rows={declared_height}, frame={geometry[3]}", "error", slide=index))
                    required = row_count * size * 1.22 / 72
                    risk = {"required_in": round(required, 3), "available_in": round(geometry[3] / EMU, 3),
                            "estimated_lines": row_count} if geometry and required > geometry[3] / EMU * 1.10 else None
                else:
                    risk = estimate_overflow(text, geometry, size)
                if risk:
                    exceptions.append(issue("TEXT_OVERFLOW_RISK", f"Slide {index} {name}", "warning", slide=index, shape=name, **risk))
                if role == "title" and geometry:
                    title_positions.setdefault(layout or "", []).append((index, geometry))
                shape_rows.append({"id": sid, "name": name, "kind": typ, "text": text, "text_chars": len(text), "geometry": geometry,
                                   "native_page_field": bool(el.xpath(".//a:fld[@type='slidenum']", namespaces=NS)),
                                   "font_size_pt": {"min": min(effective_sizes) if effective_sizes else None,
                                                    "max": max(effective_sizes) if effective_sizes else None,
                                                    "explicit_min": min(explicit_sizes) if explicit_sizes else None,
                                                    "explicit_max": max(explicit_sizes) if explicit_sizes else None,
                                                    "effective": effective,
                                                    "inherited_estimate": None if effective_sizes else size},
                                   "placeholder": {"idx": key[0], "type": key[1], "inherited_geometry": geometry is not None and direct_geometry(el) is None}})
                key_lookup = (index, str(sid))
                if key_lookup in mapped_object_ids:
                    seen_objects.add(key_lookup)
                    expected = object_lookup[key_lookup].get("expected_text")
                    if expected is not None and norm_text(expected) != norm_text(text):
                        exceptions.append(issue("SOURCE_TEXT_CHANGED", f"Slide {index} shape {sid} text differs from mapped source", "error", slide=index, shape_id=sid))
                    mapped = object_lookup[key_lookup]
                    spec = plan["slides"][index - 1] if 0 < index <= len(plan.get("slides", [])) else {}
                    planned_table = (spec.get("create") or {}).get("table") if isinstance(spec.get("create"), dict) else None
                    if typ == "table" and mapped.get("source_slide") is None and isinstance(planned_table, list) and planned_table:
                        # Recompute from the workorder-backed plan, not from the
                        # generated table or its aggregate shape text alone.
                        expected_cells = normalized_table_cells(planned_table)
                        actual_cells = [["\n".join(tc.xpath(".//a:t/text()", namespaces=NS))
                                         for tc in tr.xpath("./a:tc", namespaces=NS)]
                                        for tr in el.xpath(".//a:tbl/a:tr", namespaces=NS)]
                        actual_hash = table_cells_sha256(actual_cells)
                        expected_hash = table_cells_sha256(expected_cells)
                        shape_rows[-1]["table_text_sha256"] = actual_hash
                        shape_rows[-1]["expected_table_text_sha256"] = expected_hash
                        if ((mapped.get("expected_cells") is not None and mapped.get("expected_cells") != expected_cells) or
                                (mapped.get("table_text_sha256") is not None and mapped.get("table_text_sha256") != expected_hash)):
                            exceptions.append(issue("EVIDENCE_TABLE_HASH_MISMATCH",
                                                    f"Slide {index} shape {sid} evidence no longer matches workorder table", "error",
                                                    slide=index, shape_id=sid, expected_table_text_sha256=expected_hash))
                        if actual_cells != expected_cells:
                            differences = []
                            for rr in range(max(len(actual_cells), len(expected_cells))):
                                for cc in range(max(len(actual_cells[rr]) if rr < len(actual_cells) else 0,
                                                    len(expected_cells[rr]) if rr < len(expected_cells) else 0)):
                                    actual_value = actual_cells[rr][cc] if rr < len(actual_cells) and cc < len(actual_cells[rr]) else None
                                    expected_value = expected_cells[rr][cc] if rr < len(expected_cells) and cc < len(expected_cells[rr]) else None
                                    if actual_value != expected_value:
                                        differences.append({"row": rr, "column": cc, "expected": expected_value, "actual": actual_value})
                            exceptions.append(issue("TABLE_CELL_TEXT_CHANGED",
                                                    f"Slide {index} shape {sid} generated table cells differ from workorder", "error",
                                                    slide=index, shape_id=sid, expected_table_text_sha256=expected_hash,
                                                    actual_table_text_sha256=actual_hash, cell_differences=differences[:50]))
                    ratio = mapped.get("aspect_ratio_preserved")
                    if ratio is False:
                        exceptions.append(issue("ASPECT_RATIO_CHANGED", f"Slide {index} {name}", "error", slide=index))
            footer = any(x["name"] == "BUCT Footer" and x["text_chars"] for x in shape_rows)
            page_number = any(x["name"] == "BUCT Page Number" and x["text_chars"] and x["native_page_field"] for x in shape_rows)
            if not footer or not page_number:
                exceptions.append(issue("FOOTER_OR_PAGE_NUMBER_MISSING", f"Slide {index}", "error", slide=index))
            if not notes.strip():
                exceptions.append(issue("NOTES_MISSING", f"Slide {index}", "error", slide=index))
            if not layout or not master or not theme:
                exceptions.append(issue("INHERITANCE_CHAIN_BROKEN", f"Slide {index}: layout={layout}, master={master}, theme={theme}", "error", slide=index))
            if pictures == 1 and not tables and not charts and text_shapes <= 2:
                pic = next((x for x in shape_rows if x["kind"] == "picture" and x["geometry"]), None)
                if pic and pic["geometry"][2] * pic["geometry"][3] > .90 * slide_w * slide_h:
                    exceptions.append(issue("FULL_PAGE_RASTER", f"Slide {index} appears to be a full-page raster", "error", slide=index))
            slide_rows.append(OrderedDict(
                slide=index, part=slide_part, layout=layout, layout_name=layout_name, master=master, theme=theme,
                title=next((x for x in shape_rows if x["placeholder"]["type"] in {"title", "ctrTitle"}), {}).get("id"),
                title_text=next((x for x in shape_rows if x["placeholder"]["type"] in {"title", "ctrTitle"}), {}).get("text", ""),
                typography={"title_pt": next((x["font_size_pt"] for x in shape_rows if x["placeholder"]["type"] in {"title", "ctrTitle"}), None),
                            "body_pt": [x["font_size_pt"] for x in shape_rows if x["placeholder"]["type"] in {"body", "object"}]},
                placeholder_count=sum(bool(x["placeholder"]["type"]) for x in shape_rows), notes_chars=len(notes),
                notes_excerpt=notes[:240], footer=footer, page_number=page_number,
                editable_counts={"text_shapes": text_shapes, "pictures": pictures, "tables": tables, "charts": charts, "native_objects": native},
                shapes=shape_rows,
            ))
        missing_objects = mapped_object_ids - seen_objects
        if missing_objects:
            exceptions.append(issue("MAPPED_OBJECT_MISSING", f"{len(missing_objects)} mapped objects not found on independent reread", "error",
                                    objects=sorted(list(missing_objects))[:20]))
        for layout, positions in title_positions.items():
            first = positions[0][1]
            for slide, geometry in positions[1:]:
                if geometry[:2] != first[:2]:
                    exceptions.append(issue("TITLE_POSITION_INCONSISTENT", f"Slide {slide} differs within {layout}", "warning", slide=slide))
        # Explicit typefaces across the complete package are audited as well as theme fonts.
        for name in names:
            if name.endswith(".xml") and name.startswith("ppt/"):
                try:
                    all_fonts.update(x for x in xml(zf, name).xpath(".//a:latin/@typeface | .//a:ea/@typeface | .//a:cs/@typeface", namespaces=NS) if x and not x.startswith("+"))
                except Exception:
                    pass
        available, backend = installed_fonts()
        missing_fonts = sorted(f for f in all_fonts if f.casefold() not in available and available)
        if not available:
            exceptions.append(issue("FONT_DISCOVERY_UNAVAILABLE", "No system font discovery backend; font substitution risk remains unverified", "warning"))
        for font in missing_fonts:
            exceptions.append(issue("FONT_MISSING", f"Theme/explicit font not installed: {font}", "warning", font=font,
                                    fallback="Install the font or approve a theme-level substitute; do not claim render fidelity"))
        contrast = []
        for info in theme_rows:
            colors = info["colors"]
            for dark, light in (("dk1", "lt1"), ("dk2", "lt2"), ("tx1", "bg1"), ("tx2", "bg2")):
                if dark in colors and light in colors:
                    ratio = contrast_ratio(colors[dark], colors[light])
                    if ratio is not None:
                        contrast.append({"slide": info["slide"], "pair": f"{dark}/{light}", "ratio": round(ratio, 2)})
                        if ratio < 4.5:
                            exceptions.append(issue("THEME_CONTRAST_LOW", f"{dark}/{light}={ratio:.2f}", "warning", slide=info["slide"]))
        count = len(slide_parts)
        maximum, minimum = plan["constraints"].get("max_slides"), plan["constraints"].get("min_slides")
        if maximum is not None and count > maximum or minimum is not None and count < minimum:
            exceptions.append(issue("SLIDE_COUNT_MISMATCH", f"Actual {count}; allowed min={minimum}, max={maximum}", "error"))
        package = OrderedDict(parts=len(names), broken_relationships=broken,
                              xml_relationship_reference_errors=xml_relationship_errors,
                              zip_crc_ok=bad_crc is None,
                              content_types_present="[Content_Types].xml" in names)
    ok = not any(x["severity"] == "error" for x in exceptions)
    return OrderedDict(
        schema=SCHEMA + "/audit", deck=deck.name, independent_backend="zipfile + lxml; no generator-memory assertions",
        slide_count=len(slide_rows), slides=slide_rows, themes=theme_rows,
        font_audit={"backend": backend, "detected_font_count": len(available), "required_fonts": sorted(all_fonts), "missing_fonts": missing_fonts},
        contrast_checks=contrast, package=package,
        audit_scope=["layout→master→theme on every slide", "notes/page count/resources",
                     "all XML relationship-namespaced attribute resolution", "editable objects",
                     "workorder-backed generated table cell hashes", "footer/page fields",
                     "title geometry", "effective run typography and estimated text overflow",
                     "picture aspect/crop map", "theme font/contrast"],
        limitations=["Overflow is a conservative geometry estimate until real renderer inspection.",
                     "Theme color-pair contrast does not replace visual inspection of every run.",
                     "PDF/PNG page and raster checks do not prove semantic scientific correctness."],
        exceptions=exceptions, structure_passed=ok,
    )


def render_deck(deck: Path, out: Path, work: Path, expected_pages: int, no_render: bool, renderer: str | None = None) -> dict:
    if no_render:
        return OrderedDict(status="SKIP", render_passed=False, renderer="disabled", reason="--no-render requested", pdf=None, pngs=[])
    requested_com = bool(renderer and renderer.lower() in {"powerpoint", "com", "wps"})
    soffice = None if requested_com else (renderer or shutil.which("soffice") or shutil.which("libreoffice"))
    powershell = (shutil.which("powershell") or shutil.which("powershell.exe") or
                  shutil.which("pwsh") or shutil.which("pwsh.exe")) if os.name == "nt" else None
    com_registered = False
    com_implementation = "registered Office-compatible application"
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "PowerPoint.Application"):
                com_registered = True
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\POWERPNT.EXE") as key:
                app_path = str(winreg.QueryValueEx(key, "")[0])
                if "wps" in app_path.lower():
                    com_implementation = "WPS Office"
        except OSError:
            pass
    use_com = bool(powershell and com_registered and (requested_com or not soffice))
    if not soffice and not use_com:
        reason = "Explicit PowerPoint COM renderer unavailable" if requested_com else "No soffice/LibreOffice or registered PowerPoint-compatible COM renderer"
        return OrderedDict(status="FAIL" if requested_com else "SKIP", render_passed=False, renderer=None,
                           reason=reason, pdf=None, pngs=[])
    if soffice and not Path(soffice).exists() and not shutil.which(soffice):
        return OrderedDict(status="FAIL", render_passed=False, renderer=Path(soffice).name,
                           reason="Explicit renderer executable was not found", pdf=None, pngs=[])
    command_exe = powershell if use_com else soffice
    renderer_name = f"PowerPoint.Application COM ({com_implementation})" if use_com else Path(soffice).name

    def clean_log(value: Any) -> str:
        text = str(value)
        for original, label in ((str(deck), "presentation.pptx"), (str(out), "output"),
                                (str(work), "work"), (str(command_exe), renderer_name)):
            text = text.replace(original, label)
        return text[-1200:]

    render_dir = work / "render"
    render_dir.mkdir(parents=True, exist_ok=True)
    generated = render_dir / (deck.stem + ".pdf")
    # A renderer is allowed to return 0 without doing work.  Remove only this
    # invocation's exact stale PDF target; never clear work/output directories.
    try:
        generated.unlink()
    except FileNotFoundError:
        pass
    invocation_started_ns = time.time_ns()
    if use_com:
        script = work / "powerpoint-export.ps1"
        script.write_text("""param([Parameter(Mandatory=$true)][string]$Deck,[Parameter(Mandatory=$true)][string]$Pdf)
$ErrorActionPreference='Stop'
$app=$null; $pres=$null
try {
  $app=New-Object -ComObject PowerPoint.Application
  try { $app.DisplayAlerts=1 } catch {}
  $pres=$app.Presentations.Open($Deck,-1,0,0)
  $pres.SaveAs($Pdf,32)
  $pres.Close(); $pres=$null
  $app.Quit(); $app=$null
  if(-not (Test-Path $Pdf)){throw 'COM returned without creating PDF'}
  if((Get-Item $Pdf).Length -le 0){throw 'COM created empty PDF'}
  Write-Output 'COM_EXPORT_OK'
} finally {
  if($pres -ne $null){try{$pres.Close()}catch{}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($pres)}
  if($app -ne $null){try{$app.Quit()}catch{}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app)}
  [GC]::Collect(); [GC]::WaitForPendingFinalizers()
}
""", encoding="utf-8")
        cmd = [powershell, "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script),
               "-Deck", str(deck), "-Pdf", str(generated)]
    else:
        profile = work / "lo-profile"
        cmd = [soffice, "--headless", f"-env:UserInstallation={profile.resolve().as_uri()}",
               "--convert-to", "pdf", "--outdir", str(render_dir), str(deck)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except Exception as exc:
        return OrderedDict(status="FAIL", render_passed=False, renderer=renderer_name, reason=clean_log(exc), pdf=None, pngs=[])
    generated_stat = generated.stat() if generated.exists() else None
    fresh_pdf = bool(generated_stat and generated_stat.st_size > 0 and
                     generated_stat.st_mtime_ns + 2_000_000_000 >= invocation_started_ns)
    if proc.returncode != 0 or not fresh_pdf:
        reason = proc.stderr or proc.stdout or "PDF not generated"
        if proc.returncode == 0 and generated.exists() and not fresh_pdf:
            reason = "Renderer did not produce a fresh nonempty PDF for this invocation"
        return OrderedDict(status="FAIL", render_passed=False, renderer=renderer_name,
                           reason=clean_log(reason), pdf=None, pngs=[])
    pdf = out / "presentation.pdf"
    shutil.copyfile(generated, pdf)
    preview_dir = out / "previews"
    preview_dir.mkdir(exist_ok=True)
    pngs = []
    try:
        import fitz
        document = fitz.open(str(pdf))
        for i, page in enumerate(document, 1):
            target = preview_dir / f"slide-{i:03d}.png"
            page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).save(str(target))
            pngs.append(target)
        pages = len(document)
        document.close()
        backend = "PyMuPDF"
    except ImportError:
        pdftoppm = shutil.which("pdftoppm")
        if not pdftoppm:
            return OrderedDict(status="FAIL", render_passed=False, renderer=renderer_name, reason="PDF exported but no PNG backend (PyMuPDF/pdftoppm)",
                               pdf=pdf.name, pngs=[])
        proc2 = subprocess.run([pdftoppm, "-png", "-r", "108", str(pdf), str(preview_dir / "slide")], capture_output=True, text=True, timeout=180)
        pngs = sorted(preview_dir.glob("slide-*.png"))
        pages = len(pngs)
        backend = "pdftoppm"
        if proc2.returncode:
            return OrderedDict(status="FAIL", render_passed=False, renderer=renderer_name, reason=clean_log(proc2.stderr), pdf=pdf.name, pngs=[])
    except Exception as exc:
        return OrderedDict(status="FAIL", render_passed=False, renderer=renderer_name,
                           reason=clean_log(f"PDF/PNG backend failed: {exc}"), pdf=pdf.name, pngs=[])
    raster = []
    try:
        from PIL import Image, ImageStat
        for p in pngs:
            with Image.open(p) as im:
                gray = im.convert("L")
                stat = ImageStat.Stat(gray)
                raster.append({"file": p.name, "width": im.width, "height": im.height,
                               "stddev": round(stat.stddev[0], 3), "nonblank": stat.stddev[0] > 1.0})
    except Exception as exc:
        return OrderedDict(status="FAIL", render_passed=False, renderer=renderer_name, reason=clean_log(f"PNG validation failed: {exc}"), pdf=pdf.name, pngs=[p.name for p in pngs])
    dimensions = {(x["width"], x["height"]) for x in raster}
    passed = pages == expected_pages and len(pngs) == expected_pages and len(dimensions) == 1 and all(x["nonblank"] for x in raster)
    return OrderedDict(status="PASS" if passed else "FAIL", render_passed=passed, renderer=renderer_name, png_backend=backend,
                       reason="Real PDF and per-page PNG exported; page counts, dimensions and nonblank raster checks passed" if passed else "Rendered page count/dimension/nonblank check failed",
                       pdf=pdf.name, pngs=[p.name for p in pngs], rendered_pages=pages, consistent_dimensions=len(dimensions) == 1, raster_checks=raster,
                       comparison_scope="PPTX/PDF page count plus PNG dimensions/nonblank pixels; not a claim of pixel-perfect or scientific equivalence")


def relative_output(path: Path | None, out: Path) -> str | None:
    if path is None:
        return None
    try:
        return path.resolve().relative_to(out.resolve()).as_posix()
    except ValueError:
        return path.name


def contract_result(ctx: dict, status: str, out: Path, deck: Path | None, evidence_path: Path | None,
                    audit: dict | None, render: dict | None, exceptions: list[dict], work: Path) -> OrderedDict:
    case = ctx["case"]
    contract = case.get("output_contract") or case.get("outputContract") or {}
    keys = list(contract) if isinstance(contract, dict) else list(contract) if isinstance(contract, list) else []
    previews = []
    if render and render.get("pdf"):
        previews.append(render["pdf"])
    previews.extend("previews/" + p if not str(p).startswith("previews/") else p for p in (render.get("pngs") if render else []))
    source_files = list((ctx.get("input_manifest") or {}).get("files", []))
    sources = OrderedDict(
        template=ctx["template"].name,
        starting_deck=ctx["starting"].name if ctx["starting"] else None,
        material="material.json" if ctx["material_path"].exists() else None,
        workorder="artifacts/slide-workorder.json" if ctx["workorder_path"].exists() else None,
        source_content=[f for f in source_files if f.get("role") == "source_content"],
        paper_pdfs=[f for f in source_files if f.get("role") == "paper_pdf"],
        create_images=[f for f in source_files if f.get("role") == "create_image"],
        files=source_files,
    )
    known = OrderedDict(
        case_id=case["case_id"], status=status,
        editable_source=deck.name if deck and deck.exists() else None,
        presentation=deck.name if deck and deck.exists() else None,
        deck=deck.name if deck and deck.exists() else None,
        pptx=deck.name if deck and deck.exists() else None,
        export_artifact=OrderedDict(pdf=render.get("pdf") if render else None, png=previews[1:] if render and render.get("pdf") else previews),
        export_artifacts=previews, render_preview=previews, previews=previews,
        content_map="evidence-map.json" if evidence_path and evidence_path.exists() else None,
        evidence_map="evidence-map.json" if evidence_path and evidence_path.exists() else None,
        compliance_checks="audit.json" if audit else None,
        audit="audit.json" if audit else None,
        exceptions=exceptions, errors=[x for x in exceptions if x.get("severity") == "error"],
        uncertainty=([x["message"] for x in exceptions if x.get("severity") == "warning"] +
                     ([render.get("reason", "Real rendering was not completed")] if render and not render.get("render_passed")
                      else ([] if render else ["Real rendering was not reached"]))),
        changes="change-log.json", change_log="change-log.json", versions="version-manifest.json",
        render=render or {"status": "SKIP", "render_passed": False, "reason": "not reached"},
        sources=sources,
    )
    result = OrderedDict()
    # Contract fields appear verbatim and first; standard extras follow.
    unresolved = []
    aliases = {"source": "editable_source", "output": "presentation", "artifacts": "export_artifacts",
               "contentmap": "content_map", "checks": "compliance_checks", "audit_trail": "change_log"}
    for key in keys:
        normalized = norm_key(key)
        selected = None
        found = False
        for candidate, value in known.items():
            if norm_key(candidate) == normalized:
                selected, found = value, True
                break
        if not found and normalized in aliases:
            selected, found = known[aliases[normalized]], True
        if not found:
            unresolved.append(key)
        result[key] = selected
    for key, value in known.items():
        if key not in result:
            result[key] = value
    result["output_contract_fields"] = keys
    result["output_contract_unresolved"] = unresolved
    result["output_contract_spec"] = contract
    result["run"] = OrderedDict(schema=SCHEMA, python=sys.version.split()[0], mode=ctx["mode"],
                                structure_passed=audit.get("structure_passed") if audit else False,
                                render_passed=bool(render and render.get("render_passed")))
    result["output_contract_complete"] = all(k in result for k in keys) and "case_id" in result and result["case_id"] == case["case_id"]
    return result


def safe_source_id(path: Path, inp: Path, digest: str) -> str:
    try:
        return path.resolve().relative_to(inp.resolve()).as_posix()
    except ValueError:
        # Do not disclose absolute/user-specific paths in result artifacts.
        return f"external/{digest[:12]}/{path.name}"


def referenced_source_paths(ctx: dict, plan: dict | None = None) -> list[tuple[Path, str, str]]:
    """Find existing local source-content, paper PDF, and create-image references."""
    inp = ctx["input"]
    documents = [("material", ctx.get("material")), ("workorder", ctx.get("workorder")), ("case", ctx.get("case"))]
    if plan is not None:
        documents.append(("plan", plan.get("slides", [])))
    found: OrderedDict[str, tuple[Path, str, str]] = OrderedDict()
    image_ext = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".svg"}
    text_ext = {".md", ".markdown", ".txt"}

    def visit(value: Any, pointer: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                visit(child, f"{pointer}.{key}")
        elif isinstance(value, list):
            for i, child in enumerate(value):
                visit(child, f"{pointer}[{i}]")
        elif isinstance(value, str) and value.strip() and "://" not in value:
            suffix = Path(value.strip()).suffix.lower()
            if suffix == ".pdf":
                kind = "paper_pdf"
            elif suffix in image_ext:
                kind = "create_image"
            elif suffix in text_ext and norm_key(pointer) in {
                    "sourcecontent", "contentpath", "textpath", "sourcefile", "sourcepath",
                    "papercontent", "researchcontent"}:
                kind = "source_content"
            else:
                return
            path = resolve_path(value, [inp, inp / "artifacts"])
            if path is None or not path.is_file():
                return
            key = str(path.resolve())
            # Retain the first deterministic JSON pointer for a deduplicated file.
            found.setdefault(key, (path, pointer, kind))

    for label, document in documents:
        visit(document, label)
    return list(found.values())


def input_manifest(ctx: dict, plan: dict | None = None) -> dict:
    core = [(ctx["case_path"], "case"), (ctx["template"], "template")]
    if ctx["starting"]:
        core.append((ctx["starting"], "starting_deck"))
    for path, role in ((ctx["material_path"], "material"), (ctx["workorder_path"], "workorder")):
        if path.exists():
            core.append((path, role))
    entries: OrderedDict[str, dict] = OrderedDict()
    for path, role in core:
        digest = sha256(path)
        source_id = safe_source_id(path, ctx["input"], digest)
        entries[str(path.resolve())] = OrderedDict(
            name=path.name, source_id=source_id, path=source_id, role=role,
            sha256=digest, bytes=path.stat().st_size)
    for path, pointer, role in referenced_source_paths(ctx, plan):
        key = str(path.resolve())
        digest = sha256(path)
        if key in entries:
            entries[key].setdefault("also_referenced_as", []).append(pointer)
            continue
        source_id = safe_source_id(path, ctx["input"], digest)
        entries[key] = OrderedDict(
            name=path.name, source_id=source_id, path=source_id, role=role,
            reference=pointer, sha256=digest, bytes=path.stat().st_size)
    manifest = OrderedDict(schema=SCHEMA + "/inputs", case_id=ctx["case"]["case_id"],
                           files=list(entries.values()))
    ctx["input_manifest"] = manifest
    return manifest


def failure_context(args: argparse.Namespace) -> dict | None:
    """Recover case identity/contract even when a later required input is absent."""
    try:
        inp = Path(args.input).expanduser().resolve()
        case_path = Path(args.case).expanduser() if args.case else inp / "case.json"
        case = read_json(case_path)
        template = Path(args.template).expanduser() if args.template else inp / "target-template.pptx"
        starting = Path(args.starting_deck).expanduser() if args.starting_deck else inp / "starting-deck.pptx"
        return {"case": case, "template": template, "starting": starting if starting.exists() else None,
                "material_path": inp / "material.json", "workorder_path": inp / "artifacts" / "slide-workorder.json",
                "mode": str(case.get("mode", "unknown"))}
    except Exception:
        return None


def save_failure(work: Path, out: Path, ctx: dict | None, exc: Exception, owned_output: bool) -> Path:
    if isinstance(exc, PipelineError):
        row = issue(exc.code, exc.message, "error", detail=exc.detail)
    else:
        row = issue("UNHANDLED_PIPELINE_ERROR", str(exc), "error", traceback=traceback.format_exc()[-3000:])
    if ctx:
        result = contract_result(ctx, "failed", out, out / "presentation.pptx", None, None, None, [row], work)
    else:
        result = OrderedDict(case_id=None, status="failed", exceptions=[row], uncertainty=[], changes=[],
                             render={"status": "SKIP", "render_passed": False, "reason": "pipeline did not reach export"})
    target = out / "result.json" if owned_output else work / "result.failure.json"
    write_json(target, result)
    return target


def stage_plan(args: argparse.Namespace) -> int:
    work = Path(args.work).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    ctx = load_inputs(args)
    plan = make_plan(ctx)
    write_json(work / "content-plan.json", plan)
    write_json(work / "input-manifest.json", input_manifest(ctx, plan))
    print(f"plan: {len(plan['slides'])} slides -> {work / 'content-plan.json'}", file=sys.stderr)
    return 2 if any(x.get("severity") == "error" for x in plan["exceptions"]) else 0


def stage_run(args: argparse.Namespace) -> int:
    work = Path(args.work).expanduser().resolve()
    out = Path(args.output).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    if out.exists() and any(out.iterdir()):
        ctx = None
        try:
            ctx = load_inputs(args)
        except Exception:
            ctx = failure_context(args)
        exc = PipelineError("OUTPUT_NOT_EMPTY", "Refusing to overwrite a non-empty output directory; choose a new output path")
        target = save_failure(work, out, ctx, exc, False)
        print(f"error: {exc}; failure record: {target}", file=sys.stderr)
        return 5
    out.mkdir(parents=True, exist_ok=True)
    owned = True
    ctx = None
    deck = out / "presentation.pptx"
    try:
        ctx = load_inputs(args)
        # Early honest result: even interruption leaves contract-shaped state.
        initial = []
        write_json(out / "result.json", contract_result(ctx, "running", out, None, None, None, None, initial, work))
        edited_plan = bool(args.plan or args.reuse_plan)
        if args.plan:
            plan = read_json(Path(args.plan).expanduser())
        elif (work / "content-plan.json").exists() and args.reuse_plan:
            plan = read_json(work / "content-plan.json")
        else:
            plan = make_plan(ctx)
        if edited_plan:
            validate_edited_plan(ctx, plan)
        write_json(work / "content-plan.json", plan)
        # Include images introduced by a reviewed create-mode plan as well as
        # source files referenced directly by material/case/workorder.
        manifest = input_manifest(ctx, plan)
        write_json(work / "input-manifest.json", manifest)
        evidence, build_exceptions = build_deck(ctx, plan, deck)
        write_json(out / "evidence-map.json", evidence)
        audit = audit_deck(ctx, plan, evidence, deck)
        all_exceptions = build_exceptions + audit["exceptions"]
        # De-duplicate repeated audit/build findings without hiding occurrences.
        audit["exceptions"] = all_exceptions
        audit["structure_passed"] = not any(x.get("severity") == "error" for x in all_exceptions)
        write_json(out / "audit.json", audit)
        render = render_deck(deck, out, work, len(plan["slides"]), args.no_render, args.renderer)
        if render["status"] == "FAIL":
            all_exceptions.append(issue("RENDER_EXPORT_FAILED", render.get("reason") or "render failed", "error"))
        write_json(out / "render-report.json", render)
        changes = []
        for spec in plan["slides"]:
            changes.append(OrderedDict(slide=spec["plan_index"], source_slide=spec.get("source_slide"),
                                       continuation=spec.get("continuation", False), layout_requested=spec.get("layout_name"),
                                       action="mapped all source objects to target package; regenerated footer/page field; theme typefaces applied",
                                       evidence=spec.get("evidence") or [], notes="See presentation notes and evidence-map.json"))
        write_json(out / "change-log.json", OrderedDict(schema=SCHEMA + "/changes", slides=changes,
                                                        global_changes=["Target PPTX used as package base", "No full-slide rasterization",
                                                                        "Images uniform-fit; no new crop", "Text split before shrink; 14pt minimum policy"]))
        write_json(out / "deviations.json", OrderedDict(exceptions=all_exceptions,
                                                         compression_suggestions=[x for x in all_exceptions if x["code"] in {"TEXT_OVERFLOW_RISK", "SLIDE_LIMIT_CONTENT_DROP"}]))
        hashes = OrderedDict(schema=SCHEMA + "/versions",
                             pipeline={"file": "scripts/adapt.py", "sha256": sha256(Path(__file__).resolve())},
                             inputs=manifest["files"], outputs=[])
        for p in sorted(out.rglob("*")):
            if p.is_file() and p.name not in {"result.json", "version-manifest.json"}:
                hashes["outputs"].append({"path": p.relative_to(out).as_posix(), "sha256": sha256(p), "bytes": p.stat().st_size})
        hashes["rollback"] = {"starting_deck": ctx["starting"].name if ctx["starting"] else None,
                              "starting_deck_sha256": sha256(ctx["starting"]) if ctx["starting"] else None,
                              "target_template_sha256": sha256(ctx["template"]),
                              "procedure": "Inputs are immutable. Restore from starting-deck or rerun into a new output directory; never overwrite this run."}
        write_json(out / "version-manifest.json", hashes)
        errors = [x for x in all_exceptions if x.get("severity") == "error"]
        status = "failed" if not deck.exists() else "complete" if not errors and render.get("render_passed") else "partial"
        result = contract_result(ctx, status, out, deck, out / "evidence-map.json", audit, render, all_exceptions, work)
        write_json(out / "result.json", result)
        print(f"run: {status}; slides={len(plan['slides'])}; errors={len(errors)}; render={render['status']}", file=sys.stderr)
        return 2 if errors else 0
    except Exception as exc:
        if ctx is None:
            ctx = failure_context(args)
        target = save_failure(work, out, ctx, exc, owned)
        print(f"error: {exc}; failure record: {target}", file=sys.stderr)
        return 2


def stage_verify(args: argparse.Namespace) -> int:
    work = Path(args.work).expanduser().resolve()
    out = Path(args.output).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    ctx = load_inputs(args)
    plan_path = Path(args.plan).expanduser() if args.plan else work / "content-plan.json"
    plan = read_json(plan_path)
    evidence = read_json(out / "evidence-map.json")
    audit = audit_deck(ctx, plan, evidence, out / "presentation.pptx")
    write_json(work / "reread-audit.json", audit)
    errors = [x for x in audit["exceptions"] if x.get("severity") == "error"]
    print(f"verify: slides={audit['slide_count']}; errors={len(errors)} -> {work / 'reread-audit.json'}", file=sys.stderr)
    return 2 if errors else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="adapt", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--input", default="/input")
        p.add_argument("--work", default="/app/work")
        p.add_argument("--output", default="/app/output")
        p.add_argument("--case")
        p.add_argument("--template")
        p.add_argument("--starting-deck")
        p.add_argument("--plan")
        if name == "run":
            p.add_argument("--reuse-plan", action="store_true")
            p.add_argument("--no-render", action="store_true")
            p.add_argument("--renderer", help="Optional soffice executable or 'powerpoint'/'com'/'wps'")
        p.set_defaults(func={"plan": stage_plan, "run": stage_run, "verify": stage_verify}[name])
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
