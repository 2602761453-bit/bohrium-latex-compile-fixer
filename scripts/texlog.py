"""Parse LaTeX logs into structured, line-addressed diagnostics.

Handles both plain TeX logs and `-file-line-error` logs, so it does not stop at the
first error: every `!` block and every file-line-error entry becomes one record.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict, field

# file:line: message  (from -file-line-error)
FILE_LINE_RE = re.compile(r"^(?P<file>[^:\n]+\.(?:tex|sty|cls|def|bib|aux|bbl|cfg|clo)):(?P<line>\d+):\s*(?P<msg>.+)$")
# ! message
BANG_RE = re.compile(r"^!\s*(?P<msg>.+)$")
# l.123 followed by context
LINE_CTX_RE = re.compile(r"^l\.(?P<line>\d+)\s*(?P<ctx>.*)$")
# a file opened as (./sections/intro.tex, or as an absolute path with a drive letter
OPEN_FILE_RE = re.compile(r"\((?P<path>(?:[A-Za-z]:)?[^\s()]*?\.(?:tex|sty|cls|def|cfg|clo|bbl))")
OVERFULL_RE = re.compile(
    r"^(?P<kind>Overfull|Underfull)\s+\\[hv]box\s*\((?P<amount>[-\d.]+)pt too (?P<dir>wide|high)\)"
    r"(?:\s+in paragraph at lines\s+(?P<l1>\d+)--(?P<l2>\d+))?"
)
CITATION_UNDEF_RE = re.compile(r"Citation\s+[`'](?P<key>[^']+)'\s+.*?undefined", re.I)
REF_UNDEF_RE = re.compile(r"Reference\s+[`'](?P<key>[^']+)'\s+.*?undefined", re.I)
FILE_NOT_FOUND_RE = re.compile(r"File\s+[`'](?P<name>[^']+)'\s+not found", re.I)
FONT_NOT_FOUND_RE = re.compile(r"(?:The )?font\s+[`\"'](?P<name>[^\"'`]+)[\"'`]\s+(?:cannot be found|not found)", re.I)
RERUN_RE = re.compile(
    r"(Rerun to get|Label\(s\) may have changed|There were undefined references|"
    r"Please \(re\)run|Package rerunfilecheck Warning|Rerun LaTeX|run Biber|run BibTeX)",
    re.I,
)

# Command -> package that defines it. Only entries whose fix is unambiguous.
COMMAND_PACKAGE = {
    "\\toprule": "booktabs", "\\midrule": "booktabs", "\\bottomrule": "booktabs",
    "\\cmidrule": "booktabs",
    "\\SI": "siunitx", "\\si": "siunitx", "\\num": "siunitx", "\\qty": "siunitx",
    "\\celsius": "siunitx", "\\degree": "siunitx",
    "\\textcelsius": "textcomp", "\\textdegree": "textcomp",
    "\\multirow": "multirow", "\\multicolumn": None,
    "\\includegraphics": "graphicx", "\\rotatebox": "graphicx", "\\resizebox": "graphicx",
    "\\url": "hyperref", "\\href": "hyperref", "\\hypersetup": "hyperref",
    "\\textcolor": "xcolor", "\\colorbox": "xcolor", "\\definecolor": "xcolor",
    "\\mathbb": "amssymb", "\\mathfrak": "amssymb", "\\varnothing": "amssymb",
    "\\boxed": "amsmath", "\\text": "amsmath", "\\eqref": "amsmath",
    "\\bm": "bm", "\\boldsymbol": "amsmath",
    "\\captionof": "caption", "\\captionsetup": "caption",
    "\\newcolumntype": "array",
    "\\makecell": "makecell", "\\thead": "makecell",
    "\\lstinline": "listings", "\\lstinputlisting": "listings",
    "\\citet": "natbib", "\\citep": "natbib", "\\citealt": "natbib", "\\citeauthor": "natbib",
    "\\checkmark": "amssymb", "\\usepackage": None,
}

CATEGORY_RULES = [
    ("missing-package", re.compile(r"File\s+[`'][^']+\.sty'\s+not found", re.I)),
    ("missing-class", re.compile(r"File\s+[`'][^']+\.cls'\s+not found", re.I)),
    ("missing-font", FONT_NOT_FOUND_RE),
    ("undefined-citation", CITATION_UNDEF_RE),
    ("undefined-reference", REF_UNDEF_RE),
    ("undefined-command", re.compile(r"Undefined control sequence", re.I)),
    ("missing-math", re.compile(r"Missing \$ inserted|Extra \}", re.I)),
    ("table-overflow", re.compile(r"Overfull \\hbox", re.I)),
    ("encoding", re.compile(r"Unicode char|invalid in math mode|inputenc|UTF-8", re.I)),
    ("runaway-argument", re.compile(r"Runaway argument|File ended while scanning", re.I)),
    ("package-error", re.compile(r"Package .* Error", re.I)),
    ("class-error", re.compile(r"Class .* Error", re.I)),
    ("emergency-stop", re.compile(r"Emergency stop|Fatal error", re.I)),
]


@dataclass
class Diagnostic:
    severity: str            # error | warning | info
    category: str
    message: str
    file: str | None = None
    line: int | None = None
    context: str = ""
    fixable: bool = False
    fix_hint: str = ""
    package: str | None = None
    extra: dict = field(default_factory=dict)

    def key(self) -> tuple:
        return (self.category, self.file, self.line, self.message[:80])

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", {}, [])}


def classify(message: str) -> str:
    for name, pattern in CATEGORY_RULES:
        if pattern.search(message):
            return name
    if message.startswith("LaTeX Warning") or "Warning" in message:
        return "warning"
    return "error"


def _package_for_command(command: str) -> str | None:
    return COMMAND_PACKAGE.get(command)


def parse_log(text: str, project_root: str = "") -> list[Diagnostic]:
    """Return every diagnostic in the log, in file order."""
    out: list[Diagnostic] = []
    lines = text.splitlines()
    current_file: str | None = None
    root = project_root.replace("\\", "/").rstrip("/") if project_root else ""

    for index, raw in enumerate(lines):
        line = raw.rstrip()

        opened = OPEN_FILE_RE.search(line)
        if opened:
            candidate = opened.group("path")
            normalized = candidate.replace("\\", "/")
            # Package internals (l3backend, expl3, ...) must not steal attribution from
            # the user's own source file; only switch when the opened file is in the project.
            if not root or normalized.startswith(root) or "/" not in normalized:
                current_file = candidate
            elif current_file is None:
                current_file = candidate

        match = None
        severity = "error"

        fl = FILE_LINE_RE.match(line)
        if fl:
            msg = fl.group("msg").strip()
            ctx = ""
            line_no = int(fl.group("line"))
            # -file-line-error puts "l.NNN <source>" on one of the next lines
            for follow in lines[index + 1:index + 5]:
                ctx_match = LINE_CTX_RE.match(follow.strip())
                if ctx_match:
                    ctx = ctx_match.group("ctx").strip()
                    break
            match = {"file": fl.group("file"), "line": line_no, "msg": msg, "ctx": ctx}
        else:
            bang = BANG_RE.match(line)
            if bang:
                msg = bang.group("msg").strip()
                line_no = None
                ctx = ""
                for follow in lines[index + 1:index + 6]:
                    ctx_match = LINE_CTX_RE.match(follow.strip())
                    if ctx_match:
                        line_no = int(ctx_match.group("line"))
                        ctx = ctx_match.group("ctx").strip()
                        break
                match = {"file": current_file, "line": line_no, "msg": msg, "ctx": ctx}

        if match is not None:
            message = match["msg"]
            category = classify(message)
            diag = Diagnostic(
                severity="error",
                category=category,
                message=message,
                file=match.get("file"),
                line=match.get("line"),
                context=match.get("ctx", ""),
            )
            command = ""
            if diag.context:
                found = re.search(r"\\[A-Za-z@]+", diag.context)
                command = found.group(0) if found else ""
            diag.extra["command"] = command
            diag.package = _package_for_command(command) if command else None
            if category == "undefined-command" and command:
                if diag.package:
                    diag.fixable = True
                    diag.fix_hint = f"add \\usepackage{{{diag.package}}}"
                else:
                    diag.fix_hint = "check spelling or find the defining package"
            elif category == "missing-package":
                name = FILE_NOT_FOUND_RE.search(message)
                diag.fix_hint = f"install the package that provides {name.group('name') if name else 'it'}"
                diag.extra["missing_file"] = name.group("name") if name else None
            elif category == "missing-font":
                font = FONT_NOT_FOUND_RE.search(message)
                diag.extra["font"] = font.group("name") if font else None
                diag.fix_hint = "install the font or switch to a bundled one"
            elif category in ("undefined-citation", "undefined-reference"):
                key = (CITATION_UNDEF_RE.search(message) or REF_UNDEF_RE.search(message))
                diag.extra["key"] = key.group("key") if key else None
                diag.fix_hint = "check the .bib/.aux for the right key; rerun bib/biber"
            elif category == "table-overflow":
                diag.fix_hint = "reflow the table (p{} column, tabularx, longtable) instead of scaling"
            elif category == "missing-math":
                diag.fix_hint = "escape the special character or wrap it in math mode"
            out.append(diag)
            continue

        overfull = OVERFULL_RE.match(line)
        if overfull:
            severity = "warning"
            l1 = overfull.group("l1")
            diag = Diagnostic(
                severity="warning",
                category="table-overflow" if "wide" in (overfull.group("dir") or "") else "box-overflow",
                message=line,
                file=current_file,
                line=int(l1) if l1 else None,
                fix_hint="inspect the offending paragraph/table; avoid \\resizebox as a cure",
            )
            out.append(diag)
            continue

        if "LaTeX Warning" in line or "Package" in line and "Warning" in line:
            cit = CITATION_UNDEF_RE.search(line)
            ref = REF_UNDEF_RE.search(line)
            category = "undefined-citation" if cit else "undefined-reference" if ref else "warning"
            key = (cit or ref).group("key") if (cit or ref) else None
            line_no = None
            on_input = re.search(r"on input line (\d+)", line)
            if on_input:
                line_no = int(on_input.group(1))
            out.append(Diagnostic(
                severity="warning", category=category, message=line.strip(),
                file=current_file, line=line_no,
                fix_hint="rerun bib/biber and the engine until these disappear" if key else "",
                extra={"key": key} if key else {},
            ))
    return out


def needs_rerun(log_text: str) -> bool:
    return bool(RERUN_RE.search(log_text))


def errors(diags: list[Diagnostic]) -> list[Diagnostic]:
    return [d for d in diags if d.severity == "error"]


def dedupe(diags: list[Diagnostic]) -> list[Diagnostic]:
    seen, out = set(), []
    for d in diags:
        k = d.key()
        if k not in seen:
            seen.add(k)
            out.append(d)
    return out
