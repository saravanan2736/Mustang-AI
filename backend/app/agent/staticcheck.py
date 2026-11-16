"""
A cheap check of the code the agent just wrote, for mistakes that pass `npm run build` and then crash the page:
a React hook used but never imported ("useEffect is not defined") and a JSX component used but never imported
or defined. The warning goes into the tool result, so the model fixes it while the file is fresh in its context.
It reads the text only (no parsing of the whole language), so it is deliberately narrow and quiet: it reports only
what it is sure about.
"""

import os
import re

CODE_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs")
_HOOK = re.compile(r"(?<![\w.$])(use(?:State|Effect|Ref|Memo|Callback|Context|Reducer|LayoutEffect|Id|Transition|DeferredValue))\s*\(")
_COMPONENT = re.compile(r"<([A-Z][A-Za-z0-9_]*)[\s/>]")
_IMPORT = re.compile(r"import\s+([^;]*?)\s+from\s+['\"][^'\"]+['\"]|import\s+['\"][^'\"]+['\"]", re.S)
_DECLARED = re.compile(r"(?:function|const|let|var|class)\s+([A-Za-z_$][\w$]*)")
_REACT_BUILTINS = {"Fragment", "StrictMode", "Suspense", "Profiler"}  # (they must still be imported; listed for clarity)


def _imported_names(text: str) -> set[str]:
    names: set[str] = set()
    for m in _IMPORT.finditer(text):
        clause = m.group(1) or ""
        for part in re.split(r"[{},]", clause):
            part = part.strip()
            if not part:
                continue
            if " as " in part:
                part = part.split(" as ")[-1].strip()
            part = part.removeprefix("* as ").strip().removeprefix("type ").strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", part):
                names.add(part)
    return names


