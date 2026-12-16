"""Headless control of the local virtual display on a running Berth clone."""

import argparse
import base64
import hashlib
import io
import os
import socket
import struct
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET

import libvirt
from common import connect, name
from machines import domain, folder, get, machine_lock
from PIL import Image

# Linux input keycodes in physical US keyboard order, independent of host layout.
KEYS = {
    "esc": 1,
    "backspace": 14,
    "tab": 15,
    "enter": 28,
    "ctrl": 29,
    "shift": 42,
    "alt": 56,
    "space": 57,
    "capslock": 58,
    "f11": 87,
    "f12": 88,
    "home": 102,
    "up": 103,
    "pageup": 104,
    "left": 105,
    "right": 106,
    "end": 107,
    "down": 108,
    "pagedown": 109,
    "insert": 110,
    "delete": 111,
    "win": 125,
    "menu": 127,
}
for start, row in [(2, "1234567890-="), (16, "qwertyuiop[]"), (30, "asdfghjkl;'`"), (43, "\\zxcvbnm,./")]:
    KEYS.update({k: start + index for index, k in enumerate(row)})
KEYS.update({f"f{i}": 58 + i for i in range(1, 11)})
SHIFTED = dict(zip('~!@#$%^&*()_+{}|:"<>?', "`1234567890-=[]\\;',./", strict=True))
BUTTONS = {"left": 1, "middle": 2, "right": 4}


def chord(spec):
    parts = spec.lower().split("+")
    if (
        len(parts) > 5
        or len(parts) != len(set(parts))
        or any(p not in KEYS for p in parts)
        or any(p not in {"ctrl", "alt", "shift", "win"} for p in parts[:-1])
    ):
        raise ValueError("Invalid shortcut. Use e.g. win+r, ctrl+shift+esc or enter")
    return [KEYS[p] for p in parts]


def text_keys(text):
    if not text or len(text) > 1024 or any(not " " <= c <= "~" for c in text):
        raise ValueError("Type 1–1024 printable US ASCII characters. Send Enter and Tab with key")
    result = []
    for c in text:
        key = "space" if c == " " else SHIFTED.get(c, c.lower())
        modifiers = [KEYS["shift"]] if c.isupper() or c in SHIFTED else []
        result.append(modifiers + [KEYS[key]])
    return result


def send_keys(dom, sequence):
    for codes in sequence:
        # QEMU queues key transitions. Pace shifted characters as full chords.
        dom.sendKey(libvirt.VIR_KEYCODE_SET_LINUX, 10, codes, len(codes), 0)
        time.sleep(0.025 * len(codes))


def read_exact(sock, count):
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise RuntimeError("The VM console closed the connection")
        buf.extend(chunk)
    return bytes(buf)


def pointer_size(sock):
    """Negotiate only QEMU's RFB pointer-mode extension on a shared local console."""
    version = b"RFB 003.008\n"
    if read_exact(sock, 12) != version:
        raise RuntimeError("Expected the Berth QEMU VNC console (RFB 3.8)")
    sock.sendall(version)
    methods = read_exact(sock, read_exact(sock, 1)[0])
    if 1 not in methods:
        raise RuntimeError("This VNC configuration requires separate authentication")
    sock.sendall(b"\x01")
    if read_exact(sock, 4) != bytes(4):
        raise RuntimeError("VNC connection refused")
    sock.sendall(b"\x01")  # shared ClientInit keeps existing viewers attached
    width, height, length = struct.unpack(">HH16xI", read_exact(sock, 24))
    if length > 4096:
        raise RuntimeError("Unexpected VNC desktop name length")
    read_exact(sock, length)
    sock.sendall(struct.pack(">BxHi", 2, 1, -257))  # PointerTypeChange
    kind, count, absolute, _, w, h, encoding = struct.unpack(">BxHHHHHi", read_exact(sock, 16))
    if (kind, count, encoding, w, h) != (0, 1, -257, width, height):
        raise RuntimeError("Console changed during setup. Take a new shot")
    if absolute != 1:
        raise RuntimeError("Absolute pointer unavailable. Wait for the USB tablet or use key")
    return width, height


def pointer(sock, args, size):
    x, y = args.x, args.y
    end = (args.to_x, args.to_y) if args.op == "drag" else (x, y)
    if any(not (0 <= i < size[0] and 0 <= j < size[1]) for i, j in [(x, y), end]):
        raise ValueError(f"Outside the {size[0]}x{size[1]} console. Use native zero-based pixels")

    def event(mask, px, py):
        sock.sendall(struct.pack(">BBHH", 5, mask, px, py))

    event(0, x, y)
    time.sleep(0.05)
    if args.op == "move":
        return
    if args.op == "drag":
        try:
            event(1, x, y)
            time.sleep(0.1)
            for step in range(1, 21):
                px = x + round((end[0] - x) * step / 20)
                py = y + round((end[1] - y) * step / 20)
                event(1, px, py)
                time.sleep(0.02)
        finally:
            event(0, *end)
        return
    if args.op == "scroll":
        mask, times = (8 if args.direction == "up" else 16), args.count
    else:
        mask, times = BUTTONS[args.button], 2 if args.double else 1
    for _ in range(times):
        try:
            event(mask, x, y)
            time.sleep(0.045)
        finally:
            event(0, x, y)
        time.sleep(0.05)


def capture(conn, dom):
    buf = io.BytesIO()
    stream = conn.newStream()
    try:
        dom.screenshot(stream, 0)
        stream.recvAll(lambda _, block, out: out.write(block), buf)
        stream.finish()
    except BaseException:
        stream.abort()
        raise
    image = Image.open(buf)
    image.load()
    return image


