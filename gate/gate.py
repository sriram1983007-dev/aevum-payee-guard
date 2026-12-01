"""The payee gate: Confirmation of Payee and pre-sign checks for tUSD8 payments on Aevum Testnet.

The gate decides; the GatedVault contract enforces. For every payment request the gate:

1. confirms the payee against the owner's payee book (match, name/address mismatch, or unknown payee);
2. runs sra-riskgate's checks: look-alike addresses (strict), requests to pay a new or different address,
   self-vouching text, new payees, limits, sanctions;
3. signs a receipt for the decision, chained to the previous one (tamper-evident log);
4. only if the decision is approve, signs an EIP-712 approval for exactly that payee, amount and deadline,
   carrying the receipt's SHA-256. The vault pays out only with that signature.

Keys are test-network only. The gate key holds no funds; it can only authorise vault payouts within the
vault owner's per-payment cap.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from eth_account import Account
from sra_riskgate import (ActionDecision, ReceiptSigner, audit_report, audit_report_markdown, check_payment,
                          issue_receipt, threats_for)
from sra_riskgate.chains import register_stablecoin
from sra_riskgate.receipts import receipt_sha256

AEVUM_TESTNET = 44005
TUSD8 = "0x456569838f1d43009A91ebA4263147Afd7233483"
TUSD8_DECIMALS = 6
ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
APPROVAL_SECONDS = 600

register_stablecoin("TUSD8", AEVUM_TESTNET, TUSD8, TUSD8_DECIMALS)


@dataclass
class Payee:
    name: str
    address: str


@dataclass
class GateConfig:
    vault: str
    payees: list[Payee]
    max_amount: float = 100.0
    chain_id: int = AEVUM_TESTNET
    token: str = TUSD8
    explorer: str = ""

    @classmethod
    def load(cls, path: Path) -> "GateConfig":
        raw = json.loads(path.read_text())
        payees = [Payee(p["name"], p["address"]) for p in raw.get("payees", [])]
        for p in payees:
            if not ADDRESS.fullmatch(p.address):
                raise ValueError(f"payee {p.name!r} has an invalid address")
        if not ADDRESS.fullmatch(raw["vault"]):
            raise ValueError("vault must be a 0x address (deploy GatedVault first)")
        return cls(vault=raw["vault"], payees=payees, max_amount=float(raw.get("max_amount", 100)),
                   chain_id=int(raw.get("chain_id", AEVUM_TESTNET)), token=raw.get("token", TUSD8),
                   explorer=raw.get("explorer", ""))


def confirm_payee(book: list[Payee], name: Optional[str], address: str) -> dict[str, Any]:
    """UK-style Confirmation of Payee: does the name the payer typed belong to this address?"""
    addr = address.lower()
    by_addr = next((p for p in book if p.address.lower() == addr), None)
    if name:
        wanted = name.strip().lower()
        by_name = next((p for p in book if p.name.lower() == wanted), None)
        if by_name and by_name.address.lower() == addr:
            return {"result": "match", "payee": by_name.name}
        if by_name:
            return {"result": "mismatch", "payee": by_name.name, "registered_address": by_name.address,
                    "message": f"{by_name.name} is registered at a different address."}
    if by_addr:
        return {"result": "match" if not name else "name_mismatch", "payee": by_addr.name,
                "message": None if not name else f"This address belongs to {by_addr.name}, not {name}."}
    return {"result": "no_match", "payee": None, "message": "This address is not in your payee book."}


def read_invoice(text: str) -> dict[str, Any]:
    """Pull the payee name, address and amount out of an invoice or payment message (rule-based)."""
    out: dict[str, Any] = {}
    m = ADDRESS.search(text or "")
    if m:
        out["to"] = m.group(0)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:t?USD8|USDC|USD|\$)", text or "", re.I) or \
        re.search(r"\$\s*(\d[\d,]*(?:\.\d+)?)", text or "")
    if m:
        out["amount"] = float(m.group(1).replace(",", ""))
    m = re.search(r"(?:from|payee|pay|to)\s*:?\s*([A-Z][\w&.\- ]{1,40}?)(?:\s+(?:Ltd|Inc|LLC|GmbH))?[\n,.]", text or "")
    if m:
        out["payee_name"] = m.group(1).strip()
    return out


@dataclass
class Gate:
    config: GateConfig
    gate_key: str
    receipt_key: bytes
    log_path: Path
    _last: Optional[dict] = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.account = Account.from_key(self.gate_key)
        self.signer = ReceiptSigner.hmac(self.receipt_key)
        rows = self.receipts()
        self._last = rows[-1] if rows else None

    # ---------------------------------------------------------------- receipts

    def receipts(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines() if line.strip()]

    def report(self) -> dict:
        return audit_report(self.receipts(), key=self.receipt_key, title="GatedVault payment decisions")

    def report_markdown(self) -> str:
        return audit_report_markdown(self.report())

    # ---------------------------------------------------------------- the decision

    def check(self, *, to: str, amount: float, payee_name: Optional[str] = None,
              invoice_text: Optional[str] = None, now: Optional[int] = None) -> dict[str, Any]:
        now = int(time.time()) if now is None else now
        if not isinstance(to, str) or not ADDRESS.fullmatch(to.strip()):
            return {"decision": "reject", "flags": ["INVALID_REQUEST"], "explanation": "The payee address is invalid."}
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 0 < amount < 1e12:
            return {"decision": "reject", "flags": ["INVALID_REQUEST"], "explanation": "The amount is invalid."}
        to = to.strip()
        cop = confirm_payee(self.config.payees, payee_name, to)
        result = check_payment(
            chain_id=self.config.chain_id, sender=self.config.vault, recipient=to, amount=amount,
            token="TUSD8", allowed_tokens=["TUSD8"], peg_deviation_pct=0.0, max_amount=self.config.max_amount,
            known_recipients=[p.address for p in self.config.payees], lookalike_check="strict",
            new_counterparty="hold", untrusted_request=invoice_text or None)
        decision, flags, explanation = result.decision, list(result.flags), result.explanation
        if decision == ActionDecision.APPROVE and cop["result"] != "match":
            decision = ActionDecision.HOLD
            flags.insert(0, "PAYEE_NAME_MISMATCH")
            explanation = (cop.get("message") or "The payee name does not match.") + " Confirm the payee first."

        payment = {"chain_id": self.config.chain_id, "token": "TUSD8", "sender": self.config.vault,
                   "recipient": to, "amount": amount, "payee_name": payee_name,
                   "confirmation_of_payee": cop["result"]}
        policy = {"max_amount": self.config.max_amount, "known_payees": len(self.config.payees),
                  "lookalike_check": "strict", "new_counterparty": "hold"}
        verdict = result.model_copy(update={"decision": decision, "flags": flags, "explanation": explanation})
        receipt = issue_receipt(verdict, self.signer, payment=payment, policy=policy, previous=self._last,
                                chain_start=self._last is None)
        with self.log_path.open("a") as f:
            f.write(json.dumps(receipt, sort_keys=True) + "\n")
        self._last = receipt
        decision_hash = "0x" + receipt_sha256(receipt)

        out: dict[str, Any] = {
            "decision": decision.value if hasattr(decision, "value") else str(decision),
            "flags": flags, "explanation": explanation, "confirmation_of_payee": cop,
            "owasp": threats_for(flags), "decision_hash": decision_hash,
        }
        if decision == ActionDecision.APPROVE:
            out["approval"] = self.sign_approval(to, amount, decision_hash, now)
        return out

    def sign_approval(self, to: str, amount: float, decision_hash: str, now: int) -> dict[str, Any]:
        units = round(amount * 10 ** TUSD8_DECIMALS)
        nonce = secrets.randbits(256)
        deadline = now + APPROVAL_SECONDS
        domain = {"name": "GatedVault", "version": "1", "chainId": self.config.chain_id,
                  "verifyingContract": self.config.vault}
        types = {"Approval": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"},
                              {"name": "decisionHash", "type": "bytes32"}, {"name": "nonce", "type": "uint256"},
                              {"name": "deadline", "type": "uint256"}]}
        message = {"to": to, "amount": units, "decisionHash": bytes.fromhex(decision_hash[2:]), "nonce": nonce,
                   "deadline": deadline}
        sig = Account.sign_typed_data(self.gate_key, domain, types, message)
        return {"to": to, "amount": str(units), "decisionHash": decision_hash, "nonce": str(nonce),
                "deadline": deadline, "v": sig.v, "r": "0x" + sig.r.to_bytes(32, "big").hex(),
                "s": "0x" + sig.s.to_bytes(32, "big").hex(), "gate": self.account.address}
