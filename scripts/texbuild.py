r"""Build a LaTeX project with a self-contained multi-pass driver.

Deliberately does not depend on latexmk (which needs Perl): the driver decides the
engine, runs the bibliography tool, and repeats passes until the log stops asking for
a rerun or the pass budget is spent.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

ENGINES = {"xelatex", "pdflatex", "lualatex"}
MAGIC_RE = re.compile(r"^%+\s*!\s*T[Ee]X\s+(?:program|encoding|TS-program)\s*=\s*(\w+)", re.M)
XETEX_HINTS = ("ctex", "xeCJK", "fontspec", "unicode-math", "polyglossia")
RUNNER = {"xelatex": ["xelatex"], "pdflatex": ["pdflatex"], "lualatex": ["lualatex"]}
MAX_PASSES = 4


@dataclass
class PassResult:
    index: int
    command: str
    exit_code: int
    duration_s: float
    rerun_requested: bool
    pdf_bytes: int
    log_tail: str


@dataclass
class BuildResult:
    engine: str
    main: str
    bib_tool: str | None
    passes: list[PassResult] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    exit_code: int = 0
    pdf: str | None = None
    pdf_pages: int | None = None
    log_text: str = ""
    converged: bool = False
    duration_s: float = 0.0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "engine": self.engine,
            "main": self.main,
            "bib_tool": self.bib_tool,
            "commands": self.commands,
            "exit_code": self.exit_code,
            "pdf": self.pdf,
            "pdf_pages": self.pdf_pages,
            "converged": self.converged,
            "duration_s": round(self.duration_s, 2),
            "passes": [asdict(p) for p in self.passes],
            "notes": self.notes,
        }


def find_main_tex(project: Path) -> Path:
    r"""Prefer a root .tex that declares \documentclass and is not an \input fragment."""
    candidates = []
    for tex in sorted(project.rglob("*.tex")):
        try:
            text = tex.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\\documentclass" in text:
            candidates.append((len(tex.relative_to(project).parts), tex))
    if not candidates:
        raise FileNotFoundError(f"no .tex with \\documentclass under {project}")
    candidates.sort(key=lambda item: (item[0], len(item[1].name)))
    return candidates[0][1]


def detect_engine(main_tex: Path, text: str | None = None) -> str:
    text = text if text is not None else main_tex.read_text(encoding="utf-8", errors="replace")
    magic = MAGIC_RE.search(text)
    if magic and magic.group(1).lower() in ENGINES:
        return magic.group(1).lower()
    lowered = text.lower()
    if any(hint.lower() in lowered for hint in XETEX_HINTS):
        return "xelatex"
    if "luatex" in lowered or "luacode" in lowered:
        return "lualatex"
    return "pdflatex"


def detect_bib_tool(text: str) -> str | None:
    if "\\addbibresource" in text:
        return "biber"
    if "\\bibliography{" in text:
        if re.search(r"biblatex", text) and "backend=bibtex" not in text:
            return "biber"
        return "bibtex"
    return None


def _read_log(main_tex: Path) -> tuple[str, str]:
    base = main_tex.with_suffix("")
    log_file = base.with_suffix(".log")
    out_file = base.with_suffix(".out")
    log_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
    out_text = out_file.read_text(encoding="utf-8", errors="replace") if out_file.is_file() else ""
    return log_text, out_text


def _run(cmd: list[str], cwd: Path, timeout_s: int = 300) -> tuple[int, str, float]:
    started = time.time()
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            errors="replace", timeout=timeout_s,
        )
        code = proc.returncode
        output = (proc.stdout or "") + (proc.stderr or "")
    except FileNotFoundError:
        code, output = 127, f"{cmd[0]} not found on PATH"
    except subprocess.TimeoutExpired:
        code, output = 124, f"{cmd[0]} exceeded {timeout_s}s"
    return code, output, time.time() - started


def _aux_state(main_tex: Path) -> dict[str, float]:
    state = {}
    for suffix in (".aux", ".toc", ".lof", ".lot", ".bcf", ".bbl"):
        path = main_tex.with_suffix(suffix)
        if path.is_file():
            state[suffix] = path.stat().st_mtime
    return state


def build(project: Path, main_tex: Path, engine: str | None = None,
          max_passes: int = MAX_PASSES, timeout_s: int = 300) -> BuildResult:
    """Compile until convergence; never stop at the first error."""
    text = main_tex.read_text(encoding="utf-8", errors="replace")
    engine = engine or detect_engine(main_tex, text)
    if engine not in ENGINES:
        raise ValueError(f"unsupported engine: {engine}")
    bib_tool = detect_bib_tool(text)

    relative_main = main_tex.relative_to(project).as_posix()
    result = BuildResult(engine=engine, main=relative_main, bib_tool=bib_tool)
    started = time.time()
    log_text = ""

    for index in range(1, max_passes + 1):
        cmd = RUNNER[engine] + ["-interaction=nonstopmode", "-file-line-error", relative_main]
        code, output, duration = _run(cmd, project, timeout_s)
        result.commands.append(" ".join(cmd))
        log_text, _ = _read_log(main_tex)
        combined = log_text + "\n" + output
        rerun = bool(
            re.search(r"Rerun to get|Label\(s\) may have changed|There were undefined references|"
                      r"Please \(re\)run|Rerun LaTeX|Package rerunfilecheck Warning", combined, re.I)
        )
        pdf_path = main_tex.with_suffix(".pdf")
        pdf_bytes = pdf_path.stat().st_size if pdf_path.is_file() else 0
        result.passes.append(PassResult(
            index=index, command=" ".join(cmd), exit_code=code,
            duration_s=round(duration, 2), rerun_requested=rerun,
            pdf_bytes=pdf_bytes, log_tail="\n".join(combined.splitlines()[-6:]),
        ))
        result.exit_code = code

        if code == 0 and index == 1 and bib_tool:
            bib_cmd = [bib_tool, main_tex.stem]
            bib_code, bib_output, bib_duration = _run(bib_cmd, project, timeout_s)
            result.commands.append(" ".join(bib_cmd))
            result.passes.append(PassResult(
                index=0, command=" ".join(bib_cmd), exit_code=bib_code,
                duration_s=round(bib_duration, 2), rerun_requested=True,
                pdf_bytes=pdf_bytes, log_tail="\n".join(bib_output.splitlines()[-6:]),
            ))
            if bib_code != 0:
                result.notes.append(f"{bib_tool} exited {bib_code}; citations may stay undefined")
            rerun = True

        if code != 0:
            # A failed pass cannot converge; still try one more only if a rerun was asked for
            # and the failure was a missing .bbl from the first pass.
            if index < max_passes and rerun and "No file" in combined:
                continue
            break
        if not rerun and index >= 1:
            result.converged = True
            break
        if index >= 2:
            before = _aux_state(main_tex)
            if index == max_passes:
                break
        if not rerun:
            result.converged = True
            break

    result.log_text = log_text
    pdf_path = main_tex.with_suffix(".pdf")
    if pdf_path.is_file():
        result.pdf = pdf_path.relative_to(project).as_posix()
        result.pdf_pages = _count_pages(pdf_path)
    result.duration_s = time.time() - started
    return result


def _count_pages(pdf_path: Path) -> int | None:
    try:
        data = pdf_path.read_bytes()
    except OSError:
        return None
    return max(len(re.findall(rb"/Type\s*/Page[^s]", data)), 0) or None


def copy_project(source: Path, target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return target
