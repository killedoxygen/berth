"""Immutable named qcow2 versions, reproducible inputs and streaming replication."""

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from common import (
    CACHE,
    IMAGES,
    ROOT,
    VMS,
    catalog,
    copy,
    load,
    lock,
    name,
    qemu,
    remove_tree,
    save,
    size,
    stage,
)


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(4 << 20), b""):
            h.update(block)
        return h.hexdigest()


def checksum(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("Expected lowercase SHA-256")
    return value


def split(ref):
    family, sep, version = ref.partition("@")
    return name(family), name(version) if sep else None


def records():
    return [load(p) for p in IMAGES.glob("*@*/image.json") if not p.parent.name.startswith(".")]


def resolve(ref):
    family, version = split(ref)
    if version:
        path = IMAGES / ref / "image.json"
        if path.exists():
            return load(path)
    else:
        matches = [r for r in records() if split(r["ref"])[0] == family]
        if matches:
            return max(matches, key=lambda r: r["created"])
    raise ValueError(f"No image {ref}. Use berth vm image list or build it first")


def disk(ref):
    return IMAGES / ref / "disk.qcow2"


def inspect(path):
    info = json.loads(qemu("info", "-f", "qcow2", "--output=json", path))
    specific = info.get("format-specific", {}).get("data", {})
    if info.get("backing-filename") or specific.get("data-file") or info.get("encrypted"):
        raise ValueError("Supply a standalone, unencrypted qcow2 without a backing or external data file")
    qemu("check", "-q", "-f", "qcow2", path)
    return info["virtual-size"]


def publish(temp, ref, guest, firmware, source, expected=None):
    family, version = split(ref)
    if guest not in ("windows", "linux") or firmware not in ("uefi", "uefi-secure", "bios"):
        raise ValueError("Invalid image OS or firmware")
    path = temp / "disk.qcow2"
    sha = digest(path)
    if expected is not None and sha != checksum(expected):
        raise ValueError("Image checksum mismatch")
    version = version or sha[:16]
    ref = f"{family}@{version}"
    record = {
        "ref": ref,
        "sha256": sha,
        "os": guest,
        "firmware": firmware,
        "virtual_bytes": inspect(path),
        "bytes": path.stat().st_size,
        "created": time.time_ns(),
        "source": source,
    }
    if isinstance(source, dict) and source.get("format") == "qcow2" and not source.get("sha256"):
        source["sha256"] = sha
    if path.stat().st_nlink == 1:
        path.chmod(0o400)
    save(temp / "image.json", record)
    with catalog():
        if (IMAGES / ref).exists():
            current = resolve(ref)
            if any(current[k] != record[k] for k in ("sha256", "os", "firmware")):
                raise ValueError(f"Image version {ref} already exists with different contents or settings")
            if digest(disk(ref)) != sha:
                raise ValueError("Stored image checksum mismatch")
            return dict(current, cached=True)
        temp.rename(IMAGES / ref)
    return record


def source_file(recipe):
    src = recipe["source"]
    sha = checksum(recipe["sha256"])
    if src.startswith("https://"):
        url = urlsplit(src)
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("Use a public HTTPS URL without credentials or query parameters")
        path = CACHE / sha
        with lock(CACHE / (sha + ".lock")):
            if not path.exists():
                with stage(CACHE) as tmp:
                    with urlopen(src, timeout=60) as response, (tmp / "data").open("xb") as f:
                        if urlsplit(response.geturl()).scheme != "https":
                            raise ValueError("Refusing non-HTTPS redirect")
                        for block in iter(lambda: response.read(4 << 20), b""):
                            f.write(block)
                    if digest(tmp / "data") != sha:
                        raise ValueError("Download checksum mismatch")
                    (tmp / "data").rename(path)
    else:
        path = Path(src).expanduser().resolve(strict=True)
    if not path.is_file() or digest(path) != sha:
        raise ValueError("Source checksum mismatch")
    return path


def build(ref, recipe, link=False, local_input=None):
    keys = {"source", "sha256", "format", "os", "firmware", "size"}
    if not isinstance(recipe, dict) or set(recipe) - keys or not {"source", "sha256", "os"} <= recipe.keys():
        raise ValueError("Recipe needs source, sha256, os and optionally format, firmware, size")
    split(ref)
    if not isinstance(recipe["source"], str):
        raise TypeError("Expected a file path or HTTPS URL")
    if local_input is None:
        checksum(recipe["sha256"])
    fmt = recipe.get("format", "qcow2")
    if fmt not in ("raw", "qcow2"):
        raise ValueError("Expected raw or qcow2")
    with lock(ROOT / "cache.lock", shared=True), stage(IMAGES) as temp:
        path = local_input or source_file(recipe)
        if not path.is_file():
            raise ValueError("Expected a regular image file")
        out = temp / "disk.qcow2"
        if link:
            if fmt != "qcow2" or "size" in recipe or path.stat().st_mode & 0o222:
                raise ValueError("--link requires a read-only, standalone local qcow2 and no resize")
            os.link(path, out)
        elif fmt == "qcow2":
            copy(path, out)
        else:
            qemu("convert", "-f", "raw", "-O", "qcow2", path, out)
        expected = recipe["sha256"] if fmt == "qcow2" else None
        if "size" in recipe:
            if expected and digest(out) != expected:
                raise ValueError("Source changed during copy")
            expected = None
            inspect(out)
            out.chmod(0o600)
            qemu("resize", "-q", "-f", "qcow2", out, str(size(recipe["size"])))
        return publish(temp, ref, recipe["os"], recipe.get("firmware", "uefi"), recipe, expected)


def users(ref):
    return [
        p.parent.name
        for p in VMS.glob("*/vm.json")
        if not p.parent.name.startswith(".") and load(p)["image"] == ref
    ]


def remove(ref):
    if not split(ref)[1]:
        raise ValueError("Remove a specific immutable version, NAME@VERSION")
    resolve(ref)
    deps = users(ref)
    if deps:
        raise ValueError("Image is in use by " + ", ".join(deps))
    remove_tree(IMAGES / ref)


def prune(apply):
    with lock(ROOT / "cache.lock"), catalog():
        active = {}
        for record in records():
            key = split(record["ref"])[0]
            if key not in active or active[key]["created"] < record["created"]:
                active[key] = record
        # Imported disks and captures may be irreplaceable. Only garbage-collect
        # verified downloads. Deleting any version requires an explicit ref.
        files = [p for p in CACHE.iterdir() if re.fullmatch("[a-f0-9]{64}", p.name)]
        unused = [r["ref"] for r in records() if r not in active.values() and not users(r["ref"])]
        result = {
            "applied": apply,
            "cache_bytes": sum(p.stat().st_size for p in files),
            "unused_versions": unused,
            "downloads": [p.name for p in files],
        }
        if apply:
            for path in files:
                path.unlink()
        return result


def export(ref):
    with catalog(shared=True):
        image = resolve(ref)
        fields = {k: image[k] for k in ("ref", "os", "firmware", "sha256", "bytes")}
        # The open descriptor pins this exact inode through the transfer.
        source = disk(image["ref"]).open("rb")
    with source:
        out = sys.stdout.buffer
        out.write(json.dumps(fields).encode() + b"\n")
        for block in iter(lambda: source.read(4 << 20), b""):
            out.write(block)
        out.flush()


def receive(ref, sha, length):
    inp = sys.stdin.buffer
    header = json.loads(inp.readline(4096))
    if (header["ref"], header["sha256"], header["bytes"]) != (ref, sha, length) or length <= 0:
        raise ValueError("Image manifest does not match the requested version")
    with stage(IMAGES) as temp:
        with (temp / "disk.qcow2").open("xb") as f:
            left = length
            while left:
                block = inp.read(min(4 << 20, left))
                if not block:
                    raise ValueError("Truncated image stream")
                f.write(block)
                left -= len(block)
            if inp.read(1):
                raise ValueError("Excess image data")
        return publish(temp, ref, header["os"], header["firmware"], "replicated", sha)


def handle(a):
    op = a.image_action
    if op in ("list", "show", "verify"):
        with catalog(shared=True):
            if op == "list":
                return {"images": sorted(records(), key=lambda r: r["ref"])}
            image = resolve(a.ref)
            if op == "verify":
                if digest(disk(image["ref"])) != image["sha256"]:
                    raise ValueError("Image checksum mismatch")
                inspect(disk(image["ref"]))
            return dict(image, machines=users(image["ref"]))
    if op == "import":
        path = a.path.expanduser().resolve(strict=True)
        recipe = {
            "source": str(path),
            "sha256": a.sha256,
            "os": a.os,
            "format": a.format,
            "firmware": a.firmware,
        }
        if a.format == "raw":
            actual = digest(path)
            if a.sha256 is not None and actual != checksum(a.sha256):
                raise ValueError("Source checksum mismatch")
            recipe["sha256"] = actual
        return build(a.ref, recipe, a.link, path)
    if op == "build":
        recipe = a.recipe or ROOT / "recipes" / (split(a.ref)[0] + ".json")
        if not recipe.is_file():
            if not a.recipe:
                with catalog(shared=True):
                    try:
                        image = resolve(a.ref)
                    except ValueError:
                        pass
                    else:
                        if digest(disk(image["ref"])) != image["sha256"]:
                            raise ValueError("Stored image checksum mismatch")
                        inspect(disk(image["ref"]))
                        return dict(image, cached=True)
            raise ValueError(f"Missing recipe {recipe}. Supply --recipe FILE or use image import")
        return build(a.ref, load(recipe))
    if op == "remove":
        if not a.yes:
            raise ValueError("Confirm permanent removal with --yes")
        with catalog():
            remove(a.ref)
        return {"removed": a.ref}
    if op == "prune":
        return prune(a.apply)
    if op == "export":
        if sys.stdout.isatty():
            raise ValueError("Redirect the binary image stream")
        return export(a.ref)
    if op == "receive":
        return receive(a.ref, a.sha256, a.length)
    if op == "capture":
        from machines import capture_image

        return capture_image(a)
    raise ValueError("Unknown image operation")


def commands(parser):
    sub = parser.add_subparsers(dest="image_action", required=True)
    sub.add_parser("list", help="list immutable versions")
    for action in ("show", "verify", "import", "build", "capture", "remove", "export", "receive"):
        p = sub.add_parser(action)
        p.add_argument("ref", metavar="NAME[@VERSION]")
        if action == "import":
            p.add_argument("path", type=Path)
            p.add_argument("--os", required=True, choices=["linux", "windows"])
            p.add_argument("--format", default="qcow2", choices=["qcow2", "raw"])
            p.add_argument("--firmware", default="uefi", choices=["uefi", "uefi-secure", "bios"])
            p.add_argument("--sha256")
            p.add_argument("--link", action="store_true", help="hard-link an immutable local qcow2")
        if action == "build":
            p.add_argument("--recipe", type=Path)
        if action == "capture":
            p.add_argument("--from", dest="machine", required=True, type=name)
        if action == "remove":
            p.add_argument("--yes", action="store_true")
        if action == "receive":
            p.add_argument("--sha256", required=True)
            p.add_argument("--length", required=True, type=int)
    sub.add_parser("prune", help="preview unused versions and cached downloads").add_argument(
        "--apply", action="store_true"
    )
    for action in ("push", "pull"):
        p = sub.add_parser(action, help="copy a verified version over SSH")
        p.add_argument("ref")
        p.add_argument("host")
