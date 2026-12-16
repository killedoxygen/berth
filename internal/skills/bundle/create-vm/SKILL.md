---
name: create-vm
description: Create or manage Windows and Linux VMs with Berth.
---

Pick an image from `berth vm image list` and run `berth vm create NAME --image IMAGE@VERSION`. For an existing VM, use `berth vm start NAME`.

Once `berth vm status NAME` shows `running`, use `control-vm` for the desktop.

Snapshots require a stopped VM. Restoring one replaces the current disk.

**One-time setup on a fresh KVM host.** Run `berth vm setup`. Add `--install` for missing packages. See `manage-vm-images` for your first image.
