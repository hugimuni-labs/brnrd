"""One-way setup events for the Mac client. Run with the installed Python."""
import sys
import time
from types import SimpleNamespace
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler

from brr.loom.runtime import service, setup_channel as setup
from brr.loom.runtime.home import Home


def emit(value):
    print("MAC " + value, flush=True)


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def wait_board(home):
    port = int(setup.load_config(home.root).board_port or 0)
    if not 0 < port < 65536:
        raise ValueError("No local board")
    opener = build_opener(ProxyHandler({}), LocalOnly())
    for _ in range(60):
        if service._lock_held(home.root):
            try:
                with opener.open(f"http://127.0.0.1:{port}/", timeout=2) as response:
                    if response.status == 200 and response.headers.get_content_type() == "text/html":
                        emit(f"ready {port}")
                        return
            except OSError:
                pass
        time.sleep(1)
    raise TimeoutError("Board startup")


def main(*, reopen=False):
    root, source = service._service_home(None)
    home = Home(root)
    if reopen:
        if service._lock_held(root) and setup.load_config(root).board_port:
            wait_board(home)
            return 0
        return 1
    marker = root / "loom" / "mac-setup-pending"
    installed = service._installed_home(None, None)
    if installed and installed.resolve() != root.resolve():
        emit("existing")
        return 1
    if not marker.exists() and (installed or source != "new" or root.exists()):
        if service._lock_held(root) and setup.load_config(root).board_port:
            wait_board(home)
            return 0
        # Never adopt another person's files or change a CLI install.
        emit("existing")
        return 1
    if not marker.exists():
        root.mkdir(mode=0o700)
        marker.parent.mkdir(mode=0o700)
        marker.touch(mode=0o600)
    before = setup._loom_settings(home)
    if not installed:
        emit("ai")
        if not setup._opencode_start(home):
            return 1
        person = setup._person(home, SimpleNamespace(person=None))
        setup.init_self(root, person=person)
        emit("pair")
        setup.pair(home, "relay", "relay", person, qr=False,
                   env={"BRNRD_MAC_PAIR": "1"}, timeout=30)
        emit("starting")
        setup.pair(home, "web", "web", person, qr=False)
        setup.onboarding_asks(home, also=[])
    else:
        emit("starting")
    if not service._lock_held(root):
        setup._run_loom(home, before)
    wait_board(home)
    marker.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(reopen=sys.argv[1:] == ["--reopen"]))
