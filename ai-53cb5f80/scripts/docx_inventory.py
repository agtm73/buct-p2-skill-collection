#!/usr/bin/env python3
"""Extract DOCX paragraph/highlight metadata; formal candidates still come from input list."""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CANDIDATE = re.compile(r"(?<![A-Z0-9])(?:C\d{2}|P\d{2})-\d+(?!\d)")


def inventory(path: Path):
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml")
    root = ET.fromstring(xml)
    paragraphs = []
    anchors = []
    for index, paragraph in enumerate(root.iter(W + "p"), 1):
        pieces = []
        highlights = []
        for run in paragraph.iter(W + "r"):
            text = "".join(node.text or "" for node in run.iter(W + "t"))
            if text:
                pieces.append(text)
                props = run.find(W + "rPr")
                mark = props.find(W + "highlight") if props is not None else None
                if mark is not None:
                    highlights.append({"text": text, "color": mark.get(W + "val", "unknown")})
        text_value = "".join(pieces)
        ids = sorted(set(CANDIDATE.findall(text_value)))
        paragraphs.append({"paragraph_index": index, "text": text_value, "visible_candidate_ids": ids, "highlighted_runs": highlights})
        for candidate_id in ids:
            anchors.append({"candidate_id": candidate_id, "paragraph_index": index})
    return {
        "source_file": path.name,
        "extraction_scope": "word/document.xml paragraphs and w:highlight runs only",
        "limitations": "IDs visible in text are not the authoritative candidate list. Text boxes, comments, revisions and complex anchors need Word-tool review.",
        "paragraphs": paragraphs,
        "visible_anchor_inventory": anchors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        rendered = json.dumps(inventory(args.docx), ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        print(f"ERROR: cannot extract DOCX inventory: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
