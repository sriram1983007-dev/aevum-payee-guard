"""Print a gate approval as JSON, for the contract tests: sign_approval.py VAULT CHAIN_ID TO AMOUNT NOW KEY."""
import json
import sys
import tempfile
from pathlib import Path

from gate.gate import Gate, GateConfig

vault, chain_id, to, amount, now, key = sys.argv[1:7]
cfg = GateConfig(vault=vault, payees=[], chain_id=int(chain_id))
g = Gate(cfg, key, b"k" * 32, Path(tempfile.mkdtemp()) / "r.jsonl")
print(json.dumps(g.sign_approval(to, float(amount), "0x" + "ab" * 32, int(now))))
