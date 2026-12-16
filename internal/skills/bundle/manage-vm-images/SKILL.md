---
name: manage-vm-images
description: Prepare and share Windows or Linux images for Berth VMs.
---

Check `berth vm image list`. You only need to prepare each version once per host.

Import an installed disk with `berth vm image import IMAGE@VERSION disk.qcow2 --os linux` or use `--os windows`.

If another host has the image, run `berth vm image pull IMAGE@VERSION ALIAS`. This copies the entire disk.

To reuse a stopped VM as a base, run `berth vm image capture IMAGE@VERSION --from NAME`.
