#!/usr/bin/env python3
"""Validate this text-only Skill package; no third-party dependencies."""
from pathlib import Path
import argparse
import json
import re
import sys

ALLOWED = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex", ".py", ".sh", ".js", ".html", ".css", ".svg"}
SECRET_PATTERNS = {
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "github_token": re.compile(r"\b(?:ghp|github_pat)_[A-Za-z0-9_]{20,}\b"),
    "aws_access_key": re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    "generic_secret_assignment": re.compile(r"(?i)\b(?:password|passwd|api[_-]?key|access[_-]?token)\b\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"),
}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("package", nargs="?", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args()
    root = Path(args.package).resolve()
    errors, warnings = [], []
    if not root.is_dir():
        errors.append(f"not a directory: {root}")
        files = []
    else:
        files = sorted(p for p in root.rglob("*") if p.is_file() or p.is_symlink())
    if len(files) > 50:
        errors.append(f"too many files: {len(files)} > 50")
    total = 0
    for path in files:
        rel = path.relative_to(root)
        if path.is_symlink():
            errors.append(f"symlink forbidden: {rel}")
            continue
        size = path.stat().st_size
        total += size
        if size > 500 * 1024:
            errors.append(f"file too large: {rel} ({size} bytes)")
        if path.suffix.lower() not in ALLOWED and path.name != "LICENSE":
            errors.append(f"non-text or disallowed extension: {rel}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as exc:
            errors.append(f"not readable UTF-8: {rel}: {exc}")
            continue
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                errors.append(f"possible credential ({label}): {rel}")
        if path.suffix.lower() == ".json":
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                errors.append(f"invalid JSON: {rel}: {exc}")
    if total > 2 * 1024 * 1024:
        errors.append(f"package too large: {total} bytes")
    for name in ("SKILL.md", "SUBMISSION.md", "README.md", "GITHUB_URL.txt"):
        if not (root / name).is_file():
            errors.append(f"missing root file: {name}")
    skill = root / "SKILL.md"
    if skill.is_file():
        text = skill.read_text(encoding="utf-8")
        match = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
        if not match:
            errors.append("SKILL.md has no YAML frontmatter block")
        else:
            frontmatter = match.group(1)
            name_match = re.search(r"(?m)^name:\s*([^\s#]+)\s*$", frontmatter)
            desc_match = re.search(r"(?m)^description:\s*(.+?)\s*$", frontmatter)
            if not name_match or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name_match.group(1)):
                errors.append("frontmatter needs a lowercase hyphenated name")
            if not desc_match or len(desc_match.group(1).strip()) < 20:
                errors.append("frontmatter needs a substantive description")
    github = root / "GITHUB_URL.txt"
    if github.is_file():
        lines = github.read_text(encoding="utf-8").splitlines()
        if len(lines) < 2 or lines[0] != f"https://github.com/agtm73/buct-p2-skill-collection/tree/main/{root.parent.name}" or lines[1] != "SKILL.md":
            errors.append("GITHUB_URL.txt must contain the challenge directory URL, then SKILL.md")
    submission = root / "SUBMISSION.md"
    if submission.is_file():
        text = submission.read_text(encoding="utf-8")
        for heading in ("好任务", "好作品", "好效果"):
            if not re.search(rf"(?m)^#+\s*{heading}\s*$", text):
                errors.append(f"SUBMISSION.md missing heading: {heading}")
    report = {"ok": not errors, "root": str(root), "file_count": len(files), "total_bytes": total, "errors": errors, "warnings": warnings}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1

if __name__ == "__main__":
    sys.exit(main())
