---
name: manage-vm-images
description: Build, import, verify, cache, capture and replicate versioned Berth VM images or inspect their dependencies before cleanup.
---

## One-time per image version and host

After `berth vm doctor`, inspect `berth vm image list`. Reuse a verified matching base. Import a trusted installed disk with `berth vm image import windows-11@V PATH --os windows` or `--os linux`. Supply `--format raw` or `--firmware bios` where needed. Default input is standalone qcow2 with UEFI. The guest needs VirtIO disk support. Installation ISOs are not installed disks. Keep credentials and licensing information separately.

Use `berth vm image build NAME@V --recipe FILE` for a JSON recipe with source (absolute file path or public HTTPS URL), sha256, os and optional format, firmware and expanded size. Cache entries are keyed by verified digest. Use `berth vm image pull NAME@V HOST` for an existing trusted copy. Replication transfers a whole installed disk, including any data on it, to an authorized destination.

If you only have an installer, use `berth vm install builder --os windows --iso FILE --drivers VIRTIO_ISO --disk 32G` or `--os linux --iso FILE`. A separate `--answer FILE` ISO can supply unattended configuration. Windows installation needs enrolled Secure Boot firmware and swtpm-tools. Finish setup through the GUI. Stop the builder and use `berth vm eject builder` before capture. Prepare the disk for fresh firmware and TPM state. Size the capture budget with `BERTH_VM_BUILD_DISK` if needed.

## Routine operation

Use `berth vm image show NAME@V` for the exact version and dependent machines. Use `verify` to check integrity. Pin the version when creating guests. A bare name selects the most recently published version on that host.

Use `berth vm image capture NAME@V --from VM` to flatten a stopped guest into a new base. Review guest data before sharing. `berth vm image prune` previews cached downloads and unused versions. `--apply` deletes cached downloads only. `berth vm image remove NAME@V --yes` permanently removes a specific unused version. Keep backing files in place and use Berth for cleanup.
