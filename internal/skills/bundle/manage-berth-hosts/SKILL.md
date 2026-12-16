---
name: manage-berth-hosts
description: Register trusted SSH hosts for Berth, inspect availability, route jobs and VM commands, select a host automatically or copy VM images between machines.
---

## One-time per client and host

Install Berth on each machine, with `berth vm setup` only on VM hosts. Use an existing SSH config and verify the host identity. Run `berth host add ALIAS [USER@HOST]` on the client and `berth host check ALIAS`. Use `--bin /absolute/path/to/berth` or `--config FILE` during registration if needed. The transport uses noninteractive SSH. Keep private keys in the SSH client.

## Each task

Run `berth host list`, `berth --host ALIAS status`, or `berth host choose --memory 7G --cpus 4 --image NAME@V`. Include 1G of overhead in VM memory for the preview. Eligibility is a point-in-time check. The destination queue makes admission decisions. Ensure inputs, working directories and dependencies are available there.

Use `berth --host auto vm create NAME --image NAME@V` to select a ready host with the base cached or `berth --host auto submit -m 2G -c 2 -- COMMAND` for a job. Record the selected alias and job ID. Use the same explicit alias for all follow-up, including GUI, logs and cancellation. A lost SSH connection can leave durable work running. Check status before retrying.

Use `berth vm image push NAME@V ALIAS` or `pull` to transfer verified images explicitly. A remote GUI screenshot is returned locally. Other paths refer to the selected host. `berth host remove ALIAS` only removes the client registration.
