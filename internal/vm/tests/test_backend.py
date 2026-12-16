"""Private temporary stores. No host configuration or running guests required."""

import argparse
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import common
import images
import machines
import remote


class Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for key, sub in {"ROOT": "", "IMAGES": "images", "VMS": "machines", "CACHE": "cache"}.items():
            directory = self.root / sub
            directory.mkdir(exist_ok=True)
            for mod in (common, images, machines):
                if hasattr(mod, key):
                    ctx = patch.object(mod, key, directory)
                    ctx.start()
                    self.addCleanup(ctx.stop)
        self.disk = self.root / "disk.raw"
        self.disk.write_bytes(b"fixture" + bytes(131065))
        self.recipe = {
            "source": str(self.disk),
            "sha256": images.digest(self.disk),
            "format": "raw",
            "os": "linux",
            "firmware": "bios",
        }

    def test_independent_guests_and_lock_conflict(self):
        for guest in ("alpha", "beta"):
            (machines.VMS / guest).mkdir()
        with (
            machines.machine_lock("alpha"),
            machines.machine_lock("beta", wait=False),
            self.assertRaisesRegex(RuntimeError, "operation is in progress"),
            machines.machine_lock("alpha", wait=False),
        ):
            self.fail("Lock accepted concurrent input")

    def test_pinned_input(self):
        self.assertEqual(images.source_file(self.recipe), self.disk)
        self.disk.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            images.source_file(self.recipe)

    def test_https_cache(self):
        recipe = dict(self.recipe, source="https://example.org/disk")
        data = self.disk.read_bytes()
        reply = io.BytesIO(data)
        reply.geturl = lambda: recipe["source"]
        with patch.object(images, "urlopen", return_value=reply) as get:
            for _ in range(2):
                self.assertEqual(images.source_file(recipe).read_bytes(), data)
            get.assert_called_once()
        self.assertEqual(images.prune(False)["cache_bytes"], len(data))
        images.prune(True)
        self.assertFalse((images.CACHE / recipe["sha256"]).exists())

    @unittest.skipUnless(shutil.which("qemu-img") and sys.platform == "linux", "Linux QEMU integration")
    def test_versions_clones_and_snapshots(self):
        base = images.build("linux@1", self.recipe)
        self.assertEqual(images.resolve("linux"), base)
        self.assertTrue(images.build("linux@1", self.recipe)["cached"])
        with self.assertRaisesRegex(ValueError, "different contents"):
            images.build("linux@1", dict(self.recipe, size="2M"))
        a = argparse.Namespace(
            action="create",
            image="linux",
            name="demo",
            ram=512 * common.M,
            cpus=1,
            gpu=None,
            network="offline",
            disk=common.G,
        )
        with common.catalog():
            vm = machines.create(a)
            with self.assertRaisesRegex(ValueError, "in use"):
                images.remove("linux@1")
        images.build("linux@2", dict(self.recipe, size="2M"))
        self.assertEqual(images.resolve("linux")["ref"], "linux@2")
        self.assertEqual(vm["image"], "linux@1")
        root = ET.fromstring(machines.xml(vm))
        self.assertIsNone(root.find("devices/interface"))
        self.assertEqual(root.find("devices/graphics/listen").get("type"), "socket")
        path = machines.active(vm) / "disk.qcow2"
        self.assertEqual(
            json.loads(common.qemu("info", "--output=json", path))["backing-filename"],
            str(images.disk("linux@1")),
        )
        original = images.digest(path)
        a.action, a.snapshot = "snapshot", "fresh"
        machines.snapshot(vm, a)
        common.qemu("resize", "-q", path, "4M")
        a.action, a.yes = "restore", False
        with self.assertRaisesRegex(ValueError, "Confirm"):
            machines.snapshot(vm, a)
        a.yes = True
        machines.snapshot(vm, a)
        self.assertEqual(images.digest(machines.active(machines.get("demo")) / "disk.qcow2"), original)
        self.assertEqual(images.digest(images.disk("linux@1")), base["sha256"])
        with self.assertRaisesRegex(ValueError, "standalone"):
            images.inspect(machines.active(vm) / "disk.qcow2")

    def test_bad_replication(self):
        header = {"ref": "test@1", "sha256": "0" * 64, "bytes": 20, "os": "linux", "firmware": "bios"}
        for data in (b"partial", bytes(20), bytes(21)):
            stream = io.BytesIO(json.dumps(header).encode() + b"\n" + data)
            with patch.object(sys, "stdin", argparse.Namespace(buffer=stream)), self.assertRaises(ValueError):
                images.receive("test@1", header["sha256"], 20)
        self.assertEqual(list(images.IMAGES.iterdir()), [])

    def test_inputs(self):
        for ref in (".", "..", "/", "a@bad/version", "a@", "@", "a@1@2", "-o"):
            with self.assertRaises(ValueError):
                images.split(ref)
        with self.assertRaises(ValueError):
            images.source_file(dict(self.recipe, source="https://example.org/disk?secret=1"))


class Hosts(unittest.TestCase):
    def test_shell_round_trip(self):
        import shlex

        args = ["vm", "gui", "mine", "type", "it's $here; \n $(exit)"]
        with patch.object(
            remote, "hosts", return_value={"office": {"target": "user@office", "bin": "berth"}}
        ):
            cmd = remote.command("office", args)
            self.assertEqual(shlex.split(cmd[-1].split("; exec ", 1)[1]), ["berth", *args])

    def test_host_defaults_and_capacity(self):
        a = argparse.Namespace(image=None, cpus=None, gpus=0, memory=None, disk=common.G)
        pool = {
            "default_cpus": 2,
            "default_memory": 2 * common.G,
            "fits_now_cpus": 2,
            "fits_now_memory": 2 * common.G,
        }
        info = {"pool": pool, "admission": "ready", "health": {"disks": [{"free": 2 * common.G}]}}
        with patch.object(remote, "request", return_value=info):
            self.assertNotIn("reason", remote.candidate("local", a))
            pool["default_memory"] *= 2
            self.assertIn("reason", remote.candidate("local", a))
            a.memory, a.gpus = common.G, 1
            self.assertIn("reason", remote.candidate("local", a))
            pool["resources"] = {"gpu": 2}
            self.assertNotIn("reason", remote.candidate("local", a))
            info["admission"] = "paused"
            self.assertIn("reason", remote.candidate("local", a))

    def test_placement(self):
        a = argparse.Namespace(image="example", cpus=1, gpus=0)

        def candidate(host, _):
            return {
                "host": host,
                "memory": 10 if host == "remote" else 1,
                "cpus": 2,
                "sha256": "a",
                "image": "example@1",
                "os": "linux",
                "firmware": "uefi",
            }

        with (
            patch.object(remote, "hosts", return_value={"remote": {}}),
            patch.object(remote, "candidate", candidate),
        ):
            self.assertEqual(remote.choose(a)["selected"], "remote")
            with (
                patch.object(remote, "candidate", lambda h, x: dict(candidate(h, x), sha256=h)),
                self.assertRaisesRegex(ValueError, "disagree"),
            ):
                remote.choose(a)


if __name__ == "__main__":
    unittest.main()
