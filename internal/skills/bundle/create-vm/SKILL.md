---
name: create-vm
description: Create or manage a Windows or Linux VM with Berth, locally or over SSH.
---

Check `berth vm list` first. If the VM is stopped, bring it back with `berth vm start NAME`.

For a new VM, pick a version from `berth vm image list` and run `berth vm create NAME --image IMAGE@VERSION`. Networking is off by default. Need a base? See `manage-vm-images`.

Wait for `berth vm status NAME` to say `running` before using `control-vm`. If startup fails, check `berth logs JOB_ID`. Stop the VM before taking or restoring a snapshot. Restoring replaces the current disk.

**One-time setup.** On a fresh Linux x86_64 KVM host, check `berth vm doctor`. If needed, run `berth vm setup`. Add `--install` for missing packages. For SSH, see `manage-berth-hosts`.
