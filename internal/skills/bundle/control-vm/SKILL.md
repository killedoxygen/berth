---
name: control-vm
description: Control a running Berth VM with screenshots, mouse clicks and keystrokes.
---

Open the `png` from `berth vm gui NAME shot`. In MCP, `berth_vm_gui` returns the image directly.

Look at the screenshot after each action. For example, after `berth vm gui NAME key win+r`, wait until you see the Run dialog before typing. If a click times out, take another shot before retrying.

For `click X Y`, count pixels from the top left at the original image size. Pass the last `frame` as `--if-frame TOKEN` to skip input if the screen changed.

Typing assumes a US keyboard with Caps Lock off. For passwords, verify the focused field and use `berth vm gui NAME type --stdin < "$password_file"`. Keep secrets out of arguments and MCP.
