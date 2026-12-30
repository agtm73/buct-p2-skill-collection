#!/usr/bin/env python3
"""Deterministic, evidence-bound academic PPTX generation and local editing.

Stages:
  prepare   actual case/material/workorder -> pages, assets, editable plan, early result
  finish    corrected plan -> PPTX, independent verification, real export if available
  run       prepare + finish (one shot)
  verify    independently read a finished PPTX and write verification JSON
  rollback  restore the exact starting deck recorded by an edit run

No command installs dependencies or overwrites a previous run's files.  Paths in
this program are runtime inputs; the Skill itself contains no machine-specific
resource paths.
"""
from __future__ import annotations

import argparse
import copy
import datetime as _datetime
import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

SCHEMA = "evidence-slides/1.0"
EMU = 914400
PUBLIC_FIELDS = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]
CAPTION_RE = re.compile(
    r"(?im)^\s*(?P<kind>Figure|Fig\.|Table)\s+(?P<num>\d+)\s*(?P<punct>[:.])\s*(?P<caption>[^\n]{3,300})"
)
NUMBER_RE = re.compile(
    r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?:\s*(?:%|percent|ms|µs|μs|ns|ps|s|Hz|kHz|MHz|GHz|nm|µm|μm|mm|cm|km|mM|µM|μM|MPa|GPa|kPa|Pa|keV|MeV|GeV|eV|eV|mV|kV|V|mA|A|mW|kW|W|kJ|J|mg|kg|g|K|°C|dB|GB|MB|KB|tokens?|layers?|epochs?))?(?![\w])",
    re.IGNORECASE,
)
SECTION_WORDS = {
    "abstract": "abstract", "introduction": "introduction", "background": "background",
    "method": "method", "methods": "method", "methodology": "method", "approach": "method",
    "experiments": "experiments", "experiment": "experiments", "results": "results",
    "result": "results", "discussion": "discussion", "limitations": "limitations",
    "limitation": "limitations", "conclusion": "conclusion", "conclusions": "conclusion",
}


