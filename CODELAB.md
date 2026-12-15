# QNX-Pilot AI — Hands-On Developer Codelab

**Estimated Time:** ~15 minutes  
**Target Platform:** Windows 10/11 + QNX SDP 8.0 + QEMU x86_64 (`QNX Neutrino 8.0`)

In this hands-on codelab, you will boot a live QNX Neutrino 8.0 microkernel inside QEMU, connect the **QNX-Pilot AI Engineering Studio**, cross-compile and benchmark native C applications with `qcc`, observe deterministic `SCHED_FIFO` real-time scheduling and native microkernel message passing, inspect live `pidin`/`slog2info` telemetry, and test the `qnx_rules.md`-grounded AI Copilot.

---

## Step 1: Environment & Free QNX Everywhere License Verification (~3 min)

Before launching QNX-Pilot AI, verify that your local host has the free QNX SDP 8.0 toolchain and Python dependencies ready.

1. **Confirm your free QNX Everywhere installation:**
   - If you have not installed QNX SDP 8.0 yet, register at **[https://www.qnx.com/getqnx](https://www.qnx.com/getqnx)**, request a free non-commercial **QNX Everywhere** license, and install **QNX SDP 8.0** via QNX Software Center.
   - Open **Command Prompt** (`cmd.exe`) and verify `qcc` works:
     ```bat
     call "%USERPROFILE%\qnx800\qnxsdp-env.bat" && qcc --version
     ```
     You should see `Toolchain: gcc   Version: 12.2.0` (or your installed QNX 8.0 GCC toolchain version).
2. **Confirm your QNX 8.0 QEMU VM image:**
   - Verify `%USERPROFILE%\qnx_vm\output\disk-qemu.vmdk` and `%USERPROFILE%\qnx_vm\output\ifs.bin` exist (also auto-checked in `C:\qnx_vm`, or override with `set QNX_VM_DIR=D:\path\to\your\qnx_vm`).
   - If you do not have a QEMU image yet, generate one from a QNX SDP 8.0 shell (`call "%USERPROFILE%\qnx800\qnxsdp-env.bat"`, then run `mkqnximage --type=qemu --arch=x86_64 --build` inside `%USERPROFILE%\qnx_vm`) or download the **QNX 8.0 Quick Start Target Image** from QNX Software Center. Ensure `sshd` is active in the VM with default credentials `root` / `root` (editable in the UI **Settings** modal).
3. **Install QNX-Pilot AI Python dependencies:**
   ```bat
   cd qnx-pilot-ai
   scripts\install.bat
   ```
   This creates a local `.venv` and installs `fastapi`, `uvicorn`, `paramiko`, `httpx`, and `pydantic`.

**Checkpoint:** `qcc --version` reports the QNX 8.0 toolchain and `scripts\install.bat` exits with `[OK]`.

---

## Step 2: Launch the QNX 8.0 Microkernel VM & Connect the Studio (~2 min)

1. **Boot QNX Neutrino 8.0 in QEMU** (Terminal 1):
   ```bat
   scripts\start-qnx.bat
   ```
   The script automatically locates `qemu-system-x86_64.exe`, mounts your QNX 8.0 disk and `ifs.bin`, and forwards host `localhost:2222` → guest port `22`. Wait until the QNX login prompt appears in the serial console.
2. **Start QNX-Pilot AI** (Terminal 2):
   ```bat
   scripts\start-app.bat
   ```
   Your browser opens **`http://localhost:8000`**.
3. **Verify the SSH Bridge:**
   - Look at the top-right status pill. It should display **`Connected · QEMU :2222`** with an emerald (`#1ED760`) dot.
   - If your VM uses a custom SSH password or port, click the circular **Settings** gear icon, update **SSH Password / Port**, click **Save Settings**, and click the status pill to re-test.
   - Hover over the status pill to inspect the live `uname -a` string, round-trip latency, and locked Paramiko transport algorithms (`aes128-ctr` + `hmac-sha2-256`).

**Checkpoint:** The top-right status pill is emerald (`Connected · QEMU :2222`).

---

## Step 3: Cross-Compile & Benchmark Monotonic Clock Jitter (`01_hello_qnx.c`) (~3 min)

1. In the compact **Left Dock**, verify tile **`01`** is highlighted in emerald (`01_hello_qnx.c` is loaded in the center editor).
2. Notice the compiler flag badge above the editor: `qcc -Vgcc_ntox86_64`.
3. Click the primary emerald **`▶ COMPILE & RUN`** button in the bottom control bar (or press **`Ctrl+Enter`**).
4. Watch the Engineering Studio respond in real time:
   - The center panel's ambient header shifts to **amber** while building/running, then returns to **emerald** on success.
   - The bottom 3-step pipeline updates with real backend timings:
     `Compile (qcc) <X>ms ──► Upload (SFTP) ──► Execute (QEMU) <Y>ms`.
5. Inspect **Program Output (stdout)** in the right panel:
   - Verify `OS Name : QNX`, `Release : 8.0.0`, `Architecture : x86_64`, `Clock Res`, and the 5-sample 10 ms `CLOCK_MONOTONIC` jitter summary.

**Checkpoint:** Build Status Pill reads **`Build Passed`** (`Exit: 0`) with real QNX 8.0 `uname()` and clock jitter output.

---

## Step 4: Deterministic Scheduling & Native Microkernel IPC (`02_rtos_priorities.c` & `03_msg_passing.c`) (~4 min)

### Part A — Preemptive `SCHED_FIFO` Thread Priorities
1. Click tile **`02`** in the Left Dock (or click the **`C Templates`** filter pill and open **`02_rtos_priorities.c`**).
2. Notice two QNX-specific details in the code:
   - Each thread sets `pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED)` so QNX honors explicit `SCHED_FIFO` priorities (`LOW=12`, `MEDIUM=16`, `HIGH=22`).
   - No `-lpthread` linker flag is required—POSIX threads are built directly into QNX `libc`.
3. Press **`Ctrl+Enter`** (`▶ COMPILE & RUN`).
4. In **Program Output (stdout)**, observe that even though `LOW` is spawned first, **`HIGH (22)` finishes ahead of `MEDIUM (16)` and `LOW (12)`** once the start gate releases all three threads simultaneously.

### Part B — Native QNX Synchronous Message Passing
1. Click tile **`03`** (`03_msg_passing.c`) in the Left Dock.
2. Review the microkernel IPC lifecycle from `<sys/neutrino.h>`:
   - `ChannelCreate(0)` → `ConnectAttach(...)` → `MsgSend(...)` / `MsgReceive(...)` / `MsgReply(...)` → `ConnectDetach()` / `ChannelDestroy()`.
3. Press **`Ctrl+Enter`** (`▶ COMPILE & RUN`).
4. Inspect the client/server exchange and the **Average synchronous QNX IPC Round-Trip Time** printed in microseconds.

**Checkpoint:** Both `02_rtos_priorities.c` and `03_msg_passing.c` compile cleanly with zero warnings and run to `Exit: 0` on QNX 8.0.

---

## Step 5: Live Microkernel Telemetry (`pidin` / `slog2info`) & AI Copilot (~3 min)

### Part A — Structured `slog2` Logging & Live Telemetry
1. Click tile **`04`** (`04_slog2_logger.c`) in the Left Dock.
2. Observe that the compiler flag badge automatically updates to **`qcc -Vgcc_ntox86_64 -lslog2`** because `#include <sys/slog2.h>` is detected.
3. Press **`Ctrl+Enter`** to register the `qnx_pilot_demo` buffer set and emit `SLOG2_INFO`, `SLOG2_NOTICE`, and `SLOG2_WARNING` entries.
4. Click the **`RTOS Telemetry`** filter pill at the top of the center panel and click **`Refresh Telemetry`**:
   - Inspect live Free/Total RAM, active Process/Thread counts, vCPUs, and priority-sorted threads from `pidin -F "%a %b %N %p %J"`.
   - Click **`Analyze with AI`** to generate an RTOS health & priority report.
5. Click the **`slog2 Logs`** filter pill and verify your `qnx_pilot_demo` log messages appear in the live `slog2info -t` stream.

### Part B — AI Code Generation & Auto-Fix (`qnx_rules.md`)
1. Switch back to the **`All / Editor`** filter pill.
2. Click the pill-shaped **AI Copilot Command Bar** at the top of the window, type:
   ```text
   Create a 2-thread SCHED_FIFO IPC demo
   ```
   and press **Enter**. (Works out of the box in **Zero-Key** mode, or configure a free Gemini/Groq API key or local Ollama in **Settings**.)
3. **Test AI Explain & Auto-Fix:**
   - Add a Linux-only header `#include <sys/epoll.h>` at line 1 of the editor and click **`Compile Only`**.
   - Watch the center ambient gradient shift to **deep red**, the build pill switch to **`Build Failed`**, and **`⚡ AI Explain & Fix`** highlight in amber.
   - Click **`⚡ AI Explain & Fix`** to see why `<sys/epoll.h>` is invalid on QNX Neutrino 8.0, then click **`Apply Fixed Code`** and re-run **`Compile Only`** to watch it pass cleanly!

---

## Next Steps
- Click **`+`** in the Left Dock to write your own QNX 8.0 C program from scratch.
- Use the **Download `.c`** button in the bottom-right control bar to export your working QNX source file at any time.
