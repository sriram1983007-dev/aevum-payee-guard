// Compile contracts with solc-js (no native toolchain needed). Writes build/<Name>.json with abi and bytecode.
import fs from "node:fs";
import path from "node:path";
import solc from "solc";

export function compile(files) {
  const sources = Object.fromEntries(files.map(f => [path.basename(f), { content: fs.readFileSync(f, "utf8") }]));
  const input = { language: "Solidity", sources,
    settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "paris",
                outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } } } };
  const out = JSON.parse(solc.compile(JSON.stringify(input)));
  const errors = (out.errors || []).filter(e => e.severity === "error");
  if (errors.length) throw new Error(errors.map(e => e.formattedMessage).join("\n"));
  const result = {};
  for (const file of Object.values(out.contracts)) for (const [name, c] of Object.entries(file))
    result[name] = { abi: c.abi, bytecode: "0x" + c.evm.bytecode.object };
  return result;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const built = compile(["contracts/GatedVault.sol"]);
  fs.mkdirSync("build", { recursive: true });
  fs.writeFileSync("build/GatedVault.json", JSON.stringify(built.GatedVault, null, 2));
  console.log("wrote build/GatedVault.json (solc " + solc.version() + ")");
}
