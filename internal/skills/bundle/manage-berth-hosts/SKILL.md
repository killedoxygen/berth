---
name: manage-berth-hosts
description: Connect Berth hosts over SSH or choose where to run a job or VM.
---

**One-time setup.** Install Berth at both ends. Once you’ve verified the host and SSH works without prompts, run `berth host add ALIAS` on the client using your SSH alias. Check it with `berth host check ALIAS`.

See what’s available with `berth host list` and `berth --host ALIAS status`. Jobs need their inputs on the destination. For a VM, `berth --host auto vm create NAME --image IMAGE@VERSION` picks a host that already has the image.

Save the chosen alias and job ID. Use that alias for follow-up, including screenshots. If SSH drops, check the job before retrying.
