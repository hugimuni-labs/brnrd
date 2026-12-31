# When the inbox cannot start

A running board can outlive inbox routing. On a checkout install, the
launcher first tries its existing rollback after three failed starts. If
there is no usable rollback, it records a local incident before trying
again. Once the service owns the local loop lock, a separate thread watches
startup, tick progress, connector failures and the inbox lease. It records
a continuous failure after two minutes, sampled every ten seconds.
Another computer holding a valid lease is normal.

Look under the affected home's `loom/recovery/` directory. The latest
`requested.json` holds a failure category and time. The observer uses
code locations when available. It does not copy the ledger, message
bodies, credentials or exception text into the prompt. After recovery,
the inbox receives a notice pointing to the local record.

## Optional Codex session

To allow automatic use of your local Codex login and quota for repairs,
create a private `loom/recovery` directory under the affected home and
write the single word `on` to `loom/recovery/codex`. Write `off` to
stop future launches. The launcher checks this file separately so a
broken runtime configuration cannot disable recovery. Codex must be on
the service PATH. It can incur model usage even if the outage is caused
by connectivity. At most one attempt starts per home per hour, with a
ten-minute session limit. A healthy pass resets the observer for the
next incident.

The session runs Codex with its workspace-write sandbox in a new
`attempt-*` directory. It receives a committed source snapshot of
`src/brr/loom` and `tests/loom`. The workspace limits writes. It is
not a separate user account or a read isolation boundary. The session
can prepare changes and tests in this copy. Inspect `session.log`,
`finished.json`, the attempt's `report.md` and the diff before
applying anything. Exit 124 indicates a timeout and 127 a missing CLI.
No change is automatically installed. The normal router retains sole
authority for messages, leases and publication.

The service manager must be able to launch Python. A dead host, a disabled
login service, a stalled interpreter before the watcher starts or a disk
that cannot record the incident needs help outside this process. A
shortened ledger is grounds to preserve both histories and investigate.
Never force-push it or discard the published branch to regain the lease.
