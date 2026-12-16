"""Entry point for the embedded VM and SSH client."""

import argparse
import json
import os
import subprocess
import sys

import common
import images
import machines


def execute(args):
    if args[0] != "vm":
        import remote

        return remote.handle(args)

    if args[1:2] == ["_worker"]:
        if len(args) != 4 or not os.getenv("BERTH_JOB_ID"):
            raise ValueError("VM workers must be scheduled by berth vm start")
        return machines.worker(argparse.Namespace(name=args[2], uuid=args[3]))

    parser = argparse.ArgumentParser(prog="berth vm", description="Local libvirt VMs. Results are JSON.")
    sub = parser.add_subparsers(dest="action", required=True)
    setup = sub.add_parser("setup", help="one-time per-host VM storage and dependency setup")
    setup.add_argument("--install", action="store_true", help="install packages via apt or dnf with sudo")
    doctor = sub.add_parser("doctor", help="check this host without making changes")
    doctor.add_argument("--gpu", metavar="PCI", help="also check a pre-reserved VFIO device")
    images.commands(sub.add_parser("image", help="build, import, inspect or replicate base images"))
    machines.commands(sub)
    gui = sub.add_parser("gui", help="take a screenshot or send input and observe the result")
    if args[1:2] == ["gui"]:
        import gui as console

        console.commands(gui)
    a = parser.parse_args(args[1:])
    if a.action in ("setup", "doctor"):
        report = common.setup(a.install) if a.action == "setup" else common.doctor(a.gpu)
        if not report["ready"]:
            print(json.dumps(report))
            raise SystemExit(1)
        return report
    if a.action == "image" and a.image_action in ("push", "pull"):
        import remote

        return remote.replicate(a.ref, a.host, a.image_action)
    if not common.VMS.is_dir():
        raise ValueError("Run berth vm setup once on this host")
    if a.action == "image":
        if a.image_action in ("import", "build", "capture", "receive", "verify", "export"):
            budget = "1G"
            if a.image_action == "receive":
                budget = str(a.length)
            elif a.image_action == "import" and not a.link:
                budget = str(max(common.M, a.path.expanduser().stat().st_size))
            elif a.image_action in ("build", "capture"):
                budget = os.getenv("BERTH_VM_BUILD_DISK", "8G")
            common.admitted(args[1:], disk=budget)
        return images.handle(a)
    if a.action == "gui":
        return console.run(a)
    if a.action in ("snapshot", "restore"):
        vm = machines.get(a.name)
        source = (
            machines.active(vm)
            if a.action == "snapshot"
            else machines.folder(vm) / "snapshots" / common.name(a.snapshot)
        )
        used = (source / "disk.qcow2").stat().st_blocks * 512
        common.admitted(args[1:], disk=str(max(used + 16 * common.M, vm["disk"])))
    return machines.handle(a)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        result = execute(sys.argv[2:])
        if result is not None:
            print(json.dumps(result))
    except ModuleNotFoundError as err:
        sys.exit(f"berth: missing {err.name}. Run berth vm setup --install on the VM host")
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.SubprocessError) as err:
        sys.exit(f"berth: {err}")
    except Exception as err:
        if type(err).__module__ != "libvirt":
            raise
        sys.exit(f"berth: libvirt: {err}")
