# Changelog

## v0.4.0

- `berth vm` runs Windows and Linux guests through the queue on Linux x86_64
  KVM hosts. Create a clone, boot an installer, or snapshot and restore a
  stopped guest.
- `berth vm image` builds, imports, captures and verifies versioned images.
  Push and pull images over SSH.
- `berth vm gui` controls the desktop with screenshots, mouse and keyboard
  input. The MCP tool `berth_vm_gui` returns a PNG and frame metadata.
- `berth host add` registers SSH destinations. Use `--host ALIAS` to choose
  a machine or `--host auto` to place a job or VM based on available capacity.
- `berth setup` installs five agent skills in `~/.agents/skills` by default
  and preserves local edits. Use `--no-skills` to skip them. On an existing
  installation, run `berth skills install` to add them.

See the [VM and SSH guide](docs/vm.md) for one-time setup. The local queue
continues to work without Python or libvirt.

## v0.3.0

Multi-user (system mode) hardening, after a security review:

- Log handling as root never follows symlinks or reads files the user does not
  own; files root writes in user directories are created exclusively. (Before,
  a user could make the root daemon read any file through a planted symlink.)
- Users reach only their own jobs (get, logs, cancel, update, wait, `--after`);
  status shows others' jobs as state and size only.
- Groups are per user unless prefixed `global:`.
- `--service` is root-only unless `users.allow_services`.
- Per-user limits: `users.max_jobs`, `users.max_connections`, `users.max_share`;
  waiting users are interleaved; log eviction targets the heaviest user first.
- Jobs run in each user's own SELinux login context instead of a fixed one.
- The system service is sandboxed (NoNewPrivileges, ProtectSystem, private
  /tmp and devices, restricted namespaces); the socket directory stays
  reachable under its restrictive umask.
- The passthrough claim checks the caller's uid; labels lose control characters.

## v0.2.0

- Job logs are segmented and gzip-compressed (4M segments; finished logs fully
  compressed), capped per job (64M, keeping the start and the end with a marker),
  and capped in total (oldest finished jobs' logs go first).
- Retention: finished jobs and their logs expire after 30 days; `berth prune`
  (`--older-than`, `--dry-run`) applies it on demand. `berth status` and
  `berth doctor` report log usage.
- The daemon writes a size-rotated, compressed log (`--log-file`) when not under
  journald (launchd, hosts without systemd).
- Logs from v0.1 are converted on daemon start.
- `docs/operations.md`: install, change, upgrade, monitoring, retention and
  incident procedures. `SECURITY.md`.

## v0.1.1

- macOS: available memory and memory pressure come from the kernel's own
  memorystatus figures.

## v0.1.0

- First release.
