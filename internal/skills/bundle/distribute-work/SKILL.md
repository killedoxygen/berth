---
name: distribute-work
description: Run heavy work through Berth or follow a background job.
---

Check `berth status` to see what fits. Run a command with `berth run -m 4G -c 2 -- COMMAND`.

Need it to survive a disconnect? Use `berth submit -- COMMAND`, then `berth logs ID` or `berth wait ID`. In MCP, set `keep: true`.
