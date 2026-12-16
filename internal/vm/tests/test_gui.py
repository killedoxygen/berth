"""Offline tests. No running VM or libvirt connection is needed."""

import argparse
import base64
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
try:
    import gui
    import machines
    from PIL import Image
except ModuleNotFoundError as e:
    if e.name not in ("PIL", "libvirt"):
        raise
    raise unittest.SkipTest("GUI tests require libvirt and Pillow") from e


def command(*args):
    parser = argparse.ArgumentParser()
    gui.commands(parser)
    return parser.parse_args(["desk01", *args])


class Keyboard(unittest.TestCase):
    def test_shortcut_and_us_layout(self):
        self.assertEqual(gui.chord("Win+R"), [125, 19])
        self.assertEqual(gui.chord("ctrl+alt+delete"), [29, 56, 111])
        self.assertEqual(gui.text_keys("A: \\_!"), [[42, 30], [42, 39], [57], [43], [42, 12], [42, 2]])
        self.assertEqual(len(gui.text_keys("".join(map(chr, range(32, 127))))), 95)

    @patch.object(gui.libvirt, "open")
    def test_bad_sequence_rejected_before_connection(self, connect):
        for args in [("key", "enter", "win+unknown"), ("type", "hello\nworld"), ("type", "café")]:
            with self.assertRaises(ValueError):
                gui.run(command(*args))
        connect.assert_not_called()


class Pointer(unittest.TestCase):
    def test_shared_console_requires_absolute_mode(self):
        for mode in (0, 1):
            server = (
                b"RFB 003.008\n\x01\x01"
                + bytes(4)
                + struct.pack(">HH16xI", 800, 600, 4)
                + b"QEMU"
                + struct.pack(">BxHHHHHi", 0, 1, mode, 0, 800, 600, -257)
            )
            sock = Mock()
            raw = io.BytesIO(server)
            sock.recv.side_effect = lambda n, raw=raw: raw.read(min(n, 3))
            if mode:
                self.assertEqual(gui.pointer_size(sock), (800, 600))
            else:
                with self.assertRaisesRegex(RuntimeError, "Absolute pointer"):
                    gui.pointer_size(sock)
            self.assertEqual(sock.sendall.call_args_list[2].args, (b"\x01",))

    @patch.object(gui.time, "sleep", return_value=None)
    def test_pointer_bounds_and_release(self, sleep):
        sock = Mock()
        with self.assertRaises(ValueError):
            gui.pointer(sock, command("drag", "0", "0", "800", "1"), (800, 600))
        sock.sendall.assert_not_called()
        gui.pointer(sock, command("click", "799", "599", "--button", "right", "--double"), (800, 600))
        events = [struct.unpack(">BBHH", call.args[0]) for call in sock.sendall.call_args_list]
        self.assertEqual(events, [(5, mask, 799, 599) for mask in [0, 4, 0, 4, 0]])
        sleep.side_effect = [None, KeyboardInterrupt]
        with self.assertRaises(KeyboardInterrupt):
            gui.pointer(sock, command("drag", "0", "0", "10", "20"), (800, 600))
        self.assertEqual(struct.unpack(">BBHH", sock.sendall.call_args.args[0])[1], 0)


class Console(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.dom = Mock()
        self.dom.UUIDString.return_value = "uuid"
        self.dom.ID.return_value = 7
        self.dom.state.return_value = (gui.libvirt.VIR_DOMAIN_RUNNING, 0)
        self.dom.XMLDesc.return_value = """<domain><devices>
            <graphics type="vnc"><listen type="socket"/></graphics>
            </devices></domain>"""
        self.screen = Image.new("RGB", (20, 10))
        mock = patch.object(gui, "capture", return_value=self.screen)
        mock.start()
        self.addCleanup(mock.stop)

    def control(self, *args):
        return gui.control(None, self.dom, command(*args), None, self.directory)

    def test_private_shot_and_no_overwrite(self):
        result = self.control("shot")
        png = Path(result["png"])
        self.assertEqual(png.stat().st_mode & 0o777, 0o600)
        with Image.open(png) as image:
            self.assertEqual(image.size, (result["width"], result["height"]))
            self.assertEqual(image.format, "PNG")
        with self.assertRaises(ValueError):
            self.control("click", "1", "2", "--out", str(png))
        self.dom.openGraphicsFD.assert_not_called()

    def test_guard_rejects_changed_pixels_or_domain(self):
        frame = self.control("shot")["frame"]
        self.screen.putpixel((4, 2), (255, 0, 0))
        with self.assertRaisesRegex(ValueError, "Frame changed"):
            self.control("click", "1", "2", "--if-frame", frame)
        self.screen.putpixel((4, 2), (0, 0, 0))
        self.dom.ID.return_value = 8
        with self.assertRaisesRegex(ValueError, "Frame changed"):
            self.control("click", "1", "2", "--if-frame", frame)
        self.dom.openGraphicsFD.assert_not_called()

    def test_disappearing_guest_and_unrelated_disk(self):
        vm = {
            "name": "desk01",
            "generation": "disk-0",
            "uuid": "uuid",
            "domain": "demo",
            "job": "boot",
            "last_boot": "boot",
        }
        conn = Mock()
        conn.lookupByUUIDString.return_value = self.dom
        self.dom.name.return_value = "demo"
        self.dom.isPersistent.return_value = False
        with patch.object(machines, "VMS", self.directory):
            (machines.folder(vm) / "snapshots").mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, "Unexpected domain"):
                machines.domain(conn, vm)
            disk = machines.active(vm) / "disk.qcow2"
            self.dom.XMLDesc.return_value = (
                f'<domain><devices><disk device="disk"><source file="{disk}"/></disk></devices></domain>'
            )
            self.assertEqual(machines.summary(conn, vm, {})["state"], "running")
            expired = gui.libvirt.libvirtError("exited")
            expired.get_error_code = lambda: gui.libvirt.VIR_ERR_NO_DOMAIN
            for method in (self.dom.XMLDesc, self.dom.isPersistent, self.dom.state):
                method.side_effect = expired
                self.assertEqual(machines.summary(conn, vm, {})["state"], "stopped")
                jobs = {"boot": {"state": "running"}}
                self.assertEqual(machines.summary(conn, vm, jobs)["state"], "stopping")
                method.side_effect = None
            self.dom.XMLDesc.side_effect = gui.libvirt.libvirtError("connection lost")
            with self.assertRaises(gui.libvirt.libvirtError):
                machines.summary(conn, vm, {})

    def test_inline_capture(self):
        result = self.control("shot", "--inline")
        self.assertNotIn("png", result)
        with Image.open(io.BytesIO(base64.b64decode(result["png_base64"]))) as png:
            self.assertEqual(png.format, "PNG")
            self.assertEqual(png.size, self.screen.size)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_reject_other_console(self):
        self.dom.XMLDesc.return_value = self.dom.XMLDesc.return_value.replace("socket", "address")
        with self.assertRaisesRegex(ValueError, "local VNC"):
            self.control("click", "1", "2")
        self.dom.openGraphicsFD.assert_not_called()


if __name__ == "__main__":
    unittest.main()
