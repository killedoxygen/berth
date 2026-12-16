---
name: create-vm
description: Set up a Berth VM host once, then create, boot, inspect, pause, snapshot, restore or retire a local or remote Windows or Linux guest.
---

## One-time setup on each VM host

Check `berth vm doctor` first. Skip setup on a ready host. Local VMs require Linux x86_64, KVM access and a running Berth queue. For a fresh host run `berth vm setup`. If dependencies are missing, `berth vm setup --install` uses sudo and apt or dnf. Sign in again after any group membership change. Use `berth vm image list`. If the required base is missing, see `berth skills show manage-vm-images`. On a client, select a prepared machine with `berth --host ALIAS vm doctor`.

## Routine operation

Use `berth vm create NAME --image NAME@VERSION` with optional `--cpus 4 --ram 6G --disk 4G --network offline`. The disk flag budgets growth. Guests default to offline. NAT requires passt. Only use `--gpu PCI` with a pre-reserved VFIO device. Add `--define-only` to defer startup. Use `berth vm start NAME` for an existing guest. The job holds a CPU, memory, disk and optional GPU reservation until shutdown. It survives client disconnects.

Check `berth vm status NAME` for state, queue reasons, job ID and snapshots. Creation can return while queued. On startup failure read `berth logs JOB_ID`. Use `berth vm gui NAME shot` once running. See `berth skills show control-vm`.

Use `pause`, `resume`, `reboot` or `stop` followed by NAME. Wait for stopped state before `berth vm snapshot NAME LABEL`. A snapshot stores disk, firmware and any virtual TPM state. Restore replaces current state with `berth vm restore NAME LABEL --yes`. Permanent deletion uses `berth vm destroy NAME --yes` and additionally requires `--snapshots` if snapshots exist. Confirm what must be kept before replacing or deleting state. Job cancellation and forced stop can lose guest writes.
