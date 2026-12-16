---
name: distribute-work
description: Run heavy work through Berth, check capacity or follow a background job.
---

Follow the project’s placement rules. Check `berth status` to see what fits and why jobs are waiting. If `BERTH_JOB_ID` is set, you’re already inside a job.

For work that can stop when you disconnect, try `berth run -m 4G -c 2 --disk 2G -- COMMAND`. Adjust the numbers to fit. Disk means expected growth.

Need it to keep running? Use `berth submit --key TASK_ID -- COMMAND` and save the job ID. After a disconnect, check `berth status ID` and `berth logs ID`. Reusing the key picks up an unfinished job. In MCP, set `keep: true` for work that should outlive the session.
