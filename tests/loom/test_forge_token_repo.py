"""forge-token --repo: mint for a named repo's App installation (an operator's fork)."""
import json
import time

import pytest

from brr.loom.runtime import gates


def _gate(state):
    gates_dir = state / "gates"
    gates_dir.mkdir(parents=True)
    (gates_dir / "cloud.json").write_text(json.dumps({"brnrd_url": "https://brnrd.test"}))
    (gates_dir / "cloud.token").write_text("daemon-key\n")
    return gates_dir


def _recorder(token):
    seen = []

    def request(url, method, path, **kw):
        seen.append({"path": path, "json": kw.get("json")})
        return {"token": token, "expires_at": "2099-01-01T00:00:00Z"}

    return seen, request


def test_named_repo_sends_it_and_caches_apart(tmp_path):
    state = tmp_path / "loom"
    gates_dir = _gate(state)
    seen, request = _recorder("fork-token")
    assert gates.forge_token(state, request=request, repo="StrayUnicorn/brnrd") == "fork-token"
    assert seen == [{"path": gates.MINT_PATH, "json": {"repo_full_name": "StrayUnicorn/brnrd"}}]
    assert (gates_dir / "github.StrayUnicorn__brnrd.json").exists()
    assert not (gates_dir / gates.TOKEN_FILE).exists()

    # The home's own mint neither reuses the fork's token nor names a repo.
    seen2, request2 = _recorder("home-token")
    assert gates.forge_token(state, request=request2) == "home-token"
    assert seen2 == [{"path": gates.MINT_PATH, "json": None}]

    # Each cache answers its own repo again without minting.
    def refuse(*_a, **_k):
        raise AssertionError("minted although a live token was cached")
    assert gates.forge_token(state, request=refuse, repo="StrayUnicorn/brnrd") == "fork-token"
    assert gates.forge_token(state, request=refuse) == "home-token"


@pytest.mark.parametrize("argv", [["--repo"], ["--repo", "nope"], ["--repo", "a/b/c"],
                                  ["--repo", "/b"], ["--bogus", "x"]])
def test_bad_arguments_print_usage(argv, capsys):
    assert gates.main(argv) == 2
    assert "--repo OWNER/NAME" in capsys.readouterr().err
