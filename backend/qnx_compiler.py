"""QNX 8.0 native C compiler wrapper using qnxsdp-env.bat and qcc."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import BUILD_DIR, AppSettings


SLOG2_INCLUDE_RE = re.compile(r"^\s*#\s*include\s*<sys/slog2\.h>", re.MULTILINE)
MATH_INCLUDE_RE = re.compile(r"^\s*#\s*include\s*<math\.h>", re.MULTILINE)


def sanitize_filename(name: str) -> str:
    """Restrict source filename to safe alphanumeric characters."""
    stem = Path(name).stem
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", stem).strip("_")
    return safe or "qnx_pilot_app"


def detect_extra_flags(source_code: str) -> list[str]:
    """Auto-detect required QNX 8.0 linker flags from source includes."""
    flags: list[str] = []
    if SLOG2_INCLUDE_RE.search(source_code):
        flags.append("-lslog2")
    if MATH_INCLUDE_RE.search(source_code):
        flags.append("-lm")
    return flags


def compile_qnx_c(
    source_code: str,
    settings: AppSettings,
    program_name: str = "qnx_pilot_app",
    extra_flags: list[str] | None = None,
) -> dict[str, Any]:
    """
    Write C source to ./build/ and compile it for QNX Neutrino 8.0 x86_64
    using qnxsdp-env.bat and qcc.
    """
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(program_name)
    source_path = BUILD_DIR / f"{safe_name}.c"
    output_path = BUILD_DIR / safe_name

    # Write source using LF line endings for clean QNX/GCC diagnostics
    source_path.write_text(source_code.replace("\r\n", "\n"), encoding="utf-8")

    # Remove stale binary so we never accidentally deploy an old build
    if output_path.exists():
        try:
            output_path.unlink()
        except OSError:
            pass

    env_bat = settings.qnxsdp_env_bat
    auto_flags = detect_extra_flags(source_code)
    combined_flags: list[str] = []
    for flag in auto_flags + (extra_flags or []):
        if flag and flag not in combined_flags:
            combined_flags.append(flag)

    flags_str = f" {' '.join(combined_flags)}" if combined_flags else ""
    qcc_cmd = (
        f'qcc -Vgcc_ntox86_64 -Wall -O2 "{source_path}" -o "{output_path}"{flags_str}'
    )
    full_cmd = f'call "{env_bat}" >nul && {qcc_cmd}'
    display_cmd = f'cmd /c "call {env_bat} && {qcc_cmd}"'

    if not env_bat.exists():
        return {
            "success": False,
            "command": display_cmd,
            "stdout": "",
            "stderr": (
                f"QNX SDP 8.0 environment script not found at: {env_bat}\n"
                "Verify QNX SDP 8.0 is installed or update the QNX SDP path in Settings."
            ),
            "binary_path": None,
            "compile_time_ms": 0,
            "auto_flags": combined_flags,
        }

    start = time.perf_counter()
    try:
        completed = subprocess.run(
            full_cmd,
            shell=True,
            cwd=str(BUILD_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        success = completed.returncode == 0 and output_path.exists()
        return {
            "success": success,
            "command": display_cmd,
            "stdout": completed.stdout.strip(),
            "stderr": completed.stderr.strip(),
            "binary_path": str(output_path) if success else None,
            "compile_time_ms": elapsed_ms,
            "auto_flags": combined_flags,
        }
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return {
            "success": False,
            "command": display_cmd,
            "stdout": (exc.stdout or "").strip() if isinstance(exc.stdout, str) else "",
            "stderr": "Compilation timed out after 60 seconds.",
            "binary_path": None,
            "compile_time_ms": elapsed_ms,
            "auto_flags": combined_flags,
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return {
            "success": False,
            "command": display_cmd,
            "stdout": "",
            "stderr": f"Failed to invoke qcc compiler: {exc}",
            "binary_path": None,
            "compile_time_ms": elapsed_ms,
            "auto_flags": combined_flags,
        }
