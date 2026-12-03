"""Paramiko SSH/SFTP manager for QNX Neutrino 8.0 in QEMU.

CRITICAL SSH FIX:
Restricts Paramiko Transport security options to:
  - ciphers = ('aes128-ctr',)
  - macs    = ('hmac-sha2-256',)
before handshake to prevent 'Corrupted MAC on input' errors between
Windows hosts and QNX 8.0 running under QEMU.
"""

from __future__ import annotations

import re
import socket
import time
from pathlib import Path
from typing import Any

import paramiko

from .config import AppSettings


QNX_SSH_CIPHERS = ("aes128-ctr",)
QNX_SSH_MACS = ("hmac-sha2-256",)


class QnxSshSession:
    """Context manager for a hardened Paramiko Transport to QNX 8.0."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.sock: socket.socket | None = None
        self.transport: paramiko.Transport | None = None

    def __enter__(self) -> "QnxSshSession":
        host = self.settings.ssh_host
        port = self.settings.ssh_port
        timeout = self.settings.ssh_connect_timeout

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)

        transport = paramiko.Transport(self.sock)
        # Apply mandatory cipher and MAC restrictions prior to SSH handshake
        sec_opts = transport.get_security_options()
        sec_opts.ciphers = QNX_SSH_CIPHERS
        sec_opts.digests = QNX_SSH_MACS

        transport.banner_timeout = timeout
        transport.auth_timeout = timeout
        transport.connect(
            username=self.settings.ssh_user,
            password=self.settings.ssh_password,
        )
        self.transport = transport
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self.transport is not None:
            try:
                self.transport.close()
            except Exception:
                pass
            self.transport = None
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def exec_command(self, command: str, timeout: int = 15) -> dict[str, Any]:
        """Execute a command over an SSH channel with a strict safety timeout."""
        assert self.transport is not None
        channel = self.transport.open_session()
        channel.settimeout(1.0)

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        timed_out = False

        start = time.perf_counter()
        channel.exec_command(command)
        deadline = start + timeout

        try:
            while True:
                while channel.recv_ready():
                    stdout_chunks.append(channel.recv(4096))
                while channel.recv_stderr_ready():
                    stderr_chunks.append(channel.recv_stderr(4096))

                if channel.exit_status_ready():
                    # Drain any remaining buffered output
                    while channel.recv_ready():
                        stdout_chunks.append(channel.recv(4096))
                    while channel.recv_stderr_ready():
                        stderr_chunks.append(channel.recv_stderr(4096))
                    break

                if time.perf_counter() >= deadline:
                    timed_out = True
                    break

                time.sleep(0.05)
        finally:
            exit_code = channel.recv_exit_status() if channel.exit_status_ready() else -1
            channel.close()

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        stdout = b"".join(stdout_chunks).decode("utf-8", errors="replace").strip()
        stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()

        if timed_out:
            timeout_note = f"[QNX-Pilot AI] Execution exceeded {timeout}s safety timeout and was terminated."
            stderr = f"{stderr}\n{timeout_note}".strip()

        return {
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "exec_time_ms": elapsed_ms,
        }

    def upload_file(self, local_path: str | Path, remote_path: str) -> None:
        """Upload a compiled binary to the QNX target via SFTP."""
        assert self.transport is not None
        sftp = paramiko.SFTPClient.from_transport(self.transport)
        if sftp is None:
            raise RuntimeError("Could not initialize SFTP subsystem on QNX target.")
        try:
            sftp.put(str(local_path), remote_path)
        finally:
            sftp.close()


def test_qnx_connection(settings: AppSettings) -> dict[str, Any]:
    """Verify SSH connectivity to QNX 8.0 and return `uname -a`."""
    start = time.perf_counter()
    try:
        with QnxSshSession(settings) as session:
            result = session.exec_command("uname -a", timeout=8)
            latency_ms = int((time.perf_counter() - start) * 1000)
            return {
                "connected": True,
                "uname": result["stdout"] or "QNX Neutrino 8.0",
                "host": settings.ssh_host,
                "port": settings.ssh_port,
                "username": settings.ssh_user,
                "ciphers": list(QNX_SSH_CIPHERS),
                "macs": list(QNX_SSH_MACS),
                "latency_ms": latency_ms,
                "error": None,
            }
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return {
            "connected": False,
            "uname": None,
            "host": settings.ssh_host,
            "port": settings.ssh_port,
            "username": settings.ssh_user,
            "ciphers": list(QNX_SSH_CIPHERS),
            "macs": list(QNX_SSH_MACS),
            "latency_ms": latency_ms,
            "error": str(exc),
        }


def deploy_and_run_binary(
    binary_path: str | Path,
    settings: AppSettings,
    remote_path: str = "/tmp/qnx_pilot_app",
) -> dict[str, Any]:
    """Upload a compiled QNX x86_64 ELF binary and execute it with a timeout."""
    try:
        with QnxSshSession(settings) as session:
            # Remove any previously running instance or stale binary cleanly
            session.exec_command(f"rm -f {remote_path}", timeout=5)
            session.upload_file(binary_path, remote_path)
            run_cmd = f"chmod +x {remote_path} && {remote_path}"
            result = session.exec_command(run_cmd, timeout=settings.exec_timeout)

            # If it timed out, attempt a best-effort cleanup of the runaway process
            if result["timed_out"]:
                try:
                    proc_name = Path(remote_path).name
                    session.exec_command(f"slay -f {proc_name} 2>/dev/null || true", timeout=4)
                except Exception:
                    pass

            return {
                "success": (not result["timed_out"]) and result["exit_code"] == 0,
                "remote_path": remote_path,
                **result,
            }
    except Exception as exc:
        return {
            "success": False,
            "remote_path": remote_path,
            "stdout": "",
            "stderr": f"SSH/SFTP deploy error: {exc}",
            "exit_code": -1,
            "timed_out": False,
            "exec_time_ms": 0,
        }


def _parse_pidin_info(raw_info: str) -> dict[str, Any]:
    """Parse key metrics from QNX `pidin info` output."""
    summary: dict[str, Any] = {
        "cpu": "Unknown",
        "cpu_count": 0,
        "os": "QNX Neutrino 8.0",
        "free_memory": "N/A",
        "total_memory": "N/A",
        "free_memory_mb": None,
        "total_memory_mb": None,
        "boot_time": "N/A",
    }

    cpu_matches = re.findall(r"^\s*CPU\d+\s*:", raw_info, re.MULTILINE)
    if cpu_matches:
        summary["cpu_count"] = len(cpu_matches)

    cpu_line = re.search(r"^\s*CPU\s*:\s*(.+)$", raw_info, re.MULTILINE)
    if cpu_line:
        summary["cpu"] = cpu_line.group(1).strip()

    release_line = re.search(r"^\s*Release\s*:\s*(.+)$", raw_info, re.MULTILINE)
    if release_line:
        summary["os"] = f"QNX {release_line.group(1).strip()}"

    boot_line = re.search(r"^\s*BootTime\s*:\s*(.+)$", raw_info, re.MULTILINE)
    if boot_line:
        summary["boot_time"] = boot_line.group(1).strip()

    mem_line = re.search(
        r"FreeMem\s*:\s*([0-9.]+)\s*([KMG]?B?)\s*/\s*([0-9.]+)\s*([KMG]?B?)",
        raw_info,
        re.IGNORECASE,
    )
    if mem_line:
        free_val, free_unit, total_val, total_unit = mem_line.groups()
        summary["free_memory"] = f"{free_val} {free_unit}".strip()
        summary["total_memory"] = f"{total_val} {total_unit}".strip()
        summary["free_memory_mb"] = _to_mb(float(free_val), free_unit)
        summary["total_memory_mb"] = _to_mb(float(total_val), total_unit)

    return summary


def _to_mb(value: float, unit: str) -> float:
    u = unit.upper()
    if u.startswith("G"):
        return round(value * 1024.0, 1)
    if u.startswith("K"):
        return round(value / 1024.0, 1)
    return round(value, 1)


def _parse_pidin_threads(raw_threads: str) -> tuple[list[dict[str, Any]], int, int]:
    """Parse `pidin -F "%a %b %N %p %J"` into structured thread entries."""
    threads: list[dict[str, Any]] = []
    unique_pids: set[str] = set()

    for line in raw_threads.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("pid"):
            continue
        parts = stripped.split()
        if len(parts) < 5:
            continue
        pid = parts[0]
        tid = parts[1]
        state = parts[-1]
        priority = parts[-2]
        name = " ".join(parts[2:-2])

        # Extract numeric priority for sorting (e.g., "10r", "255f", "10")
        prio_match = re.match(r"(\d+)", priority)
        prio_num = int(prio_match.group(1)) if prio_match else 0

        unique_pids.add(pid)
        threads.append(
            {
                "pid": pid,
                "tid": tid,
                "name": name,
                "priority": priority,
                "priority_num": prio_num,
                "state": state,
            }
        )

    # Sort highest-priority real-time threads first, then active states
    threads.sort(
        key=lambda t: (
            t["state"] in ("RUNNING", "READY"),
            t["priority_num"],
        ),
        reverse=True,
    )
    return threads, len(unique_pids), len(threads)


def collect_qnx_telemetry(settings: AppSettings) -> dict[str, Any]:
    """Collect microkernel telemetry via pidin info, pidin threads, and slog2info."""
    try:
        with QnxSshSession(settings) as session:
            info_res = session.exec_command("pidin info", timeout=10)
            threads_res = session.exec_command('pidin -F "%a %b %N %p %J"', timeout=10)
            slog_res = session.exec_command("slog2info -t | tail -n 50", timeout=10)
            if not slog_res["stdout"]:
                slog_res = session.exec_command("slog2info | tail -n 50", timeout=10)

        summary = _parse_pidin_info(info_res["stdout"])
        threads, process_count, thread_count = _parse_pidin_threads(threads_res["stdout"])
        summary["process_count"] = process_count
        summary["thread_count"] = thread_count

        slog_lines = [
            line for line in slog_res["stdout"].splitlines() if line.strip()
        ]

        return {
            "success": True,
            "summary": summary,
            "threads": threads[:60],
            "slog2_lines": slog_lines,
            "raw_pidin_info": info_res["stdout"],
            "raw_pidin_threads": threads_res["stdout"],
            "raw_slog2": slog_res["stdout"],
            "error": None,
        }
    except Exception as exc:
        return {
            "success": False,
            "summary": None,
            "threads": [],
            "slog2_lines": [],
            "raw_pidin_info": "",
            "raw_pidin_threads": "",
            "raw_slog2": "",
            "error": f"Failed to collect QNX telemetry: {exc}",
        }
