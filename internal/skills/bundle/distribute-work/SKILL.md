---
name: distribute-work
description: Use Berth for resource-intensive builds, tests, containers and background jobs, capacity checks or placement on registered hosts. Follow any project-specific placement and storage rules.
---

Run `berth status` for current capacity and waiting reasons. Use `berth doctor` for installation problems. Run `berth skills list` to discover VM and host workflows. Host setup is a one-time operation. Avoid reconfiguring a working queue.

Use `berth run -m 4G -c 2 --disk 2G -- COMMAND ...` for work bound to your terminal. Size the request to actual needs. Disk is a growth budget. Use `--queue-timeout 10m` to limit the time before startup and `--timeout 1h` for execution. Check `BERTH_JOB_ID` before nesting reservations.

Use `berth submit --name LABEL --key STABLE_ID --group RESOURCE -- COMMAND ...` for durable work. Keep the returned ID. An unfinished job with that key is reused. Use `--after ID` for dependencies, `berth status ID`, `berth logs ID` and `berth wait ID` for progress, and `berth cancel ID` to stop your job. Inspect the result after disconnection before resubmitting. MCP run and submit are session-bound unless keep is true.

For a registered machine, use `berth --host ALIAS status`. Placement requires the inputs and executable on the destination. A project's own fleet reservations and leases still apply. Read `berth skills show manage-berth-hosts` for automatic placement.
