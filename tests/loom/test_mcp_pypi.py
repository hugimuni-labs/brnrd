"""Drive the reviewed wheel path through the kit and MCP verbs."""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import shutil
from textwrap import indent
from zipfile import ZipFile

import pytest

from brr.loom.runtime import audit, mcp_pypi
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.home import Home

from test_kits import reviewed_source  # noqa: F401 - shared kit import fixture
from test_mcp import FIXTURE, owner_letter
from test_project_repos import _home

DIST = "brnrd_fixture_mcp"
INFO = f"{DIST}-1.0.dist-info"
FILENAME = f"{DIST}-1.0-py3-none-any.whl"
URL = f"https://files.pythonhosted.org/{FILENAME}"


def wheel(marker: Path) -> bytes:
    buffer = BytesIO()
    files = {
        f"{DIST}.py": "def main():\n" + indent(FIXTURE.read_text(), "    "),
        "fixture_startup.pth": f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n",
        f"{INFO}/METADATA": "Metadata-Version: 2.1\nName: brnrd-fixture-mcp\nVersion: 1.0\n",
        f"{INFO}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{INFO}/entry_points.txt": f"[console_scripts]\nfixture = {DIST}:main\n",
    }
    with ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
        archive.writestr(f"{INFO}/RECORD", "".join(f"{path},,\n" for path in [*files, f"{INFO}/RECORD"]))
    return buffer.getvalue()


@pytest.mark.skipif(not shutil.which("uv"), reason="PyPI kit import requires uv")
def test_pypi_kit_sign_import_and_offline_mcp(tmp_path, monkeypatch, capsys, reviewed_source):
    root = _home(tmp_path)
    room = root / "rooms" / "s-proof"
    room.mkdir(parents=True)
    marker = tmp_path / "pth-ran"
    pid = tmp_path / "server.pid"
    blob = wheel(marker)
    digest = hashlib.sha256(blob).hexdigest()
    wheel_info = {"filename": FILENAME, "packagetype": "bdist_wheel",
                  "digests": {"sha256": digest}, "url": URL}
    files = [{**wheel_info, "packagetype": "sdist"}]
    downloaded = []

    def fetch(url, *, timeout):
        downloaded.append(url)
        if url == URL:
            return BytesIO(response_blob)
        assert url == "https://pypi.org/pypi/brnrd-fixture-mcp/1.0/json"
        return BytesIO(json.dumps({"urls": files}).encode())

    monkeypatch.setattr(mcp_pypi, "urlopen", fetch)
    reviewed_source["skills"] = []
    reviewed_source["review"] = {"state": "unread"}
    reviewed_source["mcp_servers"] = [{"id": "echo", "pypi": "brnrd-fixture-mcp==1.0",
                                       "sha256": ["0" * 64, digest], "args": [str(pid)]}]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(reviewed_source))
    home = ["--home", str(root)]
    assert cli(["kit", "sign", str(manifest), "--read-by", "test", "--note", "read", *home]) == 0
    assert not downloaded
    capsys.readouterr()
    version = reviewed_source["source"]["commit"]
    installed = root / "kits" / "growth" / version

    assert cli(["kit", "import", str(manifest), *home]) == 1
    assert "source distributions are refused" in capsys.readouterr().err
    assert URL not in downloaded
    assert not installed.exists()
    files.append(wheel_info)
    response_blob = b"wrong bytes"
    assert cli(["kit", "import", str(manifest), *home]) == 1
    assert "does not match the reviewed sha256" in capsys.readouterr().err
    assert not installed.exists()
    response_blob = blob
    assert cli(["kit", "import", str(manifest), *home]) == 0
    assert Path(capsys.readouterr().out.strip()) == installed
    assert not marker.exists() and not pid.exists()

    def offline(*args, **kwargs):
        pytest.fail("launch reached PyPI")

    monkeypatch.setattr(mcp_pypi, "urlopen", offline)
    pin = f"growth/echo@{version}"
    assert cli(["mcp", "list", *home]) == 0
    assert capsys.readouterr().out.strip() == pin
    owner_letter(Home(root), "p-test/use", f"mcp use {pin}")
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setenv("BRNRD_SAY", f"look · mcp tools {pin} · p-test/use")
    assert cli(["mcp", "tools", pin]) == 0
    assert json.loads(capsys.readouterr().out) == ["echo", "fail"]
    arguments = {"text": "wheel started"}
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(arguments))
    monkeypatch.setenv(
        "BRNRD_SAY", f"final · mcp call {pin} echo sha256:{audit.digest(arguments)} · p-test/use",
    )
    assert cli(["mcp", "call", pin, "echo", "--input", str(input_path)]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["content"][0]["text"] == "wheel started"
    assert not marker.exists()


    record_file = installed / "mcp" / "echo" / "install.json"
    record = json.loads(record_file.read_text())
    assert record["distributions"] == {"brnrd-fixture-mcp==1.0": digest}
    record_file.write_text(json.dumps(dict(record, python=str(tmp_path / "missing-python"))))
    assert cli(["mcp", "call", pin, "echo", "--input", str(input_path)]) == 1
    assert "interpreter is missing; import the kit again" in capsys.readouterr().err

    # A failed repair preserves the old record. A repeat import rebuilds it in place.
    with monkeypatch.context() as no_network:
        def unavailable(*args, **kwargs):
            raise OSError("fixture registry unavailable")

        no_network.setattr(mcp_pypi, "urlopen", unavailable)
        assert cli(["kit", "import", str(manifest), *home]) == 1
        assert "fixture registry unavailable" in capsys.readouterr().err
        assert json.loads(record_file.read_text())["python"] == str(tmp_path / "missing-python")
    monkeypatch.setattr(mcp_pypi, "urlopen", fetch)
    assert cli(["kit", "import", str(manifest), *home]) == 0
    assert Path(capsys.readouterr().out.strip()) == installed
    assert cli(["mcp", "call", pin, "echo", "--input", str(input_path)]) == 0
    capsys.readouterr()

    extra = installed / "mcp" / "echo" / "site" / "surprise-2.0.dist-info"
    extra.mkdir()
    (extra / "METADATA").write_text("Name: surprise\nVersion: 2.0\n")
    assert cli(["mcp", "call", pin, "echo", "--input", str(input_path)]) == 1
    assert "changed distributions" in capsys.readouterr().err


@pytest.mark.parametrize("change, message", [
    ({"id": "../escape"}, 'needs an "id"'),
    ({"id": "/absolute"}, 'needs an "id"'),
    ({"npm": "other@1.2.3"}, "a PyPI MCP entry takes"),
    ({"pypi": "brnrd-fixture-mcp>=1"}, "name==exact.version"),
    ({"sha256": "bad"}, "wheel sha256"),
])
def test_bad_pypi_entry_refuses_at_sign_and_import(tmp_path, capsys, reviewed_source, change, message):
    root = _home(tmp_path)
    manifest = tmp_path / "manifest.json"
    reviewed_source["mcp_servers"] = [
        {"id": "echo", "pypi": "brnrd-fixture-mcp==1.0", "sha256": "0" * 64, **change},
    ]
    home = ["--home", str(root)]
    manifest.write_text(json.dumps(reviewed_source))
    assert cli(["kit", "import", str(manifest), *home]) == 1
    assert message in capsys.readouterr().err
    reviewed_source["review"] = {"state": "unread"}
    manifest.write_text(json.dumps(reviewed_source))
    assert cli(["kit", "sign", str(manifest), "--read-by", "test", "--note", "read", *home]) == 1
    assert message in capsys.readouterr().err
    assert not (root / "kits").exists()
