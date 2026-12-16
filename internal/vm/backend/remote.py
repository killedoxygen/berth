"""Client-side SSH routing. Only the chosen host can admit and run a job."""

import argparse
import base64
import json
import os
import re
import shlex
import subprocess as sp
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import machines
from common import BIN, CONFIG, HOME, G, load, lock, name, save, size

HOSTS = CONFIG / "hosts.json"


def hosts():
    return load(HOSTS) if HOSTS.exists() else {}


def command(host, args):
    if host == "local":
        return [BIN, *args]
    entry = hosts().get(name(host))
    if not entry:
        raise ValueError(f"Unknown host {host}. Run berth host add {host} first")
    options = [
        "ssh",
        "-T",
        "-oBatchMode=yes",
        "-oConnectTimeout=8",
        "-oServerAliveInterval=15",
        "-oServerAliveCountMax=3",
    ]
    if entry.get("config"):
        options += ["-F", entry["config"]]
    if entry.get("port"):
        options += ["-p", str(entry["port"])]
    # OpenSSH joins command arguments with spaces. Supply exactly one quoted
    # shell command, so even newlines and apostrophes survive as literal data.
    remote = 'export PATH="$HOME/.local/bin:$PATH"; exec ' + shlex.join([entry["bin"], *args])
    return [*options, "--", entry["target"], remote]


def request(host, args, timeout=None, stdin=sp.DEVNULL):
    proc = sp.run(command(host, args), stdin=stdin, capture_output=True, check=False, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(
            f"{host}: {proc.stderr.decode(errors='replace').strip() or proc.stdout[:1024].decode(errors='replace')}"
        )
    return json.loads(proc.stdout)


def candidate(host, a):
    out = {"host": host}
    try:
        info = request(host, ["status", "--json"], 15)
        pool = info["pool"]
        available = pool.get("resources", {}).get("gpu", 0) - pool.get("resources_in_use", {}).get("gpu", 0)
        if info["admission"] != "ready":
            raise ValueError(info["admission"])
        memory = pool["default_memory"] if a.memory is None else a.memory
        cpus = pool["default_cpus"] if a.cpus is None else a.cpus
        if pool["fits_now_memory"] < memory or pool["fits_now_cpus"] < cpus or available < a.gpus:
            raise ValueError("insufficient free memory, CPUs or GPUs")
        free = [d["free"] for d in info["health"].get("disks", [])]
        if free and min(free) < a.disk:
            raise ValueError("insufficient free disk")
        if a.image:
            doctor = ["vm", "doctor"]
            if getattr(a, "gpu", None):
                doctor += ["--gpu", a.gpu]
            checks = request(host, doctor, 15)
            if not checks["ready"] or checks["checks"]["storage"]["free"] < a.disk:
                raise ValueError("VM host is not ready")
            if getattr(a, "network", None) == "nat" and not checks["nat"]:
                raise ValueError("NAT requires passt")
            record = request(host, ["vm", "image", "show", a.image], 15)
            if record["firmware"] == "uefi-secure" and not (checks.get("secure_boot") and checks.get("tpm")):
                raise ValueError("Missing Secure Boot or virtual TPM support")
            if getattr(a, "image_sha256", None) and a.image_sha256 != record["sha256"]:
                raise ValueError("Different image digest")
            out.update(
                image=record["ref"], sha256=record["sha256"], os=record["os"], firmware=record["firmware"]
            )
        out.update(memory=pool["fits_now_memory"], cpus=pool["fits_now_cpus"], gpus=available)
    except (OSError, RuntimeError, ValueError, KeyError, sp.TimeoutExpired) as exc:
        out["reason"] = str(exc)
    return out


def choose(a):
    if (a.cpus is not None and not 0 < a.cpus < float("inf")) or a.gpus < 0:
        raise ValueError("CPUs must be positive and GPUs cannot be negative")
    choices = ["local", *sorted(hosts())]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda h: candidate(h, a), choices))
    ready = [r for r in results if "reason" not in r]
    if not ready:
        raise ValueError("No matching host. " + json.dumps(results))
    if a.image and len({(r["sha256"], r["os"], r["firmware"]) for r in ready}) > 1:
        raise ValueError(
            "Hosts disagree on image contents or settings. Pin a matching NAME@VERSION or choose a host"
        )
    best = max(ready, key=lambda r: (r["memory"], r["cpus"]))
    return {
        "selected": best["host"],
        "candidates": results,
        "image": best.get("image"),
        "sha256": best.get("sha256"),
    }


def replicate(ref, host, action):
    if host in ("local", "auto"):
        raise ValueError("Select one registered destination")
    source, target = ("local", host) if action == "push" else (host, "local")
    info = request(source, ["vm", "image", "show", ref])
    ref = info["ref"]
    versions = request(target, ["vm", "image", "list"])["images"]
    for entry in versions:
        if entry["ref"] == ref:
            if any(info[k] != entry[k] for k in ("sha256", "os", "firmware")):
                raise ValueError(f"Destination already has a different {ref}")
            result = request(target, ["vm", "image", "verify", ref])
            return dict(result, cached=True, host=target)
    read = command(source, ["vm", "image", "export", ref])
    write = command(
        target, ["vm", "image", "receive", ref, "--sha256", info["sha256"], "--length", str(info["bytes"])]
    )
    with sp.Popen(read, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sys.stderr) as sending:
        try:
            received = sp.run(write, stdin=sending.stdout, stdout=sp.PIPE, check=True)
        finally:
            sending.stdout.close()
            if sys.exc_info()[0] and sending.poll() is None:
                sending.terminate()
        if sending.wait() != 0:
            raise RuntimeError("Image export failed. Verify the destination before retrying")
    result = json.loads(received.stdout)
    if result["sha256"] != info["sha256"]:
        raise RuntimeError("Unexpected destination checksum")
    return dict(result, host=target)


