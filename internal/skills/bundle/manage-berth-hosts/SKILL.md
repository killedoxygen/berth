---
name: manage-berth-hosts
description: Connect Berth hosts over SSH and choose where work runs.
---

**One-time setup.** Install Berth at both ends. Register your SSH alias with `berth host add ALIAS` and test it with `berth host check ALIAS`.

Use `berth --host ALIAS status` to check capacity. To let Berth choose, try `berth --host auto vm create NAME --image IMAGE@VERSION`. Use the returned host for follow-up commands.
