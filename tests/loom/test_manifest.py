"""Every body folder declares one harness template, and a hole in it is refused.

Step 1 of the body-rails design: a ``manifest`` per harness ``bodies/<shell>/``
with the same fields for every harness, a check that the manifest agrees with
the folder, and a failure case for every missing required field.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from brr.loom.runtime import adapters, manifest, providers
from brr.loom.runtime.home import Home

BODIES = Path(manifest.__file__).parent / "bodies"
OFFERED = adapters.default_order()
BUNDLED = sorted(p.name for p in BODIES.iterdir()
                 if p.is_dir() and (p / "run").is_file() and p.name != "fake")


def _text(shell: str = "claude") -> str:
    return (BODIES / shell / "manifest").read_text(encoding="utf-8")


def _lines(text: str) -> list[str]:
    return text.splitlines()


def _field_index(lines: list[str], field: str) -> int:
    for index, raw in enumerate(lines):
        line = raw.split("#", 1)[0].strip()
        if line.split() and line.split()[0] == field:
            return index
    raise AssertionError(f"{field!r} is not in the manifest text")


def _home_with(tmp_path, text: str, *, cache: str | None = None, tanks: str | None = None) -> Home:
    folder = tmp_path / "loom" / "bodies" / "odd"
    folder.mkdir(parents=True)
    run = folder / "run"
    run.write_text("#!/bin/sh\n")
    run.chmod(0o755)
    (folder / "usage").write_text("#!/bin/sh\n")
    if cache is not None:
        (folder / "cache").write_text(cache)
    if tanks is not None:
        (folder / "tanks").write_text(tanks)
    (folder / "manifest").write_text(text)
    return Home(tmp_path)


def test_every_bundled_body_declares_a_complete_template(tmp_path):
    home = Home(tmp_path)
    assert set(OFFERED) | set(providers.PROVIDERS) | {"kiro"} == set(BUNDLED)
    for shell in BUNDLED:
        template = manifest.declared(home, shell)
        assert set(template.values) == set(manifest.FIELDS)
        for field in manifest.REQUIRED:
            assert template[field] != manifest.UNSUPPORTED, (shell, field)
            assert template.supports(field)


def test_the_template_matches_what_the_folder_gives(tmp_path):
    home = Home(tmp_path)
    for shell in BUNDLED:
        folder = BODIES / shell
        template = manifest.declared(home, shell)
        assert os.access(folder / "run", os.X_OK), f"{shell}/run is not executable"
        assert (folder / "usage").is_file(), f"{shell} declares usage but has no usage script"
        assert (folder / "tanks").is_file(), f"{shell} has no tanks file"
        cache_file = folder / "cache"
        if cache_file.is_file():
            assert template["cache"] == cache_file.read_text(encoding="utf-8").strip()
        else:
            assert template["cache"] == manifest.UNSUPPORTED


def test_the_offered_templates_match_the_designed_capabilities(tmp_path):
    """The design's 'Today' column, one field at a time, so the manifests cannot drift silently."""
    home = Home(tmp_path)
    templates = {shell: manifest.declared(home, shell) for shell in OFFERED}
    assert {s for s, t in templates.items() if t["wall"] == "one-call"} == {"claude"}
    assert {s for s, t in templates.items() if t["cache"] != manifest.UNSUPPORTED} == {"claude"}
    assert {s for s, t in templates.items() if t["spend"] == "transcript"} == {"claude", "codex"}
    assert {s for s, t in templates.items() if t["start"] == manifest.UNSUPPORTED} == {"vibe"}
    assert {s for s, t in templates.items() if t["usage"] == "unmetered"} == {"vibe", "agy", "copilot"}
    assert {s for s, t in templates.items() if t["pre.rewrite"] == manifest.UNSUPPORTED} == {"vibe", "copilot"}
    assert templates["agy"]["pre.rewrite"] == "overwrite"
    assert {s for s, t in templates.items() if t["pre.rewrite"] == "updated-input"} == {
        "claude", "codex", "grok", "opencode"}
    assert {s for s, t in templates.items() if t["pre.context"] != manifest.UNSUPPORTED} == {
        "claude", "codex", "copilot", "opencode"}
    for shell, template in templates.items():
        assert template["contract"] == "shell-guard", shell


def test_every_provider_body_declares_the_harness_it_runs_on(tmp_path):
    home = Home(tmp_path)
    claude = manifest.declared(home, "claude")
    for name in providers.PROVIDERS:
        assert providers.harness(name) == "claude"
        template = manifest.declared(home, name)
        for field in ("run", "start", "pre.deny", "pre.rewrite", "pre.context",
                      "post.context", "stop.block", "wall", "spend", "contract"):
            assert template[field] == claude[field], (name, field)


def test_the_shell_guard_contract_covers_offered_bodies_and_draft_kiro():
    import test_shell_guard_contract

    assert test_shell_guard_contract.ORDER == [*OFFERED, "kiro"]


@pytest.mark.parametrize("field", manifest.REQUIRED)
def test_a_missing_required_field_is_refused(tmp_path, field):
    lines = _lines(_text())
    del lines[_field_index(lines, field)]
    home = _home_with(tmp_path, "\n".join(lines) + "\n")
    with pytest.raises(ValueError, match=f"missing required field {field!r}"):
        manifest.declared(home, "odd")


@pytest.mark.parametrize("field", manifest.DECLARED)
def test_a_missing_declared_field_is_refused(tmp_path, field):
    lines = _lines(_text())
    del lines[_field_index(lines, field)]
    home = _home_with(tmp_path, "\n".join(lines) + "\n")
    with pytest.raises(ValueError, match=f"missing declared field {field!r}"):
        manifest.declared(home, "odd")


