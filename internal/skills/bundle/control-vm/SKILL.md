---
name: control-vm
description: Operate a running Berth guest's virtual desktop through PNG screenshots, keyboard shortcuts, text entry, clicks, drags and scrolling, including offline guests.
---

Check the selected machine with `berth vm status NAME`. Use `berth vm gui NAME shot` and inspect the JSON png path with an image viewer. With MCP, berth_vm_gui returns a native image and structured dimensions. Each action returns the next screenshot. Verify the focused window and visible result before proceeding. The virtual display is screen 0. A display connected only to a physical GPU is separate.

After `berth vm gui NAME` use `key win+r`, `type notepad`, `key enter --delay 1500` for a Windows example. Use `move X Y`, `click X Y` with optional `--double` or `--button right`, `drag X Y TO_X TO_Y`, or `scroll X Y down 3`. Use zero-based native PNG pixels from the top left. Wait for the USB tablet during boot.

Only one agent should control a guest at a time. Pass `--if-frame TOKEN` using the previous frame field to reject input if pixels changed. Even a blinking caret can change it. After errors, inspect a fresh `shot --delay 1000` before retrying. Use `--out FILE` for a new private capture. The default file is replaced per guest.

Typing assumes US ASCII and Caps Lock off. For sensitive input verify the masked field first and redirect a private file to `type --stdin`. Keep secrets out of arguments and MCP requests. One trailing newline is dropped. Send Enter separately. Treat screenshots as private.
