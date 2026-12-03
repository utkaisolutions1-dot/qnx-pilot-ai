# QNX Neutrino 8.0 C Programming Rules & Constraints

You are generating or fixing native C code for **QNX Neutrino RTOS 8.0 (x86_64)** compiled with the QNX SDP 8.0 toolchain (`qcc`). Follow every rule strictly so code compiles cleanly on the first attempt and runs deterministically on a QNX 8.0 QEMU target.

## 1. Compiler & Linker Rules
- Target compiler command: `qcc -Vgcc_ntox86_64 -Wall -O2 <source.c> -o <output>`
- **Do NOT link `-lpthread` or `-lrt`**. POSIX threads (`pthread_*`), real-time clocks (`clock_gettime`), semaphores, and shared memory are built directly into QNX `libc`.
- Link `-lslog2` **only** when `#include <sys/slog2.h>` is used (QNX-Pilot AI auto-detects `<sys/slog2.h>` and appends `-lslog2`).
- Link `-lm` when using `<math.h>`.
- Prefer standard C11/POSIX headers (`<stdio.h>`, `<stdlib.h>`, `<stdint.h>`, `<string.h>`, `<unistd.h>`, `<errno.h>`, `<pthread.h>`, `<sched.h>`, `<time.h>`, `<sys/utsname.h>`).

## 2. Forbidden Linux-Only APIs (Do NOT Use)
QNX Neutrino is a POSIX-compliant microkernel RTOS, **not** Linux. Never use:
- `<sys/epoll.h>` / `epoll_create`, `epoll_wait` (use QNX pulses/channels, `ionotify`, or POSIX `select`/`poll`).
- `<sys/sysinfo.h>` / `sysinfo()`.
- `<linux/*>` headers, `eventfd`, `timerfd`, `signalfd`, `inotify`.
- Reading Linux `/proc/meminfo`, `/proc/cpuinfo`, or `/proc/stat` text files (QNX `/proc` uses binary `devctl()` interfaces, not Linux procfs text).
- GNU-only extensions that fail under QNX `qcc` without feature macros.

## 3. Native QNX Microkernel IPC (Message Passing)
- Include `<sys/neutrino.h>` and `<sys/netmgr.h>`.
- Core synchronous message-passing primitives:
  - `int chid = ChannelCreate(0);`
  - `int coid = ConnectAttach(ND_LOCAL_NODE, 0, chid, _NTO_SIDE_CHANNEL, 0);`
  - `int rcvid = MsgReceive(chid, &rx_msg, sizeof(rx_msg), NULL);`
  - `MsgReply(rcvid, EOK, &reply_msg, sizeof(reply_msg));`
  - `MsgSend(coid, &tx_msg, sizeof(tx_msg), &reply_msg, sizeof(reply_msg));`
- Always clean up with `ConnectDetach(coid)` and `ChannelDestroy(chid)`.
- Always check return values (`== -1`) and print `strerror(errno)` on failure.

## 4. Deterministic RTOS Scheduling & Priorities
- Include `<pthread.h>` and `<sched.h>`.
- QNX Neutrino 8.0 supports priority-driven preemptive scheduling (`SCHED_FIFO`, `SCHED_RR`, `SCHED_OTHER`).
- When creating threads with explicit priorities, **always** call:
  ```c
  pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
  pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
  struct sched_param param = { .sched_priority = 20 };
  pthread_attr_setschedparam(&attr, &param);
  ```
- Without `PTHREAD_EXPLICIT_SCHED`, POSIX ignores the attribute's scheduling policy and priority!
- Keep demonstration priorities in a safe non-privileged or moderate range (e.g., 10 to 30) so they do not starve critical system drivers or SSH daemons.

## 5. High-Resolution Timing & Latency Measurement
- Use `clock_gettime(CLOCK_MONOTONIC, &ts)` for portable nanosecond timestamps.
- For sub-microsecond hardware cycle counters on QNX, use `ClockCycles()` from `<sys/neutrino.h>` together with `SYSPAGE_ENTRY(qtime)->cycles_per_sec` from `<sys/syspage.h>`.
- Use `nanosleep()` or `usleep()` for bounded sleeps.

## 6. Structured System Logging (`slog2`)
- Include `<sys/slog2.h>`.
- Configure a `slog2_buffer_set_config_t`, register via `slog2_register(&config, buffer_handles, 0)`, and emit logs using `slog2f(buffer_handles[0], code, SLOG2_INFO, "format %d", val)`.
- Always set `SLOG2_INFO` (or `SLOG2_NOTICE`, `SLOG2_WARNING`, `SLOG2_ERROR`) appropriately and configure `config.verbosity_level = SLOG2_INFO`.

## 7. Clean Remote Execution Requirement
- Binaries are deployed to `/tmp/qnx_pilot_app` and executed remotely over SSH with a 15-second timeout.
- **Never** write unbounded infinite loops (`while (1)`) without an explicit iteration limit or termination condition.
- Flush output (`fflush(stdout)`) when logging progress across multiple threads so output appears cleanly and deterministically.
- Always return `0` on success and non-zero on error.
