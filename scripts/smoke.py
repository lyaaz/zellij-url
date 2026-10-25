#!/usr/bin/env python3
"""Exercise Zellij 0.45.1 and the built WASM through an isolated real PTY.

Only the opener and terminal application are temporary fixtures. Zellij, WASM
execution, permission prompts, highlight registration, mouse decoding, rendering,
and command execution are real. No third-party Python packages are needed.
"""

import argparse
import codecs
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata
import uuid
from dataclasses import dataclass, replace


ROWS = 32
COLS = 100
URLS = {
    "plain": "https://example.com/plain?x=1&y=2#part",
    "unicode": "https://example.com/中文/路径?q=%E4%B8%AD#片段",
    "color": "https://example.com/color?escaped=%20&keep=%2f#Case",
    "first": "https://example.com/first",
    "second": "https://example.com/second",
    "wrap": "https://example.com/wrapped/" + "segment/" * 15 + "end?q=1#part",
    "ipv6": "http://[::1]:8080/a?x=%20#part",
    "safe": "https://example.com/safe?literal=%24%28echo%20NO%29&x=1#no-shell",
    "new": "https://example.com/new-pane?created=after-grant#part",
}


class SmokeFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise SmokeFailure(message)


def passed(case, message):
    print(f"PASS [{case}] {message}", flush=True)


def acquire_controlling_terminal():
    # This harness is single-threaded. Run after Popen redirects fd 0, in the
    # child only: terminal discovery/raw-mode setup must see our PTY, not the
    # invoking user's controlling terminal.
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


@dataclass(frozen=True)
class Style:
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False
    strike: bool = False
    fg: tuple = ()
    bg: tuple = ()