def _strip_comments_and_strings(text: str) -> str:
    """Remove comments and string/template contents so words inside them are not mistaken for code."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"(?<!:)//[^\n]*", " ", text)
    text = re.sub(r"'(?:\\.|[^'\\\n])*'", "''", text)
    text = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', text)
    return text


def warnings_for(path: str, text: str) -> list[str]:
    """Plain sentences about names used in `text` that the file never imports or declares (empty if all fine)."""
    if os.path.splitext(path)[1].lower() not in CODE_SUFFIXES or len(text) > 400_000:
        return []
    code = _strip_comments_and_strings(text)
    known = _imported_names(text) | set(_DECLARED.findall(code))
    out: list[str] = []

    hooks = sorted({h for h in _HOOK.findall(code) if h not in known})
    for h in hooks:
        out.append(f"{h} is used but not imported or defined: add `import {{ {h} }} from 'react'`.")

    if path.lower().endswith((".jsx", ".tsx")):
        parts = sorted({c for c in _COMPONENT.findall(code) if c not in known and c not in _REACT_BUILTINS})
        for c in parts:
            out.append(f"<{c}> is used but not imported or defined in this file.")
    return out[:5]


def note_for(path: str, text: str) -> str:
    """The text appended to a tool result, or an empty string."""
    found = warnings_for(path, text)
    if not found:
        return ""
    return ("\nWarning: this file will crash when it runs even though a build may pass. "
            + " ".join(found) + " Fix it now with a small edit.")


# --- relative imports that point at files that do not exist ---------------------------------------

_REL_IMPORT = re.compile(r"""(?:import\s+(?:[^;'"]*?\s+from\s+)?|export\s+[^;'"]*?\s+from\s+|require\(|import\()\s*['"](\.{1,2}/[^'"]*)['"]""")
_RESOLVE_SUFFIXES = ("", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".json", ".css", ".scss", ".vue", ".svelte")
_INDEX_NAMES = ("index.js", "index.jsx", "index.ts", "index.tsx", "index.mjs")


def _resolves(base: str, spec: str) -> bool:
    target = os.path.normpath(os.path.join(os.path.dirname(base), spec))
    for suffix in _RESOLVE_SUFFIXES:
        candidate = target + suffix
        if os.path.isfile(candidate):
            return True
    return os.path.isdir(target) and any(os.path.isfile(os.path.join(target, n)) for n in _INDEX_NAMES)


def unresolved_imports(root: str, rel_paths: list[str]) -> list[str]:
    """For each code file given (paths relative to the workspace `root`), the relative imports ('./x', '../y.css')
    that do not lead to an existing file: 'src/App.jsx imports ./components/Contact (no such file)'."""
    out: list[str] = []
    for rel in sorted(set(rel_paths)):
        if os.path.splitext(rel)[1].lower() not in CODE_SUFFIXES:
            continue
        path = os.path.join(root, rel)
        try:
            text = open(path, encoding="utf-8", errors="replace").read(400_001)
        except OSError:
            continue
        for spec in dict.fromkeys(_REL_IMPORT.findall(_strip_comments(text))):
            if not _resolves(path, spec):
                out.append(f"{rel.replace(chr(92), '/')} imports {spec} (no such file)")
    return out[:8]


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"(?<!:)//[^\n]*", " ", text)


# --- files that were written but are never used by the app ----------------------------------------

_SCRIPT_SRC = re.compile(r"""<script[^>]*\bsrc=["']([^"']+)["']""", re.I)
_SKIP_DIRS = {"node_modules", "dist", "build", ".git", ".mustang-backups", "coverage"}


def _resolve_path(base: str, spec: str) -> str | None:
    """The file a relative import points at (as the bundler would find it), or None."""
    target = os.path.normpath(os.path.join(os.path.dirname(base), spec))
    for suffix in _RESOLVE_SUFFIXES:
        if os.path.isfile(target + suffix):
            return os.path.normpath(target + suffix)
    if os.path.isdir(target):
        for name in _INDEX_NAMES:
            if os.path.isfile(os.path.join(target, name)):
                return os.path.normpath(os.path.join(target, name))
    return None


def _imports_of(path: str) -> list[str]:
    try:
        text = open(path, encoding="utf-8", errors="replace").read(400_001)
    except OSError:
        return []
    found = []
    for spec in dict.fromkeys(_REL_IMPORT.findall(_strip_comments(text))):
        resolved = _resolve_path(path, spec)
        if resolved:
            found.append(resolved)
    return found


def _web_projects(root: str) -> list[tuple[str, str]]:
    """(project folder, entry script) for each index.html under `root` (up to 3 levels) that names a script."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        if os.path.relpath(dirpath, root).count(os.sep) >= 3:
            dirnames[:] = []
        if "index.html" in filenames:
            try:
                html = open(os.path.join(dirpath, "index.html"), encoding="utf-8", errors="replace").read(200_000)
            except OSError:
                continue
            m = _SCRIPT_SRC.search(html)
            if m and not m.group(1).startswith(("http:", "https:", "//")):
                entry = os.path.normpath(os.path.join(dirpath, m.group(1).lstrip("/")))
                if os.path.isfile(entry):
                    out.append((os.path.normpath(dirpath), entry))
    return out


def unused_files(root: str, rel_paths: list[str]) -> list[str]:
    """Code files (paths relative to `root`) that were written under a web project's src folder but are not reachable
    through imports from the page's entry script: written, yet the page never uses them (seen: a whole portfolio of
    components written while the stock template kept rendering). Only checks projects that have an index.html."""
    root = os.path.normpath(root)
    unused: list[str] = []
    for project, entry in _web_projects(root):
        reachable = {entry}
        stack = [entry]
        while stack:
            for dep in _imports_of(stack.pop()):
                if dep not in reachable:
                    reachable.add(dep)
                    stack.append(dep)
        src = os.path.join(project, "src") + os.sep
        for rel in sorted(set(rel_paths)):
            full = os.path.normpath(os.path.join(root, rel))
            if (full.startswith(src) and full not in reachable and os.path.isfile(full)
                    and os.path.splitext(full)[1].lower() in CODE_SUFFIXES + (".css", ".scss")
                    and ".config." not in os.path.basename(full)):
                unused.append(rel.replace(chr(92), "/"))
    return unused[:8]


def project_language_note(root: str, rel_path: str) -> str:
    """A warning when a .js/.jsx file is written inside a TypeScript project (a tsconfig above it): the build runs
    `tsc` first and fails on untyped modules ("Could not find a declaration file"), seen after the model picked the
    react-ts template and then wrote .jsx components. Empty string when all is well."""
    ext = os.path.splitext(rel_path)[1].lower()
    if ext not in (".js", ".jsx") or os.path.basename(rel_path).lower().endswith((".config.js", ".config.mjs")):
        return ""
    folder = os.path.dirname(os.path.join(root, rel_path))
    root = os.path.normpath(root)
    while True:
        if any(os.path.isfile(os.path.join(folder, n)) for n in ("tsconfig.json", "tsconfig.app.json")):
            if "src" in os.path.relpath(os.path.join(root, rel_path), folder).replace(chr(92), "/").split("/"):
                return (f"\nWarning: this project is TypeScript (it has a tsconfig), so a {ext} file under src makes the "
                        f"build's type check fail. Write it as {ext.replace('js', 'ts')} instead and import it without an extension.")
            return ""
        parent = os.path.dirname(folder)
        if os.path.normpath(folder) == root or parent == folder:
            return ""
        folder = parent
