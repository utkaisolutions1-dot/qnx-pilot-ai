# QNX-Pilot AI

**A minimalist "Engineering Studio" web IDE bridging Windows, `qnx_rules.md`-grounded Generative AI, and QNX Neutrino 8.0 RTOS on QEMU.**

Built for the **QNX Global Hackathon** (*Category: Developer Tooling & Host Tools*), QNX-Pilot AI removes the friction of getting started with QNX Neutrino 8.0 on Windows. Write native C code in a high-contrast studio IDE, cross-compile with `qcc`, deploy and execute on a QNX 8.0 QEMU target via hardened SSH/SFTP, inspect live microkernel telemetry (`pidin` and `slog2info`), and generate or auto-fix QNX-compliant C code with a zero-cost AI Copilot.

🎥 **Watch the 2-Minute Demo Video:** [QNX-Pilot AI Demo on YouTube](https://www.youtube.com/watch?v=2rs67O3IUfs)

> Want a guided 15-minute hands-on walkthrough? Jump straight into **[CODELAB.md](CODELAB.md)** after completing the prerequisites below.

---

## Screenshots

### 1. One-Click Cross-Compilation & Live Deployment (qcc + SFTP)

![One-Click Cross-Compilation & Live Deployment (qcc + SFTP)](assets/01-compile-run.png)

### 2. Real-Time RTOS Telemetry (pidin & slog2)

![Real-Time RTOS Telemetry (pidin & slog2)](assets/02-telemetry.png)

### 3. Live AI Error Diagnosis & Self-Healing

![Live AI Error Diagnosis & Self-Healing](assets/03-ai-healing.png)

---

## Architecture

```mermaid
flowchart LR
    UI["Engineering Studio Web IDE\n(frontend/: HTML, CSS, JS, CodeMirror)"]
    API["FastAPI Orchestrator\n(backend/main.py · localhost:8000)"]
    QCC["Local qcc Cross-Compiler\n(qnxsdp-env.bat + qcc -Vgcc_ntox86_64)"]
    SSH["Hardened Paramiko SSH/SFTP\n(aes128-ctr + hmac-sha2-256)"]
    AI["AI Copilot Engine\n(qnx_rules.md · Zero-Key / Gemini / Groq / Ollama)"]
    QNX["QEMU x86_64 Target\n(QNX Neutrino 8.0 · localhost:2222 -> :22)"]

    UI <-->|REST / JSON| API
    API -->|Compile C -> ELF| QCC
    API <-->|SFTP /tmp + Exec + pidin/slog2info| SSH
    API <-->|Generate / Fix / Analyze| AI
    SSH <-->|SSH/SFTP Bridge| QNX
```

| Layer | Responsibility |
| --- | --- |
| **Engineering Studio UI (`frontend/`)** | Zero-build dark studio IDE with pill-shaped AI Command Bar, compact template dock (`01`–`04`), dynamic ambient build status, filterable Editor / Templates / Telemetry / `slog2` views, and a live 3-step deployment pipeline (`Compile (qcc)` → `Upload (SFTP)` → `Execute (QEMU)`). |
| **FastAPI Orchestrator (`backend/`)** | Auto-detects QNX SDP 8.0 (`qnxsdp-env.bat`), invokes `qcc` with automatic `-lslog2` / `-lm` detection, manages Paramiko SSH/SFTP execution with a 15-second safety timeout, parses `pidin` & `slog2info`, and serves AI workflows. |
| **QNX 8.0 Target (`scripts/start-qnx.bat`)** | Auto-detects `qemu-system-x86_64.exe` and boots your QNX Neutrino 8.0 x86_64 VM with port forwarding (`2222 → 22` for SSH/SFTP, `8080 → 8080` for target apps). |

---

## Mandatory Prerequisites & Free QNX License

> [!IMPORTANT]
> **QNX SDP 8.0 is proprietary software and is NOT bundled in this repository.**
> However, QNX Software Development Platform 8.0 is **completely free for non-commercial, academic, hackathon, and evaluation use** through the official **QNX Everywhere** program. You must obtain your own free license and install QNX SDP 8.0 locally before running QNX-Pilot AI.

### Step-by-Step: Getting Your Free QNX Everywhere License & SDP 8.0

1. **Register at the official QNX Portal:**
   Visit **[https://www.qnx.com/getqnx](https://www.qnx.com/getqnx)** and create a free myQNX account.
2. **Request a Free QNX Everywhere License:**
   In your myQNX portal, enroll in the **QNX Everywhere** non-commercial program to generate your free QNX SDP 8.0 license key.
3. **Install QNX Software Center (QSC):**
   Download and install **QNX Software Center** for Windows from the portal.
4. **Activate & Install QNX SDP 8.0 Locally:**
   - Open QNX Software Center, sign in with your myQNX account, and activate your free QNX Everywhere license.
   - Install **QNX Software Development Platform 8.0** to the default location (`%USERPROFILE%\qnx800` or `C:\qnx800`).
   - Confirm `%USERPROFILE%\qnx800\qnxsdp-env.bat` exists on your machine.
5. **Prepare Your QNX 8.0 x86_64 QEMU Image:**
   - Place or generate your QNX 8.0 QEMU target image directory at `%USERPROFILE%\qnx_vm` (or `C:\qnx_vm`, or point `QNX_VM_DIR` to its path). It must contain `output\disk-qemu.vmdk` and `output\ifs.bin`.
   - **How to create/obtain it:**
     - **Option A (`mkqnximage` via QNX SDP 8.0):** Open `cmd.exe`, source your SDP environment, and build a QEMU x86_64 image:
       ```bat
       call "%USERPROFILE%\qnx800\qnxsdp-env.bat"
       mkdir "%USERPROFILE%\qnx_vm" && cd /d "%USERPROFILE%\qnx_vm"
       mkqnximage --type=qemu --arch=x86_64 --build
       ```
     - **Option B (QNX Software Center):** Download/export the official **QNX 8.0 Quick Start Target Image** (QEMU x86_64) from QNX Software Center and place `output\disk-qemu.vmdk` and `output\ifs.bin` inside `%USERPROFILE%\qnx_vm`.
   - **SSH requirement:** Ensure `sshd` is running inside the QNX VM with default credentials `root` / `root` (or configure custom SSH host/port/user/password in the UI **Settings** modal).
6. **Host Tools Required on Windows 10/11:**
   - **Python 3.12+** in `PATH`.
   - **QEMU for Windows** (`qemu-system-x86_64.exe` installed in `C:\Program Files\qemu`, MSYS2 `C:\msys64\ucrt64\bin`, QNX host tools, or anywhere in `PATH`).

---

## Quick Start

### 1. Clone & Install Dependencies
```bat
git clone https://github.com/utkaisolutions1-dot/qnx-pilot-ai.git
cd qnx-pilot-ai
scripts\install.bat
```

### 2. Boot the QNX Neutrino 8.0 QEMU VM
In a dedicated terminal window:
```bat
scripts\start-qnx.bat
```
Wait for QNX Neutrino 8.0 to finish booting and bring up `sshd` on guest port `22` (forwarded to host `localhost:2222`).

### 3. Launch the Engineering Studio IDE
In a second terminal window:
```bat
scripts\start-app.bat
```
The script starts FastAPI (`uvicorn`) on **`http://localhost:8000`** and opens your browser automatically.

1. Click the top-right status pill to verify **`Connected · QEMU :2222`**.
2. Click **`▶ COMPILE & RUN`** (or press `Ctrl+Enter`) to cross-compile and run `01_hello_qnx.c` directly on QNX 8.0.

---

## AI Copilot Modes (Zero-Key vs. BYOK)

Every AI action (**Generate C Code**, **AI Explain & Fix**, and **Analyze Telemetry**) injects [`backend/qnx_rules.md`](backend/qnx_rules.md) to enforce real QNX Neutrino 8.0 rules (e.g., no `-lpthread`/`-lrt`, no Linux-only `<sys/epoll.h>` or `/proc` parsing, native `<sys/neutrino.h>` IPC, and `PTHREAD_EXPLICIT_SCHED`).

Click the **Settings** gear icon in the Studio UI to choose your mode:

| Mode | Cost / Setup | Best For |
| --- | --- | --- |
| **Zero-Key Local (`none`)** *(Default)* | **$0 · No API key · Offline** | Instant QNX 8.0 IPC/`SCHED_FIFO`/`slog2` templates, rule-based portability fixes, and local `pidin`/`slog2info` health summaries out of the box. |
| **Google Gemini (`gemini`)** | **Free-Tier BYOK** (`Auto` live discovery + automatic `403`/`404`/`429`/`5xx`/timeout fallback, or custom/paid model ID) | Free-form QNX 8.0 C code generation, deep compiler error explanation, and RTOS telemetry diagnostics. |
| **Groq (`groq`)** | **Free-Tier BYOK** (`Auto` live discovery + automatic `403`/`404`/`429`/`5xx`/timeout fallback, or custom/paid model ID) | Ultra-fast cloud inference for iterative QNX C generation and debugging. |
| **Local Ollama (`ollama`)** | **$0 · Fully Local** (`http://localhost:11434`, `Auto` tag discovery or custom model ID) | 100% private on-device LLM assistance with zero cloud calls. |

---

## Included QNX 8.0 Starter Templates

| Dock Tile | File | Concepts Demonstrated |
| :---: | --- | --- |
| **01** | [`templates_qnx/01_hello_qnx.c`](templates_qnx/01_hello_qnx.c) | `uname()`, PID/PPID inspection, `clock_getres()`, and 5x 10 ms `CLOCK_MONOTONIC` jitter benchmark. |
| **02** | [`templates_qnx/02_rtos_priorities.c`](templates_qnx/02_rtos_priorities.c) | Deterministic preemptive `SCHED_FIFO` scheduling across priorities 12, 16, and 22 using `PTHREAD_EXPLICIT_SCHED` (no `-lpthread`). |
| **03** | [`templates_qnx/03_msg_passing.c`](templates_qnx/03_msg_passing.c) | Native QNX microkernel synchronous IPC (`ChannelCreate`, `ConnectAttach`, `MsgSend`, `MsgReceive`, `MsgReply`) with round-trip latency stats. |
| **04** | [`templates_qnx/04_slog2_logger.c`](templates_qnx/04_slog2_logger.c) | Native `slog2` structured system logging (`slog2_register`, `slog2f`) with automatic `-lslog2` linker detection. |

---

## Environment Variables & Auto-Detection

QNX-Pilot AI works out of the box with zero hardcoded usernames:

- **`QNX_SDP_DIR`** *(optional)* — Overrides automatic detection of `qnxsdp-env.bat` (checked in `%QNX_SDP_DIR%`, `%QNX_TARGET%`, `%USERPROFILE%\qnx800`, and `C:\qnx800`).
- **`QNX_VM_DIR`** *(optional)* — Overrides automatic detection (`%USERPROFILE%\qnx_vm`, fallback `C:\qnx_vm`) for `scripts\start-qnx.bat` and backend defaults.
- **`QNX_SSH_HOST` / `QNX_SSH_PORT` / `QNX_SSH_USER` / `QNX_SSH_PASSWORD`** *(optional)* — Defaults to `127.0.0.1`, `2222`, `root`, `root` (also editable in the UI Settings modal).

---

## Repository Structure

```text
qnx-pilot-ai/
├── backend/
│   ├── main.py              # FastAPI server (API + static frontend on port 8000)
│   ├── config.py            # Portable auto-detection for QNX SDP, QEMU VM, SSH & AI
│   ├── qnx_compiler.py      # qnxsdp-env.bat + qcc -Vgcc_ntox86_64 wrapper
│   ├── qnx_ssh.py           # Paramiko SSH/SFTP manager (aes128-ctr + hmac-sha2-256)
│   ├── qnx_rules.md         # QNX Neutrino 8.0 C engineering constraints
│   └── ai_engine.py         # Zero-Key, Gemini, Groq & Ollama Copilot engine
├── frontend/
│   ├── index.html           # Engineering Studio IDE layout
│   ├── styles.css           # High-contrast #000000 / #121212 / #1ED760 studio theme
│   └── app.js               # Editor, live 3-step pipeline, telemetry & AI controller
├── templates_qnx/           # 4 verified QNX 8.0 C starter programs
├── scripts/
│   ├── install.bat          # Creates .venv and installs Python dependencies
│   ├── start-qnx.bat        # Auto-detects QEMU and boots QNX 8.0 VM (2222->22)
│   └── start-app.bat        # Launches uvicorn on http://localhost:8000
├── CODELAB.md               # 15-minute hands-on developer codelab
├── requirements.txt
└── LICENSE                  # MIT License
```

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| **`Corrupted MAC on input` on Windows ↔ QEMU SSH** | Solved automatically in `backend/qnx_ssh.py` by locking Paramiko transport `ciphers=('aes128-ctr',)` and `digests=('hmac-sha2-256',)` prior to handshake. |
| **Top-right pill shows `Disconnected`** | Verify `scripts\start-qnx.bat` has finished booting, `sshd` is running on the QNX guest, and the SSH password in **Settings** matches your VM (`root` by default). |
| **`qnxsdp-env.bat` not found** | Ensure QNX SDP 8.0 is installed via QNX Software Center, then set `QNX_SDP_DIR` or update **QNX SDP 8.0 Directory** in the UI Settings modal. |
| **`qemu-system-x86_64.exe` not found** | Install QEMU for Windows (`C:\Program Files\qemu`) or add `qemu-system-x86_64.exe` to your system `PATH`. |
| **Program timed out after 15s** | Remote runs enforce a 15-second safety timeout so infinite loops never stall the IDE. Ensure your C program exits cleanly (`return 0;`). |

---

## License

Released under the **MIT License** — see [LICENSE](LICENSE).
