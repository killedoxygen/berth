"""Berth owns durable disks. A scheduled worker owns each transient libvirt domain."""

import json
import os
import re
import shutil
import signal
import sys
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

import images
from common import (
    BIN,
    VMS,
    G,
    M,
    catalog,
    connect,
    copy,
    firmware,
    load,
    lock,
    name,
    qemu,
    remove_tree,
    run,
    save,
    size,
    stage,
    status,
)


def get(machine):
    path = VMS / name(machine) / "vm.json"
    if not path.is_file():
        raise ValueError(f"No Berth VM named {machine}")
    record = load(path)
    if record["name"] != machine or str(uuid.UUID(record["uuid"])) != record["uuid"]:
        raise ValueError("VM record identity mismatch")
    return record


def folder(vm):
    return VMS / name(vm["name"])


def active(vm):
    return folder(vm) / name(vm["generation"])


@contextmanager
def machine_lock(machine, *, wait=True):
    # A shared catalog lock pins the directory and its backing image. Hold
    # only this VM's exclusive lock through disk copies, startup or input.
    with catalog(shared=True):
        directory = VMS / name(machine)
        if not directory.is_dir():
            raise ValueError(f"No Berth VM named {machine}")
        with lock(directory / "vm.lock", wait=wait):
            yield


def observe_domain(conn, vm):
    import libvirt

    # A transient guest can disappear between any two libvirt reads, even
    # after lookup succeeded. Only absence is benign. Identity mismatches,
    # transport errors and permission failures must still block control.
    try:
        dom = conn.lookupByUUIDString(vm["uuid"])
        devices = ET.fromstring(dom.XMLDesc(0)).find("devices")
        if (
            dom.name() != vm["domain"]
            or dom.isPersistent()
            or not any(
                src.get("file") == str(active(vm) / "disk.qcow2")
                for src in devices.findall("disk[@device='disk']/source")
            )
        ):
            raise RuntimeError("Unexpected domain or overlay. Refusing to control it")
        state = {
            libvirt.VIR_DOMAIN_RUNNING: "running",
            libvirt.VIR_DOMAIN_PAUSED: "paused",
            libvirt.VIR_DOMAIN_SHUTDOWN: "stopping",
        }.get(dom.state()[0], "active")
        return dom, state
    except libvirt.libvirtError as exc:
        if exc.get_error_code() != libvirt.VIR_ERR_NO_DOMAIN:
            raise
        return None, "stopped"


def domain(conn, vm):
    return observe_domain(conn, vm)[0]


def summary(conn, vm, jobs):
    dom, state = observe_domain(conn, vm)
    job = jobs.get(vm.get("job"), {})
    if dom is None and job.get("state") in ("queued", "running", "starting", "stopping"):
        if job["state"] == "stopping" or vm.get("last_boot") == vm["job"]:
            state = "stopping"
        else:
            state = "queued" if job["state"] == "queued" else "starting"
    return dict(
        vm,
        state=state,
        job_state=job.get("state"),
        reasons=job.get("reasons", []),
        note=job.get("note"),
        snapshots=sorted(p.name for p in (folder(vm) / "snapshots").iterdir() if not p.name.startswith(".")),
    )


def job_map():
    return {j["id"]: j for j in status()["jobs"] or []}


def stopped(conn, vm):
    if summary(conn, vm, job_map())["state"] != "stopped":
        raise RuntimeError("Stop the VM and wait for its job to finish first")


def gpu_devices(address):
    if not address:
        return []
    if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.0", address):
        raise ValueError("Specify a reserved GPU as 0000:01:00.0")
    pci = Path("/sys/bus/pci/devices")
    if not (pci / address / "class").read_text().startswith("0x03"):
        raise ValueError("Selected PCI function is not a GPU")
    devices = sorted(pci.glob(address[:-1] + "?"))
    for d in devices:
        if (d / "driver").resolve().name != "vfio-pci":
            raise ValueError(f"{d.name} must already be reserved for VFIO")
        group = d / "iommu_group/devices"
        if not group.is_dir() or any(pci / p.name not in devices for p in group.iterdir()):
            raise ValueError(f"{d.name} does not have an isolated IOMMU group")
    return [d.name for d in devices]


