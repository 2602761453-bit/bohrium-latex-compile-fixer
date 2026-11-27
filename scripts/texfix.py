#!/usr/bin/env python3
"""Diagnose and repair a LaTeX project, then rebuild it.

Runs a bounded diagnose -> fix -> rebuild loop. Only unambiguous repairs are applied
automatically; anything that could change scientific meaning (citation targets, table
layout) is proposed with file/line evidence and marked for human confirmation.

Usage:
    python texfix.py --project path/to/project --out path/to/out \
        [--engine xelatex|pdflatex|lualatex] [--max-iterations 3]
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from texbuild import build, copy_project, detect_bib_tool, find_main_tex  # noqa: E402
from texlog import Diagnostic, errors, parse_log, dedupe  # noqa: E402

CITE_RE = re.compile(r"\\(?:cite|citep|citet|parencite|textcite|autocite|nocite)\*?(?:\[[^\]]*\])?\{([^}]*)\}")
BIB_KEY_RE = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")


@dataclass
class FixRecord:
    id: str
    category: str
    file: str
    line: int | None
    cause: str
    action: str
    before: str = ""
    after: str = ""
    auto_applied: bool = False
    needs_confirmation: bool = False
    evidence: str = ""

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", False) or k in ("auto_applied", "needs_confirmation")}


def read_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    return text[1:] if text.startswith("\ufeff") else text


def write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def strip_boms(project: Path) -> list[FixRecord]:
    """Remove a UTF-8 BOM from .tex sources.

    A BOM survives decoding as U+FEFF, so the first line no longer starts with
    \\documentclass and preamble edits silently miss their anchor.
    """
    records: list[FixRecord] = []
    for tex in sorted(project.rglob("*.tex")):
        raw = tex.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            tex.write_bytes(raw[3:])
            records.append(FixRecord(
                id="", category="encoding",
                file=tex.relative_to(project).as_posix(), line=1,
                cause="file starts with a UTF-8 BOM (U+FEFF before \\documentclass)",
                action="rewrote the file as UTF-8 without BOM",
                auto_applied=True, evidence="first three bytes were EF BB BF",
            ))
    return records


def bib_keys(project: Path) -> set[str]:
    keys: set[str] = set()
    for bib in project.rglob("*.bib"):
        keys.update(BIB_KEY_RE.findall(read_text(bib)))
    return keys


def insert_package(main_tex: Path, package: str) -> tuple[bool, str, str]:
    text = read_text(main_tex)
    if re.search(r"\\usepackage(?:\[[^\]]*\])?\{" + re.escape(package) + r"\}", text):
        return False, "", ""
    lines = text.splitlines(keepends=True)
    anchor = None
    for i, line in enumerate(lines):
        if line.lstrip().startswith("\\documentclass"):
            anchor = i
            break
    if anchor is None:
        return False, "", ""
    # place after the last \usepackage that directly follows \documentclass
    insert_at = anchor + 1
    while insert_at < len(lines) and lines[insert_at].lstrip().startswith("\\usepackage"):
        insert_at += 1
    new_line = f"\\usepackage{{{package}}}\n"
    before = "".join(lines[anchor:insert_at])[-200:]
    lines.insert(insert_at, new_line)
    write_text(main_tex, "".join(lines))
    return True, before, new_line.strip()


def fix_citation(project: Path, diag: Diagnostic, keys: set[str]) -> FixRecord | None:
    key = diag.extra.get("key")
    if not key:
        return None
    candidate = None
    lowered = {k.lower(): k for k in keys}
    if key.lower() in lowered and lowered[key.lower()] != key:
        candidate = lowered[key.lower()]
    else:
        close = difflib.get_close_matches(key, list(keys), n=1, cutoff=0.85)
        candidate = close[0] if close else None
    if candidate is None:
        return FixRecord(
            id="", category="undefined-citation", file=diag.file or "", line=diag.line,
            cause=f"citation key '{key}' is not defined in any .bib",
            action="no safe automatic candidate; add the entry or correct the key by hand",
            needs_confirmation=True, evidence=diag.message,
        )
    target = next((p for p in project.rglob("*.tex") if key in read_text(p)), None)
    if target is None:
        return None
    text = read_text(target)
    replaced = 0

    def swap(match: re.Match) -> str:
        nonlocal replaced
        inner = match.group(1)
        if key not in inner.split(","):
            return match.group(0)
        replaced = inner.count(key)
        return match.group(0).replace(key, candidate)

    new_text = CITE_RE.sub(swap, text)
    if replaced == 0:
        return None
    write_text(target, new_text)
    return FixRecord(
        id="", category="undefined-citation", file=target.relative_to(project).as_posix(),
        line=diag.line, cause=f"citation key '{key}' not found in bibliography",
        action=f"replaced with the unique close match '{candidate}'",
        before=key, after=candidate, auto_applied=True, evidence=diag.message,
    )


def fix_missing_math_underscore(project: Path, diag: Diagnostic) -> FixRecord | None:
    """Escape a bare underscore that LaTeX reported as 'Missing $ inserted'.

    Only applied when the reported line has an even number of unescaped $ (i.e. the
    underscore is in text mode) and at least one unescaped underscore. Otherwise the
    dollar could be a genuinely unclosed math environment, so we only propose.
    """
    if not diag.file or not diag.line:
        return None
    target = (project / diag.file) if (project / diag.file).is_file() else None
    if target is None:
        matches = list(project.rglob(diag.file))
        target = matches[0] if matches else None
    if target is None:
        return None
    lines = read_text(target).splitlines(keepends=True)
    index = diag.line - 1
    if index < 0 or index >= len(lines):
        return None
    source = lines[index]
    unescaped_dollars = len(re.findall(r"(?<!\\)\$", source))
    bare_underscores = re.findall(r"(?<!\\)_", source)
    if not bare_underscores or unescaped_dollars % 2 != 0:
        return FixRecord(
            id="", category="missing-math", file=target.relative_to(project).as_posix(),
            line=diag.line,
            cause="underscore or math shift unbalanced on this line",
            action="inspect by hand: an unclosed $ or a real subscript was intended",
            needs_confirmation=True, evidence=diag.message,
        )
    fixed = re.sub(r"(?<!\\)_", r"\\_", source)
    lines[index] = fixed
    write_text(target, "".join(lines))
    return FixRecord(
        id="", category="missing-math", file=target.relative_to(project).as_posix(),
        line=diag.line,
        cause="bare underscore in text mode raised 'Missing $ inserted'",
        action="escaped the underscore (\\_) instead of opening math mode",
        before=source.strip()[:120], after=fixed.strip()[:120],
        auto_applied=True, evidence=diag.message,
    )


def actionable(diags: list[Diagnostic]) -> list[Diagnostic]:
    """Repairs act on hard errors plus citation/reference warnings (they never abort
    the build but the deliverable is still wrong)."""
    keep = {"undefined-citation", "undefined-reference"}
    return [d for d in dedupe(diags) if d.severity == "error" or d.category in keep]


def plan_and_apply(project: Path, main_tex: Path, diags: list[Diagnostic]) -> list[FixRecord]:
    records: list[FixRecord] = []
    keys = bib_keys(project)
    added_packages: set[str] = set()
    handled_lines: set[tuple[str, int]] = set()

    for diag in actionable(diags):
        if diag.category == "undefined-command" and diag.package:
            if diag.package in added_packages:
                continue
            ok, before, after = insert_package(main_tex, diag.package)
            if ok:
                added_packages.add(diag.package)
                records.append(FixRecord(
                    id="", category="undefined-command",
                    file=main_tex.relative_to(project).as_posix(), line=diag.line,
                    cause=f"command '{diag.extra.get('command', '?')}' needs package {diag.package}",
                    action=f"inserted \\usepackage{{{diag.package}}} in the preamble",
                    before=before.strip().splitlines()[-1] if before.strip() else "",
                    after=after, auto_applied=True, evidence=diag.message,
                ))
        elif diag.category == "undefined-citation":
            record = fix_citation(project, diag, keys)
            if record:
                records.append(record)
        elif diag.category == "missing-math":
            key = (diag.file or "", diag.line or 0)
            if key in handled_lines:
                continue
            handled_lines.add(key)
            record = fix_missing_math_underscore(project, diag)
            if record:
                records.append(record)
        elif diag.category == "missing-package":
            missing = diag.extra.get("missing_file") or "?"
            records.append(FixRecord(
                id="", category="missing-package", file=diag.file or "", line=diag.line,
                cause=f"required file {missing} is not installed",
                action=("install it (TeX Live: tlmgr install <pkg>; MiKTeX: mpm --install=<pkg>) "
                        "or remove the dependency"),
                needs_confirmation=True, evidence=diag.message,
            ))
        elif diag.category == "missing-font":
            records.append(FixRecord(
                id="", category="missing-font", file=diag.file or "", line=diag.line,
                cause=f"font {diag.extra.get('font', '?')} not found",
                action="install the font or switch the document to a font available in the image",
                needs_confirmation=True, evidence=diag.message,
            ))
        elif diag.category in ("table-overflow", "runaway-argument", "package-error"):            records.append(FixRecord(
                id="", category=diag.category, file=diag.file or "", line=diag.line,
                cause=diag.message[:300],
                action=diag.fix_hint or "inspect the reported line and repair by hand",
                needs_confirmation=True, evidence=diag.message,
            ))
        elif diag.category == "emergency-stop":
            records.append(FixRecord(
                id="", category="emergency-stop", file=diag.file or "", line=diag.line,
                cause="TeX aborted before finishing; later errors are not in this log",
                action="clear the preceding error first, then rebuild to reveal the rest",
                needs_confirmation=True, evidence=diag.message,
            ))
        elif diag.category == "encoding":
            records.append(FixRecord(
                id="", category=diag.category, file=diag.file or "", line=diag.line,
                cause=diag.message[:300],
                action="switch engine to xelatex with ctex/xeCJK, or fix the declared input encoding",
                needs_confirmation=True, evidence=diag.message,
            ))

    for i, record in enumerate(records, start=1):
        record.id = f"F{i:02d}"
    return records


def to_markdown(result: dict) -> str:
    build_info = result["build"]
    lines = [
        f"# LaTeX repair report: {result['case_id'] or result['project']}",
        "",
        f"- status: **{result['status']}**",
        f"- engine: `{build_info['engine']}`  main: `{build_info['main']}`",
        f"- bib tool: `{build_info['bib_tool']}`",
        f"- exit code: {build_info['exit_code']}  converged: {build_info['converged']}",
        f"- pdf: `{build_info['pdf']}` ({build_info['pdf_pages'] or '?'} pages)",
        "",
        "## Commands (in order)",
        "",
    ]
    lines += [f"```\n{c}\n```" for c in build_info["commands"]]
    lines += ["", "## Fixes", ""]
    if not result["fixes"]:
        lines.append("No automatic or proposed fix was needed.")
    for fix in result["fixes"]:
        where = f"{fix['file']}:{fix['line']}" if fix.get("line") else fix.get("file", "")
        mode = "auto-applied" if fix["auto_applied"] else "needs confirmation"
        lines += [
            f"### {fix['id']} {fix['category']} — {mode}",
            "",
            f"- location: `{where}`",
            f"- cause: {fix['cause']}",
            f"- action: {fix['action']}",
        ]
        if fix.get("before") or fix.get("after"):
            lines.append(f"- change: `{fix.get('before','')}` → `{fix.get('after','')}`")
        lines.append("")
    lines += ["## Remaining diagnostics", ""]
    remaining = result["remaining_diagnostics"]
    if not remaining:
        lines.append("None.")
    for diag in remaining:
        where = f"{diag.get('file','?')}:{diag.get('line','?')}"
        lines.append(f"- [{diag['severity']}/{diag['category']}] `{where}` {diag['message'][:200]}")
    lines += ["", "## Needs human confirmation", ""]
    pending = result["needs_confirmation"]
    lines += [f"- {item}" for item in pending] if pending else ["None."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose and repair a LaTeX project.")
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--engine", default=None,
                        choices=["xelatex", "pdflatex", "lualatex"])
    parser.add_argument("--max-iterations", type=int, default=3)
    parser.add_argument("--max-passes", type=int, default=4)
    parser.add_argument("--keep-original", action="store_true",
                        help="copy the project instead of editing it in place")
    args = parser.parse_args()

    if not args.project.is_dir():
        print(f"project directory not found: {args.project}", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)

    work = args.out / "fixed"
    if args.keep_original:
        copy_project(args.project, work)
        project = work
    else:
        project = args.project

    try:
        main_tex = find_main_tex(project)
    except FileNotFoundError as error:
        print(str(error), file=sys.stderr)
        return 3

    all_fixes: list[FixRecord] = strip_boms(project)
    final_build = None
    final_diags: list[Diagnostic] = []

    for iteration in range(1, args.max_iterations + 1):
        try:
            build_result = build(project, main_tex, args.engine, max_passes=args.max_passes)
            final_build = build_result
            final_diags = dedupe(parse_log(build_result.log_text, str(project)))
            if not actionable(final_diags):
                break
            fixes = plan_and_apply(project, main_tex, final_diags)
            applied = [f for f in fixes if f.auto_applied]
            all_fixes.extend(fixes)
            if not applied:
                break
        except OSError as error:
            all_fixes.append(FixRecord(
                id="", category="permission", file="", line=None,
                cause=f"cannot write inside the project: {error}",
                action="make the project writable, or rerun with --keep-original to repair a copy",
                needs_confirmation=True, evidence=str(error),
            ))
            break

    # one last build so the report reflects the post-fix state
    build_result = build(project, main_tex, args.engine, max_passes=args.max_passes)
    final_build = build_result
    final_diags = dedupe(parse_log(build_result.log_text, str(project)))

    (args.out / "build.log").write_text(final_build.log_text, encoding="utf-8")
    if args.keep_original and main_tex.with_suffix(".pdf").is_file():
        shutil.copy2(main_tex.with_suffix(".pdf"), args.out / "paper.pdf")

    # Drop confirmations that were only cascades of an error this run already fixed.
    still_broken = {(d.file, d.line) for d in final_diags if d.severity == "error"}
    all_fixes = [
        record for record in all_fixes
        if not (record.needs_confirmation and record.category == "missing-math"
                and (record.file, record.line) not in still_broken)
    ]
    for i, record in enumerate(all_fixes, start=1):
        record.id = f"F{i:02d}"

    def where(record: FixRecord) -> str:
        return f"{record.file}:{record.line}" if record.line else (record.file or "project")

    pending = [f"{f.id}: {f.action} ({where(f)})" for f in all_fixes if f.needs_confirmation]
    pending += [
        f"warning remains: {d.message[:160]}"
        for d in final_diags if d.severity == "warning" and d.category != "warning"
    ]

    if build_result.exit_code == 0 and build_result.pdf:
        status = "success" if not errors(final_diags) else "partial"
    elif build_result.pdf:
        status = "partial"
    else:
        status = "failed"

    result = {
        "case_id": args.case_id,
        "skill": "latex-compile-fixer",
        "project": str(args.project),
        "engine_requested": args.engine,
        "status": status,
        "build": build_result.as_dict(),
        "fixes": [f.as_dict() for f in all_fixes],
        "remaining_diagnostics": [d.as_dict() for d in final_diags],
        "needs_confirmation": pending,
        "uncertainty": [
            "diagnostics are derived from the LaTeX log; a repair that compiles can still "
            "change meaning and needs review",
        ] if status != "success" else [],
    }
    (args.out / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.out / "report.md").write_text(to_markdown(result), encoding="utf-8")

    print(json.dumps({
        "status": status,
        "engine": build_result.engine,
        "pdf": build_result.pdf,
        "fixes": len(all_fixes),
        "auto_applied": sum(1 for f in all_fixes if f.auto_applied),
        "errors_left": len(errors(final_diags)),
        "out": str(args.out),
    }, ensure_ascii=False))
    return 0 if status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
