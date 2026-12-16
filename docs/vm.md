# Virtual machines and SSH hosts

Berth manages a private library of Windows and Linux disks. The guest runs on one Linux x86_64 KVM host. A client on Linux or macOS can control it over SSH. Every host keeps its own queue and admission policy. No Berth network listener is required.

## One-time setup on each machine

Install the current Berth binary, then run `berth setup` once as the user who will run the queue. An installer that runs setup for you has already done this step. Use `berth doctor` to check the queue. Use `berth setup --linger` on a systemd user host if jobs should continue after logout. Keep the executable at a stable path since queued jobs invoke it later.

Setup installs five embedded skills under `~/.agents/skills`. Discover them with `berth skills list` or `berth skills list --json`. Use `berth skills show create-vm` to print the bundled guidance. Re-running `berth skills install` upgrades managed copies. Add one or more names to install selectively. Both install and remove accept `--dry-run` before names. Modified skills, pre-existing directories and symlinked skill directories are preserved. A hidden checksum marks each managed copy. Use `berth setup --no-skills` to skip this step. System-wide setup seeds `/etc/skel/.agents/skills` for new accounts. Existing accounts can run `berth skills install` themselves. The system install script also does this for the invoking account.

### VM host only

Use a normal user with read/write access to `/dev/kvm`, a per-user Berth queue, and libvirt's local QEMU session. Enable hardware virtualization if needed. Grant the user KVM access using the distribution's normal group or login policy and sign in again if that changes. System-wide queues that cannot delegate their job cgroups to the user are unsuitable for VM execution.

```sh
berth vm doctor
berth vm setup --install
berth vm doctor
```

Skip setup if already ready. Use plain `berth vm setup` if packages are present. The optional `--install` flag invokes sudo with apt or dnf. It installs QEMU/KVM, qemu-img, libvirt and its Python bindings, Pillow, OVMF, passt and virtual TPM tools. Install the equivalents manually on other distributions. The host needs Python 3.10+ at /usr/bin/python3. The VM library lives in `$XDG_DATA_HOME/berth/vm` (default `~/.local/share/berth/vm`). A writable private directory holds the image store, recipes, cache, machine metadata, firmware and disks. Keep the location stable. Include that filesystem in Berth's watched paths. Back up the entire library together while stopped.

Doctor reports basic readiness separately from the optional NAT, Secure Boot and TPM capabilities. The standard queue and skills work without VM dependencies. A remote-only client needs Python 3.10+ and OpenSSH.

### One-time base image preparation

Choose one method for each desired version. Berth supplies no proprietary OS media, licenses or guest credentials. Keep passwords outside the library and out of shared recipes. Use trusted standalone bootable disks with VirtIO block support. Every clone inherits the original disk contents, including accounts, keys, machine identity and application state. Prepare a generalized template, keep it offline while customizing it, and verify it boots on new firmware before sharing.

**Import an installed disk.** The default is qcow2 with UEFI. Specify `--format raw` or `--firmware bios` where applicable. Use `--firmware uefi-secure` for Secure Boot with a new virtual TPM 2.0. Use `--sha256 HEX` to require an expected source digest. Imported qcow2 disks must be self-contained. Flatten any backing chain first or capture a stopped Berth guest.

```sh
berth vm image import windows-11@1 /path/to/installed.qcow2 --os windows
berth vm image import linux@1 /path/to/installed.raw --os linux --format raw
berth vm image verify windows-11@1
```

The optional `--link` creates a hard link to an immutable local qcow2 on the same filesystem. Berth requires all write bits to be clear. Never make that inode writable through another path. A normal import creates an independent disk. Verification checks the saved SHA-256 and qcow2 consistency.

**Build from a pinned recipe.** For example, prepare an installed Linux cloud image with a larger virtual disk. Customize cloud images for local console access first if necessary. This example computes the digest of a local file you already trust.

```sh
disk=/absolute/path/to/linux.qcow2
sha=$(sha256sum "$disk" | cut -d' ' -f1)
cat > linux.json <<JSON
{"source":"$disk","sha256":"$sha","os":"linux","format":"qcow2","firmware":"uefi","size":"64G"}
JSON
berth vm image build linux@2 --recipe linux.json
```

