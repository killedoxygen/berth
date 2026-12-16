---
name: manage-vm-images
description: Prepare, share or clean up Windows and Linux images for Berth VMs.
---

Prepare a base once per host. Check `berth vm image list` first. Pin `IMAGE@VERSION` so clones always start from the same base.

- If another host has it, run `berth vm image pull IMAGE@VERSION ALIAS`.
- For an installed disk, try `berth vm image import IMAGE@VERSION disk.qcow2 --os linux` or use `--os windows`.
- For a recipe, run `berth vm image build IMAGE@VERSION --recipe FILE`. The JSON needs `source`, `sha256` and `os`.
- Starting from an ISO? See `berth vm install --help`. Finish setup in the GUI, stop the VM, then run `berth vm eject NAME` and `berth vm image capture IMAGE@VERSION --from NAME`.

Sharing copies the whole disk. Check for private data first. Before deleting a version, check which guests depend on it with `berth vm image show IMAGE@VERSION`.
