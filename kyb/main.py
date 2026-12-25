"""HTTP API.

POST /v1/kyb/check   run one company check
GET  /v1/vendors     which vendors are configured
GET  /healthz        liveness
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from kyb.config import Settings, build_orchestrator
from kyb.schemas import CompanyQuery, KybResult

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# httpx logs full URLs at INFO, and URLs carry company names. Keep them out of logs.
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    app.state.settings = settings
    app.state.orchestrator = build_orchestrator(settings)
    yield


app = FastAPI(
    title="KYB vendor normalizer",
    version="0.1.0",
    description="Calls several business-registry and screening sources, maps their responses "
    "into one profile with per-field provenance, and returns an explainable risk score.",
    lifespan=lifespan,
)


@app.get("/healthz")
async def healthz(request: Request) -> dict:
    return {"ok": True, "mode": request.app.state.settings.mode}


@app.get("/v1/vendors")
async def vendors(request: Request) -> list[dict]:
    orch = request.app.state.orchestrator
    out = []
    probe = CompanyQuery(name="probe", country="GB")
    for a in orch.adapters:
        try:
            a.check_applicable(probe)
            status, detail = "configured", None
        except Exception as e:  # noqa: BLE001
            status, detail = "not_configured", str(e)
        out.append({"vendor": a.name, "stage": a.stage, "status": status, "detail": detail})
    return out


@app.post("/v1/kyb/check", response_model=KybResult)
async def check(query: CompanyQuery, request: Request) -> KybResult:
    return await request.app.state.orchestrator.run(query)