A source can also be a public HTTPS URL with a pinned digest. Verified downloads are cached by digest. Recipes never execute arbitrary setup commands. `format` defaults to qcow2 and `firmware` to uefi. An optional size expands the virtual disk. Grow the guest filesystem separately. Store a recipe at `recipes/windows-11.json` in the library for `berth vm image build windows-11`. Without a recipe, build verifies and reuses an existing image. A missing version defaults to a content hash on publication. Referring to a family later selects the most recently published version on that host. Explicit versions are immutable. Reusing the same version with different content fails.

**Install from media.** Start a fresh installer with a blank disk and read-only ISO attachments. Installations can write many GiB, so budget for growth. The default virtual size is 96G. Windows installs use enrolled UEFI keys, a virtual TPM and a VirtIO disk. Supply a compatible VirtIO driver disc and load its storage driver in Windows Setup if needed. An optional `--answer FILE.iso` attaches a separate unattended configuration disc. Installer media must remain readable on this host until ejected.

```sh
berth vm install builder --os windows --iso /media/windows.iso --drivers /media/virtio-win.iso --disk 32G
berth vm status builder
berth vm gui builder shot
```

For Linux use `--os linux --iso /media/linux.iso`. Complete installation through the console, including any prompts to boot from optical media. A blank system boots the installer, then prefers the installed hard disk on reboot. Shut the guest down cleanly and wait for stopped state before ejecting installer media and capturing the disk.

```sh
berth vm eject builder
BERTH_VM_BUILD_DISK=32G berth vm image capture windows-11@1 --from builder
```

Capture flattens the installed disk into an independent base. It intentionally excludes TPM identity, firmware variables and installer media. Prepare the guest for a fresh TPM and firmware. Retain recovery material for encrypted volumes. Test a new clone before retiring the builder. Build and capture jobs reserve 8G of expected disk growth by default. Set `BERTH_VM_BUILD_DISK` on the executing host to cover the actual expected growth, including downloads.

## Everyday VM operations

```sh
berth vm image list
berth vm create desktop --image windows-11@1
berth vm status desktop
berth vm list
```

Successful VM commands print JSON. Creation pins the selected image and creates a private copy-on-write disk. Defaults are four vCPUs, 6G guest RAM, 4G anticipated disk growth and offline networking. Use `--cpus`, `--ram`, `--disk`, `--network`, or `--define-only` to override. Windows requires at least two vCPUs and 4G RAM. `--image-sha256` checks the selected version's recorded digest. Use image verify to check disk bytes.

NAT uses passt with a VirtIO NIC. `network:NAME` and `bridge:NAME` require an existing network accessible from the libvirt session. Only use `--gpu 0000:01:00.0` with an isolated, pre-reserved VFIO GPU whose functions are accessible to the session. Use `berth vm doctor --gpu 0000:01:00.0` to check the driver and IOMMU group first. Berth reserves a GPU slot and passes all functions on that card. It leaves the host display driver and desktop alone. The console shows the virtual display only.

Create and start return a job ID while the guest is queued or starting. Check status and inspect `berth logs JOB_ID` on failure. Repeating start reuses the active boot. If a submission fails after the disk is created, fix the failure and use start. The guest's durable job survives an SSH or MCP disconnect. Running and paused guests retain their full reservation, including 1G overhead. The worker starts a transient libvirt domain paused, checks the QEMU process identity and joins it to the job's cgroup before allowing guest execution. On the process backend the worker polls QEMU resident memory. Disk budgets are admission estimates. Cancellation, emergency stop or losing the owning libvirt connection can power off a guest immediately. State on disk persists.

```sh
berth vm pause desktop
berth vm resume desktop
berth vm reboot desktop
berth vm stop desktop
berth vm status desktop
```

Stop requests a clean shutdown or cancels an outstanding boot. Wait for stopped state. `stop --force` is an immediate power cut. Use `berth vm start desktop` for subsequent boots. Only managed domains with the recorded UUID and disk are eligible for control. Existing external libvirt domains remain independent.

