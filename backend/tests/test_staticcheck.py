"""The write-time check for names that build fine but crash the page ("useEffect is not defined")."""

import asyncio

import pytest

from app.agent import staticcheck, tools
from app.agent.registry import ToolContext
from app.agent.workspace import Workspace

GOOD = """import { useState, useEffect as onMount } from 'react'
import Hero from './Hero'
// useRef( appears only in a comment, and <Ghost> too
const note = "useMemo( in a string and <Nope> too"
export default function App() {
  const [n, setN] = useState(0)
  onMount(() => {}, [])
  return <div><Hero /><Footer /><Card.Item /></div>
}
function Footer() { return <p>{note}</p> }
"""


def test_a_file_that_imports_and_defines_what_it_uses_gets_no_warning():
    assert staticcheck.warnings_for("src/App.jsx", GOOD) == []
    assert staticcheck.note_for("src/App.jsx", GOOD) == ""


def test_an_unimported_hook_and_an_undefined_component_are_reported():
    bad = "import { useState } from 'react'\nexport default () => { useEffect(() => {}, []); const [a] = useState(); return <Nav /> }\n"
    found = staticcheck.warnings_for("src/Header.jsx", bad)
    assert any("useEffect is used but not imported" in w for w in found)
    assert any("<Nav> is used but not imported or defined" in w for w in found)
    note = staticcheck.note_for("src/Header.jsx", bad)
    assert note.startswith("\nWarning:") and "import { useEffect } from 'react'" in note


def test_namespace_imports_and_non_code_files_are_left_alone():
    star = "import * as React from 'react'\nexport const A = () => { React.useEffect(() => {}); return null }\n"
    assert staticcheck.warnings_for("a.jsx", star) == []
    assert staticcheck.warnings_for("style.css", "useEffect(") == []
    assert staticcheck.warnings_for("a.js", "useEffect(() => {})") != []  # plain .js: hooks are checked, tags are not
    assert staticcheck.warnings_for("a.js", "const x = <Nav />") == []


@pytest.mark.asyncio
async def test_create_file_and_edit_file_results_carry_the_warning(tmp_path):
    ctx = ToolContext(workspace=Workspace(tmp_path), conversation_id="sc")
    bad = "export default () => { useEffect(() => {}, []); return null }\n"
    created = await tools._prepare_create("Header.jsx", bad, ctx).apply("c1")
    assert created.startswith("Created Header.jsx") and "useEffect is used but not imported" in created
    fixed = "import { useEffect } from 'react'\n" + bad
    replaced = await tools._prepare_create("Header.jsx", fixed, ctx).apply("c2")
    assert replaced.startswith("Replaced Header.jsx") and "Warning" not in replaced
    (tmp_path / "Foot.jsx").write_text("export default () => <p>x</p>\n", encoding="utf-8")
    edit = await tools._prepare_edit("Foot.jsx", "<p>x</p>", "<Missing />", ctx).apply("c3")
    assert edit.startswith("Edited Foot.jsx") and "<Missing> is used but not imported" in edit
    plain = await tools._prepare_create("notes.md", "useEffect( here\n", ctx).apply("c4")
    assert "Warning" not in plain


def test_relative_imports_that_point_nowhere_are_found(tmp_path):
    (tmp_path / "src" / "components").mkdir(parents=True)
    (tmp_path / "src" / "lib").mkdir()
    for name in ("components/Hero.jsx", "index.css", "lib/index.js", "data.json"):
        (tmp_path / "src" / name).write_text("x", encoding="utf-8")
    (tmp_path / "src" / "App.jsx").write_text(
        "import Hero from './components/Hero'\nimport Contact from './components/Contact'\nimport './index.css'\n"
        "import '../styles/main.css'\nimport lib from './lib'\nimport data from './data.json'\nimport React from 'react'\n"
        "// import X from './commented'\nexport { y } from './nothing'\n", encoding="utf-8")
    found = staticcheck.unresolved_imports(str(tmp_path), ["src/App.jsx", "src/index.css", "src/missing.jsx"])
    assert found == ["src/App.jsx imports ./components/Contact (no such file)",
                     "src/App.jsx imports ../styles/main.css (no such file)",
                     "src/App.jsx imports ./nothing (no such file)"]
    assert staticcheck.unresolved_imports(str(tmp_path), ["src/components/Hero.jsx"]) == []