def token(dom, image):
    # Bind the pixels to the running domain, even if a clone name gets reused.
    identity = f"{dom.UUIDString()}/{dom.ID()}/{image.size}/{image.mode}"
    digest = hashlib.sha256(identity.encode())
    digest.update(image.tobytes())
    return digest.hexdigest()[:20]


def publish(image, directory, uuid, output):
    dest = output.absolute() if output else directory / f"{uuid}.png"
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        try:
            image.save(tmp, format="PNG", compress_level=2)
            tmp.close()
            if output:
                os.link(tmp.name, dest)  # named captures never overwrite an existing file
            else:
                os.replace(tmp.name, dest)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return str(dest)


def observe(conn, dom, args, directory):
    delay = args.delay if args.delay is not None else (0 if args.op == "shot" else 450)
    time.sleep(delay / 1000)
    image = capture(conn, dom)
    uuid = dom.UUIDString()
    result = {
        "vm": args.name,
        "uuid": uuid,
        "action": args.op,
        "width": image.width,
        "height": image.height,
        "frame": token(dom, image),
    }
    if args.inline:
        buf = io.BytesIO()
        image.save(buf, format="PNG", compress_level=2)
        result["png_base64"] = base64.b64encode(buf.getvalue()).decode()
    else:
        result["png"] = publish(image, directory, uuid, args.out)
    return result


def control(conn, dom, args, sequence, directory):
    if dom.state()[0] != libvirt.VIR_DOMAIN_RUNNING:
        raise ValueError("VM is not running. Check berth vm status")
    devices = ET.fromstring(dom.XMLDesc(0)).find("devices")
    graphics = devices.find("graphics")
    if graphics is None or graphics.get("type") != "vnc" or graphics.find("listen[@type='socket']") is None:
        raise ValueError("Expected a local VNC console")
    if args.out and (os.path.lexists(args.out) or not os.access(args.out.parent, os.W_OK)):
        raise ValueError("Choose a new --out path in a writable directory")

    if args.op == "shot":
        return observe(conn, dom, args, directory)
    if args.if_frame is not None:
        before = capture(conn, dom)
        if args.if_frame != token(dom, before):
            raise ValueError("Frame changed. No input sent. Take a new shot")
    if sequence:
        send_keys(dom, sequence)
    else:
        with socket.socket(fileno=dom.openGraphicsFD(0, 0)) as sock:
            sock.settimeout(3)
            size = pointer_size(sock)
            if args.if_frame is not None and size != before.size:
                raise ValueError("Console size changed. No input sent. Take a new shot")
            pointer(sock, args, size)

    try:
        return observe(conn, dom, args, directory)
    except (ValueError, RuntimeError, OSError, libvirt.libvirtError) as error:
        raise RuntimeError(
            f"Input sent but capture failed. Take a new shot before retrying. {error}"
        ) from error


def run(args):
    if args.delay is not None and not 0 <= args.delay <= 30000:
        raise ValueError("--delay must be 0–30000 milliseconds")
    sequence = None
    if args.op == "key":
        sequence = [chord(spec) for spec in args.chords]
    elif args.op == "type":
        text = sys.stdin.read(1026).removesuffix("\n") if args.stdin else args.text
        sequence = text_keys(text)
    elif args.op == "scroll" and not 1 <= args.count <= 30:
        raise ValueError("Scroll count must be 1–30")

    with machine_lock(args.name, wait=False), closing(connect()) as conn:
        vm = get(args.name)
        dom = domain(conn, vm)
        if dom is None:
            raise ValueError("Guest is offline. Check berth vm status")
        return control(conn, dom, args, sequence, folder(vm))


def commands(parser):
    parser.add_argument("name", type=name, help="Berth VM name")
    actions = parser.add_subparsers(dest="op", required=True, title="actions")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--delay", type=int, metavar="MS", help="wait before capture (0 for shot, 450 after input)"
    )
    output = common.add_mutually_exclusive_group()
    output.add_argument("--inline", action="store_true", help="return base64 PNG in JSON")
    output.add_argument(
        "--out", type=Path, metavar="FILE", help="save a new PNG instead of replacing the latest one"
    )
    guarded = argparse.ArgumentParser(add_help=False, parents=[common])
    guarded.add_argument("--if-frame", metavar="TOKEN", help="reject input if the previous frame changed")
    actions.add_parser("shot", parents=[common], help="capture screen 0 without input")
    keys = actions.add_parser(
        "key", parents=[guarded], help="press shortcuts, e.g. win+r or ctrl+a backspace"
    )
    keys.add_argument("chords", nargs="+", metavar="CHORD")
    typing = actions.add_parser("type", parents=[guarded], help="type printable US ASCII with Caps Lock off")
    source = typing.add_mutually_exclusive_group(required=True)
    source.add_argument("text", nargs="?", metavar="TEXT")
    source.add_argument(
        "--stdin", action="store_true", help="read text from a file or pipe, dropping one final newline"
    )
    for op, help_text in [
        ("move", "hover at X Y"),
        ("click", "click X Y"),
        ("drag", "left-drag from X Y to TO_X TO_Y"),
        ("scroll", "scroll at X Y up or down"),
    ]:
        cmd = actions.add_parser(op, parents=[guarded], help=help_text)
        cmd.add_argument("x", type=int, metavar="X")
        cmd.add_argument("y", type=int, metavar="Y")
        if op == "click":
            cmd.add_argument("--button", choices=BUTTONS, default="left")
            cmd.add_argument("--double", action="store_true")
        elif op == "drag":
            cmd.add_argument("to_x", type=int, metavar="TO_X")
            cmd.add_argument("to_y", type=int, metavar="TO_Y")
        elif op == "scroll":
            cmd.add_argument("direction", choices=["up", "down"])
            cmd.add_argument("count", type=int, nargs="?", default=1)
