"""Private per-user VM store and admission helpers."""

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
import uuid
from pathlib import Path

M = 1 << 20
G = 1 << 30
HOME = Path.home()
CONFIG = Path(os.getenv("XDG_CONFIG_HOME") or HOME / ".config") / "berth"
DATA = Path(os.getenv("XDG_DATA_HOME") or HOME / ".local/share") / "berth"
ROOT = DATA / "vm"
IMAGES, VMS, CACHE = ROOT / "images", ROOT / "machines", ROOT / "cache"
BIN = sys.argv[1] if len(sys.argv) > 1 else "berth"
URI = "qemu:///session"


def name(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", value):
        raise ValueError("Use simple names of 1–63 letters, digits, dots, underscores or dashes")
    return value


def size(value):
    match = re.fullmatch(r"([1-9][0-9]{0,6})([gm])(?:i?b)?", value.lower())
    if not match:
        raise argparse.ArgumentTypeError("Use an integer size such as 512M or 4G")
    return int(match[1]) * (G if match[2] == "g" else M)


def run(*cmd, **opts):
    proc = sp.run(cmd, capture_output=True, check=False, text=True, **opts)
    if proc.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} failed: {proc.stderr.strip() or proc.returncode}")
    return proc.stdout.strip()


def load(path):
    with path.open() as f:
        return json.load(f)


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


@contextlib.contextmanager
def lock(path, *, shared=False, wait=True):
    with path.open("a") as f:
        flags = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(f, flags | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise RuntimeError("Another operation is in progress. Inspect status before retrying") from None
        yield


def catalog(shared=False):
    return lock(ROOT / "catalog.lock", shared=shared)


@contextlib.contextmanager
def stage(parent):
    path = Path(tempfile.mkdtemp(prefix=".stage-", dir=parent))
    try:
        yield path
    finally:
        if path.exists():
            shutil.rmtree(path)


def remove_tree(path):
    # Unpublish with one rename. A crash during cleanup leaves no partial record.
    tomb = path.with_name(".removed-" + uuid.uuid4().hex)
    path.rename(tomb)
    shutil.rmtree(tomb)


def copy(src, dest):
    run("cp", "--reflink=auto", "--sparse=always", "--", src, dest)


def qemu(*args):
    return run("qemu-img", *args)


def status():
    return json.loads(run(BIN, "status", "--json"))


def admitted(argv, memory="1G", cpus=2, disk="2G"):
    # Let the submitter keep stdin/stdout for image streams and JSON.
    if os.getenv("BERTH_JOB_ID"):
        return False
    cmd = [
        BIN,
        "run",
        "--quiet",
        "--name",
        "vm-" + argv[0],
        "-m",
        memory,
        "-c",
        str(cpus),
        "--disk",
        str(disk),
        "--",
        BIN,
        "vm",
        *argv,
    ]
    raise SystemExit(sp.call(cmd))


def firmware(secure=False):
    if secure:
        for directory, code, nvram in [
            ("/usr/share/OVMF", "OVMF_CODE_4M.ms.fd", "OVMF_VARS_4M.ms.fd"),
            ("/usr/share/edk2/ovmf", "OVMF_CODE.secboot.fd", "OVMF_VARS.secboot.fd"),
        ]:
            paths = Path(directory) / code, Path(directory) / nvram
            if all(p.is_file() for p in paths):
                return paths
        raise RuntimeError("Missing Secure Boot firmware with enrolled keys")
    for directory, code, nvram in [
        ("/usr/share/OVMF", "OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd"),
        ("/usr/share/edk2/ovmf", "OVMF_CODE.fd", "OVMF_VARS.fd"),
        ("/usr/share/OVMF", "OVMF_CODE.fd", "OVMF_VARS.fd"),
        ("/usr/share/edk2/x64", "OVMF_CODE.4m.fd", "OVMF_VARS.4m.fd"),
    ]:
        paths = Path(directory) / code, Path(directory) / nvram
        if all(p.is_file() for p in paths):
            return paths
    raise RuntimeError("Missing OVMF firmware. Run berth vm doctor")


def connect():
    import libvirt

    libvirt.registerErrorHandler(lambda *_: None, None)
    return libvirt.open(URI)


def doctor(gpu=None):
    checks = {}

    def check(key, fn):
        try:
            checks[key] = fn() or "ok"
        except Exception as exc:  # noqa: BLE001 - report each independent dependency failure, including libvirt
            checks[key] = {"error": str(exc)}

    def host():
        if os.uname().sysname != "Linux" or os.uname().machine != "x86_64":
            raise ValueError("Local guests require Linux x86_64. Use --host for a remote VM host")
        if not os.access("/dev/kvm", os.R_OK | os.W_OK):
            raise ValueError("Enable KVM and grant this user access to /dev/kvm, then log in again")

    def domain():
        with contextlib.closing(connect()) as conn:
            conn.getDomainCapabilities(None, "x86_64", "q35", "kvm", 0)
            return conn.getURI()

    def storage():
        if not all(p.is_dir() and os.access(p, os.W_OK) for p in (IMAGES, VMS, CACHE)):
            raise ValueError("Run berth vm setup once")
        return {"root": str(ROOT), "free": shutil.disk_usage(ROOT).free}

    def queue():
        current = status()
        if current["backend"] == "systemd-system" and os.geteuid() != 0:
            raise ValueError("VM hosts need a per-user Berth queue with a writable job cgroup")
        return {"version": current["version"], "backend": current["backend"]}

    if gpu:
        from machines import gpu_devices

        check("gpu", lambda: gpu_devices(gpu))
    check("kvm", host)
    check("berth", queue)
    check("libvirt", domain)
    check("pillow", lambda: __import__("PIL.Image").__version__)
    check("qemu-img", lambda: qemu("--version").splitlines()[0])
    check("ovmf", lambda: list(map(str, firmware())))
    check("storage", storage)
    try:
        secure = bool(firmware(True))
    except RuntimeError:
        secure = False
    return {
        "secure_boot": secure,
        "ready": not any(isinstance(v, dict) and "error" in v for v in checks.values()),
        "checks": checks,
        "nat": bool(shutil.which("passt")),
        "tpm": all(shutil.which(c) for c in ("swtpm", "swtpm_setup")),
    }


def setup(install):
    if install:
        if shutil.which("apt-get"):
            cmd = [
                "apt-get",
                "install",
                "-y",
                "qemu-system-x86",
                "qemu-utils",
                "libvirt-daemon-system",
                "libvirt-clients",
                "python3-libvirt",
                "python3-pil",
                "ovmf",
                "passt",
                "swtpm",
                "swtpm-tools",
            ]
        elif shutil.which("dnf"):
            cmd = [
                "dnf",
                "install",
                "-y",
                "qemu-kvm",
                "qemu-img",
                "libvirt-daemon-kvm",
                "libvirt-client",
                "python3-libvirt",
                "python3-pillow",
                "edk2-ovmf",
                "passt",
                "swtpm",
                "swtpm-tools",
            ]
        else:
            raise RuntimeError(
                "Install QEMU, libvirt and its Python bindings, Pillow, OVMF and passt manually"
            )
        sp.run((["sudo", "--"] if os.getuid() else []) + cmd, stdout=sys.stderr, check=True)
    for path in (IMAGES, VMS, CACHE, ROOT / "recipes"):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return doctor()