class Terminal:
    """Small VT output consumer, not a replacement for a graphical terminal.

    Tracks the cells/styles emitted by this baseline's renderer. Unsupported
    text-affecting CSI sequences fail rather than silently producing evidence.
    String protocols (OSC/DCS/APC) are discarded, not treated as screen text.
    """

    def __init__(self, reply):
        self.reply = reply
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.state = "text"
        self.sequence = ""
        self.string_kind = ""
        self.style = Style()
        self.x = self.y = 0
        self.saved = (0, 0)
        self.top, self.bottom = 0, ROWS - 1
        self.cells = [[(" ", Style()) for _ in range(COLS)] for _ in range(ROWS)]
        self.mouse_protocols = set()

    def blank(self):
        return [(" ", self.style) for _ in range(COLS)]

    def newline(self):
        if self.y == self.bottom:
            del self.cells[self.top]
            self.cells.insert(self.bottom, self.blank())
        else:
            self.y = min(ROWS - 1, self.y + 1)

    def feed(self, data):
        for c in self.decoder.decode(data):
            if self.state == "string":
                if c == "\x07":
                    self.string_end()
                    self.state = "text"
                elif c == "\x1b":
                    self.state = "string-escape"
                else:
                    self.sequence += c
                continue
            if self.state == "string-escape":
                if c == "\\":
                    self.string_end()
                    self.state = "text"
                else:
                    self.sequence += "\x1b" + c
                    self.state = "string"
                continue
            if self.state == "escape":
                self.state = "text"
                if c == "[":
                    self.state, self.sequence = "csi", ""
                elif c in "]P_^X":
                    self.state, self.sequence, self.string_kind = "string", "", c
                elif c in "()*+":
                    self.state = "charset"
                elif c == "7":
                    self.saved = self.x, self.y
                elif c == "8":
                    self.x, self.y = self.saved
                elif c == "D":
                    self.newline()
                elif c == "E":
                    self.x = 0
                    self.newline()
                elif c == "M":
                    if self.y == self.top:
                        self.cells.insert(self.top, self.blank())
                        del self.cells[self.bottom + 1]
                    else:
                        self.y = max(0, self.y - 1)
                elif c == "c":
                    self.cells = [self.blank() for _ in range(ROWS)]
                    self.x = self.y = 0
                continue
            if self.state == "charset":
                self.state = "text"
                continue
            if self.state == "csi":
                if "@" <= c <= "~":
                    self.csi(self.sequence, c)
                    self.state = "text"
                else:
                    self.sequence += c
                continue
            if c == "\x1b":
                self.state = "escape"
            elif c == "\r":
                self.x = 0
            elif c in "\n\v\f":
                self.newline()
            elif c == "\b":
                self.x = max(0, self.x - 1)
            elif c == "\t":
                self.x = min(COLS - 1, (self.x // 8 + 1) * 8)
            elif ord(c) >= 32 and c != "\x7f":
                if unicodedata.combining(c):
                    x = min(COLS - 1, max(0, self.x - 1))
                    old, style = self.cells[self.y][x]
                    self.cells[self.y][x] = (old + c, style)
                    continue
                width = 2 if unicodedata.east_asian_width(c) in "WF" else 1
                if self.x + width > COLS:
                    self.x = 0
                    self.newline()
                self.cells[self.y][self.x] = (c, self.style)
                if width == 2:
                    self.cells[self.y][self.x + 1] = ("", self.style)
                self.x += width

    def string_end(self):
        # Respond in stream order, before the following primary-DA barrier.
        # The state machine retains fragmented OSC queries across PTY reads.
        if self.string_kind == "]" and re.fullmatch(r"(?:10|11|4;[0-9]+);\?", self.sequence):
            code = self.sequence[:-2]
            rgb = "0000/0000/0000" if code == "11" else "dddd/dddd/dddd"
            self.reply(f"\x1b]{code};rgb:{rgb}\x1b\\".encode())
        self.sequence = ""

    def csi(self, raw, final):
        if final == "t" and raw == "14":
            self.reply(f"\x1b[4;{ROWS * 18};{COLS * 9}t".encode())
            return
        if final == "t" and raw == "16":
            self.reply(b"\x1b[6;18;9t")
            return
        if final == "c":
            # No Sixel/Kitty graphics advertisement. Primary DA is also the
            # host's startup/forwarded-query barrier, so always answer it.
            self.reply(b"\x1b[?1;2c" if not raw.startswith(">") else b"\x1b[>0;0;0c")
            return
        if final == "n":
            if raw == "6":
                self.reply(f"\x1b[{self.y + 1};{min(self.x + 1, COLS)}R".encode())
            elif raw == "5":
                self.reply(b"\x1b[0n")
            elif raw == "?996":
                self.reply(b"\x1b[?997;1n")
            return
        if final == "p" and raw == "?2026$":
            self.reply(b"\x1b[?2026;2$y")
            return
        if final in "hl" and raw.startswith("?"):
            for mode in raw[1:].split(";"):
                if mode in ("1000", "1002", "1003", "1006"):
                    if final == "h":
                        self.mouse_protocols.add(mode)
                    else:
                        self.mouse_protocols.discard(mode)
                if mode in ("1047", "1049") and final == "h":
                    self.cells = [self.blank() for _ in range(ROWS)]
                    self.x = self.y = 0
            return
        if final == "m":
            self.sgr(raw)
            return
        if raw.startswith(("?", ">", "=")):
            return
        if final in "tqhl":
            return  # Window operations, cursor shape, ordinary terminal modes.
        numbers = [int(n) if n else 0 for n in raw.split(";")] if raw else [0]
        n = numbers[0] or 1
        if final in "Hf":
            self.y = min(ROWS - 1, max(0, numbers[0] - 1))
            self.x = min(COLS - 1, max(0, (numbers[1] if len(numbers) > 1 else 1) - 1))
        elif final == "A":
            self.y = max(0, self.y - n)
        elif final in "Be":
            self.y = min(ROWS - 1, self.y + n)
        elif final in "Ca":
            self.x = min(COLS - 1, self.x + n)
        elif final == "D":
            self.x = max(0, self.x - n)
        elif final == "E":
            self.y, self.x = min(ROWS - 1, self.y + n), 0
        elif final == "F":
            self.y, self.x = max(0, self.y - n), 0
        elif final in "G`":
            self.x = min(COLS - 1, n - 1)
        elif final == "d":
            self.y = min(ROWS - 1, n - 1)
        elif final == "J":
            for y in range(ROWS):
                for x in range(COLS):
                    if numbers[0] in (2, 3) or (numbers[0] == 0 and (y, x) >= (self.y, self.x)) or (numbers[0] == 1 and (y, x) <= (self.y, self.x)):
                        self.cells[y][x] = (" ", self.style)
        elif final == "K":
            for x in range(COLS):
                if numbers[0] == 2 or (numbers[0] == 0 and x >= self.x) or (numbers[0] == 1 and x <= self.x):
                    self.cells[self.y][x] = (" ", self.style)
        elif final == "X":
            for x in range(self.x, min(COLS, self.x + n)):
                self.cells[self.y][x] = (" ", self.style)
        elif final == "r":
            self.top = max(0, numbers[0] - 1)
            self.bottom = min(ROWS - 1, (numbers[1] if len(numbers) > 1 and numbers[1] else ROWS) - 1)
            self.x = self.y = 0
        elif final in "ST":
            for _ in range(min(n, ROWS)):
                if final == "S":
                    del self.cells[self.top]
                    self.cells.insert(self.bottom, self.blank())
                else:
                    self.cells.insert(self.top, self.blank())
                    del self.cells[self.bottom + 1]
        elif final == "s":
            self.saved = self.x, self.y
        elif final == "u":
            self.x, self.y = self.saved
        elif final in "tqhl":
            pass  # Window operations, cursor shape, and ordinary terminal modes.
        else:
            raise SmokeFailure(f"unsupported text-affecting host CSI: {raw!r} {final!r}")

    def sgr(self, raw):
        parts = raw.split(";") if raw else ["0"]
        i = 0
        while i < len(parts):
            part = parts[i]
            code = int(part.split(":")[0] or "0")
            if code == 0:
                self.style = Style()
            elif code in (1, 2, 3, 4, 7, 9, 21, 22, 23, 24, 27, 29):
                changes = {
                    1: {"bold": True}, 2: {"dim": True}, 3: {"italic": True},
                    4: {"underline": part != "4:0"}, 7: {"reverse": True},
                    9: {"strike": True}, 21: {"underline": True},
                    22: {"bold": False, "dim": False}, 23: {"italic": False},
                    24: {"underline": False}, 27: {"reverse": False}, 29: {"strike": False},
                }
                self.style = replace(self.style, **changes[code])
            elif code in (38, 48, 58):
                if ":" in part:
                    color = tuple(int(p) if p else 0 for p in part.split(":")[1:])
                else:
                    require(i + 1 < len(parts), "truncated host SGR color")
                    count = 3 if parts[i + 1] == "2" else 1
                    require(i + 2 + count <= len(parts), "truncated host SGR color")
                    color = tuple(int(p) for p in parts[i + 1:i + 2 + count])
                    i += count + 1
                if code != 58:
                    self.style = replace(self.style, **{"fg" if code == 38 else "bg": color})
            elif 30 <= code <= 37 or 90 <= code <= 97:
                self.style = replace(self.style, fg=(code,))
            elif 40 <= code <= 47 or 100 <= code <= 107:
                self.style = replace(self.style, bg=(code,))
            elif code in (39, 49):
                self.style = replace(self.style, **{"fg" if code == 39 else "bg": ()})
            i += 1

    def text(self):
        return "\n".join("".join(c for c, _ in row) for row in self.cells)

    def locate(self, needle):
        """Locate fixture text inside the full-frame pane, joining wrapped rows."""
        chars, positions = [], []
        for y, row in enumerate(self.cells):
            for x, (char, _) in enumerate(row[1:-1], start=1):
                for codepoint in char:
                    chars.append(codepoint)
                    positions.append((x, y))
        offset = "".join(chars).find(needle)
        return None if offset < 0 else positions[offset:offset + len(needle)]

    def styles(self, positions):
        return [self.cells[y][x][1] for x, y in positions]


class Session:
    def __init__(self, args, root, case):
        self.args, self.case = args, case
        self.root = root / case
        self.root.mkdir()
        self.log = self.root / "argv.jsonl"
        self.name = f"uc-{os.getpid()}-{uuid.uuid4().hex[:6]}-{case}"
        self.master = None
        self.process = None
        self.transcript = None
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("ZELLIJ")}
        for name in ("home", "config", "data", "cache", "runtime", "sockets", "bin"):
            (self.root / name).mkdir(mode=0o700)
        self.env.update({
            "HOME": str(self.root / "home"), "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_DATA_HOME": str(self.root / "data"), "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_RUNTIME_DIR": str(self.root / "runtime"),
            "TMPDIR": str(self.root / "runtime"),
            "ZELLIJ_SOCKET_DIR": str(self.root / "sockets"),
            "ZELLIJ_CONFIG_DIR": str(self.root / "config"),
            "TERM": "xterm-256color", "COLORTERM": "truecolor",
            "PATH": str(self.root / "bin") + os.pathsep + os.environ.get("PATH", os.defpath),
        })
        self.fixture = self.root / "fixture.py"
        fixture_source = """import os, sys, termios, time, tty
from pathlib import Path
urls = URLS_VALUE
label = sys.argv[1]
tty.setraw(0)
print('\\x1b[2J\\x1b[H', end='')
if label == 'new':
    print('NEW_PANE_READY\\r')
    print(urls['new'] + '\\r')
else:
    print('SMOKE_READY_existing\\r')
    print('plain ' + urls['plain'] + '\\r')
    print('中文🙂 ' + urls['unicode'] + '\\r')
    print('color \\x1b[38;2;210;80;40;48;2;20;40;60m' + urls['color'] + '\\x1b[0m\\r')
    print('two ' + urls['first'] + ' ' + urls['second'] + '\\r')
    print(urls['wrap'] + '\\r')
    print('ipv6 ' + urls['ipv6'] + '\\r')
    print('safe ' + urls['safe'] + '\\r')
    print('official file ./link-fixture.txt\\r')
    print('AWAY_FROM_URL\\r')
sys.stdout.flush()
Path('ready-' + label).write_text('ready')
while True:
    if not os.read(0, 4096):
        break
""".replace("URLS_VALUE", repr(URLS))
        self.fixture.write_text(fixture_source, encoding="utf-8")
        (self.root / "link-fixture.txt").write_text("Harmless builtin-link coexistence fixture.\n", encoding="utf-8")
        opener_source = (
            f"#!{sys.executable}\nimport json, os, sys\n"
            f"fd = os.open({str(self.log)!r}, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)\n"
            "record = {'argv': sys.argv[1:], 'executable': os.path.basename(sys.argv[0])}\n"
            "os.write(fd, (json.dumps(record, ensure_ascii=False) + '\\n').encode('utf-8'))\n"
            "os.close(fd)\n"
        )
        for name in ("fake-opener", "xdg-open"):
            path = self.root / "bin" / name
            path.write_text(opener_source, encoding="utf-8")
            path.chmod(0o700)
        q = lambda value: json.dumps(str(value), ensure_ascii=False)
        self.config = self.root / "config" / "config.kdl"
        builtin = '    "zellij:link"\n' if not args.without_link else ""
        self.config.write_text(
            'mouse_mode true\nadvanced_mouse_actions true\npane_frames true\npane_frame_style "full"\n'
            'show_startup_tips false\nshow_release_notes false\n'
            'session_serialization false\nsupport_kitty_keyboard_protocol false\n'
            'support_kitty_graphics_protocol false\nweb_server false\non_force_close "quit"\n'
            'load_plugins {\n' + builtin + '    ' + q(args.wasm.as_uri()) + ' {\n'
            '        opener ' + q(self.root / 'bin' / 'fake-opener') + '\n    }\n}\n',
            encoding="utf-8",
        )
        self.layout = self.root / "layout.kdl"
        self.layout.write_text(
            'layout {\n    pane command=' + q(sys.executable) + ' cwd=' + q(self.root) + ' {\n'
            '        args ' + q(self.fixture) + ' "existing"\n    }\n}\n', encoding="utf-8",
        )
        self.command = [str(args.zellij), "--config", str(self.config), "--config-dir", str(self.config.parent),
                        "--data-dir", str(self.root / "data")]
        self.terminal = Terminal(self.send)

    def start(self):
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, COLS * 9, ROWS * 18))
        self.transcript = (self.root / "host-output.bin").open("wb")
        try:
            self.process = subprocess.Popen(
                self.command + ["--session", self.name, "--new-session-with-layout", str(self.layout)],
                stdin=slave, stdout=slave, stderr=slave, cwd=self.root, env=self.env,
                preexec_fn=acquire_controlling_terminal,
            )
        finally:
            os.close(slave)
        self.until(lambda: all(marker in self.terminal.text() for marker in ("Allow?", "Access Zellij state", "Run commands")),
                   "real host permission prompt")
        self.until(lambda: (self.root / "ready-existing").exists(), "existing terminal before permission answer")
        passed(self.case, "real external-plugin permission prompt displayed; terminal already exists")

    def send(self, data):
        if self.master is not None:
            try:
                os.write(self.master, data)
            except OSError as error:
                raise SmokeFailure(f"PTY write failed: {error}") from error

    def pump(self, seconds=0.05):
        ready, _, _ = select.select([self.master], [], [], max(0, seconds))
        if ready:
            try:
                data = os.read(self.master, 65536)
            except OSError as error:
                if error.errno == errno.EIO:
                    data = b""
                else:
                    raise
            require(data, "real host PTY closed unexpectedly")
            self.transcript.write(data)
            self.transcript.flush()
            self.terminal.feed(data)
        require(self.process.poll() is None, f"Zellij client exited with status {self.process.returncode}")

    def until(self, predicate, description):
        deadline = time.monotonic() + self.args.timeout
        while not predicate():
            require(time.monotonic() < deadline, f"timeout waiting for {description}")
            self.pump(min(0.05, max(0, deadline - time.monotonic())))

    def observe(self, seconds=None, check=None):
        deadline = time.monotonic() + (self.args.settle if seconds is None else seconds)
        while time.monotonic() < deadline:
            self.pump(min(0.05, max(0, deadline - time.monotonic())))
            if check:
                check()

    def records(self):
        if not self.log.exists():
            return []
        data = self.log.read_text(encoding="utf-8")
        # One atomic append per invocation; do not accept malformed/partial logs.
        return [json.loads(line) for line in data.splitlines()]

    def expect_records(self, expected):
        actual = self.records()
        wanted = [{"argv": [url], "executable": "fake-opener"} for url in expected]
        require(actual == wanted, f"opener argv/count mismatch: expected {wanted!r}, received {actual!r}")

    def mouse(self, positions, button=35, release=False):
        x, y = positions[0]
        self.send(f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}".encode())

    def target(self, text):
        self.until(lambda: self.terminal.locate(text) is not None, f"visible fixture {text!r}")
        return self.terminal.locate(text)

    def click(self, url, expected, button=8):
        positions = self.target(url)
        self.mouse(positions, button)
        self.mouse(positions, button, release=True)
        self.until(lambda: len(self.records()) >= len(expected), "opener invocation")
        self.expect_records(expected)
        self.observe(check=lambda: self.expect_records(expected))

    def hover(self, text, expected, case_label):
        positions = self.target(text)
        baseline = self.terminal.styles(positions)
        require(all(not s.italic and not s.underline for s in baseline), "fixture unexpectedly starts highlighted")
        self.mouse(positions)
        wanted = [replace(s, italic=True, underline=True) for s in baseline]
        self.until(lambda: self.terminal.styles(positions) == wanted, "italic + underline with unchanged colors")
        self.until(lambda: "Alt <Click> - Open" in self.terminal.text(), "pane-frame Open hint")
        self.expect_records(expected)
        away = self.target("AWAY_FROM_URL")
        away_baseline = self.terminal.styles(away)
        self.mouse(away)
        self.until(lambda: self.terminal.styles(positions) == baseline, "original URL style restoration")
        self.until(lambda: "Alt <Click> - Open" not in self.terminal.text(), "pane-frame hint removal")
        require(self.terminal.styles(away) == away_baseline, "hover leaked styles to non-URL cells")
        passed(self.case, case_label + ": italic/underline and Open hint; colors preserved; move-away restores cells and clears hint")

    def action(self, *arguments):
        result = subprocess.run(self.command + ["--session", self.name, "action", *arguments],
                                cwd=self.root, env=self.env, capture_output=True, timeout=self.args.timeout)
        require(result.returncode == 0, f"host action {arguments[0]} failed: {result.stderr.decode(errors='replace')}")
        return result.stdout

    def grant(self):
        self.send(b"y")
        self.until(lambda: "Allow?" not in self.terminal.text() and self.terminal.locate(URLS["plain"]) is not None,
                   "permission grant and existing terminal restoration")
        self.until(lambda: "1006" in self.terminal.mouse_protocols and "1003" in self.terminal.mouse_protocols,
                   "host SGR all-motion mouse reporting")
        passed(self.case, "permission granted through real host y input; SGR/all-motion mode enabled")
        expected = []
        self.hover(URLS["plain"], expected, "existing pane after grant")
        self.hover(URLS["unicode"], expected, "Chinese + emoji prefix / Unicode URL")
        self.hover(URLS["color"], expected, "truecolor URL")
        self.hover(URLS["wrap"], expected, "soft-wrapped URL")
        require(len({y for _, y in self.target(URLS["wrap"])}) > 1, "softwrap fixture did not wrap")
        if not self.args.without_link:
            self.hover("./link-fixture.txt", expected, "official link coexistence: file-path highlight survives")
        positions = self.target(URLS["plain"])
        for button, label in ((0, "ordinary left"), (16, "Ctrl-left")):
            self.mouse(positions, button)
            self.mouse(positions, button, release=True)
            self.observe(check=lambda: self.expect_records(expected))
            passed(self.case, label + " click: no opener during bounded observation")
        # Move away after selection so the next hover is a fresh event.
        self.mouse(self.target("AWAY_FROM_URL"))
        for key in ("plain", "plain", "first", "second", "unicode", "color", "wrap", "ipv6", "safe"):
            expected.append(URLS[key])
            self.click(URLS[key], expected)
            passed(self.case, f"Alt-left {key}: exact one-argument URL; total opener calls={len(expected)}")
        passed(self.case, "two intentional clicks on the same URL both executed (no global debounce)")
        self.action("new-pane", "--in-place", "--close-replaced-pane", "--", sys.executable, str(self.fixture), "new")
        self.until(lambda: self.terminal.locate("NEW_PANE_READY") is not None, "terminal created after grant")
        positions = self.target(URLS["new"])
        self.mouse(positions)
        self.until(lambda: all(s.italic and s.underline for s in self.terminal.styles(positions)),
                   "new terminal pane hover registration")
        expected.append(URLS["new"])
        self.click(URLS["new"], expected)
        passed(self.case, "terminal created after load/grant: hover and exactly one opener invocation")

    def deny(self):
        self.send(b"n")
        self.until(lambda: "Allow?" not in self.terminal.text() and self.terminal.locate(URLS["plain"]) is not None,
                   "permission denial and terminal restoration")
        positions = self.target(URLS["plain"])
        baseline = self.terminal.styles(positions)
        require(all(not s.italic and not s.underline for s in baseline), "denied plugin left hover styles")
        self.mouse(positions)
        self.mouse(positions, 8)
        self.mouse(positions, 8, release=True)
        def denied_state():
            self.expect_records([])
            require("Allow?" not in self.terminal.text(), "plugin repeated its permission prompt")
            require(self.terminal.styles(positions) == baseline, "denied plugin left misleading highlights")
            require("Alt <Click> - Open" not in self.terminal.text(), "denied plugin left misleading Open hint")
        self.observe(seconds=max(1.0, self.args.settle), check=denied_state)
        passed(self.case, "permission denied through real n input: no URL style/opener/re-prompt during observation")

    def close(self):
        if self.process is None:
            return True
        clean = True
        try:
            result = subprocess.run(self.command + ["kill-session", self.name], cwd=self.root, env=self.env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=self.args.timeout)
            # If startup failed before a session existed, a failed kill is fine.
            clean = result.returncode == 0 or self.process.poll() is not None
        except (OSError, subprocess.TimeoutExpired):
            clean = False
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            # Only the client process group created by this harness is signaled.
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait(timeout=3)
                clean = False
        if self.master is not None:
            os.close(self.master)
            self.master = None
        if self.transcript:
            self.transcript.close()
        return clean


