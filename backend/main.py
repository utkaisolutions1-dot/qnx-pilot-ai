"""FastAPI server for QNX-Pilot AI (API + static web IDE on http://localhost:8000)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .ai_engine import (
    analyze_qnx_telemetry,
    clear_resolved_model_cache,
    fix_qnx_code,
    generate_qnx_code,
    get_cached_resolved_model,
    list_provider_models,
)
from .config import (
    FRONTEND_DIR,
    TEMPLATES_DIR,
    AppSettings,
    current_settings,
    save_settings,
)
from .qnx_compiler import compile_qnx_c
from .qnx_ssh import (
    collect_qnx_telemetry,
    deploy_and_run_binary,
    test_qnx_connection,
)

app = FastAPI(
    title="QNX-Pilot AI",
    description="Local Web IDE, QCC Compiler, SSH/SFTP Runner, Telemetry & AI Copilot for QNX Neutrino 8.0",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TEMPLATE_META: dict[str, dict[str, str]] = {
    "01_hello_qnx.c": {
        "title": "01. Hello QNX 8.0 & Clock Latency",
        "badge": "Basics",
        "description": "Queries uname(), PID, and measures CLOCK_MONOTONIC sleep latency.",
    },
    "02_rtos_priorities.c": {
        "title": "02. RTOS Thread Priorities (SCHED_FIFO)",
        "badge": "Scheduling",
        "description": "Demonstrates deterministic preemptive scheduling across QNX thread priorities.",
    },
    "03_msg_passing.c": {
        "title": "03. Native Microkernel IPC",
        "badge": "IPC",
        "description": "Synchronous client/server message passing with ChannelCreate, MsgSend, MsgReceive & MsgReply.",
    },
    "04_slog2_logger.c": {
        "title": "04. Structured System Logging (slog2)",
        "badge": "Telemetry",
        "description": "Emits structured QNX slog2 events (auto-linked with -lslog2) visible in slog2info.",
    },
}


class SettingsUpdateRequest(BaseModel):
    qnx_sdp_dir: str | None = None
    qnx_vm_dir: str | None = None
    ssh_host: str | None = None
    ssh_port: int | None = None
    ssh_user: str | None = None
    ssh_password: str | None = None
    exec_timeout: int | None = None
    ai_provider: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    groq_api_key: str | None = None
    groq_model: str | None = None
    ollama_url: str | None = None
    ollama_model: str | None = None
    custom_base_url: str | None = None
    custom_api_key: str | None = None
    custom_model: str | None = None


class CompileRunRequest(BaseModel):
    code: str
    program_name: str = "qnx_pilot_app"
    extra_flags: list[str] | None = None


class AiGenerateRequest(BaseModel):
    prompt: str
    provider: str | None = None
    api_key: str | None = None
    model: str | None = None
    base_url: str | None = None


class AiFixRequest(BaseModel):
    code: str
    error_output: str
    provider: str | None = None
    api_key: str | None = None
    model: str | None = None
    base_url: str | None = None


class AiTelemetryRequest(BaseModel):
    telemetry: dict[str, Any]
    provider: str | None = None
    api_key: str | None = None
    model: str | None = None
    base_url: str | None = None


def _get_settings() -> AppSettings:
    return current_settings


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    return {"status": "ok", "app": "QNX-Pilot AI"}


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    cfg = _get_settings()
    data = cfg.model_dump()
    # Provide convenience flags while keeping local tool editable
    data["qnxsdp_env_exists"] = cfg.qnxsdp_env_bat.exists()
    data["qnx_vm_exists"] = Path(cfg.qnx_vm_dir).exists()
    data["resolved_model"] = get_cached_resolved_model(cfg)
    return data


@app.post("/api/config")
def update_config(req: SettingsUpdateRequest) -> dict[str, Any]:
    global current_settings
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    current_settings = current_settings.model_copy(update=updates)
    clear_resolved_model_cache()
    save_settings(current_settings)
    data = current_settings.model_dump()
    data["qnxsdp_env_exists"] = current_settings.qnxsdp_env_bat.exists()
    data["qnx_vm_exists"] = Path(current_settings.qnx_vm_dir).exists()
    data["resolved_model"] = get_cached_resolved_model(current_settings)
    return data


@app.get("/api/templates")
def list_templates() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    if TEMPLATES_DIR.exists():
        for path in sorted(TEMPLATES_DIR.glob("*.c")):
            meta = TEMPLATE_META.get(
                path.name,
                {
                    "title": path.stem.replace("_", " ").title(),
                    "badge": "QNX C",
                    "description": "QNX Neutrino 8.0 C template.",
                },
            )
            items.append(
                {
                    "filename": path.name,
                    "title": meta["title"],
                    "badge": meta["badge"],
                    "description": meta["description"],
                    "code": path.read_text(encoding="utf-8"),
                }
            )
    return {"templates": items}


@app.get("/api/qnx/status")
def qnx_status() -> dict[str, Any]:
    return test_qnx_connection(_get_settings())


@app.post("/api/qnx/compile")
def qnx_compile(req: CompileRunRequest) -> dict[str, Any]:
    return compile_qnx_c(
        source_code=req.code,
        settings=_get_settings(),
        program_name=req.program_name,
        extra_flags=req.extra_flags,
    )


@app.post("/api/qnx/run")
def qnx_compile_and_run(req: CompileRunRequest) -> dict[str, Any]:
    settings = _get_settings()
    compile_res = compile_qnx_c(
        source_code=req.code,
        settings=settings,
        program_name=req.program_name,
        extra_flags=req.extra_flags,
    )
    if not compile_res["success"] or not compile_res["binary_path"]:
        return {
            "stage": "compile",
            "success": False,
            "compile": compile_res,
            "run": None,
        }

    run_res = deploy_and_run_binary(
        binary_path=compile_res["binary_path"],
        settings=settings,
    )
    return {
        "stage": "run",
        "success": bool(run_res["success"]),
        "compile": compile_res,
        "run": run_res,
    }


@app.get("/api/qnx/telemetry")
def qnx_telemetry() -> dict[str, Any]:
    return collect_qnx_telemetry(_get_settings())


@app.get("/api/ai/models")
async def ai_list_models(
    provider: str | None = None,
    x_ai_api_key: str | None = Header(default=None),
    x_ollama_url: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return await list_provider_models(
            settings=_get_settings(),
            provider=provider,
            api_key_override=x_ai_api_key,
            ollama_url_override=x_ollama_url,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/generate")
async def ai_generate(req: AiGenerateRequest) -> dict[str, Any]:
    if not req.prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")
    try:
        return await generate_qnx_code(
            prompt=req.prompt,
            settings=_get_settings(),
            provider=req.provider,
            api_key=req.api_key,
            model=req.model,
            base_url=req.base_url,
        )
    except Exception as exc:
        print(f"[QNX-Pilot AI] /api/ai/generate error: {exc}", flush=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/fix")
async def ai_fix(req: AiFixRequest) -> dict[str, Any]:
    try:
        return await fix_qnx_code(
            code=req.code,
            error_output=req.error_output,
            settings=_get_settings(),
            provider=req.provider,
            api_key=req.api_key,
            model=req.model,
            base_url=req.base_url,
        )
    except Exception as exc:
        print(f"[QNX-Pilot AI] /api/ai/fix error: {exc}", flush=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/analyze-telemetry")
async def ai_analyze_telemetry(req: AiTelemetryRequest) -> dict[str, Any]:
    try:
        return await analyze_qnx_telemetry(
            telemetry=req.telemetry,
            settings=_get_settings(),
            provider=req.provider,
            api_key=req.api_key,
            model=req.model,
            base_url=req.base_url,
        )
    except Exception as exc:
        print(f"[QNX-Pilot AI] /api/ai/analyze-telemetry error: {exc}", flush=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# Serve frontend assets
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(str(index_path))
