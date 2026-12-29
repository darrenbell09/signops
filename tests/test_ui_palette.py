"""Command palette, toasts, confirm dialog and motion."""

from tests.test_console_ui import SCRIPTS
from tests.ui_helpers import code, needs_node, read, run_js

CMDS = ('[{label: "Audit log", group: "Go to"}, {label: "Sales", group: "Signature"},'
        '{label: "Team sales", group: "Signature"},'
        '{label: "Ada", group: "Employee", keywords: "ada@acme.example", searchOnly: true}]')


@needs_node
def test_filter_commands():
    def labels(q):
        return run_js("palette.js", f'm.filterCommands({CMDS}, "{q}").map((c) => c.label)')

    assert labels("") == ["Audit log", "Sales", "Team sales"]
    assert labels("SALES") == ["Sales", "Team sales"]
    assert labels("acme.example") == ["Ada"]
    assert labels("signature team") == ["Team sales"]
    assert labels("zzz") == []


@needs_node
def test_palette_is_bounded_and_wraps():
    assert run_js("palette.js", 'm.filterCommands(Array(100).fill({label: "a", group: "b"}), "a").length') == 40
    assert run_js("palette.js", "[m.stepIndex(0, -1, 3), m.stepIndex(2, 1, 3), m.stepIndex(0, 1, 0)]") == [2, 0, 0]


def test_palette_is_closed_while_locked_and_never_writes():
    app = code("app.js")
    assert "if (!state.sessionUnlocked || !state.org) return [];" in app
    assert "if (!unlocked) {\n    closePalette();" in app
    assert "api(" not in code("palette.js")


@needs_node
def test_only_plain_success_becomes_a_toast():
    got = run_js("common.js", '[m.isToast("Saved", "ok", null), m.isToast("No", "err", null),'
                              'm.isToast("Saved", "ok", {}), m.isToast("Info", "", null), m.isToast("", "ok", null)]')
    assert got == [True, False, False, False, False]


def test_confirm_dialog_replaces_native_confirm():
    for name in SCRIPTS:
        assert "window.confirm" not in code(name)
    src = code("confirm.js")
    assert "let ok = false" in src and 'button("Cancel", "btn", () => dlg.close(), { autofocus: true })' in src
    assert "if (!confirmed) return;" in code("app.js")


def test_reduced_motion_disables_animation():
    css = read("styles.css")
    block = css[css.index("@media (prefers-reduced-motion: reduce)"):][:200]
    assert "animation: none !important" in block and "transition: none !important" in block