def main():
    parser = argparse.ArgumentParser(
        description="Real Zellij 0.45.1 PTY integration: permissions, hover styles, exact opener argv, repeated clicks and a new pane.",
        epilog="Requires Python 3.9+ on Linux, Zellij 0.45.1 and an already-built WASM. Example: mise exec -- python3 scripts/smoke.py. "
               "Does not build, touch your config/sessions, start a browser, or prove Foot/font/Wayland display. "
               "Official zellij:link is co-loaded by default. All PASS lines name assertions actually executed; timeout/failure exits nonzero.",
    )
    parser.add_argument("--wasm", type=Path, default=Path(__file__).resolve().parents[1] / "target/wasm32-wasip1/release/zellij-url-click.wasm",
                        help="built plugin path (default: repository target/wasm32-wasip1/release/zellij-url-click.wasm)")
    parser.add_argument("--zellij", default="zellij", help="Zellij 0.45.1 executable or path (default: PATH lookup)")
    parser.add_argument("--timeout", type=float, default=20.0, help="maximum seconds per startup/action/assertion (default: 20)")
    parser.add_argument("--settle", type=float, default=0.75, help="bounded duplicate/no-opener observation seconds (default: 0.75)")
    parser.add_argument("--without-link", action="store_true", help="explicit isolated comparison without builtin link; does not assert coexistence")
    parser.add_argument("--keep", action="store_true", help="retain this run's temporary configs, argv JSONL and raw host PTY transcripts even on success")
    args = parser.parse_args()
    require(sys.platform.startswith("linux"), "this PTY harness requires Linux")
    require(0.1 <= args.timeout <= 120, "--timeout must be between 0.1 and 120 seconds")
    require(0.1 <= args.settle <= 10, "--settle must be between 0.1 and 10 seconds")
    args.wasm = args.wasm.resolve()
    require(args.wasm.is_file(), f"built WASM not found: {args.wasm}; build it before running this harness")
    executable = shutil.which(args.zellij)
    require(executable is not None, f"Zellij executable not found: {args.zellij}")
    args.zellij = Path(executable).resolve()
    require(not any(c.isspace() for c in sys.executable), "Python executable path must not contain spaces (temporary executable shebang)")
    version = subprocess.run([str(args.zellij), "--version"], capture_output=True, text=True, timeout=args.timeout)
    require(version.returncode == 0 and version.stdout.strip() == "zellij 0.45.1",
            f"requires exact host zellij 0.45.1; received {version.stdout.strip()!r} {version.stderr.strip()!r}")
    print(f"HOST {version.stdout.strip()}; WASM {args.wasm}; PTY {COLS}x{ROWS}; builtin link={'off' if args.without_link else 'on'}", flush=True)
    # A short private path also keeps AF_UNIX socket names below Linux's limit.
    root = Path(tempfile.mkdtemp(prefix="zuc-", dir="/tmp"))
    failed = False
    cleanup_failed = False
    try:
        for case in ("grant", "deny"):
            session = Session(args, root, case)
            try:
                session.start()
                session.grant() if case == "grant" else session.deny()
            except BaseException:
                print(f"SCREEN [{case}]\n{session.terminal.text()}", file=sys.stderr)
                raise
            finally:
                if not session.close():
                    cleanup_failed = True
                    print(f"FAIL cleanup: could not confirm shutdown of own session {session.name!r}; artifacts retained at {root}", file=sys.stderr)
        require(not cleanup_failed, "own session cleanup failed")
        print("PASS real-host PTY integration completed. NOT TESTED: Foot visual/font rendering, 200% scaling, Wayland pointer delivery, real browser load, multi-client/TUI/mode matrix.", flush=True)
    except BaseException:
        failed = True
        raise
    finally:
        if args.keep or failed or cleanup_failed:
            print(f"ARTIFACTS {root} (only this harness's files; raw output may contain fixture URLs)", flush=True)
        else:
            shutil.rmtree(root)


if __name__ == "__main__":
    try:
        main()
    except (SmokeFailure, OSError, subprocess.TimeoutExpired, ValueError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("FAIL interrupted; own session cleanup attempted", file=sys.stderr)
        sys.exit(130)
