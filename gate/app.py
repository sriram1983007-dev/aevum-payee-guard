"""HTTP API and web page for the payee gate.

    SRA_GATE_KEY=0x...  SRA_RECEIPT_KEY=<hex>  uvicorn gate.app:app --port 8787

Reads gate/config.json (vault address, payee book, per-payment limit). Keys come only from the environment.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from gate.gate import Gate, GateConfig, TUSD8_DECIMALS, read_invoice

ROOT = Path(__file__).resolve().parent.parent
CONFIG = Path(os.environ.get("GATE_CONFIG", ROOT / "gate" / "config.json"))
LOG = Path(os.environ.get("GATE_RECEIPTS", ROOT / "gate" / "receipts.jsonl"))


def _key(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise RuntimeError(f"set {name} (test-network key only; see README)")
    return v


def build_gate() -> Gate:
    return Gate(GateConfig.load(CONFIG), _key("SRA_GATE_KEY"), bytes.fromhex(_key("SRA_RECEIPT_KEY").removeprefix("0x")), LOG)


app = FastAPI(title="Aevum Payee Guard")
_gate: Optional[Gate] = None


def gate() -> Gate:
    global _gate
    if _gate is None:
        _gate = build_gate()
    return _gate


class CheckRequest(BaseModel):
    to: str
    amount: float
    payee_name: Optional[str] = None
    invoice_text: Optional[str] = None


class InvoiceRequest(BaseModel):
    text: str


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/api/config")
def config():
    g = gate()
    c = g.config
    return {"chainId": c.chain_id, "token": c.token, "decimals": TUSD8_DECIMALS, "vault": c.vault,
            "gate": g.account.address, "maxAmount": c.max_amount, "explorer": c.explorer,
            "payees": [{"name": p.name, "address": p.address} for p in c.payees]}


@app.post("/api/invoice")
def invoice(req: InvoiceRequest):
    return read_invoice(req.text)


@app.post("/api/check")
def check(req: CheckRequest):
    try:
        return gate().check(to=req.to, amount=req.amount, payee_name=req.payee_name, invoice_text=req.invoice_text)
    except Exception as e:  # fail closed: no approval is ever returned on an error
        raise HTTPException(status_code=500, detail=f"check failed ({type(e).__name__}); nothing was approved")


@app.get("/api/receipts")
def receipts():
    return gate().receipts()


@app.get("/api/report", response_class=PlainTextResponse)
def report():
    return gate().report_markdown()