@pytest.mark.parametrize("field", manifest.REQUIRED)
def test_a_required_field_cannot_be_unsupported(tmp_path, field):
    lines = _lines(_text())
    lines[_field_index(lines, field)] = f"{field} unsupported"
    home = _home_with(tmp_path, "\n".join(lines) + "\n")
    with pytest.raises(ValueError, match=f"field {field!r} is required"):
        manifest.declared(home, "odd")


def test_an_unknown_field_or_bad_value_is_refused(tmp_path):
    home = _home_with(tmp_path, _text() + "frobnicate yes\n")
    with pytest.raises(ValueError, match="unknown field 'frobnicate'"):
        manifest.declared(home, "odd")
    lines = _lines(_text())
    lines[_field_index(lines, "start")] = "start somewhere"
    home = _home_with(tmp_path / "bad-value", "\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="field 'start' expects"):
        manifest.declared(home, "odd")
    home = _home_with(tmp_path / "duplicate", _text() + "run headless\n")
    with pytest.raises(ValueError, match="declared twice"):
        manifest.declared(home, "odd")


def test_cache_seconds_must_agree_with_the_folder_file(tmp_path):
    lines = _lines(_text())
    home = _home_with(tmp_path / "no-file", "\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="no cache file"):
        manifest.declared(home, "odd")
    home = _home_with(tmp_path / "wrong", "\n".join(lines) + "\n", cache="600")
    with pytest.raises(ValueError, match="cache file says '600'"):
        manifest.declared(home, "odd")
    home = _home_with(tmp_path / "matching", "\n".join(lines) + "\n", cache="3600\n")
    assert manifest.declared(home, "odd")["cache"] == "3600"
    lines[_field_index(lines, "cache")] = "cache unsupported"
    home = _home_with(tmp_path / "stale", "\n".join(lines) + "\n", cache="3600\n")
    with pytest.raises(ValueError, match="has a cache file"):
        manifest.declared(home, "odd")
    home = _home_with(tmp_path / "none", "\n".join(lines) + "\n")
    assert manifest.declared(home, "odd")["cache"] == manifest.UNSUPPORTED


def test_a_body_with_no_manifest_is_refused_when_its_template_is_asked_for(tmp_path):
    folder = tmp_path / "loom" / "bodies" / "odd"
    folder.mkdir(parents=True)
    (folder / "run").write_text("#!/bin/sh\n")
    with pytest.raises(ValueError, match="no manifest"):
        manifest.declared(Home(tmp_path), "odd")


def test_resolve_refuses_a_malformed_manifest(tmp_path):
    home = _home_with(tmp_path, _text().replace("stop.block\n", ""))
    with pytest.raises(ValueError, match="missing required field 'stop.block'"):
        adapters.resolve(home, "odd")


def test_resolve_requires_a_manifest_for_bundled_production_bodies(tmp_path, monkeypatch):
    scratch = tmp_path / "bundled"
    for name in ("claude", "fake"):
        folder = scratch / "bodies" / name
        folder.mkdir(parents=True)
        (folder / "run").write_text("#!/bin/sh\n")
        (folder / "usage").write_text("#!/bin/sh\n")
    monkeypatch.setattr(adapters, "BUNDLED", scratch)
    home = Home(tmp_path / "home")
    with pytest.raises(ValueError, match="no manifest"):
        adapters.resolve(home, "claude")
    (scratch / "bodies" / "claude" / "manifest").write_text(_text())
    (scratch / "bodies" / "claude" / "cache").write_text("3600")
    assert adapters.resolve(home, "claude") == (scratch / "bodies" / "claude").resolve()
    assert adapters.resolve(home, "fake") == (scratch / "bodies" / "fake").resolve()


def test_resolve_keeps_working_for_a_local_override_without_a_manifest(tmp_path):
    folder = tmp_path / "loom" / "bodies" / "local"
    folder.mkdir(parents=True)
    (folder / "run").write_text("#!/bin/sh\n")
    assert adapters.resolve(Home(tmp_path), "local") == folder.resolve()
    with pytest.raises(ValueError, match="no manifest"):
        manifest.declared(Home(tmp_path), "local")


@pytest.mark.parametrize("tanks", [
    "plan\nnative\nkey unsupported\n",
    "plan\nkey env=ANTHROPIC_API_KEY\n",
])
def test_a_credits_tank_requires_credits_in_usage(tmp_path, tanks):
    lines = _lines(_text())
    lines[_field_index(lines, "usage")] = "usage windows"
    home = _home_with(tmp_path, "\n".join(lines) + "\n", cache="3600", tanks=tanks)
    with pytest.raises(ValueError, match="must declare 'credits'"):
        manifest.declared(home, "odd")
    with pytest.raises(ValueError, match="must declare 'credits'"):
        adapters.resolve(home, "odd")


def test_usage_without_a_credits_tank_may_declare_windows_only(tmp_path):
    lines = _lines(_text())
    lines[_field_index(lines, "usage")] = "usage windows"
    home = _home_with(tmp_path, "\n".join(lines) + "\n", cache="3600", tanks="plan\n")
    assert manifest.declared(home, "odd")["usage"] == "windows"


def test_declared_parses_the_manifest_once(tmp_path, monkeypatch):
    calls = []
    original = manifest.parse

    def counting(folder):
        calls.append(Path(folder))
        return original(folder)

    monkeypatch.setattr(manifest, "parse", counting)
    assert manifest.declared(Home(tmp_path), "claude")["run"] == "headless"
    assert len(calls) == 1