def gui(host, argv):
    if "--inline" in argv or "-h" in argv or "--help" in argv:
        raise SystemExit(sp.call(command(host, argv)))
    # --out always refers to the client's filesystem. Reserve the destination
    # before input so a path error cannot accidentally trigger a second click.
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--out", type=Path)
    opts, argv = parser.parse_known_args(argv)
    directory = Path(os.getenv("XDG_RUNTIME_DIR") or HOME / ".cache") / "berth-gui"
    if not opts.out:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = None
    try:
        with (
            opts.out.absolute().open("xb")
            if opts.out
            else tempfile.NamedTemporaryFile(prefix=host + "-", suffix=".png", dir=directory, delete=False)
        ) as file:
            path = Path(file.name)
            result = request(host, [*argv, "--inline"], stdin=None if "--stdin" in argv else sp.DEVNULL)
            data = base64.b64decode(result.pop("png_base64"), validate=True)
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Expected PNG from remote host")
            file.write(data)
        if not opts.out:
            latest = directory / (host + "-" + name(result["uuid"]) + ".png")
            path.replace(latest)
            path = latest
        return dict(result, host=host, png=str(path))
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise


def route(args):
    if args[0] == "--host":
        if len(args) < 3:
            raise ValueError("Usage: berth --host NAME COMMAND ...")
        host, args = args[1], args[2:]
    else:
        host, args = args[0].partition("=")[2], args[1:]
    if not args:
        raise ValueError("Specify a command")
    if host == "auto":
        parser = argparse.ArgumentParser(prog="berth --host auto", allow_abbrev=False)
        if args[:2] == ["vm", "create"]:
            machines.creation(parser)
            a = parser.parse_args(args[2:])
            a.memory, a.gpus = a.ram + G, int(bool(a.gpu))
            selected = choose(a)
            host = selected["selected"]
            # Bind to the exact version observed during selection.
            args = [
                "vm",
                "create",
                a.name,
                "--image",
                selected["image"],
                "--image-sha256",
                selected["sha256"],
                "--cpus",
                str(a.cpus),
                "--ram",
                f"{a.ram >> 20}M",
                "--disk",
                f"{a.disk >> 20}M",
                "--network",
                a.network,
            ]
            if a.gpu:
                args.extend(["--gpu", a.gpu])
            if a.define_only:
                args.append("--define-only")
        elif args[0] in ("run", "submit"):
            if "--" not in args:
                raise ValueError("Separate job options and command with -- for automatic placement")
            resources(parser)
            a, _ = parser.parse_known_args(args[1 : args.index("--")])
            host = choose(a)["selected"]
        else:
            raise ValueError(
                "Automatic placement supports vm create, run and submit. Use a named host for follow-up"
            )
        print(f"berth: selected {host}", file=sys.stderr, flush=True)
    name(host)
    if host != "local" and args[:2] == ["vm", "gui"]:
        return gui(host, args)
    if args[:2] == ["vm", "create"] and not any(x in args for x in ("-h", "--help")):
        return dict(request(host, args), host=host)
    raise SystemExit(sp.call(command(host, args)))


def resources(p):
    p.add_argument("-m", "--memory", type=size, help="defaults to each host's configured job memory")
    p.add_argument("-c", "--cpus", type=float, help="defaults to each host's configured job CPUs")
    p.add_argument("--disk", type=size, default=2 * G)
    p.add_argument("--gpus", type=int, default=0)
    p.add_argument("--image", help="require this VM image")


def handle(args):
    if args[0] != "host":
        return route(args)
    p = argparse.ArgumentParser(
        prog="berth host", description="Register SSH aliases. Use berth --host NAME COMMAND."
    )
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    add = sub.add_parser("add")
    add.add_argument("name", type=name)
    add.add_argument("target", nargs="?", help="SSH alias or user@hostname, defaults to name")
    add.add_argument("--bin", default="berth", help="remote executable")
    add.add_argument("--config", type=Path, help="SSH config file on this client")
    add.add_argument("--port", type=int)
    sub.add_parser("remove").add_argument("name", type=name)
    sub.add_parser("check").add_argument("name", type=name)
    resources(sub.add_parser("choose", help="preview placement based on current capacity"))
    a = p.parse_args(args[1:])
    if a.action == "list":
        return {"hosts": hosts()}
    if a.action == "check":
        info = request(a.name, ["status", "--json"], 15)
        return {k: info[k] for k in ("version", "admission", "pool")}
    if a.action == "choose":
        return choose(a)
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock(CONFIG / "hosts.lock"):
        table = hosts()
        if a.action == "add":
            target = a.target or a.name
            if (
                a.name in ("auto", "local")
                or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@:-]*", target)
                or a.port is not None
                and not 1 <= a.port <= 65535
            ):
                raise ValueError("Invalid host alias, SSH target or port")
            entry = {
                "target": target,
                "bin": a.bin,
                "port": a.port,
                "config": str(a.config.expanduser().resolve(strict=True)) if a.config else None,
            }
            if a.name in table and table[a.name] != entry:
                raise ValueError("Host alias already in use. Remove it before changing the destination")
            table[a.name] = entry
        else:
            if a.name not in table:
                raise ValueError("Unknown host")
            del table[a.name]
        save(HOSTS, table)
    return {"hosts": table}
