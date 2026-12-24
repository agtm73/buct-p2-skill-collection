#!/usr/bin/env python3
"""Extract paragraph text and highlight metadata from a DOCX; no semantic review."""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
TARGET = re.compile(r"(?<![A-Z0-9])E\d{2}(?!\d)")


def inventory(path: Path):
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml")
    root = ET.fromstring(xml)
    paragraphs = []
    targets = []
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
        ids = sorted(set(TARGET.findall(text_value)))
        item = {
            "paragraph_index": index,
            "text": text_value,
            "target_ids": ids,
            "highlighted_runs": highlights,
        }
        paragraphs.append(item)
        for target_id in ids:
            targets.append({"target_id": target_id, "paragraph_index": index})
    return {
        "source_file": path.name,
        "extraction_scope": "word/document.xml paragraphs and w:highlight runs only",
        "limitations": "Text boxes, comments, revisions, numbering semantics and non-paragraph content may require separate Word-tool review.",
        "paragraphs": paragraphs,
        "target_inventory": targets,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--output", type=Path, help="Write UTF-8 JSON here instead of stdout")
    args = parser.parse_args()
    try:
        result = inventory(args.docx)
        rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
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