### Snapshots and removal

Snapshot and restore require a stopped machine. Snapshot copies the writable layer, firmware variables and any TPM state. Restore replaces the current generation. Save any changes you want to keep first. Snapshots do not contain RAM or copies of the read-only parent. All versions required by a clone and its snapshots remain protected.

```sh
berth vm snapshot desktop clean
berth vm restore desktop clean --yes
berth vm drop-snapshot desktop clean --yes
berth vm destroy desktop --yes
berth vm image show windows-11@1
berth vm image prune
```

Destroy requires an additional `--snapshots` if snapshots exist. Image prune previews cached downloads and reports older unreferenced versions. `--apply` deletes cached downloads only. `berth vm image remove NAME@VERSION --yes` removes a specific unused version. Keep all backing paths intact. Berth uninstall leaves VM data in place.

## Desktop control and MCP

Inspect the `png` file from each command before sending more input. Use zero-based native pixels from the top left. The latest private PNG is replaced per VM. Use `--out FILE` for a new file, `--inline` for base64 JSON or `--delay MS` to change the capture delay. Each action holds an input lock. Coordinate with human viewers and other agents between commands.

```sh
berth vm gui desktop shot
berth vm gui desktop key win+r
berth vm gui desktop type notepad
berth vm gui desktop key enter --delay 1500
berth vm gui desktop move 300 180
berth vm gui desktop click 300 180 --double
berth vm gui desktop click 300 180 --button right
berth vm gui desktop drag 210 80 350 110
berth vm gui desktop scroll 450 250 down 3
```

Append `--if-frame TOKEN` using the previous frame field to reject input if the pixels or running domain changed. A blinking caret can change the token. If an operation times out or a capture fails, check the guest before repeating input. Pointer actions wait for you to retry once the USB tablet is active. Typing supports up to 1024 printable US ASCII characters with Caps Lock off. For a password, verify a masked field has focus and redirect a private file to `type --stdin`. One final newline is stripped. Send Enter separately. Treat screenshots as private.

`berth mcp` exposes berth_vm_doctor, berth_vm_status, berth_vm_create, berth_vm_install, berth_vm_lifecycle, berth_vm_image, berth_vm_gui and berth_host. The GUI result includes a PNG image block plus structured metadata and the frame token. Never submit secrets through MCP arguments. The VM tools use the same local CLI implementation and support the host field. VM jobs persist until shutdown independently of the MCP session.

## Optional multi-machine setup

Register only trusted machines with working noninteractive SSH and verified host keys. Both ends need this version of Berth. Host registration is a one-time client operation. SSH aliases, ports, users and identity files can be configured in the normal SSH config. Registration also accepts `--config FILE`, `--port N`, and `--bin /absolute/path/to/berth`.

```sh
berth host add horizon
berth host add workstation user@workstation.example
berth host list
berth host check horizon
berth --host horizon vm doctor
berth vm image push windows-11@1 horizon
berth vm image pull linux@2 workstation
berth --host horizon vm create remote-desktop --image windows-11@1
berth --host horizon vm gui remote-desktop shot
```

Push and pull stream a complete installed disk over SSH and check its byte count, SHA-256 and qcow2 consistency before publishing. A matching destination is verified and reused. Transfer only to authorized machines. Separate password files, VM overlays and snapshots stay on the original host. A remote GUI screenshot is saved on the client. Other input and output paths are on the selected host.

```sh
berth host choose --memory 7G --cpus 4 --disk 4G --image windows-11@1
berth --host auto vm create desk02 --image windows-11@1
berth --host auto submit -m 2G -c 2 -- /opt/jobs/check.sh
berth --host horizon status
berth host remove workstation
```

Automatic placement checks local and registered hosts, skips unavailable candidates, prefers free memory then CPUs, and reports the selection. VM creation requires the image on the destination. Conflicting digests are rejected. The selected queue enforces admission, so a change in capacity can still leave a request waiting. A preview reserves no capacity. Replicate images explicitly and make job inputs available first. Save the selected alias and job ID for follow-up. If SSH fails after dispatch, inspect that host before retrying. Host removal only forgets a client alias.
