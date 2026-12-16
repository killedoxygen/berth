---
name: control-vm
description: See and control a Berth VM’s desktop.
---

Open the `png` from `berth vm gui NAME shot`. In MCP, `berth_vm_gui` returns the image directly.

Try `berth vm gui NAME click X Y` or `berth vm gui NAME key win+r`. Each action returns a fresh screenshot. Measure pixels from the top left.

For passwords, use `berth vm gui NAME type --stdin < "$password_file"`.
