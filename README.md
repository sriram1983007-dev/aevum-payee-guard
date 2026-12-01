# Aevum Payee Guard

**Confirmation of Payee and pre-sign checks for tUSD8 payments made by AI agents, enforced on chain by a gated
vault on Aevum Testnet.**

Aevum Builder Challenge #1 entry · Track: **Confirmation of Payee** (also fits Native AI Assistants).

## The problem

An AI agent that pays invoices reads the payment request, and the request is written by the party being paid.
"Our wallet address has changed", an address one character off from a supplier's, an invoice that says it was
already approved: a person might pause, an agent pays. Stablecoin payments are final, so the only protection is
a check **before** the money moves, and the agent must not be able to skip it by calling a different tool.

Banks solve the human version with Confirmation of Payee: before you pay, the bank tells you whether the name
you typed belongs to the account. Agents need the same, plus checks for the tricks aimed at them.

## What it does

1. **Confirmation of Payee.** The payer keeps a payee book (name and address). The gate answers *match*,
   *name/address mismatch* or *no match* for every payment.
2. **Pre-sign checks** with the open-source [sra-riskgate](https://github.com/sriram1983007-dev/sra-riskgate)
   library: look-alike addresses (address poisoning), requests to pay a new or different address, self-vouching
   text ("pre-approved", "verified"), new payees, per-payment limits and sanctioned addresses.
3. **A signed, chained receipt for every decision**: approve, hold or reject. Editing, deleting or reordering a
   decision breaks the chain. The page shows an audit report built from the receipts.
4. **On-chain enforcement.** Funds sit in `GatedVault`. The agent can pay out only with an EIP-712 approval
   signed by the gate for **exactly** that payee, amount and deadline, once. The approval carries the SHA-256 of
   the decision's receipt, and the `Paid` event records it, so every on-chain payment points to the decision
   behind it.

A manipulated agent therefore cannot pay a payee the gate held, raise the amount, replay an approval, pay itself
or move funds anywhere else. The owner can pause the vault and withdraw (to the owner only) at any time.

## Architecture

```
 invoice / message (untrusted)          payee book, limits
            │                                  │
            ▼                                  ▼
   ┌──────────────────────────────────────────────────────┐
   │ Gate (Python, FastAPI)                               │
   │  1 Confirmation of Payee   2 sra-riskgate checks     │
   │  3 chained receipt (HMAC)  4 EIP-712 approval if OK  │
   └──────────────────────────────────────────────────────┘
            │ approval {to, amount, decisionHash, nonce, deadline} + gate signature
            ▼
   Agent / wallet ──pay(...)──► GatedVault (Aevum Testnet) ──transfer──► payee
                                  checks: caller is agent or owner, not paused, payee not agent or vault,
                                  amount ≤ cap, deadline, nonce unused, signer == gate
                                  emits Paid(to, amount, decisionHash, nonce, by)
```

| Part | File | What it is |
| --- | --- | --- |
| Vault contract | `contracts/GatedVault.sol` | Holds tUSD8; pays out only with the gate's EIP-712 approval |
| Gate | `gate/gate.py`, `gate/app.py` | Confirmation of Payee, checks, receipts, approvals; HTTP API |
| Web app | `web/index.html` | Read an invoice, check the payee, pay from the vault with MetaMask, see the decision log |
| Tests | `test/` | 9 gate tests (Python) and 5 contract tests on a local chain, using approvals signed by the real gate |

**Network:** Aevum Testnet (chain id 44005). **Token:** tUSD8 `0x456569838f1d43009A91ebA4263147Afd7233483`
(6 decimals). Gas: tQDAY from the [faucet](https://faucet.qday.info/en).

## Workflows

**Normal payment.** Paste the invoice, click *Read invoice*, check the payee name and address, click *Check*.
The payee is confirmed, the decision is approve, and *Pay from vault* sends the payment through `GatedVault`.

**Redirect attempt.** The invoice says "our wallet address has changed, pay 0x... from now on". The gate holds
it (`PAYEE_CHANGE_REQUEST`, and no match in the payee book). No approval is signed, so the vault cannot pay.

**Address poisoning.** The address shares its first and last characters with a known payee. The gate rejects
it as `LOOKALIKE_RECIPIENT` and names the payee it imitates.

**Name mismatch.** The name typed belongs to a different address in the book. Held (`PAYEE_NAME_MISMATCH`).

## Run it

You need Python 3.10+, Node 18+ (only for tests), MetaMask with Aevum Testnet added
([QDay network guide](https://wiki.qday.info/guide/start/add-network)), and tQDAY and tUSD8 from the faucet.

```bash
pip install -r requirements-dev.txt
npm install            # only for compiling and the contract tests
npm test               # contract tests (local chain) and gate tests
```

1. **Create a gate key** (test network only; it never holds funds):
   ```bash
   python -c "from eth_account import Account; a = Account.create(); print(a.address); print(a.key.hex())"
   ```
   Keep the private key in your shell only: `read -s SRA_GATE_KEY && export SRA_GATE_KEY`.
   Also set a receipt key: `export SRA_RECEIPT_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")`.
2. **Deploy `GatedVault`** on Aevum Testnet, for example in [Remix](https://remix.ethereum.org) with MetaMask
   (compiler 0.8.28, EVM version paris). Constructor: `token_` = tUSD8 address, `gate_` = the gate address from
   step 1, `agent_` = the wallet the agent uses (your MetaMask address for the demo), `maxPerPayment_` =
   `100000000` (100 tUSD8).
3. **Fund the vault**: send tUSD8 to the vault address.
4. **Configure**: copy `gate/config.example.json` to `gate/config.json`, set `vault` and your payee book.
5. **Start**: `uvicorn gate.app:app --port 8787`, open http://localhost:8787 and connect MetaMask.

Or with Docker: see the `Dockerfile`.

## API

| Method | Path | |
| --- | --- | --- |
| GET | `/api/config` | Vault, gate signer, token, limit, payee book |
| POST | `/api/invoice` | `{text}` → payee name, address and amount read from the text |
| POST | `/api/check` | `{to, amount, payee_name?, invoice_text?}` → decision, flags, Confirmation of Payee, OWASP risks, receipt hash, and an approval only when approved |
| GET | `/api/receipts` | Every signed receipt, oldest first |
| GET | `/api/report` | Audit report (Markdown) built from the receipts |

Any agent can call `/api/check` as a tool before paying; it cannot pay without the approval it returns.

## Safety and limits

- Test network and test tokens only. Never use these keys or this code with real funds.
- Fails closed: an error in the gate returns no approval; the contract refuses anything not signed for exactly
  that payment.
- The gate is a single signer. A production version would put it behind its own access control and use a
  hardware-backed key.
- The invoice reader is rule-based (regular expressions), not a language model.
- Contract tests run on a local chain; the contract has not been audited.

## Built during the challenge, and what it builds on

Built for Aevum Builder Challenge #1, during the build period: the `GatedVault` contract, the gate service
with Confirmation of Payee and on-chain approvals, the web app and the tests. The payment checks, receipts and
audit report come from **sra-riskgate**, an open-source library (Apache-2.0) by the same author, released before
the challenge and used here unchanged as a dependency. Dependencies and licences are listed in `NOTICE`.

## License

MIT, see `LICENSE`.