def xml(vm):
    root = ET.Element("domain", type="kvm")
    sub = ET.SubElement
    sub(root, "name").text = vm["domain"]
    sub(root, "uuid").text = vm["uuid"]
    sub(root, "memory", unit="KiB").text = str(vm["ram"] // 1024)
    sub(root, "vcpu").text = str(vm["cpus"])
    boot = sub(root, "os")
    sub(boot, "type", arch="x86_64", machine="q35").text = "hvm"
    secure = vm["firmware"] == "uefi-secure"
    if vm["firmware"] != "bios":
        loader = sub(boot, "loader", readonly="yes", type="pflash")
        if secure:
            loader.set("secure", "yes")
        loader.text = str(firmware(secure)[0])
        sub(boot, "nvram").text = str(active(vm) / "vars.fd")
    sub(boot, "boot", dev="hd")
    if vm.get("media"):
        sub(boot, "boot", dev="cdrom")
    features = sub(root, "features")
    if secure:
        sub(features, "smm", state="on")
    sub(features, "acpi")
    sub(features, "apic")
    cpu = sub(root, "cpu", mode="host-passthrough")
    sub(cpu, "topology", sockets="1", cores=str(vm["cpus"]), threads="1")
    sub(root, "clock", offset="localtime" if vm["os"] == "windows" else "utc")
    sub(root, "on_poweroff").text = "destroy"
    sub(root, "on_reboot").text = "restart"
    devices = sub(root, "devices")
    disk = sub(devices, "disk", device="disk", type="file")
    sub(disk, "driver", name="qemu", type="qcow2", discard="unmap")
    sub(disk, "source", file=str(active(vm) / "disk.qcow2"))
    sub(disk, "target", dev="vda", bus="virtio")
    for index, medium in enumerate(vm.get("media", [])):
        if not Path(medium).is_file():
            raise ValueError(f"Missing install medium {medium}. Restore it or eject before boot")
        cd = sub(devices, "disk", device="cdrom", type="file")
        sub(cd, "driver", name="qemu", type="raw")
        sub(cd, "source", file=medium)
        sub(cd, "target", dev="sd" + chr(97 + index), bus="sata")
        sub(cd, "readonly")
    if secure:
        backend = sub(
            sub(devices, "tpm", model="tpm-crb"),
            "backend",
            type="emulator",
            version="2.0",
            persistent_state="yes",
        )
        sub(backend, "source", type="dir", path=str(active(vm) / "tpm"))
    if vm["network"] != "offline":
        if vm["network"] == "nat":
            interface = sub(devices, "interface", type="user")
            sub(interface, "backend", type="passt")
        else:
            kind, target = vm["network"].split(":", 1)
            interface = sub(devices, "interface", type=kind)
            sub(interface, "source", **{kind: target})
        sub(interface, "model", type="virtio")
        sub(interface, "mac", address=vm["mac"])
    sub(devices, "controller", type="usb", model="qemu-xhci")
    sub(devices, "input", type="tablet", bus="usb")
    sub(sub(devices, "graphics", type="vnc"), "listen", type="socket")
    sub(sub(devices, "video"), "model", type="vga")
    for addr in gpu_devices(vm["gpu"]):
        dev = sub(devices, "hostdev", mode="subsystem", type="pci", managed="no")
        values = ["0x" + part for part in re.split("[:.]", addr)]
        sub(sub(dev, "source"), "address", **dict(zip(("domain", "bus", "slot", "function"), values)))
    return ET.tostring(root, encoding="unicode")


def validate(a):
    if not 1 <= a.cpus <= 256 or not 128 * M <= a.ram <= 1024 * G:
        raise ValueError("Use 1–256 CPUs and 128M–1024G RAM")
    if not re.fullmatch(r"offline|nat|(?:bridge|network):[a-zA-Z0-9_.-]{1,63}", a.network):
        raise ValueError("Use offline, nat, bridge:NAME or network:NAME")
    if a.network == "nat" and not shutil.which("passt"):
        raise ValueError("Install passt for NAT")
    gpu_devices(a.gpu)


def create(a):
    validate(a)
    media = []
    if a.action == "install":
        if a.size < (64 * G if a.os == "windows" else G):
            raise ValueError("Install disks require at least 64G for Windows or 1G for Linux")
        image = {"ref": None, "os": a.os, "firmware": "uefi-secure" if a.os == "windows" else "uefi"}
        for path in (a.iso, a.drivers, a.answer):
            if path:
                medium = path.expanduser().resolve(strict=True)
                if not medium.is_file() or not os.access(medium, os.R_OK):
                    raise ValueError("Use readable ISO files on the VM host")
                media.append(str(medium))
    else:
        image = images.resolve(a.image)
        if getattr(a, "image_sha256", None) and image["sha256"] != a.image_sha256:
            raise ValueError("Image changed during placement. Inspect image versions and retry")
    if image["firmware"] == "uefi-secure" and not all(shutil.which(c) for c in ("swtpm", "swtpm_setup")):
        raise ValueError("Secure UEFI guests require swtpm and swtpm-tools. Use vm setup --install")
    if image["os"] == "windows" and (a.cpus < 2 or a.ram < 4 * G):
        raise ValueError("Windows guests require at least 2 CPUs and 4G RAM")
    ident = uuid.uuid4()
    record = {
        "name": a.name,
        "media": media,
        "uuid": str(ident),
        "domain": "berth-" + ident.hex,
        "image": image["ref"],
        "os": image["os"],
        "firmware": image["firmware"],
        "mac": "52:54:00:" + ident.bytes[-3:].hex(":"),
        "generation": "disk-0",
        "ram": a.ram,
        "cpus": a.cpus,
        "disk": a.disk,
        "gpu": a.gpu,
        "network": a.network,
    }
    dest = folder(record)
    if dest.exists():
        raise ValueError("VM already exists. Use start or choose another name")
    with stage(VMS) as temp:
        (temp / "snapshots").mkdir()
        drive = temp / record["generation"]
        drive.mkdir()
        if media:
            qemu("create", "-q", "-f", "qcow2", drive / "disk.qcow2", str(a.size))
        else:
            qemu(
                "create",
                "-q",
                "-f",
                "qcow2",
                "-F",
                "qcow2",
                "-b",
                images.disk(image["ref"]),
                drive / "disk.qcow2",
            )
        if record["firmware"] != "bios":
            secure = record["firmware"] == "uefi-secure"
            if secure:
                (drive / "tpm").mkdir()
            copy(firmware(secure)[1], drive / "vars.fd")
            (drive / "vars.fd").chmod(0o600)
        save(temp / "vm.json", record)
        temp.rename(dest)
    return record


def queue(conn, vm):
    current = summary(conn, vm, job_map())
    if current["state"] != "stopped":
        return current
    xml(vm)  # fail invalid host selections before queueing
    cmd = [
        BIN,
        "submit",
        "--json",
        "--clean-env",
        "--cwd",
        str(folder(vm)),
        "--name",
        "vm:" + vm["name"],
        "--group",
        "vm:" + vm["uuid"],
        "--key",
        "vm:" + vm["uuid"],
        "--label",
        "vm=" + vm["uuid"],
        "-c",
        str(vm["cpus"]),
        "-m",
        str(vm["ram"] + G),
        "--disk",
        str(vm["disk"]),
    ]
    if vm["gpu"]:
        cmd.extend(["--gpus", "1"])
    for key in ("XDG_RUNTIME_DIR", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "BERTH_SOCKET"):
        if key in os.environ:
            cmd.extend(["--env", key + "=" + os.environ[key]])
    job = json.loads(run(*cmd, "--", BIN, "vm", "_worker", vm["name"], vm["uuid"]))
    vm["job"] = job["id"]
    save(folder(vm) / "vm.json", vm)
    return dict(vm, state=job["state"] if job["state"] == "queued" else "starting")


def account_qemu(vm):
    """Attach paused QEMU to the actual transient job unit before vCPUs run."""
    runtime = Path(os.getenv("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    pidfile = runtime / "libvirt/qemu/run" / (vm["domain"] + ".pid")
    if not pidfile.exists():
        pidfile = Path.home() / ".cache/libvirt/qemu/run" / pidfile.name
    pid = int(pidfile.read_text())
    proc = Path("/proc") / str(pid)
    args = (proc / "cmdline").read_bytes().split(bytes(1))
    if (
        proc.stat().st_uid != os.getuid()
        or b"-uuid" not in args
        or args[args.index(b"-uuid") + 1] != vm["uuid"].encode()
        or "qemu" not in (proc / "exe").resolve().name
    ):
        raise RuntimeError("Unexpected QEMU process identity")
    unit = "berth-" + vm["job"] + ".service"
    group = Path("/proc/self/cgroup").read_text().strip()
    if group.startswith("0::/") and group.endswith("/" + unit):
        dest = Path("/sys/fs/cgroup") / group[4:] / "cgroup.procs"
        dest.write_text(str(pid))
        if (proc / "cgroup").read_text().strip() != group:
            raise RuntimeError("QEMU did not join the job cgroup")
        return None
    if status()["backend"] != "process":
        raise RuntimeError("Cannot identify a writable Berth job cgroup for QEMU")
    # Match the process backend's RSS polling on hosts without cgroup v2.
    return proc


def worker(a):
    import libvirt

    with closing(connect()) as conn:
        with machine_lock(a.name):
            vm = get(a.name)
            if vm["uuid"] != a.uuid or not vm.get("job") or vm["job"] != os.getenv("BERTH_JOB_ID"):
                raise RuntimeError("This job no longer owns the VM")
            if domain(conn, vm) is not None:
                raise RuntimeError("Guest is already running")
            disk = active(vm) / "disk.qcow2"
            info = json.loads(qemu("info", "-f", "qcow2", "--output=json", disk))
            expected = str(images.disk(vm["image"])) if vm["image"] else None
            if info.get("backing-filename") != expected:
                raise RuntimeError("The backing file does not match the recorded image")
            dom = conn.createXML(
                xml(vm), libvirt.VIR_DOMAIN_START_AUTODESTROY | libvirt.VIR_DOMAIN_START_PAUSED
            )
            monitor = account_qemu(vm)
            vm["last_boot"] = vm["job"]
            save(folder(vm) / "vm.json", vm)
            dom.resume()
        print(f"Running {vm['name']} as {vm['domain']}", file=sys.stderr, flush=True)
        # Keep the owning connection alive through guest reboots. If the
        # supervisor dies, libvirt tears down the guest on disconnect.
        stop = False

        def cancelled(*_):
            nonlocal stop
            stop = True

        signal.signal(signal.SIGTERM, cancelled)
        while True:
            try:
                if not dom.isActive():
                    break
                if monitor and monitor.exists():
                    rss = int((monitor / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
                    if rss > vm["ram"] + G:
                        raise RuntimeError("QEMU exceeded its memory reservation")
                if stop:
                    dom.destroy()
                    break
            except libvirt.libvirtError as exc:
                if exc.get_error_code() != libvirt.VIR_ERR_NO_DOMAIN:
                    raise
                break
            time.sleep(0.5)


def clone_drive(vm, source, dest):
    for filename in ["disk.qcow2"] + (["vars.fd"] if vm["firmware"] != "bios" else []):
        copy(source / filename, dest / filename)
    if vm["firmware"] == "uefi-secure":
        shutil.copytree(source / "tpm", dest / "tpm")
    qemu("check", "-q", "-f", "qcow2", dest / "disk.qcow2")


def snapshot(vm, a):
    snaps = folder(vm) / "snapshots"
    path = snaps / name(a.snapshot)
    if a.action == "snapshot":
        if path.exists():
            raise ValueError("Snapshot already exists")
        with stage(snaps) as temp:
            clone_drive(vm, active(vm), temp)
            temp.rename(path)
    elif a.action == "restore":
        if not a.yes:
            raise ValueError("Restore replaces the current disk and firmware state. Confirm with --yes")
        old = active(vm)
        vm["generation"] = "disk-" + uuid.uuid4().hex
        with stage(folder(vm)) as temp:
            clone_drive(vm, path, temp)
            temp.rename(active(vm))
        save(folder(vm) / "vm.json", vm)
        remove_tree(old)
    else:
        if not a.yes:
            raise ValueError("Confirm snapshot deletion with --yes")
        remove_tree(path)
    return {"name": vm["name"], a.action: a.snapshot}


def capture_image(a):
    with stage(images.IMAGES) as temp:
        with machine_lock(a.machine), closing(connect()) as conn:
            vm = get(a.machine)
            stopped(conn, vm)
            if vm.get("media"):
                raise ValueError("Complete the installation and eject the media before capture")
            qemu("convert", "-f", "qcow2", "-O", "qcow2", active(vm) / "disk.qcow2", temp / "disk.qcow2")
        return images.publish(
            temp, a.ref, vm["os"], vm["firmware"], {"machine": vm["uuid"], "parent": vm["image"]}
        )


def handle(a):
    if a.action in ("list", "status"):
        guard = catalog(shared=True)
    elif a.action in ("create", "install", "destroy"):
        guard = catalog()
    else:
        guard = machine_lock(a.name)
    with closing(connect()) as conn, guard:
        if a.action in ("list", "status"):
            jobs = job_map()
            if a.name:
                return summary(conn, get(a.name), jobs)
            return {
                "machines": [
                    summary(conn, get(p.parent.name), jobs)
                    for p in sorted(VMS.glob("*/vm.json"))
                    if not p.parent.name.startswith(".")
                ]
            }
        if a.action in ("create", "install"):
            vm = create(a)
            if a.define_only:
                return dict(vm, state="stopped")
        else:
            vm = get(a.name)
        if a.action in ("create", "install", "start"):
            return queue(conn, vm)
        if a.action in ("stop", "reboot", "pause", "resume"):
            dom = domain(conn, vm)
            if a.action == "stop" and dom is None:
                if summary(conn, vm, job_map())["state"] != "stopped":
                    run(BIN, "cancel", vm["job"])
                return dict(vm, state="stopped")
            if dom is None:
                raise ValueError("The guest is not running")
            if a.action == "stop":
                if a.force:
                    dom.destroy()
                else:
                    dom.shutdown()
            elif a.action == "reboot":
                dom.reboot(0)
            elif a.action == "pause":
                dom.suspend()
            else:
                dom.resume()
            return {"name": a.name, "requested": a.action}
        stopped(conn, vm)
        if a.action == "eject":
            vm["media"] = []
            save(folder(vm) / "vm.json", vm)
            return dict(vm, state="stopped")
        if a.action == "destroy":
            if not a.yes:
                raise ValueError("Confirm permanent VM deletion with --yes")
            if any((folder(vm) / "snapshots").iterdir()) and not a.snapshots:
                raise ValueError("VM has snapshots. Also specify --snapshots to delete them")
            remove_tree(folder(vm))
            return {"destroyed": a.name}
        return snapshot(vm, a)


def creation(p, installer=False):
    p.add_argument("name", type=name)
    if installer:
        p.add_argument("--iso", required=True, type=Path, help="installer ISO on this host")
        p.add_argument("--drivers", type=Path, help="optional driver ISO, e.g. VirtIO-Win")
        p.add_argument("--answer", type=Path, help="optional unattended setup ISO")
        p.add_argument("--size", type=size, default=96 * G, help="virtual disk size (default 96G)")
        p.add_argument("--os", required=True, choices=["linux", "windows"])
    else:
        p.add_argument("--image", required=True)
        p.add_argument("--image-sha256", help="require this exact image digest")
    p.add_argument("--cpus", type=int, default=4)
    p.add_argument("--ram", type=size, default=6 * G)
    p.add_argument("--disk", type=size, default=4 * G, help="expected disk growth, default 4G")
    p.add_argument("--network", default="offline", help="offline, nat, network:NAME or bridge:NAME")
    p.add_argument("--gpu", metavar="PCI", help="pre-reserved VFIO GPU, e.g. 0000:01:00.0")
    p.add_argument("--define-only", action="store_true")


def commands(sub):
    creation(sub.add_parser("create", help="clone a pinned image and schedule a boot"))
    creation(sub.add_parser("install", help="boot an installer ISO with a new blank disk"), installer=True)
    sub.add_parser("list", aliases=["status"], help="inspect VMs, jobs and snapshots").add_argument(
        "name", nargs="?", type=name
    )
    descriptions = {
        "start": "queue an existing guest, reusing a pending or active boot",
        "stop": "request shutdown or cancel a queued boot",
        "eject": "detach installer media from a stopped VM",
        "pause": "suspend guest CPUs and retain the reservation",
        "resume": "resume paused guest CPUs",
        "reboot": "request a guest restart",
        "destroy": "delete a stopped guest and its writable disk",
        "snapshot": "copy stopped guest disk, firmware and TPM state",
        "restore": "replace a stopped guest's state from a named snapshot",
        "drop-snapshot": "delete a named snapshot",
    }
    for action, description in descriptions.items():
        p = sub.add_parser(action, help=description)
        p.add_argument("name", type=name)
        if action in ("snapshot", "restore", "drop-snapshot"):
            p.add_argument("snapshot", type=name)
        if action in ("restore", "drop-snapshot", "destroy"):
            p.add_argument("--yes", action="store_true")
        if action == "destroy":
            p.add_argument("--snapshots", action="store_true")
        if action == "stop":
            p.add_argument("--force", action="store_true", help="immediate power off, can lose unsaved work")
