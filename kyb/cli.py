"""Run one check from the command line, no server needed.

    python -m kyb.cli --name "Northwind Analytics Ltd" --country GB
    python -m kyb.cli --reg 00445790 --country GB --live --vendors gleif
    python -m kyb.cli --lei <LEI> --country GB --live --vendors gleif --show-raw

``--live`` makes real HTTP calls; without it the bundled synthetic fixtures
answer. ``--vendors`` limits which vendors run (comma-separated).
``--show-raw`` also prints each vendor's raw HTTP response body, so you can
compare what the vendor sent with what the adapter mapped.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import httpx

from kyb.config import KNOWN_VENDORS, Settings, build_orchestrator
from kyb.schemas import CompanyQuery, KybResult


class RecordingTransport(httpx.AsyncBaseTransport):
    """Wraps a transport and keeps every request URL and response body."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.exchanges: list[tuple[str, int, str]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        body = await response.aread()
        self.exchanges.append((f"{request.method} {request.url}", response.status_code, body.decode(errors="replace")))
        return httpx.Response(response.status_code, headers=response.headers, content=body, request=request)

    async def aclose(self) -> None:
        # The orchestrator opens and closes one client per vendor on this
        # shared transport; close the inner one only once, at the end.
        pass


def summary(r: KybResult) -> str:
    p = r.profile
    out = ["Vendors:"]
    for v in r.vendors:
        detail = f" ({v.detail})" if v.detail else ""
        out.append(f"  {v.vendor:<16} {v.status.value:<9} attempts={v.attempts} {v.latency_ms}ms{detail}")

    def line(label, sourced, show=str):
        if sourced is not None:
            out.append(f"  {label:<20} {show(sourced.value)}   [from {sourced.source}]")

    out.append("Profile:")
    line("legal name", p.legal_name)
    line("status", p.status, lambda s: s.value)
    line("registration no.", p.registration_number)
    line("LEI", p.lei)
    line("incorporated", p.incorporation_date)
    line("registered address", p.registered_address, lambda a: a.one_line())
    out.append(f"  officers             {len(p.officers)}, beneficial owners {len(p.beneficial_owners)}")
    for c in p.conflicts:
        out.append(f"  CONFLICT {c.field}: " + "; ".join(f"{v.source}={v.value}" for v in c.values))
    for f in p.flags:
        out.append(f"  flag                 {f.value}   [from {f.source}]")
    risk = r.risk
    out.append(f"Risk: {risk.band.value} (score {risk.score}, hard_stop={risk.hard_stop}, complete={risk.complete})")
    for reason in risk.reasons:
        out.append(f"  +{reason.points:<3} {reason.detail}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kyb.cli", description="Run one KYB check.")
    ap.add_argument("--name")
    ap.add_argument("--country", required=True, help="ISO 2-letter code, e.g. GB")
    ap.add_argument("--reg", help="registration number")
    ap.add_argument("--lei")
    ap.add_argument("--live", action="store_true", help="call the real vendor APIs")
    ap.add_argument("--vendors", help=f"comma-separated subset of {','.join(KNOWN_VENDORS)}")
    ap.add_argument("--json", action="store_true", help="print the full JSON result instead of a summary")
    ap.add_argument("--show-raw", action="store_true", help="also print each raw vendor response")
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    if args.live:
        settings.mode = "live"
    if args.vendors:
        settings.vendors = {v.strip() for v in args.vendors.split(",") if v.strip()}

    try:
        query = CompanyQuery(name=args.name, country=args.country, registration_number=args.reg, lei=args.lei)
        recorder = None
        if args.show_raw:
            if settings.mode == "fixtures":
                from kyb.fixtures import FixtureTransport

                inner: httpx.AsyncBaseTransport = FixtureTransport(fail=settings.fixture_fail)
            else:
                inner = httpx.AsyncHTTPTransport()
            recorder = RecordingTransport(inner)
        orch = build_orchestrator(settings, transport=recorder)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    async def run() -> KybResult:
        try:
            return await orch.run(query)
        finally:
            if recorder:
                await recorder.inner.aclose()

    result = asyncio.run(run())
    print(f"mode={settings.mode} vendors={','.join(a.name for a in orch.adapters)}")
    print(result.model_dump_json(indent=2) if args.json else summary(result))
    if recorder:
        for url, status, body in recorder.exchanges:
            print(f"\n--- {url} -> HTTP {status}")
            try:
                print(json.dumps(json.loads(body), indent=2)[: int(os.environ.get("KYB_RAW_MAX", "6000"))])
            except ValueError:
                print(body[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
