// GatedVault on a local chain (ganache), with approvals signed by the real Python gate.
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import ganache from "ganache";
import { ethers } from "ethers";
import { compile } from "../scripts/compile.mjs";

const GATE_KEY = "0x" + "11".repeat(32);
const C = compile(["contracts/GatedVault.sol", "test/MockToken.sol"]);
let provider, owner, agent, stranger, payee, token, vault, chainId;

function approval(to, amount, now, key = GATE_KEY) {
  const out = execFileSync("python3", ["test/sign_approval.py", vault.target, String(chainId), to, String(amount),
                                       String(now), key], { encoding: "utf8",
    env: { ...process.env, PYTHONPATH: process.cwd() } });
  return JSON.parse(out);
}
const args = a => [a.to, a.amount, a.decisionHash, a.nonce, a.deadline, a.v, a.r, a.s];
async function now() { return (await provider.getBlock("latest")).timestamp; }
async function reverts(p, name) {
  await assert.rejects(p, e => e.revert?.name === name, name);
}

before(async () => {
  const g = ganache.provider({ logging: { quiet: true }, chain: { chainId: 44005 } });
  provider = new ethers.BrowserProvider(g);
  [owner, agent, stranger, payee] = await Promise.all([0, 1, 2, 3].map(i => provider.getSigner(i)));
  chainId = Number((await provider.getNetwork()).chainId);
  const T = new ethers.ContractFactory(C.MockToken.abi, C.MockToken.bytecode, owner);
  token = await T.deploy(); await token.waitForDeployment();
  const gateAddr = new ethers.Wallet(GATE_KEY).address;
  const V = new ethers.ContractFactory(C.GatedVault.abi, C.GatedVault.bytecode, owner);
  vault = await V.deploy(token.target, gateAddr, await agent.getAddress(), 100_000_000n); await vault.waitForDeployment();
  await (await token.mint(vault.target, 500_000_000n)).wait();
});

test("the agent pays exactly what the gate approved, once", async () => {
  const to = await payee.getAddress();
  const a = approval(to, 25, await now());
  const v = vault.connect(agent);
  await (await v.pay(...args(a))).wait();
  assert.equal(await token.balanceOf(to), 25_000_000n);
  await reverts(v.pay.staticCall(...args(a)), "NonceUsed");
});

test("a changed payee or amount, or another signer, is refused", async () => {
  const to = await payee.getAddress();
  const a = approval(to, 10, await now());
  const v = vault.connect(agent);
  await reverts(v.pay.staticCall(...args({ ...a, to: await stranger.getAddress() })), "BadSignature");
  await reverts(v.pay.staticCall(...args({ ...a, amount: "20000000" })), "BadSignature");
  const forged = approval(to, 10, await now(), "0x" + "22".repeat(32));
  await reverts(v.pay.staticCall(...args(forged)), "BadSignature");
});

test("expired approvals, strangers, self-payment and over-limit amounts are refused", async () => {
  const to = await payee.getAddress();
  const v = vault.connect(agent);
  const old = approval(to, 1, (await now()) - 3600);
  await reverts(v.pay.staticCall(...args(old)), "Expired");
  const ok = approval(to, 1, await now());
  await reverts(vault.connect(stranger).pay.staticCall(...args(ok)), "NotAgentOrOwner");
  const self = approval(await agent.getAddress(), 1, await now());
  await reverts(v.pay.staticCall(...args(self)), "BadPayee");
  const big = approval(to, 150, await now());
  await reverts(v.pay.staticCall(...args(big)), "BadAmount");
});

test("the owner can pause and withdraw; nobody else can", async () => {
  const to = await payee.getAddress();
  await reverts(vault.connect(agent).withdraw.staticCall(1n), "NotOwner");
  await reverts(vault.connect(agent).setGate.staticCall(await agent.getAddress()), "NotOwner");
  await (await vault.setPaused(true)).wait();
  await reverts(vault.connect(agent).pay.staticCall(...args(approval(to, 1, await now()))), "IsPaused");
  await (await vault.setPaused(false)).wait();
  const before = await token.balanceOf(await owner.getAddress());
  await (await vault.withdraw(5_000_000n)).wait();
  assert.equal(await token.balanceOf(await owner.getAddress()) - before, 5_000_000n);
});

test("the Paid event carries the decision hash", async () => {
  const a = approval(await payee.getAddress(), 2, await now());
  const rc = await (await vault.connect(agent).pay(...args(a))).wait();
  const ev = rc.logs.map(l => vault.interface.parseLog(l)).find(e => e && e.name === "Paid");
  assert.equal(ev.args.decisionHash, a.decisionHash);
});
