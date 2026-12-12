"""Isolate a Wayland session, inject XTest events and capture the host pixels."""

from contextlib import contextmanager, suppress
from pathlib import Path
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time

from PIL import ImageGrab
import prctl


ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("KIBERNON_OUT", ROOT.parent / "out")).resolve()
BIN = Path(os.environ.get("KIBERNON_BIN", ROOT / "target/release/kibernon")).resolve()
FRAMES = OUT / "frames"
HOST_NAME = "k-host"


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def wait(fn, reason, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.03)
    raise AssertionError(reason)


def read(path):
    try:
        return path.read_text(errors="replace")
    except FileNotFoundError:
        return ""


class Host:
    def __init__(self, directory):
        self.dir = directory
        self.config = directory / "config.lua"
        self.log = directory / "session.log"
        self.processes = []
        self.proc = None
        self.env = dict(
            PATH=os.environ["PATH"], LC_ALL="C.UTF-8", HOME=str(directory),
            XDG_RUNTIME_DIR=str(directory), XDG_CONFIG_HOME=str(directory / ".config"),
            XDG_SESSION_TYPE="wayland", GDK_BACKEND="wayland", GSETTINGS_BACKEND="memory",
            LIBGL_ALWAYS_SOFTWARE="1", NO_AT_BRIDGE="1", KIBERNON_TEST_DIR=str(directory),
        )

    def spawn(self, *args, stdout=None, env=None):
        with self.log.open("ab") as log:
            proc = subprocess.Popen(
                args, cwd=self.dir, env=env or self.env, stdout=stdout or log,
                stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
            )
        self.processes.append(proc)
        return proc

    def start_host(self):
        xserver = self.spawn("Xvfb", "-nolisten", "tcp", "-screen", "0", "1280x800x24",
                             "-displayfd", "1", "-noreset", stdout=subprocess.PIPE)
        with xserver.stdout as pipe:
            require(select.select([pipe], [], [], 5)[0], "Xvfb startup timed out")
            display = pipe.readline().decode().strip()
        require(display.isdigit(), "Xvfb startup failed")
        self.display = ":" + display
        self.spawn("weston", "--backend=x11", "--renderer=pixman", "--shell=kiosk-shell.so",
                   "--width=1280", "--height=800", "--idle-time=0", "--no-config",
                   "--socket=" + HOST_NAME, env=self.env | {"DISPLAY": self.display})
        wait(lambda: (self.dir / HOST_NAME).is_socket(), "Wayland host did not start")
        # Kibernon and its children have no X display.
        self.env["WAYLAND_DISPLAY"] = HOST_NAME
        self.move(8, 8)

    def listening(self):
        return any(path.is_socket() for path in self.dir.glob("wayland-*"))

    def start(self, config, binary=BIN):
        options = []
        if config is not None:
            self.config.write_text(config)
            options = ["--config", self.config]
        self.proc = self.spawn(binary, *options)

        def ready():
            require(self.proc.poll() is None, f"startup exited with {self.proc.returncode}")
            return self.listening()

        wait(ready, "Kibernon did not open a Wayland socket")
        time.sleep(0.15)
        self.move(5, 5)

    def reload(self, config):
        offset = len(read(self.log))
        edit = self.dir / "edit.lua"
        edit.write_text(config)
        edit.replace(self.config)
        wait(lambda: "Reloaded" in read(self.log)[offset:], "no config reload")

    def x(self, *args):
        subprocess.run(["xdotool", *map(str, args)], check=True, timeout=5,
                       env=self.env | {"DISPLAY": self.display}, capture_output=True)

    def key(self, key):
        self.x("key", "--delay", 24, key)

    def mod(self, key):
        self.key("Super_L+" + key)

    def move(self, x, y):
        self.x("mousemove", round(x), round(y))

    def wheel(self, button, xy):
        self.move(*xy)
        self.x("keydown", "Super_L", "click", button, "keyup", "Super_L")

    def click(self, button, xy):
        self.move(*xy)
        self.x("click", button)

    def screen(self):
        return ImageGrab.grab(xdisplay=self.display)

    def shot(self, name):
        self.move(5, 5)
        time.sleep(0.1)
        image = self.screen()
        image.save(FRAMES / (name + ".png"))
        return image

    def marker(self, filename):
        return read(self.dir / filename)

    def expect(self, filename, expected=None):
        def match():
            value = self.marker(filename)
            return value if expected is None or value == expected else None

        reason = f"missing {filename} event" if expected is None else f"expected {filename} = {expected!r}"
        return wait(match, reason)

    def close(self):
        for proc in reversed(self.processes):
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=1)
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        # The compositor, terminal and test clients can each have descendants.
        # Reap orphans here, even when the container's PID 1 does not.
        def reaped():
            try:
                while os.waitpid(-1, os.WNOHANG)[0]:
                    pass
            except ChildProcessError:
                return True
            return False

        wait(reaped, "client failed to exit", 2)


@contextmanager
def session(test, config=..., binary=BIN):
    prctl.set_child_subreaper(True)
    with tempfile.TemporaryDirectory(prefix="check-", dir=OUT) as directory:
        host = Host(Path(directory))
        try:
            host.start_host()
            if config is not ...:
                host.start(config, binary)
            yield host
        except Exception:
            with suppress(Exception):
                host.screen().save(FRAMES / (test + "-failure.png"))
            if host.log.exists():
                shutil.copy(host.log, OUT / (test + ".log"))
            raise
        finally:
            host.close()