class PipelineError(RuntimeError):
    """An expected input, output-safety, or artifact failure."""


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def read_json(path: Path):
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise PipelineError(f"required JSON not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PipelineError(f"invalid JSON {path}: {exc}") from exc


def json_bytes(data) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_json_new(path: Path, data, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json_bytes(data)
    if path.exists() and not replace:
        raise PipelineError(f"refusing to overwrite existing output: {path}")
    if replace:
        tmp = path.with_name(path.name + ".tmp")
        if tmp.exists():
            raise PipelineError(f"temporary output already exists: {tmp}")
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    else:
        with path.open("xb") as handle:
            handle.write(payload)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def copy_new(source: Path, target: Path) -> None:
    if target.exists():
        raise PipelineError(f"refusing to overwrite existing output: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst)


def norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def sentences(text: str) -> list[str]:
    clean = norm_text(text)
    if not clean:
        return []
    return [s.strip() for s in re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9\u4e00-\u9fff(])", clean) if len(s.strip()) > 2]


def trim(text: str, limit: int) -> str:
    text = norm_text(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    word = cut.rfind(" ")
    if word > int(limit * 0.65):
        cut = cut[:word]
    return cut.rstrip(" ,;:.-") + "…"


def safe_get(mapping: dict, keys: tuple[str, ...], default=None):
    """Breadth-first exact-key lookup; never traverses request/future collections."""
    queue = [mapping]
    seen = set()
    while queue:
        current = queue.pop(0)
        if not isinstance(current, dict) or id(current) in seen:
            continue
        seen.add(id(current))
        for key in keys:
            if key in current and current[key] not in (None, ""):
                return current[key]
        for key, value in current.items():
            if key.lower() in {"requests", "future_requests", "future", "output_contract"}:
                continue
            if isinstance(value, dict):
                queue.append(value)
    return default


def as_int(value, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        match = re.search(r"\d+", value)
        if match:
            return int(match.group())
    return default


def as_minutes(value, default: float = 10.0) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0.5, float(value))
    if isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value)
        if match:
            return max(0.5, float(match.group()))
    return default


def contract_fields(case: dict) -> list[str]:
    contract = case.get("output_contract", case.get("outputContract", PUBLIC_FIELDS))
    if isinstance(contract, list):
        return [str(k) for k in contract]
    if isinstance(contract, dict):
        if isinstance(contract.get("fields"), list):
            return [str(k) for k in contract["fields"]]
        return list(contract.keys())
    return list(PUBLIC_FIELDS)


def original_case_id(case: dict):
    if "case_id" in case:
        return case["case_id"]
    if "id" in case:
        return case["id"]
    if "caseId" in case:
        return case["caseId"]
    raise PipelineError("case.json has no case_id (or explicit id/caseId fallback)")


def resolve_ref(root: Path, value) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        candidate = candidate.resolve()
        candidate.relative_to(root.resolve())
    except (ValueError, OSError):
        return None
    return candidate if candidate.is_file() else None


def collect_refs(payload, suffixes: set[str]) -> list[str]:
    found: list[str] = []
    blocked = {"requests", "future_requests", "future", "output_contract"}
    def walk(value, key=""):
        if isinstance(value, dict):
            for k, v in value.items():
                if k.lower() not in blocked:
                    walk(v, k)
        elif isinstance(value, list) and key.lower() not in blocked:
            for item in value:
                walk(item, key)
        elif isinstance(value, str) and PurePosixPath(value.replace("\\", "/")).suffix.lower() in suffixes:
            if value not in found:
                found.append(value)
    walk(payload)
    return found


def discover_file(root: Path, payloads: list[dict], suffixes: set[str], canonical: list[str], keyword: str | None = None) -> Path | None:
    refs: list[str] = []
    for payload in payloads:
        for ref in collect_refs(payload, suffixes):
            if keyword and keyword not in ref.lower() and len(payloads) > 0:
                # Keyword filtering is applied only when a keyword-specific reference exists.
                pass
            if ref not in refs:
                refs.append(ref)
    if keyword:
        specific = [r for r in refs if keyword in r.lower()]
        if specific:
            refs = specific + [r for r in refs if r not in specific]
    for ref in refs:
        path = resolve_ref(root, ref)
        if path:
            return path
    for name in canonical:
        path = root / name
        if path.is_file():
            return path.resolve()
    return None


def find_template(root: Path, payloads: list[dict]) -> Path | None:
    refs = []
    for payload in payloads:
        refs.extend(collect_refs(payload, {".pptx"}))
    ordered = [r for r in refs if "target-template" in r.lower() or "template" in r.lower()]
    for ref in ordered + [r for r in refs if r not in ordered and "starting" not in r.lower()]:
        path = resolve_ref(root, ref)
        if path:
            return path
    for name in ("target-template.pptx", "artifacts/target-template.pptx", "template.pptx"):
        if (root / name).is_file():
            return (root / name).resolve()
    return None


def find_starting(root: Path, payloads: list[dict]) -> Path | None:
    refs = []
    for payload in payloads:
        refs.extend(collect_refs(payload, {".pptx"}))
    for ref in [r for r in refs if "starting" in r.lower() or "start-deck" in r.lower()]:
        path = resolve_ref(root, ref)
        if path:
            return path
    for name in ("starting-deck.pptx", "artifacts/starting-deck.pptx"):
        if (root / name).is_file():
            return (root / name).resolve()
    return None


def load_context(root: Path) -> dict:
    case_path = root / "case.json"
    case = read_json(case_path)
    material_path = root / "material.json"
    workorder_path = root / "artifacts" / "slide-workorder.json"
    material = read_json(material_path) if material_path.is_file() else {}
    workorder = read_json(workorder_path) if workorder_path.is_file() else {}
    if not workorder_path.is_file() and isinstance(case.get("slide_workorder"), dict):
        workorder = case["slide_workorder"]
    payloads = [workorder, material, case]
    paper = discover_file(root, payloads, {".pdf", ".txt", ".md"}, ["paper.pdf", "paper.txt", "source.pdf", "source.txt"])
    template = find_template(root, payloads)
    starting = find_starting(root, payloads)
    mode_raw = str(safe_get(workorder, ("mode", "task_mode"), safe_get(case, ("mode", "task_mode"), "create"))).lower()
    if mode_raw in {"new", "generate", "generation", "build", "from_scratch"}:
        mode_raw = "create"
    if mode_raw in {"update", "revise", "revision", "local_edit"}:
        mode_raw = "edit"
    if mode_raw in {"adaptation", "adapt_template"}:
        mode_raw = "adapt"
    if mode_raw not in {"create", "edit", "adapt"}:
        raise PipelineError(f"unsupported mode: {mode_raw}")
    if not paper and not isinstance(material.get("paper_text"), str):
        raise PipelineError("no actual paper PDF/text resolved from current case/material/workorder")
    if mode_raw in {"edit", "adapt"} and not starting:
        raise PipelineError(f"mode {mode_raw} requires actual starting-deck.pptx")
    requested = safe_get(workorder, ("slide_count", "total_slides", "num_slides", "number_of_slides", "max_slides"),
                           safe_get(case, ("slide_count", "total_slides", "num_slides", "number_of_slides", "max_slides"), None))
    default_count = 8
    if starting:
        try:
            from pptx import Presentation
            default_count = len(Presentation(str(starting)).slides)
        except Exception as exc:
            raise PipelineError(f"cannot open starting deck: {exc}") from exc
    slide_count = as_int(requested, default_count)
    if slide_count < 1 or slide_count > 100:
        raise PipelineError(f"slide count outside supported 1..100: {slide_count}")
    minutes = as_minutes(safe_get(workorder, ("time_minutes", "duration_minutes", "presentation_minutes", "time", "duration"),
                                  safe_get(case, ("time_minutes", "duration_minutes", "presentation_minutes"), 10)))
    language = str(safe_get(workorder, ("language", "lang"), safe_get(case, ("language", "lang"), "en"))).lower()
    language = "zh" if language.startswith("zh") or "中文" in language else "en"
    preservation = safe_get(workorder, ("source_preservation", "preserve_source", "source_preservation_rules", "preservation"),
                              safe_get(case, ("source_preservation", "preserve_source", "source_preservation_rules"), "full-source"))
    return {
        "root": root, "case_path": case_path, "material_path": material_path,
        "workorder_path": workorder_path, "case": case, "material": material,
        "material_present": material_path.is_file(), "workorder_present": workorder_path.is_file() or isinstance(case.get("slide_workorder"), dict),
        "workorder": workorder, "paper": paper, "template": template, "starting": starting,
        "mode": mode_raw, "slide_count": slide_count, "minutes": minutes,
        "audience": safe_get(workorder, ("audience", "target_audience"), safe_get(case, ("audience", "target_audience"), "research audience")),
        "language": language, "source_preservation": preservation,
        "case_id": original_case_id(case), "contract_fields": contract_fields(case),
    }


def split_text_pages(raw: str) -> list[str]:
    marker = re.compile(r"(?im)^\s*=====\s*PAGE\s+(\d+)\s*=====\s*$")
    matches = list(marker.finditer(raw))
    if matches:
        pages = []
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
            pages.append(raw[match.end():end].strip("\n"))
        return pages
    parts = raw.split("\f")
    if parts and not parts[-1].strip():
        parts.pop()
    return [p.strip("\n") for p in parts if p.strip()]


def extract_pages(context: dict, work: Path) -> dict:
    source = context["paper"]
    pages: list[str] = []
    metadata_title = None
    backend = ""
    if source is None:
        raw = context["material"]["paper_text"]
        pages = split_text_pages(raw)
        backend = "material.paper_text"
        source_name = "material.json#paper_text"
        source_hash = sha256_bytes(raw.encode("utf-8"))
    elif source.suffix.lower() in {".txt", ".md"}:
        raw = source.read_text(encoding="utf-8", errors="strict")
        pages = split_text_pages(raw)
        backend = "text"
        source_name = str(source)
        source_hash = sha256_file(source)
    else:
        source_name = str(source)
        source_hash = sha256_file(source)
        errors = []
        try:
            import fitz
            with fitz.open(str(source)) as doc:
                pages = [page.get_text("text") for page in doc]
                metadata_title = (doc.metadata or {}).get("title") or None
            backend = "pymupdf"
        except Exception as exc:
            errors.append(f"pymupdf: {exc}")
        if not any(p.strip() for p in pages):
            exe = shutil.which("pdftotext")
            if exe:
                with tempfile.TemporaryDirectory(dir=str(work)) as tmp:
                    target = Path(tmp) / "paper.txt"
                    proc = subprocess.run([exe, "-layout", "-enc", "UTF-8", str(source), str(target)], capture_output=True, text=True, timeout=90)
                    if proc.returncode == 0:
                        pages = split_text_pages(target.read_text(encoding="utf-8", errors="replace"))
                        backend = "pdftotext"
                    else:
                        errors.append(f"pdftotext: {proc.stderr[:300]}")
            else:
                errors.append("pdftotext: unavailable")
        if not any(p.strip() for p in pages):
            raise PipelineError("no usable PDF text; OCR is required before this deterministic stage: " + " | ".join(errors))
    if not pages:
        raise PipelineError("paper contains no page-delimited text")
    payload = {
        "schema": SCHEMA + "/pages", "source": source_name, "source_sha256": source_hash,
        "backend": backend, "metadata_title": metadata_title, "page_count": len(pages),
        "pages": [{"page": i + 1, "text": text} for i, text in enumerate(pages)],
    }
    write_json_new(work / "pages.json", payload)
    (work / "source-text.txt").write_text("\n\n".join(f"===== PAGE {i+1} =====\n{p['text']}" for i, p in enumerate(payload["pages"])), encoding="utf-8")
    return payload


def detect_sections(page_rows: list[dict]) -> list[dict]:
    found = []
    for row in page_rows:
        for line in row["text"].splitlines():
            clean = norm_text(line).strip(" .:")
            match = re.match(r"^(?:\d+(?:\.\d+)*\s+)?([A-Za-z]+)$", clean)
            if match and match.group(1).lower() in SECTION_WORDS:
                found.append({"page": row["page"], "key": SECTION_WORDS[match.group(1).lower()], "heading": clean})
    return found


def section_text(page_rows: list[dict], sections: list[dict], keys: tuple[str, ...]) -> tuple[str, int, str]:
    matching = [s for s in sections if s["key"] in keys]
    if matching:
        start = matching[0]
        next_page = min([s["page"] for s in sections if s["page"] > start["page"]] or [10**9])
        selected = [r for r in page_rows if start["page"] <= r["page"] < next_page]
        text = "\n".join(r["text"] for r in selected)
        aliases = "|".join(re.escape(word) for word in SECTION_WORDS)
        wanted = "|".join(re.escape(key) for key in keys)
        heading = rf"^\s*(?:\d+(?:\.\d+)*\s+)?(?:{wanted})\s*$"
        match = re.search(rf"(?ims){heading}\s*\n?(.*?)(?=^\s*(?:\d+(?:\.\d+)*\s+)?(?:{aliases})\s*$|\Z)", text)
        if match:
            text = match.group(1)
        elif keys == ("abstract",):
            match = re.search(r"(?is)abstract\s*[.:]?\s*(.*?)(?:\n\s*(?:1\s+)?introduction\b|$)", text)
            if match:
                text = match.group(1)
        return text, start["page"], start["key"]
    for row in page_rows:
        for line in row["text"].splitlines():
            clean = norm_text(line)
            for key in keys:
                if clean.lower().startswith(key):
                    return row["text"], row["page"], key
    return "", 1, keys[0]


def collect_captions(page_rows: list[dict]) -> list[dict]:
    result = []
    seen = set()
    for row in page_rows:
        for match in CAPTION_RE.finditer(row["text"]):
            kind = "table" if match.group("kind").lower() == "table" else "figure"
            label = ("Table " if kind == "table" else "Figure ") + match.group("num")
            key = (kind, match.group("num"))
            if key in seen:
                continue
            seen.add(key)
            result.append({
                "id": f"{kind}-{match.group('num')}-p{row['page']}", "kind": kind,
                "label": label, "number": match.group("num"), "page": row["page"],
                "caption": norm_text(match.group("caption")), "available": False,
                "reason": "PDF region extraction has not run",
            })
    return result


def find_reference(page_rows: list[dict], candidate: dict) -> dict | None:
    pattern = re.compile(rf"\b(?:Figure|Fig\.|Table)\s*{candidate['number']}\b", re.I)
    for row in page_rows:
        for sentence in sentences(row["text"]):
            if pattern.search(sentence) and not re.match(r"^(?:Figure|Fig\.|Table)\s*\d+\s*[:.]", sentence, re.I):
                return {"page": row["page"], "section": "body", "quote": sentence}
    return None


def caption_line_rect(page, candidate: dict):
    pattern = re.compile(rf"^(?:Figure|Fig\.|Table)\s*{candidate['number']}\s*[:.]", re.I)
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            text = norm_text("".join(span.get("text", "") for span in line.get("spans", [])))
            if pattern.match(text):
                import fitz
                return fitz.Rect(line["bbox"])
    return None


def extract_pdf_assets(context: dict, work: Path, candidates: list[dict]) -> list[dict]:
    source = context["paper"]
    if not source or source.suffix.lower() != ".pdf":
        for candidate in candidates:
            candidate["reason"] = "text-only source has no PDF pixels; use a supplied source image or sourced editable data"
        return candidates
    try:
        import fitz
    except Exception:
        for candidate in candidates:
            candidate["reason"] = "PyMuPDF unavailable; no figure pixels extracted"
        return candidates
    try:
        with fitz.open(str(source)) as doc:
            for candidate in candidates:
                page = doc[candidate["page"] - 1]
                cap = caption_line_rect(page, candidate)
                if cap is None:
                    candidate["reason"] = "caption bounding box not found"
                    continue
                clip = None
                image_rects = []
                for image in page.get_images(full=True):
                    try:
                        for rect in page.get_image_rects(image[0]):
                            if rect.y1 <= cap.y0 + 4 and cap.y0 - rect.y1 < 360 and rect.get_area() > 100:
                                image_rects.append(rect)
                    except Exception:
                        continue
                if image_rects:
                    chosen = max(image_rects, key=lambda r: r.get_area())
                    clip = chosen | cap
                else:
                    # Vector figures are copied as a real PDF region, never redrawn from guessed data.
                    clip = fitz.Rect(30, max(0, cap.y0 - 235), page.rect.width - 30, min(page.rect.height, cap.y1 + 5))
                clip = clip & page.rect
                if clip.width < 20 or clip.height < 20:
                    candidate["reason"] = "degenerate PDF crop"
                    continue
                relative = Path("assets") / f"{candidate['id']}.png"
                target = work / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise PipelineError(f"asset output already exists: {target}")
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip, alpha=False)
                pix.save(str(target))
                candidate.update({
                    "available": True, "path": relative.as_posix(), "sha256": sha256_file(target),
                    "crop_pdf_points": [round(v, 3) for v in (clip.x0, clip.y0, clip.x1, clip.y1)],
                    "transform": "PDF page region rasterized at 2x; aspect ratio preserved on slide",
                    "source_sha256": sha256_file(source), "reason": None,
                })
    except PipelineError:
        raise
    except Exception as exc:
        for candidate in candidates:
            if not candidate["available"]:
                candidate["reason"] = f"PDF region extraction failed: {exc}"
    return candidates


def pick_title(page_rows: list[dict], metadata_title: str | None) -> tuple[str, str]:
    if metadata_title and 8 <= len(metadata_title.strip()) <= 200 and not metadata_title.lower().startswith("microsoft word"):
        title = norm_text(metadata_title)
    else:
        lines = [norm_text(x) for x in (page_rows[0]["text"] if page_rows else "").splitlines() if norm_text(x)]
        scored = []
        for i, line in enumerate(lines[:15]):
            if 8 <= len(line) <= 190 and not re.search(r"@|arxiv|doi|abstract|university|department|https?://", line, re.I) and not re.fullmatch(r"[\d\s.,/–-]+", line):
                score = (5 if 3 <= len(line.split()) <= 22 else 0) + max(0, 5 - i)
                scored.append((score, -i, line))
        title = max(scored)[2] if scored else "Untitled source"
    first_text = page_rows[0]["text"] if page_rows else ""
    lines = [norm_text(x) for x in first_text.splitlines()]
    authors = ""
    if title in lines:
        for line in lines[lines.index(title) + 1: lines.index(title) + 5]:
            if line and not re.search(r"abstract|arxiv|doi|https?://|\d{4}", line, re.I):
                authors = line
                break
    return title, authors


def evidence(page: int, section: str, quote: str, **extra) -> dict:
    item = {"type": "source_quote", "page": page, "section": section, "quote": norm_text(quote)}
    item.update(extra)
    return item


def source_only_evidence(slide_index: int, texts: list[str]) -> dict:
    """Identify preserved starting-deck content without inventing paper support."""
    return {
        "type": "source_only", "source": "starting_deck", "source_slide": slide_index,
        "section": "starting_deck", "quote": norm_text("\n".join(texts)),
    }


def first_claim(text: str, page: int, section: str, prefer_numbers: bool = False) -> tuple[str, dict] | None:
    candidates = [s for s in sentences(text) if 20 <= len(s) <= 420 and not CAPTION_RE.match(s)]
    if prefer_numbers:
        candidates = [s for s in candidates if NUMBER_RE.search(s)] + [s for s in candidates if not NUMBER_RE.search(s)]
    if not candidates:
        return None
    claim = candidates[0]
    return claim, evidence(page, section, claim)


def allocate_times(slides: list[dict], minutes: float) -> None:
    weights = [0.75 if s["kind"] == "title" else 1.25 if s["kind"] in {"figure", "table", "chart"} else 1.0 for s in slides]
    total_seconds = int(round(minutes * 60))
    raw = [total_seconds * w / sum(weights) for w in weights]
    values = [int(x) for x in raw]
    remainder = total_seconds - sum(values)
    order = sorted(range(len(slides)), key=lambda i: (-(raw[i] - values[i]), i))
    for i in order[:remainder]:
        values[i] += 1
    for slide, seconds in zip(slides, values):
        slide["time_seconds"] = seconds


def speaker_notes(slide: dict, context: dict) -> str:
    page_values = sorted({e.get("page") for e in slide.get("evidence", []) if isinstance(e.get("page"), int)})
    pages = ", ".join(str(p) for p in page_values) or "the cited source"
    role = slide.get("role", slide["kind"])
    if context["language"] == "zh":
        role_hint = {
            "title": "交代听众、时长和汇报路线，不朗读标题。",
            "question": "先解释为什么这个问题值得研究，再引出下一页的方法。",
            "method": "强调输入、关键步骤与评价判据之间的因果关系。",
            "result": "先给结论，再指出证据中支撑结论的细节，避免逐项念图。",
            "limitations": "主动区分作者证据与尚未验证的外推。",
            "conclusion": "收束为问题—方法—证据—边界，并提出讨论问题。",
        }.get(role, "解释这一页在论证链中的作用，不复述页面。")
        return f"过渡与讲法：{role_hint}本页分配 {slide['time_seconds']} 秒。若被追问细节，回到原文第 {pages} 页核对；不把口头解释说成论文新增结论。"
    role_hint = {
        "title": "Frame the audience, time budget and route instead of reading the title.",
        "question": "Explain why the problem matters, then use that gap to introduce the method.",
        "method": "Connect the input, decisive steps and evaluation criterion rather than listing them mechanically.",
        "result": "State the takeaway first, then point to the exact visual detail that supports it.",
        "limitations": "Separate the authors' evidence from extrapolations that remain untested.",
        "conclusion": "Close the problem-method-evidence-boundary arc and invite a focused question.",
    }.get(role, "Explain this page's role in the argument rather than repeating its text.")
    return f"Transition and delivery: {role_hint} Budget {slide['time_seconds']} seconds. If challenged, return to source page {pages}; do not present oral interpretation as a new result from the paper."


def make_slide(index: int, kind: str, role: str, title: str, claim: str, anchors: list[dict], **extra) -> dict:
    slide = {
        "index": index, "kind": kind, "role": role, "title": trim(title, 110),
        "claim": claim, "bullets": [], "evidence": anchors, "notes": "",
    }
    slide.update(extra)
    return slide


def draft_create_plan(context: dict, pages_data: dict, candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    rows = pages_data["pages"]
    sections = detect_sections(rows)
    title, authors = pick_title(rows, pages_data.get("metadata_title"))
    abstract, ap, asec = section_text(rows, sections, ("abstract",))
    if not abstract:
        abstract, ap, asec = section_text(rows, sections, ("introduction", "background"))
    method, mp, msec = section_text(rows, sections, ("method", "experiments"))
    results, rp, rsec = section_text(rows, sections, ("results", "discussion"))
    limits, lp, lsec = section_text(rows, sections, ("limitations", "discussion"))
    conclusion, cp, csec = section_text(rows, sections, ("conclusion",))
    target = context["slide_count"]
    exceptions = []
    slides = [make_slide(1, "title", "title", title, authors, [evidence(1, "title", title)])]
    if target >= 3:
        picked = first_claim(abstract, ap, asec)
        if picked:
            slides.append(make_slide(0, "content", "question", trim(picked[0], 88), picked[0], [picked[1]]))
    if target >= 4:
        picked = first_claim(method, mp, msec)
        if picked:
            slides.append(make_slide(0, "content", "method", trim(picked[0], 88), picked[0], [picked[1]]))
    result_candidates = []
    for candidate in candidates:
        ref = find_reference(rows, candidate)
        anchors = [evidence(candidate["page"], candidate["kind"], candidate["caption"], figure=candidate["label"])]
        if ref:
            anchors.append(ref)
        claim = ref["quote"] if ref else candidate["caption"]
        if candidate["available"]:
            result_candidates.append(make_slide(0, candidate["kind"], "result", trim(claim, 88), claim, anchors,
                                                asset_id=candidate["id"], figure_label=candidate["label"], caption=candidate["caption"]))
        else:
            # A text-only evidence page can remain useful, but it is explicitly degraded and never a figure frame.
            result_candidates.append(make_slide(0, "content", "result", trim(claim, 88), claim, anchors,
                                                requested_kind=candidate["kind"], requested_asset_id=candidate["id"],
                                                degraded=True, degradation_reason=candidate["reason"]))
    if results:
        used = {id(c) for c in result_candidates}
        for sent in sentences(results):
            if len(sent) < 25 or CAPTION_RE.match(sent) or any(sent in c["claim"] for c in result_candidates):
                continue
            result_candidates.append(make_slide(0, "content", "result", trim(sent, 88), sent, [evidence(rp, rsec, sent)]))
            if len(result_candidates) >= 12:
                break
    reserve_limit = target >= 6 and bool(first_claim(limits, lp, lsec))
    reserve_conclusion = target >= 2
    remaining = target - len(slides) - int(reserve_limit) - int(reserve_conclusion)
    selected = result_candidates[:max(0, remaining)]
    slides.extend(selected)
    for candidate in result_candidates[max(0, remaining):]:
        if candidate.get("degraded"):
            exceptions.append({"code": "figure_slot_omitted", "message": f"{candidate.get('requested_asset_id')} omitted by slide budget", "severity": "warning"})
    if reserve_limit:
        picked = first_claim(limits, lp, lsec)
        slides.append(make_slide(0, "content", "limitations", trim(picked[0], 88), picked[0], [picked[1]]))
    if reserve_conclusion:
        picked = first_claim(conclusion, cp, csec) or first_claim(abstract, ap, asec)
        if picked:
            slides.append(make_slide(0, "content", "conclusion", trim(picked[0], 88), picked[0], [picked[1]]))
    # Fill small gaps with distinct source sentences, never invented text.
    if len(slides) < target:
        existing = {s["claim"] for s in slides}
        extras = []
        for row in rows:
            for sent in sentences(row["text"]):
                if len(sent) >= 25 and sent not in existing and not CAPTION_RE.match(sent):
                    extras.append(make_slide(0, "content", "result", trim(sent, 88), sent, [evidence(row["page"], "body", sent)]))
                    existing.add(sent)
        insert_at = max(1, len(slides) - int(reserve_limit) - int(reserve_conclusion))
        slides[insert_at:insert_at] = extras[:target - len(slides)]
    if len(slides) > target:
        slides = slides[:target]
        exceptions.append({"code": "content_trimmed_to_slide_count", "message": "later optional source pages were trimmed", "severity": "warning"})
    if len(slides) < target:
        exceptions.append({"code": "insufficient_source_for_slide_count", "message": f"only {len(slides)} of {target} evidence-bearing pages could be planned", "severity": "error"})
    for slide in slides:
        if slide.get("degraded"):
            exceptions.append({"code": "figure_unavailable", "slide": slide["index"], "asset_id": slide.get("requested_asset_id"), "message": slide.get("degradation_reason"), "severity": "error"})
    return slides, exceptions


def extract_operations(workorder: dict) -> list[dict]:
    raw = safe_get(workorder, ("operations", "edits", "changes", "slide_edits"), [])
    operations = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                item = copy.deepcopy(value)
                item.setdefault("slide", key)
                operations.append(item)
    elif isinstance(raw, list):
        operations = [copy.deepcopy(x) for x in raw if isinstance(x, dict)]
    return operations


def deck_plan_slides(path: Path) -> list[dict]:
    from pptx import Presentation
    prs = Presentation(str(path))
    slides = []
    for i, slide in enumerate(prs.slides, 1):
        texts = [shape.text_frame.text.strip() for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip()]
        title = slide.shapes.title.text_frame.text.strip() if slide.shapes.title is not None else (texts[0] if texts else f"Slide {i}")
        notes = slide.notes_slide.notes_text_frame.text.strip() if slide.has_notes_slide else ""
        slides.append({"index": i, "kind": "existing", "role": "existing", "title": title, "claim": "\n".join(texts), "bullets": [], "evidence": [source_only_evidence(i, texts)], "notes": notes, "time_seconds": 0})
    return slides


def prepare(args) -> dict:
    work, out = Path(args.work), Path(args.out)
    for directory in (work, out):
        if directory.exists() and any(directory.iterdir()):
            raise PipelineError(f"run directory must be new or empty: {directory}")
        directory.mkdir(parents=True, exist_ok=True)
    context = load_context(Path(args.input_root))
    pages = extract_pages(context, work)
    candidates = collect_captions(pages["pages"])
    candidates = extract_pdf_assets(context, work, candidates)
    if context["mode"] == "create":
        slides, exceptions = draft_create_plan(context, pages, candidates)
        allocate_times(slides, context["minutes"])
        for slide in slides:
            slide["notes"] = speaker_notes(slide, context)
        operations = []
    else:
        slides = deck_plan_slides(context["starting"])
        allocate_times(slides, context["minutes"])
        operations = extract_operations(context["workorder"])
        exceptions = []
        if len(slides) != context["slide_count"]:
            exceptions.append({"code": "edit_slide_count_mismatch", "message": f"starting deck has {len(slides)} slides; request says {context['slide_count']}; no silent add/delete", "severity": "error"})
    if not context["material_present"]:
        exceptions.append({"code": "material_missing", "message": "material.json was not present; only explicit current-case fallbacks were used", "severity": "error"})
    if not context["workorder_present"]:
        exceptions.append({"code": "workorder_missing", "message": "slide-workorder.json was not present; constraints fell back to case.json/defaults", "severity": "error"})
    if context["mode"] == "create" and not context["template"]:
        exceptions.append({"code": "template_unavailable", "message": "no actual target-template.pptx; built-in editable layout used without claiming template compliance", "severity": "error"})
    plan = {
        "schema": SCHEMA + "/plan", "draft": True, "case_id": context["case_id"], "mode": context["mode"],
        "audience": context["audience"], "time_minutes": context["minutes"], "requested_slide_count": context["slide_count"],
        "language": context["language"], "source_preservation": context["source_preservation"],
        "source": {"path": pages["source"], "sha256": pages["source_sha256"], "backend": pages["backend"], "pages": pages["page_count"]},
        "template": str(context["template"]) if context["template"] else None,
        "template_sha256": sha256_file(context["template"]) if context["template"] else None,
        "starting_deck": str(context["starting"]) if context["starting"] else None,
        "starting_deck_sha256": sha256_file(context["starting"]) if context["starting"] else None,
        "figures": candidates, "slides": slides, "operations": operations, "preparation_exceptions": exceptions,
        "agent_correction": "Edit titles/claims/order/notes only with truthful source anchors. A figure/table slide must retain an available asset_id; otherwise use content kind and keep degraded=true. Do not fabricate chart data.",
    }
    write_json_new(work / "plan.json", plan)
    write_json_new(out / "plan.json", plan)
    provenance = {"schema": SCHEMA + "/figures", "source_sha256": pages["source_sha256"], "figures": candidates}
    write_json_new(out / "figure-provenance.json", provenance)
    early = base_result(context)
    early["exceptions"] = exceptions + ([{"code": "finish_pending", "message": "plan and early result saved; PPTX/export verification is pending", "severity": "info"}])
    write_json_new(out / "result.json", early)
    manifest = {"schema": SCHEMA + "/run", "case_id": context["case_id"], "prepared": True, "replace_only": ["plan.json", "result.json"]}
    write_json_new(work / "run.json", manifest)
    log(f"prepare: {len(slides)} slides, {sum(1 for f in candidates if f['available'])} extracted figure/table assets")
    return context


def base_result(context: dict) -> dict:
    result = {
        "case_id": context["case_id"], "status": "partial", "editable_source": None,
        "export_artifact": None, "content_map": [], "compliance_checks": {"state": "pending"},
        "exceptions": [], "preview_images": [], "sources": {
            "case": str(context["case_path"]), "material": str(context["material_path"]),
            "workorder": str(context["workorder_path"]), "paper": str(context["paper"]) if context["paper"] else "material.json#paper_text",
            "template": str(context["template"]) if context["template"] else None,
            "starting_deck": str(context["starting"]) if context["starting"] else None,
        },
        "changes": [], "versions": {}, "render": {"available": False, "converted": False, "status": "PENDING"},
        "output_contract_declaration": context["case"].get("output_contract", context["case"].get("outputContract", PUBLIC_FIELDS)),
    }
    for key in context["contract_fields"]:
        result.setdefault(key, None)
    return result


def remove_all_slides(prs) -> None:
    for slide_id in list(prs.slides._sldIdLst):
        rel_id = slide_id.rId
        prs.part.drop_rel(rel_id)
        prs.slides._sldIdLst.remove(slide_id)


def layout_choice(prs, kind: str) -> int:
    scored = []
    for i, layout in enumerate(prs.slide_layouts):
        types = []
        for shape in layout.placeholders:
            try:
                types.append(str(shape.placeholder_format.type))
            except Exception:
                pass
        has_title = any("TITLE" in t for t in types)
        has_body = any("BODY" in t or "OBJECT" in t for t in types)
        has_picture = any("PICTURE" in t for t in types)
        score = (4 if has_title else 0) + (3 if has_body else 0)
        if kind == "title":
            score = (4 if has_title else 0) + (2 if any("SUBTITLE" in t for t in types) else 0) - (2 if has_body else 0)
        # Prefer a normal title+body layout for visual pages. Picture/caption
        # layouts vary widely and some caption slots have zero inherited width;
        # the real picture is still contained within the body placeholder box.
        scored.append((score, -i, i))
    return max(scored)[2] if scored else 0


def set_text_frame(shape, claim: str, bullets: list[str]) -> None:
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    values = ([claim] if claim else []) + list(bullets)
    if not values:
        return
    for i, value in enumerate(values):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        paragraph.text = value


def format_shape_text(shape, size: float, bold: bool = False, no_bullet: bool = False) -> None:
    """Set explicit renderer-safe typography instead of inheriting huge theme text."""
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.margin_left = frame.margin_right = 0
    frame.margin_top = frame.margin_bottom = 0
    for paragraph in frame.paragraphs:
        paragraph.space_before = Pt(0)
        paragraph.space_after = Pt(0)
        paragraph.line_spacing = 1.0
        for run in paragraph.runs:
            run.font.size = Pt(size)
            run.font.bold = bold
        if no_bullet:
            properties = paragraph._p.get_or_add_pPr()
            for element in list(properties.xpath("./a:buChar | ./a:buAutoNum | ./a:buBlip | ./a:buNone")):
                properties.remove(element)
            properties.append(OxmlElement("a:buNone"))


def title_shape(slide):
    if slide.shapes.title is not None:
        return slide.shapes.title
    for shape in slide.shapes:
        if getattr(shape, "has_text_frame", False) and shape.is_placeholder:
            return shape
    return None


def body_shape(slide):
    for shape in slide.placeholders:
        if shape == slide.shapes.title:
            continue
        try:
            kind = str(shape.placeholder_format.type)
            if "BODY" in kind or "OBJECT" in kind or "SUBTITLE" in kind:
                return shape
        except Exception:
            continue
    return None


def add_textbox(slide, left, top, width, height, text, size=18, bold=False, color=None, name="text"):
    from pptx.util import Pt
    shape = slide.shapes.add_textbox(int(left), int(top), int(width), int(height))
    shape.name = name
    shape.text_frame.word_wrap = True
    shape.text_frame.text = text
    for paragraph in shape.text_frame.paragraphs:
        for run in paragraph.runs:
            run.font.size = Pt(size)
            run.font.bold = bold
            if color:
                from pptx.dml.color import RGBColor
                run.font.color.rgb = RGBColor(*color)
    return shape


def add_source_footer(slide, slide_data: dict, index: int, total: int, prs) -> None:
    pages = sorted({str(e["page"]) for e in slide_data.get("evidence", []) if e.get("page")})
    labels = sorted({e["figure"] for e in slide_data.get("evidence", []) if e.get("figure")})
    bits = []
    if pages:
        bits.append("Source p. " + ",".join(pages))
    if labels:
        bits.append(", ".join(labels))
    text = " · ".join(bits) if bits else "Source: supplied starting deck / see change record"
    add_textbox(slide, int(prs.slide_width * 0.06), int(prs.slide_height * 0.925), int(prs.slide_width * 0.78), int(prs.slide_height * 0.04), text, 9, name="evidence-footer")
    add_textbox(slide, int(prs.slide_width * 0.88), int(prs.slide_height * 0.925), int(prs.slide_width * 0.06), int(prs.slide_height * 0.04), f"{index}/{total}", 9, name="slide-number")


def asset_for_slide(plan: dict, slide_data: dict, work: Path) -> tuple[dict, Path] | None:
    asset_id = slide_data.get("asset_id")
    for asset in plan.get("figures", []):
        if asset["id"] == asset_id and asset.get("available") and asset.get("path"):
            path = work / asset["path"]
            if path.is_file() and sha256_file(path) == asset.get("sha256"):
                return asset, path
            raise PipelineError(f"figure asset missing or hash mismatch: {path}")
    return None


def add_picture_contain(slide, image: Path, box, label: str, description: str):
    from PIL import Image
    left, top, width, height = box
    with Image.open(image) as im:
        ratio = im.width / im.height
    box_ratio = width / height
    if ratio >= box_ratio:
        actual_w, actual_h = width, width / ratio
    else:
        actual_h, actual_w = height, height * ratio
    actual_left = left + (width - actual_w) / 2
    actual_top = top + (height - actual_h) / 2
    picture = slide.shapes.add_picture(str(image), int(actual_left), int(actual_top), int(actual_w), int(actual_h))
    picture.name = "source-image-" + re.sub(r"[^A-Za-z0-9_-]", "-", label)
    c_nv_pr = picture._element.xpath(".//p:cNvPr")[0]
    c_nv_pr.set("descr", description[:1000])
    return picture


def add_native_chart(slide, slide_data: dict, box) -> None:
    data = slide_data.get("data") or {}
    categories = data.get("categories")
    series = data.get("series")
    if not isinstance(categories, list) or not categories or not isinstance(series, list) or not series:
        raise PipelineError("chart slide requires explicit categories and series from sourced data")
    from pptx.chart.data import ChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    chart_data = ChartData()
    chart_data.categories = [str(x) for x in categories]
    for item in series:
        values = item.get("values")
        if not isinstance(values, list) or len(values) != len(categories) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
            raise PipelineError("chart values must be numeric and aligned to categories")
        chart_data.add_series(str(item.get("name", "series")), values)
    left, top, width, height = box
    chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, int(left), int(top), int(width), int(height), chart_data).chart
    chart.has_legend = len(series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    chart.has_title = False


def add_native_table(slide, slide_data: dict, box) -> None:
    data = slide_data.get("data") or {}
    rows = data.get("rows")
    if not isinstance(rows, list) or len(rows) < 2 or not all(isinstance(r, list) and len(r) == len(rows[0]) for r in rows):
        raise PipelineError("editable table requires rectangular data.rows with a header")
    left, top, width, height = box
    table = slide.shapes.add_table(len(rows), len(rows[0]), int(left), int(top), int(width), int(height)).table
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = str(value)


def build_create(plan: dict, work: Path, target: Path) -> dict:
    from pptx import Presentation
    template = Path(plan["template"]) if plan.get("template") else None
    if template and not template.is_file():
        raise PipelineError(f"target template not found: {template}")
    prs = Presentation(str(template)) if template else Presentation()
    remove_all_slides(prs)
    if not template:
        from pptx.util import Inches
        prs.slide_width, prs.slide_height = Inches(13.333333), Inches(7.5)
    prs.core_properties.author = "Evidence-bound academic slides"
    prs.core_properties.created = _datetime.datetime(2000, 1, 1)
    prs.core_properties.modified = _datetime.datetime(2000, 1, 1)
    total = len(plan["slides"])
    for i, data in enumerate(plan["slides"], 1):
        data["index"] = i
        layout_index = layout_choice(prs, data["kind"])
        slide = prs.slides.add_slide(prs.slide_layouts[layout_index])
        data["layout"] = {"index": layout_index, "name": slide.slide_layout.name, "partname": str(slide.slide_layout.part.partname)}
        title = title_shape(slide)
        if title is None:
            title = add_textbox(slide, prs.slide_width * 0.06, prs.slide_height * 0.04, prs.slide_width * 0.88, prs.slide_height * 0.16, data["title"], 24, True, name="slide-title")
        else:
            title.text = data["title"]
        title.left, title.top = int(prs.slide_width * 0.06), int(prs.slide_height * (0.15 if data["kind"] == "title" else 0.04))
        title.width, title.height = int(prs.slide_width * 0.88), int(prs.slide_height * (0.22 if data["kind"] == "title" else 0.16))
        cjk_title = len(re.findall(r"[\u4e00-\u9fff]", data["title"]))
        title_size = 28 if data["kind"] == "title" else 20 if cjk_title > 45 else 22 if len(data["title"]) > 80 else 24
        format_shape_text(title, title_size, bold=True, no_bullet=True)
        body = body_shape(slide)
        if body is not None:
            body.left, body.width = int(prs.slide_width * 0.06), int(prs.slide_width * 0.88)
        if data["kind"] == "title":
            if body is not None:
                body.top, body.height = int(prs.slide_height * 0.53), int(prs.slide_height * 0.18)
                set_text_frame(body, data.get("claim", ""), data.get("bullets", []))
                format_shape_text(body, 20, no_bullet=True)
            elif data.get("claim"):
                add_textbox(slide, prs.slide_width * 0.08, prs.slide_height * 0.55, prs.slide_width * 0.84, prs.slide_height * 0.18, data["claim"], 18, name="subtitle")
        elif data["kind"] in {"figure", "table", "chart"}:
            if body is None:
                body = add_textbox(slide, prs.slide_width * 0.06, prs.slide_height * 0.22, prs.slide_width * 0.88, prs.slide_height * 0.11, data["claim"], 14, name="claim")
            else:
                set_text_frame(body, data["claim"], [])
            body.top, body.height = int(prs.slide_height * 0.22), int(prs.slide_height * 0.11)
            format_shape_text(body, 14, no_bullet=True)
            visual_top = body.top + body.height + int(prs.slide_height * 0.015)
            visual_bottom = int(prs.slide_height * 0.89)
            visual_height = visual_bottom - visual_top
            visual_box = (body.left, visual_top, body.width, visual_height)
            if data["kind"] == "chart":
                add_native_chart(slide, data, visual_box)
            elif data["kind"] == "table" and data.get("data"):
                add_native_table(slide, data, visual_box)
            else:
                found = asset_for_slide(plan, data, work)
                if not found:
                    raise PipelineError(f"{data['kind']} slide {i} has no verified real asset; convert it to degraded content instead")
                asset, path = found
                description = f"{asset['label']}; source page {asset['page']}; {asset['caption']}; sha256={asset['sha256']}"
                add_picture_contain(slide, path, visual_box, asset["label"], description)
        else:
            if body is None:
                body = add_textbox(slide, prs.slide_width * 0.06, prs.slide_height * 0.23, prs.slide_width * 0.88, prs.slide_height * 0.62, "", 18, name="body")
            body.top, body.height = int(prs.slide_height * 0.23), int(prs.slide_height * 0.62)
            set_text_frame(body, data["claim"], data.get("bullets", []))
            format_shape_text(body, 18, no_bullet=not bool(data.get("bullets")))
        add_source_footer(slide, data, i, total, prs)
        slide.notes_slide.notes_text_frame.text = data.get("notes", "")
    save_pptx_deterministic(prs, target)
    return {"slide_count": total, "template_used": bool(template), "template_sha256": sha256_file(template) if template else None}


def save_pptx_deterministic(prs, target: Path) -> None:
    if target.exists():
        raise PipelineError(f"refusing to overwrite existing deck: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(target.parent)) as tmp:
        raw = Path(tmp) / "raw.pptx"
        prs.save(str(raw))
        normalize_zip(raw, target)


def normalize_zip(source: Path, target: Path) -> None:
    if target.exists():
        raise PipelineError(f"refusing to overwrite existing ZIP: {target}")
    with zipfile.ZipFile(source, "r") as zin, zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
        for name in sorted(zin.namelist()):
            data = zin.read(name)
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            zout.writestr(info, data)


def operation_slide(op: dict) -> int | None:
    value = safe_get(op, ("slide", "slide_number", "slide_index", "page", "index"), None)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def replace_text_in_slide(slide, old: str, new: str) -> int:
    count = 0
    for shape in slide.shapes:
        if not getattr(shape, "has_text_frame", False):
            continue
        for paragraph in shape.text_frame.paragraphs:
            for run in paragraph.runs:
                if old in run.text:
                    count += run.text.count(old)
                    run.text = run.text.replace(old, new)
            if old in paragraph.text:
                # Cross-run match: replace only this paragraph, preserving its first-run style.
                full = paragraph.text
                occurrences = full.count(old)
                if occurrences:
                    count += occurrences
                    paragraph.text = full.replace(old, new)
    return count


def snapshot_deck(path: Path) -> dict:
    from pptx import Presentation
    prs = Presentation(str(path))
    rows = {}
    with zipfile.ZipFile(path) as archive:
        for i, slide in enumerate(prs.slides, 1):
            part = str(slide.part.partname).lstrip("/")
            xml = archive.read(part)
            texts = [s.text_frame.text for s in slide.shapes if getattr(s, "has_text_frame", False)]
            notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
            rows[str(i)] = {
                "part": part, "xml_sha256": sha256_bytes(xml), "text_sha256": sha256_bytes("\n".join(texts).encode("utf-8")),
                "notes_sha256": sha256_bytes(notes.encode("utf-8")), "layout": str(slide.slide_layout.part.partname),
            }
        shared = {name: sha256_bytes(archive.read(name)) for name in archive.namelist() if name.startswith("ppt/slideMasters/") or name.startswith("ppt/slideLayouts/") or name.startswith("ppt/theme/")}
    return {"slides": rows, "shared_parts": shared}


def full_source_required(plan: dict) -> bool:
    value = plan.get("source_preservation")
    if value is False:
        return False
    if isinstance(value, dict) and value.get("enabled") is False:
        return False
    return str(value).lower() not in {"none", "false", "flexible", "off", "paraphrase_allowed"}


def paper_anchor_check(anchor, pages_data: dict) -> dict:
    """Validate one paper anchor without consulting unrelated pages or quotes."""
    if not isinstance(anchor, dict):
        return {"verified": False, "code": "source_preservation_evidence_malformed", "message": "evidence anchor must be an object"}
    kind = anchor.get("type", anchor.get("evidence_type", "source_quote"))
    page = anchor.get("page")
    quote = norm_text(anchor.get("quote", "")) if isinstance(anchor.get("quote", ""), str) else ""
    if kind not in {"source_quote", "paper_quote"} or isinstance(page, bool) or not isinstance(page, int) or not quote:
        return {"verified": False, "code": "source_preservation_evidence_malformed", "page": page, "quote": quote,
                "message": "paper evidence requires type=source_quote, an integer page and a nonempty quote"}
    if not 1 <= page <= len(pages_data.get("pages", [])):
        return {"verified": False, "code": "source_preservation_evidence_unverified", "page": page, "quote": quote,
                "message": "evidence page is outside the extracted source"}
    source_text = norm_text(pages_data["pages"][page - 1]["text"])
    ok = quote in source_text
    return {"verified": ok, "code": None if ok else "source_preservation_evidence_unverified",
            "page": page, "quote": quote, "message": None if ok else "quote is not continuous text on its declared source page"}


def operation_evidence_check(op: dict, pages_data: dict) -> tuple[list[dict], list[dict]]:
    """Reject missing, empty, malformed, unverified and replacement-unbound evidence."""
    if "evidence" not in op:
        return [], [{"code": "source_preservation_evidence_missing", "message": "scientific content edit requires evidence[]"}]
    raw = op.get("evidence")
    if not isinstance(raw, list):
        return [], [{"code": "source_preservation_evidence_malformed", "message": "evidence must be a nonempty list of paper anchors"}]
    if not raw:
        return [], [{"code": "source_preservation_evidence_empty", "message": "evidence[] must not be empty"}]
    anchors = []
    errors = []
    for index, anchor in enumerate(raw, 1):
        result = paper_anchor_check(anchor, pages_data)
        if not result["verified"]:
            errors.append({"code": result["code"], "evidence_index": index, "message": result["message"],
                           "page": result.get("page"), "quote": result.get("quote")})
        else:
            normalized = copy.deepcopy(anchor)
            normalized["type"] = "source_quote"
            normalized["quote"] = result["quote"]
            anchors.append(normalized)
    if errors:
        return [], errors

    # A local replacement is bound to the quote containing its own new text.  A
    # valid but unrelated quote from the same page is not sufficient.  Other
    # scientific fields may be paraphrased, but every emitted numeric+unit token
    # must occur in one of this operation's own verified quotes.
    old = op.get("old", op.get("find"))
    new = op.get("new", op.get("replace"))
    if old is not None and new is not None:
        replacement = norm_text(str(new))
        if replacement:
            supporting = [a for a in anchors if replacement in norm_text(a.get("quote", ""))]
            if not supporting:
                errors.append({"code": "scientific_replacement_unbound", "message": "replacement text is not present in this operation's verified evidence quote", "replacement": replacement})
            else:
                for token in numeric_details(replacement):
                    if not any(numeric_token_in_text(token, a["quote"]) for a in supporting):
                        errors.append({"code": "scientific_replacement_unit_unbound", "message": "replacement numeric+unit context is absent from its own evidence quote", "replacement": replacement, "value": token["value"]})
    else:
        replacement_text = " ".join(str(op[k]) for k in ("title", "claim", "body") if k in op)
        if isinstance(op.get("bullets"), list):
            replacement_text += " " + " ".join(str(x) for x in op["bullets"])
        for token in numeric_details(replacement_text):
            if not any(numeric_token_in_text(token, a["quote"]) for a in anchors):
                errors.append({"code": "scientific_content_numeric_unbound", "message": "numeric+unit context is absent from this operation's own evidence quotes", "value": token["value"]})
    return anchors, errors


def synchronize_edit_plan(prs, plan: dict, operations: list[dict]) -> None:
    """Synchronize plan/read-back claims with final text and successful change records."""
    successful_scientific = {}
    for diff in operations:
        if any(x == "set_title" or x == "set_body" or x.startswith("replace_text:") for x in diff.get("changed", [])):
            successful_scientific.setdefault(diff["slide"], []).extend(diff.get("evidence", []))
    by_index = {int(s["index"]): s for s in plan.get("slides", [])}
    for index, slide in enumerate(prs.slides, 1):
        data = by_index.get(index)
        if data is None:
            continue
        title = title_shape(slide)
        data["title"] = title.text_frame.text.strip() if title is not None else ""
        content = [shape.text_frame.text.strip() for shape in slide.shapes
                   if getattr(shape, "has_text_frame", False) and shape != title
                   and shape.name not in {"evidence-footer", "slide-number"} and shape.text_frame.text.strip()]
        data["claim"] = "\n".join(content)
        data["notes"] = slide.notes_slide.notes_text_frame.text.strip() if slide.has_notes_slide else ""
        if index in successful_scientific and isinstance(data.get("evidence"), list):
            existing = {json.dumps(a, ensure_ascii=False, sort_keys=True) for a in data["evidence"]}
            for anchor in successful_scientific[index]:
                normalized = copy.deepcopy(anchor)
                normalized.setdefault("type", "source_quote")
                key = json.dumps(normalized, ensure_ascii=False, sort_keys=True)
                if key not in existing:
                    data["evidence"].append(normalized)
                    existing.add(key)


def apply_edit_operations(prs, plan: dict, work: Path, pages_data: dict) -> tuple[list[dict], list[dict]]:
    diffs = []
    exceptions = []
    total = len(prs.slides)
    for op_index, op in enumerate(plan.get("operations", []), 1):
        number = operation_slide(op)
        reason = str(op.get("reason", "requested local edit"))
        if number is None or not 1 <= number <= total:
            exceptions.append({"code": "invalid_edit_slide", "operation": op_index, "message": f"invalid 1-based slide target: {number}", "severity": "error"})
            continue
        changes_scientific_content = any(k in op for k in ("old", "find", "new", "replace", "title", "claim", "body", "bullets"))
        verified_evidence = op.get("evidence", [])
        if changes_scientific_content and (full_source_required(plan) or "evidence" in op):
            verified_evidence, evidence_errors = operation_evidence_check(op, pages_data)
            if evidence_errors:
                for error in evidence_errors:
                    error.update({"slide": number, "operation": op_index, "severity": "error",
                                  "message": "content edit skipped before mutation: " + error["message"]})
                exceptions.extend(evidence_errors)
                diffs.append({"slide": number, "operation": op_index, "changed": [], "reason": reason, "evidence": op.get("evidence", [])})
                continue
        slide = prs.slides[number - 1]
        changed = []
        old = op.get("old", op.get("find"))
        new = op.get("new", op.get("replace"))
        if old is not None and new is not None:
            count = replace_text_in_slide(slide, str(old), str(new))
            if count:
                changed.append(f"replace_text:{count}")
            else:
                exceptions.append({"code": "edit_text_not_found", "slide": number, "operation": op_index, "message": f"text not found: {old}", "severity": "error"})
        if "title" in op:
            shape = title_shape(slide)
            if shape is None:
                exceptions.append({"code": "title_slot_missing", "slide": number, "message": "no editable title shape", "severity": "error"})
            else:
                shape.text = str(op["title"])
                changed.append("set_title")
        if any(k in op for k in ("claim", "body", "bullets")):
            shape = body_shape(slide)
            if shape is None:
                exceptions.append({"code": "body_slot_missing", "slide": number, "message": "no editable body placeholder; no overlay was forced", "severity": "error"})
            else:
                claim = str(op.get("claim", op.get("body", "")))
                bullets = op.get("bullets", [])
                if not isinstance(bullets, list):
                    exceptions.append({"code": "invalid_bullets", "slide": number, "message": "bullets must be a list", "severity": "error"})
                    bullets = []
                set_text_frame(shape, claim, [str(x) for x in bullets])
                changed.append("set_body")
        if "notes" in op or "speaker_notes" in op:
            slide.notes_slide.notes_text_frame.text = str(op.get("notes", op.get("speaker_notes", "")))
            changed.append("set_notes")
        figure = op.get("figure", op.get("asset_id"))
        action = str(op.get("action", "")).lower()
        if figure or action in {"insert_figure", "insert_table"}:
            label = str(figure or "")
            matches = [a for a in plan.get("figures", []) if a["id"] == label or a["label"].lower() == label.lower()]
            if not matches:
                exceptions.append({"code": "edit_figure_unavailable", "slide": number, "message": f"no real extracted asset for {label}", "severity": "error"})
            else:
                asset = matches[0]
                path = work / asset["path"]
                if not asset.get("available") or not path.is_file() or sha256_file(path) != asset.get("sha256"):
                    exceptions.append({"code": "edit_figure_hash_failure", "slide": number, "message": label, "severity": "error"})
                else:
                    body = body_shape(slide)
                    if body:
                        box = (body.left, body.top + body.height * 0.25, body.width, body.height * 0.70)
                    else:
                        box = (prs.slide_width * 0.10, prs.slide_height * 0.30, prs.slide_width * 0.80, prs.slide_height * 0.55)
                    add_picture_contain(slide, path, box, asset["label"], f"{asset['label']}; page {asset['page']}; {asset['caption']}; sha256={asset['sha256']}")
                    changed.append("insert_real_figure:" + asset["id"])
        if not changed and not any(e.get("operation") == op_index for e in exceptions):
            exceptions.append({"code": "unsupported_or_empty_edit", "slide": number, "operation": op_index, "message": "no supported local field was changed", "severity": "error"})
        diffs.append({"slide": number, "operation": op_index, "changed": changed, "reason": reason, "evidence": verified_evidence})
    return diffs, exceptions


def build_edit(plan: dict, work: Path, target: Path, versions_dir: Path, pages_data: dict) -> dict:
    from pptx import Presentation
    source = Path(plan["starting_deck"])
    if not source.is_file() or sha256_file(source) != plan.get("starting_deck_sha256"):
        raise PipelineError("starting deck is missing or changed since prepare")
    before = snapshot_deck(source)
    rollback = versions_dir / "rollback.pptx"
    copy_new(source, rollback)
    prs = Presentation(str(source))
    prs.core_properties.modified = _datetime.datetime(2000, 1, 1)
    operations, exceptions = apply_edit_operations(prs, plan, work, pages_data)
    synchronize_edit_plan(prs, plan, operations)
    save_pptx_deterministic(prs, target)
    after = snapshot_deck(target)
    page_diff = []
    for i in range(1, len(prs.slides) + 1):
        old, new = before["slides"][str(i)], after["slides"][str(i)]
        reasons = [op for op in operations if op["slide"] == i]
        changed = old["xml_sha256"] != new["xml_sha256"] or old["notes_sha256"] != new["notes_sha256"]
        page_diff.append({
            "slide": i, "status": "changed" if changed else "unchanged", "before_xml_sha256": old["xml_sha256"],
            "after_xml_sha256": new["xml_sha256"], "before_notes_sha256": old["notes_sha256"],
            "after_notes_sha256": new["notes_sha256"], "operations": reasons,
            "preservation_ok": changed or old == new,
        })
    shared_unchanged, shared_detail = shared_template_parts_equal(source, target)
    if not shared_unchanged:
        exceptions.append({"code": "master_layout_theme_changed", "message": "local edit altered shared master/layout/theme parts", "severity": "error"})
    versions = {
        "schema": SCHEMA + "/versions", "mode": plan["mode"], "starting_deck_sha256": sha256_file(source),
        "presentation_sha256": sha256_file(target), "rollback_file": str(rollback), "rollback_sha256": sha256_file(rollback),
        "rollback_command": f"python scripts/academic_slides.py rollback --versions {versions_dir} --out <new-restored.pptx>",
        "master_layout_theme_unchanged": shared_unchanged, "shared_part_check": shared_detail, "page_diff": page_diff,
    }
    write_json_new(versions_dir / "rollback.json", {
        "source_sha256": versions["starting_deck_sha256"], "rollback_file": "rollback.pptx",
        "rollback_sha256": versions["rollback_sha256"], "presentation_sha256": versions["presentation_sha256"],
    })
    return {"versions": versions, "operations": operations, "exceptions": exceptions}


def zip_part_hashes(path: Path, prefixes: tuple[str, ...]) -> dict:
    with zipfile.ZipFile(path) as archive:
        return {name: sha256_bytes(archive.read(name)) for name in archive.namelist() if any(name.startswith(p) for p in prefixes)}


def canonical_xml(data: bytes) -> bytes:
    try:
        return ET.canonicalize(xml_data=data)
    except Exception:
        return data


def shared_template_parts_equal(template: Path, deck: Path) -> tuple[bool, dict]:
    """Compare actual template parts semantically, allowing a notes-master theme addition.

    python-pptx may normalize XML declarations/empty-tag whitespace and create
    theme2.xml with the notes master.  Those are not template design changes.
    Missing or changed original master/layout/theme parts remain failures.
    """
    prefixes = ("ppt/theme/", "ppt/slideMasters/", "ppt/slideLayouts/")
    with zipfile.ZipFile(template) as before_zip, zipfile.ZipFile(deck) as after_zip:
        before_names = {n for n in before_zip.namelist() if n.startswith(prefixes)}
        after_names = {n for n in after_zip.namelist() if n.startswith(prefixes)}
        missing = sorted(before_names - after_names)
        changed = []
        for name in sorted(before_names & after_names):
            before = before_zip.read(name)
            after = after_zip.read(name)
            if before != after and canonical_xml(before) != canonical_xml(after):
                changed.append(name)
        extras = sorted(after_names - before_names)
        allowed_extras = [n for n in extras if n.startswith("ppt/theme/theme") and "ppt/notesMasters/notesMaster1.xml" in after_zip.namelist()]
        unexpected_extras = [n for n in extras if n not in allowed_extras]
        return not missing and not changed and not unexpected_extras, {
            "missing_parts": missing, "changed_parts": changed,
            "notes_theme_additions": allowed_extras, "unexpected_new_parts": unexpected_extras,
            "comparison": "canonical XML for original parts; notes-master theme addition allowed",
        }


def check_open_xml(path: Path) -> dict:
    errors = []
    xml_count = 0
    try:
        with zipfile.ZipFile(path) as archive:
            bad = archive.testzip()
            if bad:
                errors.append("CRC failure: " + bad)
            names = set(archive.namelist())
            for required in ("[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml"):
                if required not in names:
                    errors.append("missing part: " + required)
            for name in sorted(names):
                if name.endswith(".xml") or name.endswith(".rels"):
                    try:
                        root = ET.fromstring(archive.read(name))
                        xml_count += 1
                    except Exception as exc:
                        errors.append(f"XML parse failure {name}: {exc}")
                        continue
                if name.endswith(".rels"):
                    if "/_rels/" in name:
                        prefix, rel_name = name.rsplit("/_rels/", 1)
                        source = prefix + "/" + rel_name[:-5]
                    elif name.startswith("_rels/"):
                        source = ""
                    else:
                        continue
                    base = posixpath.dirname(source)
                    for rel in root:
                        if rel.attrib.get("TargetMode") == "External":
                            continue
                        target = rel.attrib.get("Target", "").split("#")[0]
                        if not target:
                            continue
                        resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
                        if resolved not in names:
                            errors.append(f"missing relationship target {name}: {target} -> {resolved}")
    except Exception as exc:
        errors.append(str(exc))
    return {"ok": not errors, "xml_parts_parsed": xml_count, "errors": errors}


def numeric_core(value: str) -> str:
    match = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", value)
    return match.group().replace(",", "") if match else value


_UNIT_EXACT = {
    "%": "%", "µs": "us", "μs": "us", "ns": "ns", "ps": "ps", "ms": "ms", "s": "s",
    "mM": "mM", "µM": "uM", "μM": "uM", "mm": "mm", "cm": "cm", "km": "km", "nm": "nm",
    "µm": "um", "μm": "um", "MPa": "MPa", "GPa": "GPa", "kPa": "kPa", "Pa": "Pa",
    "keV": "keV", "MeV": "MeV", "GeV": "GeV", "eV": "eV", "mV": "mV", "kV": "kV", "V": "V",
    "mA": "mA", "A": "A", "mW": "mW", "kW": "kW", "W": "W", "kJ": "kJ", "J": "J",
    "mg": "mg", "kg": "kg", "g": "g", "K": "K", "°C": "°C", "dB": "dB",
    "GB": "GB", "MB": "MB", "KB": "KB", "Hz": "Hz", "kHz": "kHz", "MHz": "MHz", "GHz": "GHz",
}
_UNIT_CASEFOLD = {key.casefold(): value for key, value in _UNIT_EXACT.items()
                  if key not in {"mM", "µM", "μM", "mm", "MPa", "GPa", "kPa", "Pa", "MeV", "meV"}}


def canonical_unit(unit: str) -> str | None:
    unit = norm_text(unit)
    if not unit:
        return None
    if unit.casefold() == "percent":
        return "%"
    if unit in _UNIT_EXACT:
        return _UNIT_EXACT[unit]
    return _UNIT_CASEFOLD.get(unit.casefold(), unit)


def numeric_details(text: str) -> list[dict]:
    """Keep numeric value and unit together; never reduce a unit-bearing token to its core."""
    details = []
    seen = set()
    for match in NUMBER_RE.finditer(text or ""):
        value = norm_text(match.group())
        prefix = re.match(r"[-+]?\d[\d,]*(?:\.\d+)?", value)
        core = prefix.group().replace(",", "") if prefix else numeric_core(value)
        unit = value[prefix.end():].strip() if prefix else ""
        key = (core, canonical_unit(unit))
        if key in seen:
            continue
        seen.add(key)
        details.append({"value": value, "core": core, "unit": unit or None, "canonical_unit": canonical_unit(unit)})
    return details


def numeric_values(text: str) -> list[str]:
    return [item["value"] for item in numeric_details(text)]


def numeric_tokens_match(output: dict, source: dict) -> bool:
    if output["core"] != source["core"]:
        return False
    # Unitless chart/workbook cells may link to a page containing the explicit
    # unit.  A unit-bearing slide token, however, requires a compatible unit.
    return output["canonical_unit"] is None or output["canonical_unit"] == source["canonical_unit"]


def numeric_token_in_text(token, text: str) -> bool:
    output = numeric_details(str(token))[0] if not isinstance(token, dict) else token
    return any(numeric_tokens_match(output, source) for source in numeric_details(text))


def verify_numbers(text: str, page_rows: list[dict], evidence_pages: list[int] | None = None,
                   source_contexts: list[dict] | None = None) -> list[dict]:
    if source_contexts is None:
        allowed = set(evidence_pages) if evidence_pages is not None else None
        source_contexts = [{"type": "source_quote", "page": row["page"], "text": row["text"]}
                           for row in page_rows if allowed is None or row["page"] in allowed]
    checks = []
    for token in numeric_details(text):
        matches = []
        for context in source_contexts:
            if any(numeric_tokens_match(token, source) for source in numeric_details(context.get("text", ""))):
                matches.append({k: context[k] for k in ("type", "page", "source_slide") if context.get(k) is not None})
        checks.append({**token, "verified": bool(matches),
                       "source_pages": sorted({m["page"] for m in matches if "page" in m}), "sources": matches})
    return checks


def validate_time_allocation(plan: dict, requested_minutes=None) -> tuple[dict, list[dict]]:
    """Validate corrected plan times without coercing strings, booleans or nonfinite values."""
    exceptions = []
    minutes_value = plan.get("time_minutes") if requested_minutes is None else requested_minutes
    minutes_ok = isinstance(minutes_value, (int, float)) and not isinstance(minutes_value, bool) and math.isfinite(float(minutes_value)) and float(minutes_value) > 0
    expected_seconds = int(round(float(minutes_value) * 60)) if minutes_ok else None
    if not minutes_ok:
        exceptions.append({"code": "time_minutes_invalid", "message": "requested time_minutes must be positive, numeric and finite", "value": minutes_value, "severity": "error"})
    valid_seconds = []
    per_slide = []
    for index, slide in enumerate(plan.get("slides", []), 1):
        value = slide.get("time_seconds") if isinstance(slide, dict) else None
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) and float(value) > 0
        per_slide.append({"slide": slide.get("index", index) if isinstance(slide, dict) else index, "value": value, "ok": ok})
        if ok:
            valid_seconds.append(float(value))
        else:
            exceptions.append({"code": "invalid_time_seconds", "slide": slide.get("index", index) if isinstance(slide, dict) else index,
                               "message": "time_seconds must be positive, numeric and finite", "value": value, "severity": "error"})
    actual_seconds = sum(valid_seconds)
    total_ok = minutes_ok and len(valid_seconds) == len(plan.get("slides", [])) and abs(actual_seconds - expected_seconds) < 0.001
    if minutes_ok and len(valid_seconds) == len(plan.get("slides", [])) and not total_ok:
        exceptions.append({"code": "time_total_mismatch", "message": "sum(time_seconds) must equal requested time_minutes",
                           "expected_seconds": expected_seconds, "actual_seconds": actual_seconds, "severity": "error"})
    check = {"ok": not exceptions and total_ok, "requested_time_minutes": minutes_value,
             "expected_seconds": expected_seconds, "actual_seconds": actual_seconds,
             "tolerance_seconds": 0.001, "slides": per_slide}
    return check, exceptions


def source_only_anchor_check(anchor, starting_texts: dict[int, str]) -> dict:
    if not isinstance(anchor, dict):
        return {"verified": False, "code": "evidence_malformed", "message": "source-only anchor must be an object"}
    slide = anchor.get("source_slide")
    quote_value = anchor.get("quote", "")
    if anchor.get("type") != "source_only" or anchor.get("source") != "starting_deck" or isinstance(slide, bool) or not isinstance(slide, int) or not isinstance(quote_value, str):
        return {"verified": False, "code": "evidence_malformed", "source_slide": slide,
                "message": "source-only evidence requires starting_deck, integer source_slide and string quote"}
    source_text = norm_text(starting_texts.get(slide, ""))
    quote = norm_text(quote_value)
    ok = bool(source_text) and (not quote or quote in source_text)
    return {"verified": ok, "code": None if ok else "evidence_quote_unverified", "type": "source_only",
            "source_slide": slide, "quote": quote,
            "message": None if ok else "source-only text is not present on its declared starting-deck slide"}


def estimate_overflow(shape) -> dict | None:
    if not getattr(shape, "has_text_frame", False) or not shape.text_frame.text.strip():
        return None
    sizes = [run.font.size.pt for p in shape.text_frame.paragraphs for run in p.runs if run.font.size is not None]
    if not sizes:
        return None
    size = max(sizes)
    width = shape.width / EMU
    height = shape.height / EMU
    if width <= 0 or height <= 0:
        return {"shape": shape.name, "reason": "nonpositive text box"}
    text = shape.text_frame.text
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    units = cjk + (len(text) - cjk) * 0.53
    lines = max(1, int(units / max(1.0, width * 72 / size)) + 1) + text.count("\n")
    needed = lines * size * 1.23 / 72
    if needed > height * 1.12:
        return {"shape": shape.name, "estimated_height_in": round(needed, 3), "box_height_in": round(height, 3)}
    return None


def independent_verify(deck: Path, plan: dict, pages_data: dict, template: Path | None = None, requested_minutes=None) -> dict:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    prs = Presentation(str(deck))
    exceptions = []
    slide_rows = []
    plan_slides = {int(s["index"]): s for s in plan.get("slides", [])}
    starting_texts = {}
    if plan.get("mode") in {"edit", "adapt"} and plan.get("starting_deck"):
        starting_path = Path(plan["starting_deck"])
        if starting_path.is_file():
            starting_prs = Presentation(str(starting_path))
            for index, starting_slide in enumerate(starting_prs.slides, 1):
                starting_texts[index] = "\n".join(shape.text_frame.text for shape in starting_slide.shapes
                                                   if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip())
    all_numbers_verified = True
    all_notes = True
    all_evidence = True
    all_figures = True
    overflow_risks = []
    with zipfile.ZipFile(deck) as archive:
        media_hashes = {name: sha256_bytes(archive.read(name)) for name in archive.namelist() if name.startswith("ppt/media/")}
    for i, slide in enumerate(prs.slides, 1):
        texts = []
        title = ""
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                texts.append(shape.text_frame.text.strip())
        if slide.shapes.title is not None:
            title = slide.shapes.title.text_frame.text.strip()
        if not title:
            title = next((s.name for s in []), "")
            titled = next((s for s in slide.shapes if s.name == "slide-title" and getattr(s, "has_text_frame", False)), None)
            title = titled.text_frame.text.strip() if titled else (texts[0] if texts else "")
        notes = slide.notes_slide.notes_text_frame.text.strip() if slide.has_notes_slide else ""
        pictures = sum(1 for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE)
        charts = sum(1 for s in slide.shapes if getattr(s, "has_chart", False))
        tables = sum(1 for s in slide.shapes if getattr(s, "has_table", False))
        planned = plan_slides.get(i, {})
        visible_for_numbers = "\n".join(s.text_frame.text for s in slide.shapes if getattr(s, "has_text_frame", False) and s.name not in {"evidence-footer", "slide-number"})
        planned_data = planned.get("data") or {}
        if planned.get("kind") == "chart":
            data_text = " ".join(str(x) for x in planned_data.get("categories", []))
            data_text += " " + " ".join(str(v) for series in planned_data.get("series", []) for v in series.get("values", []))
            visible_for_numbers += "\n" + data_text
        elif planned.get("kind") == "table" and planned_data:
            visible_for_numbers += "\n" + " ".join(str(v) for row in planned_data.get("rows", []) for v in row)
        evidence_checks = []
        numeric_contexts = []
        anchors = planned.get("evidence")
        if not isinstance(anchors, list) or not anchors:
            all_evidence = False
            exceptions.append({"code": "evidence_missing", "slide": i, "message": "delivered slide has no page-level evidence", "severity": "error"})
            anchors = []
        for anchor in anchors:
            kind = anchor.get("type", anchor.get("evidence_type", "source_quote")) if isinstance(anchor, dict) else None
            if kind == "source_only":
                checked = source_only_anchor_check(anchor, starting_texts)
                if checked["verified"]:
                    numeric_contexts.append({"type": "source_only", "source_slide": checked["source_slide"],
                                             "text": starting_texts[checked["source_slide"]]})
            else:
                checked = paper_anchor_check(anchor, pages_data)
                checked["type"] = "source_quote"
                if checked["verified"]:
                    numeric_contexts.append({"type": "source_quote", "page": checked["page"],
                                             "text": pages_data["pages"][checked["page"] - 1]["text"]})
            evidence_checks.append(checked)
            if not checked["verified"]:
                all_evidence = False
                exceptions.append({"code": checked.get("code") or "evidence_quote_unverified", "slide": i,
                                   "message": checked.get("message"), "evidence": checked, "severity": "error"})
        numbers = verify_numbers(visible_for_numbers, pages_data["pages"], source_contexts=numeric_contexts)
        unverified = [n for n in numbers if not n["verified"]]
        if unverified:
            all_numbers_verified = False
            exceptions.append({"code": "number_unverified", "slide": i, "message": [n["value"] for n in unverified], "severity": "error"})
        notes_ok = bool(notes) and norm_text(notes) != norm_text("\n".join(texts))
        if not notes_ok:
            all_notes = False
            targeted = i in {operation_slide(op) for op in plan.get("operations", [])}
            code = "notes_missing_or_duplicated" if plan.get("mode") == "create" or targeted else "preserved_notes_missing_or_duplicated"
            exceptions.append({"code": code, "slide": i, "message": "speaker notes absent or identical to visible slide; preserved pages were not silently rewritten", "severity": "error"})
        kind = planned.get("kind")
        figure_ok = True
        asset_hash_matches = []
        for op in plan.get("operations", []):
            if operation_slide(op) != i or not op.get("figure"):
                continue
            requested = str(op.get("figure"))
            asset = next((a for a in plan.get("figures", []) if a["id"] == requested or a["label"].lower() == requested.lower()), None)
            match = bool(asset and asset.get("sha256") in media_hashes.values())
            asset_hash_matches.append({"asset_id": asset["id"] if asset else requested, "embedded_hash_match": match})
            if not match:
                figure_ok = False
        if kind in {"figure", "table"} and not planned.get("data"):
            figure_ok = pictures >= 1
            asset = next((a for a in plan.get("figures", []) if a["id"] == planned.get("asset_id")), None)
            if asset:
                match = asset.get("sha256") in media_hashes.values()
                asset_hash_matches.append({"asset_id": asset["id"], "embedded_hash_match": match})
                figure_ok = figure_ok and match
        elif kind == "chart":
            figure_ok = charts >= 1
        elif kind == "table" and planned.get("data"):
            figure_ok = tables >= 1
        if planned.get("degraded"):
            exceptions.append({"code": "figure_unavailable", "slide": i, "asset_id": planned.get("requested_asset_id"), "message": planned.get("degradation_reason"), "severity": "error"})
        if not figure_ok:
            all_figures = False
            exceptions.append({"code": "real_figure_missing", "slide": i, "message": f"{kind} page lacks verified embedded source visual", "severity": "error"})
        for shape in slide.shapes:
            risk = estimate_overflow(shape)
            if risk:
                risk["slide"] = i
                overflow_risks.append(risk)
            if shape.left < 0 or shape.top < 0 or shape.left + shape.width > prs.slide_width + 100 or shape.top + shape.height > prs.slide_height + 100:
                overflow_risks.append({"slide": i, "shape": shape.name, "reason": "shape outside slide bounds"})
        slide_rows.append({
            "index": i, "title": title, "visible_text": "\n".join(texts), "notes": notes,
            "time_seconds": planned.get("time_seconds"),
            "claim": "\n".join(shape.text_frame.text.strip() for shape in slide.shapes
                               if getattr(shape, "has_text_frame", False) and shape != slide.shapes.title
                               and shape.name not in {"evidence-footer", "slide-number"} and shape.text_frame.text.strip()),
            "evidence": planned.get("evidence", []), "evidence_checks": evidence_checks,
            "layout": {"name": slide.slide_layout.name, "partname": str(slide.slide_layout.part.partname)},
            "pictures": pictures, "charts": charts, "tables": tables, "asset_hash_matches": asset_hash_matches,
            "numbers": numbers, "degraded": planned.get("degraded", False), "requested_kind": planned.get("requested_kind"),
        })
    operation_evidence_rows = []
    if full_source_required(plan):
        for op_index, op in enumerate(plan.get("operations", []), 1):
            if not any(k in op for k in ("old", "find", "new", "replace", "title", "claim", "body", "bullets")):
                continue
            anchors, evidence_errors = operation_evidence_check(op, pages_data)
            if evidence_errors:
                operation_evidence_rows.append({"operation": op_index, "verified": False, "errors": evidence_errors})
            for anchor in anchors:
                operation_evidence_rows.append({"operation": op_index, "page": anchor["page"], "quote": anchor["quote"],
                                                "verified": True, "replacement_bound": True})
        if any(not row["verified"] for row in operation_evidence_rows):
            exceptions.append({"code": "source_preservation_violation", "message": [row for row in operation_evidence_rows if not row["verified"]], "severity": "error"})
    open_xml = check_open_xml(deck)
    if not open_xml["ok"]:
        exceptions.append({"code": "open_xml_invalid", "message": open_xml["errors"], "severity": "error"})
    expected = plan.get("requested_slide_count")
    count_ok = len(prs.slides) == expected
    if not count_ok:
        exceptions.append({"code": "slide_count_mismatch", "message": f"expected {expected}, read {len(prs.slides)}", "severity": "error"})
    time_check, time_exceptions = validate_time_allocation(plan, requested_minutes)
    exceptions.extend(time_exceptions)
    theme = {"checked": False, "ok": None, "reason": "no external template; built-in theme"}
    if template:
        before = zip_part_hashes(template, ("ppt/theme/", "ppt/slideMasters/", "ppt/slideLayouts/"))
        shared_ok, shared_detail = shared_template_parts_equal(template, deck)
        theme = {"checked": True, "ok": shared_ok, "template_sha256": sha256_file(template), "shared_part_count": len(before), **shared_detail}
        if not theme["ok"]:
            exceptions.append({"code": "template_theme_layout_mismatch", "message": shared_detail, "severity": "error"})
    if overflow_risks:
        exceptions.append({"code": "overflow_risk", "message": f"{len(overflow_risks)} heuristic text/geometry risk(s)", "severity": "error"})
    checks = {
        "slide_count": {"ok": count_ok, "expected": expected, "actual": len(prs.slides)},
        "time_allocation": time_check,
        "notes": {"ok": all_notes, "read_back": True}, "evidence": {"ok": all_evidence, "quote_page_check": True, "source_only_type_check": True},
        "numbers": {"ok": all_numbers_verified, "read_back_visible_text": True, "evidence_linked_pages_only": True, "unit_context_required": True},
        "figures_tables": {"ok": all_figures, "embedded_asset_hash_check": True},
        "theme_layout": theme, "overflow_risk": {"ok": not overflow_risks, "heuristic_only": True, "risks": overflow_risks},
        "source_preservation": {"ok": all(row["verified"] for row in operation_evidence_rows), "required": full_source_required(plan), "operation_evidence": operation_evidence_rows},
        "open_xml": open_xml,
    }
    return {"schema": SCHEMA + "/verification", "deck": str(deck), "deck_sha256": sha256_file(deck), "slides": slide_rows, "checks": checks, "exceptions": exceptions}


COM_RENDERER_ALIASES = {"powerpoint", "com", "wps"}


def detect_powerpoint_com() -> dict:
    """Detect the registered COM implementation without assuming its vendor.

    WPS Office can register PowerPoint.Application.  The executable identity is
    recorded separately from the ProgID so a compatible WPS backend is neither
    rejected nor reported as Microsoft PowerPoint.
    """
    info = {
        "registered": False, "available": False, "prog_id": "PowerPoint.Application",
        "implementation": "unknown Office-compatible application", "app_path": None,
        "powershell": None, "reason": None,
    }
    if os.name != "nt":
        info["reason"] = "PowerPoint.Application COM detection requires Windows"
        return info
    info["powershell"] = (shutil.which("powershell") or shutil.which("powershell.exe")
                          or shutil.which("pwsh") or shutil.which("pwsh.exe"))
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "PowerPoint.Application"):
            info["registered"] = True
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\POWERPNT.EXE") as key:
                info["app_path"] = str(winreg.QueryValueEx(key, "")[0])
        except OSError:
            pass
    except OSError as exc:
        info["reason"] = f"PowerPoint.Application ProgID unavailable: {exc}"
    app_path = str(info.get("app_path") or "").lower()
    if "wps" in app_path or "kingsoft" in app_path:
        info["implementation"] = "WPS Office"
    elif "microsoft office" in app_path or "office16" in app_path or "office15" in app_path or "office14" in app_path:
        info["implementation"] = "Microsoft PowerPoint"
    info["available"] = bool(info["registered"] and info["powershell"])
    if info["registered"] and not info["powershell"]:
        info["reason"] = "PowerPoint.Application is registered but Windows PowerShell/pwsh is unavailable"
    return info


def select_renderer(explicit: str | None) -> dict:
    """Keep LibreOffice first; use registered compatible COM only as fallback."""
    requested = str(explicit or "").strip()
    if requested.lower() in COM_RENDERER_ALIASES:
        com = detect_powerpoint_com()
        return {"kind": "com", "requested": requested.lower(), "explicit": True, **com}
    if requested:
        executable = requested if Path(requested).is_file() else shutil.which(requested)
        return {"kind": "soffice", "explicit": True, "requested": requested,
                "available": bool(executable), "executable": executable,
                "renderer": Path(requested).name, "reason": None if executable else "explicit renderer executable was not found"}
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if executable:
        return {"kind": "soffice", "explicit": False, "requested": None, "available": True,
                "executable": executable, "renderer": Path(executable).name, "reason": None}
    com = detect_powerpoint_com()
    return {"kind": "com", "requested": None, "explicit": False, **com}


def com_export_script() -> str:
    # Late-bound COM avoids a pywin32 dependency.  Open ReadOnly=True,
    # Untitled=False and WithWindow=False; PDF is PpSaveAsFileType value 32.
    return """param([Parameter(Mandatory=$true)][string]$Deck,[Parameter(Mandatory=$true)][string]$Pdf)
$ErrorActionPreference='Stop'
$app=$null; $pres=$null
try {
  $app=New-Object -ComObject PowerPoint.Application
  try { $app.DisplayAlerts=1 } catch {}
  $pres=$app.Presentations.Open($Deck,-1,0,0)
  $pres.SaveAs($Pdf,32)
  $pres.Close(); $pres=$null
  $app.Quit(); $app=$null
  if(-not (Test-Path -LiteralPath $Pdf)){throw 'COM returned without creating PDF'}
  if((Get-Item -LiteralPath $Pdf).Length -le 0){throw 'COM created empty PDF'}
  Write-Output 'COM_EXPORT_OK'
} finally {
  if($pres -ne $null){try{$pres.Close()}catch{}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($pres)}
  if($app -ne $null){try{$app.Quit()}catch{}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app)}
  [GC]::Collect(); [GC]::WaitForPendingFinalizers()
}
"""


def render_export(deck: Path, work: Path, out: Path, explicit: str | None, no_render: bool) -> tuple[dict, list[dict]]:
    exceptions = []
    if no_render:
        return {"available": False, "converted": False, "status": "SKIP", "reason": "render explicitly skipped by --no-render", "pdf": None, "pngs": []}, [{"code": "render_skipped", "message": "PDF/PNG export skipped; visual acceptance not claimed", "severity": "error"}]
    selected = select_renderer(explicit)
    is_com = selected["kind"] == "com"
    renderer_name = (f"PowerPoint.Application COM ({selected['implementation']})" if is_com
                     else str(selected.get("renderer") or "soffice/LibreOffice"))
    base = {
        "available": bool(selected.get("available")), "converted": False,
        "renderer": renderer_name if selected.get("available") else None,
        "renderer_kind": selected["kind"], "renderer_requested": selected.get("requested"),
        "renderer_explicit": selected.get("explicit", False),
        "com_implementation": selected.get("implementation") if is_com else None,
        "pdf": None, "pdf_pages": 0, "pptx_pages": 0, "pngs": [], "raster_checks": [],
    }
    if not selected.get("available"):
        reason = selected.get("reason") or "no soffice/LibreOffice or registered PowerPoint-compatible COM renderer found"
        base.update({"status": "FAILED" if selected.get("explicit") else "SKIP", "reason": reason})
        return base, [{"code": "renderer_unavailable", "message": reason + "; PDF/PNG and visual acceptance are not claimed", "severity": "error"}]
    render_dir = work / "render"
    render_dir.mkdir(parents=True, exist_ok=False)
    if is_com:
        script = work / "powerpoint-export.ps1"
        script.write_text(com_export_script(), encoding="utf-8")
        command = [selected["powershell"], "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                   "-File", str(script), "-Deck", str(deck), "-Pdf", str(render_dir / (deck.stem + ".pdf"))]
        base.update({"com_prog_id": "PowerPoint.Application", "com_registered": selected["registered"],
                     "com_app_path": selected.get("app_path"), "open_mode": "ReadOnly=True; WithWindow=False"})
    else:
        profile = work / "soffice-profile"
        command = [selected["executable"], "--headless", f"-env:UserInstallation={profile.resolve().as_uri()}",
                   "--convert-to", "pdf:impress_pdf_Export", "--outdir", str(render_dir), str(deck)]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=180)
        returncode, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    except Exception as exc:
        base.update({"status": "FAILED", "reason": str(exc), "command": command})
        return base, [{"code": "render_execution_failed", "message": str(exc), "severity": "error"}]
    generated = render_dir / (deck.stem + ".pdf")
    base.update({"status": "FAILED", "returncode": returncode, "command": command,
                 "stdout": stdout[-1000:], "stderr": stderr[-1000:]})
    if returncode != 0 or not generated.is_file() or generated.stat().st_size <= 0:
        message = f"renderer returned {returncode}; expected nonempty PDF exists={generated.is_file() and generated.stat().st_size > 0}"
        base["reason"] = message
        exceptions.append({"code": "export_failed", "message": message, "severity": "error"})
        return base, exceptions
    try:
        import fitz
        from pptx import Presentation
        from PIL import Image, ImageStat
        with fitz.open(str(generated)) as pdf:
            if not pdf.is_pdf or pdf.needs_pass:
                raise PipelineError("generated file is not an unencrypted readable PDF")
            pdf_pages = len(pdf)
            if pdf_pages < 1:
                raise PipelineError("generated PDF has no pages")
        deck_pages = len(Presentation(str(deck)).slides)
        base.update({"pdf_pages": pdf_pages, "pptx_pages": deck_pages})
        if pdf_pages != deck_pages:
            raise PipelineError(f"PDF/deck page mismatch: {pdf_pages} vs {deck_pages}")
        final_pdf = out / "presentation.pdf"
        copy_new(generated, final_pdf)
        preview_dir = out / "previews"
        preview_dir.mkdir(parents=True, exist_ok=False)
        pngs = []
        raster_checks = []
        with fitz.open(str(final_pdf)) as pdf:
            if len(pdf) != deck_pages:
                raise PipelineError("copied final PDF page count changed")
            for i, page in enumerate(pdf, 1):
                target = preview_dir / f"slide-{i:03d}.png"
                pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
                pix.save(str(target))
                if not target.is_file() or target.stat().st_size <= 0:
                    raise PipelineError(f"PNG missing or empty: slide {i}")
                with Image.open(target) as image:
                    image.load()
                    gray = image.convert("L")
                    extrema = gray.getextrema()
                    stddev = float(ImageStat.Stat(gray).stddev[0])
                    nonblank = stddev > 1.0 and extrema[1] - extrema[0] > 10
                    raster_checks.append({"slide": i, "file": target.name, "bytes": target.stat().st_size,
                                          "width": image.width, "height": image.height, "stddev": round(stddev, 3),
                                          "gray_extrema": list(extrema), "nonblank": nonblank,
                                          "sha256": sha256_file(target)})
                    if not nonblank:
                        raise PipelineError(f"blank or near-blank PNG: slide {i}")
                pngs.append(str(target))
        if len(pngs) != deck_pages or len(pngs) != pdf_pages:
            raise PipelineError(f"PNG page mismatch: {len(pngs)} PNGs, {deck_pages} PPTX pages, {pdf_pages} PDF pages")
        base.update({"converted": True, "status": "RENDERED", "pdf": str(final_pdf),
                     "pdf_sha256": sha256_file(final_pdf), "pngs": pngs, "raster_checks": raster_checks,
                     "png_backend": "PyMuPDF", "nonblank_pngs": len(raster_checks),
                     "reason": "real PDF opened; PPTX/PDF/PNG page counts match and every PNG is nonblank"})
    except Exception as exc:
        exceptions.append({"code": "export_validation_failed", "message": str(exc), "severity": "error"})
        base["reason"] = str(exc)
    return base, exceptions


def apply_contract_aliases(result: dict, context: dict) -> None:
    aliases = {
        "deck": "editable_source", "presentation": "editable_source", "pptx": "editable_source",
        "pdf": "export_artifact", "previews": "preview_images", "slides": "content_map",
        "evidence_map": "content_map", "slide_notes": "slide_notes", "verification": "compliance_checks",
        "verify_report": "compliance_checks", "uncertainty": "exceptions", "changes": "changes",
        "change_records": "changes", "versions": "versions", "render": "render", "sources": "sources",
    }
    for key in context["contract_fields"]:
        if key in aliases:
            source = aliases[key]
            result[key] = copy.deepcopy(result.get(source))
    unmapped = [key for key in context["contract_fields"] if key not in result]
    # base_result created unknown keys as None; preserve them and report rather than inventing semantics.
    unmapped = [key for key in context["contract_fields"] if result.get(key) is None and key not in {"editable_source", "export_artifact"} and key not in aliases and key not in PUBLIC_FIELDS]
    for key in unmapped:
        result["exceptions"].append({"code": "contract_field_unmapped", "field": key, "message": "field retained as null; no deterministic semantic mapping was available", "severity": "error"})
    result["output_contract_fields"] = context["contract_fields"]
    result["output_contract_missing"] = [key for key in context["contract_fields"] if key not in result]


def finish(args) -> None:
    work, out = Path(args.work), Path(args.out)
    manifest_path = work / "run.json"
    manifest = read_json(manifest_path)
    if not manifest.get("prepared"):
        raise PipelineError("run manifest is not prepared")
    context = load_context(Path(args.input_root))
    if context["case_id"] != manifest["case_id"]:
        raise PipelineError("case_id changed between prepare and finish")
    plan = read_json(work / "plan.json")
    pages_data = read_json(work / "pages.json")
    deck = out / "presentation.pptx"
    build_exceptions = []
    if plan["mode"] == "create":
        build = build_create(plan, work, deck)
        versions = {"mode": "create", "presentation_sha256": sha256_file(deck), "starting_deck_sha256": None, "rollback_file": None, "page_diff": [{"slide": i, "status": "added", "reason": "initial evidence-bound generation"} for i in range(1, len(plan["slides"]) + 1)]}
        operations = []
    else:
        edit = build_edit(plan, work, deck, out / "versions", pages_data)
        versions = edit["versions"]
        operations = edit["operations"]
        build_exceptions.extend(edit["exceptions"])
    write_json_new(out / "plan.json", plan, replace=True)
    verification = independent_verify(deck, plan, pages_data, Path(plan["template"]) if plan.get("template") and plan["mode"] == "create" else None, requested_minutes=context["minutes"])
    verification["exceptions"].extend(build_exceptions)
    if plan["mode"] in {"edit", "adapt"}:
        unchanged_ok = all(row["preservation_ok"] for row in versions["page_diff"])
        verification["checks"]["unchanged_slides"] = {"ok": unchanged_ok and versions["master_layout_theme_unchanged"], "master_layout_theme_unchanged": versions["master_layout_theme_unchanged"]}
    write_json_new(out / "verification.json", verification)
    changes = {"schema": SCHEMA + "/changes", "versions": versions, "operations": operations, "page_diff": versions["page_diff"]}
    write_json_new(out / "change-log.json", changes)
    render, render_exceptions = render_export(deck, work, out, getattr(args, "renderer", None), getattr(args, "no_render", False))
    result = base_result(context)
    result.update({
        "editable_source": str(deck), "export_artifact": render.get("pdf"), "preview_images": render.get("pngs", []),
        "content_map": verification["slides"], "compliance_checks": verification["checks"],
        "exceptions": verification["exceptions"] + render_exceptions,
        "changes": operations if operations else versions["page_diff"], "versions": versions, "render": render,
        "slide_notes": [{"index": s["index"], "title": s["title"], "notes": s["notes"]} for s in verification["slides"]],
        "verification_report": str(out / "verification.json"), "figure_provenance": str(out / "figure-provenance.json"),
        "change_log": str(out / "change-log.json"),
    })
    combined_exceptions = list(plan.get("preparation_exceptions", [])) + list(result["exceptions"])
    unique_exceptions = []
    seen_exceptions = set()
    for item in combined_exceptions:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen_exceptions:
            seen_exceptions.add(key)
            unique_exceptions.append(item)
    result["exceptions"] = unique_exceptions
    apply_contract_aliases(result, context)
    critical = [e for e in result["exceptions"] if e.get("severity") == "error"]
    result["status"] = "partial" if critical or not render.get("converted") else "complete"
    result["compliance_checks"]["overall"] = {"ok": result["status"] == "complete", "error_count": len(critical), "visual_acceptance": "NOT_ASSESSED" if not render.get("converted") else "RENDERED_NOT_HUMAN_CERTIFIED"}
    write_json_new(out / "result.json", result, replace=True)
    log(f"finish: {result['status']}; {len(critical)} error(s); render={render['status']}")


def finish_command(args) -> int:
    try:
        finish(args)
        return 0
    except Exception as exc:
        # Preserve a truthful terminal state if a build fails after prepare.
        result_path = Path(args.out) / "result.json"
        if result_path.is_file() and (Path(args.work) / "run.json").is_file():
            try:
                result = read_json(result_path)
                result["status"] = "failed"
                result["compliance_checks"] = {"state": "failed", "reason": str(exc)}
                result["exceptions"] = [e for e in result.get("exceptions", []) if e.get("code") != "finish_pending"]
                result["exceptions"].append({"code": "fatal_finish_failure", "message": f"{type(exc).__name__}: {exc}", "severity": "error"})
                if result.get("render", {}).get("status") == "PENDING":
                    result["render"] = {"available": False, "converted": False, "status": "NOT_REACHED", "reason": "finish failed before rendering", "pdf": None, "pngs": []}
                write_json_new(result_path, result, replace=True)
            except Exception:
                # Never hide the original failure behind a secondary recovery error.
                pass
        raise


def rollback(args) -> None:
    versions = Path(args.versions)
    info = read_json(versions / "rollback.json")
    source = versions / info["rollback_file"]
    if not source.is_file() or sha256_file(source) != info["rollback_sha256"]:
        raise PipelineError("rollback file missing or hash mismatch")
    target = Path(args.out)
    copy_new(source, target)
    if sha256_file(target) != info["source_sha256"]:
        raise PipelineError("restored file hash does not equal starting deck")
    print(json.dumps({"restored": str(target), "sha256": sha256_file(target)}, ensure_ascii=False))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="academic_slides", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    def io_parser(name, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--input-root", default="/input")
        p.add_argument("--work", default="/app/work")
        p.add_argument("--out", default="/app/output")
        return p
    p = io_parser("prepare", "extract and save editable plan plus early honest result")
    p.set_defaults(func=lambda a: prepare(a) and 0)
    p = io_parser("finish", "build from corrected plan, independently verify and really render")
    p.add_argument("--no-render", action="store_true")
    p.add_argument("--renderer", help="soffice/LibreOffice executable, or powerpoint|com|wps for registered Windows COM; no auto-install")
    p.set_defaults(func=finish_command)
    p = io_parser("run", "prepare then finish in one deterministic invocation")
    p.add_argument("--no-render", action="store_true")
    p.add_argument("--renderer", help="soffice/LibreOffice executable, or powerpoint|com|wps for registered Windows COM; no auto-install")
    def run_command(a):
        prepare(a)
        return finish_command(a)
    p.set_defaults(func=run_command)
    p = sub.add_parser("verify", help="independent PPTX/Open XML/source read-back")
    p.add_argument("--deck", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--pages", required=True)
    p.add_argument("--template")
    p.add_argument("--out", required=True)
    def verify_command(a):
        report = independent_verify(Path(a.deck), read_json(Path(a.plan)), read_json(Path(a.pages)), Path(a.template) if a.template else None)
        write_json_new(Path(a.out), report)
        return 1 if any(e.get("severity") == "error" for e in report["exceptions"]) else 0
    p.set_defaults(func=verify_command)
    p = sub.add_parser("rollback", help="restore exact starting deck to a new path")
    p.add_argument("--versions", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=lambda a: rollback(a) or 0)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except PipelineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (OSError, zipfile.BadZipFile) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
