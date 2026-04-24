#!/usr/bin/env node
/**
 * Circle Gateway Nanopayments bridge.
 *
 * stdin -> stdout JSON contract used by the Python agent.
 *
 * Modes:
 *   - dry-run/default: returns deterministic local proofs so the Python demo runs
 *     without private keys or live providers.
 *   - live Gateway mode: set CIRCLE_GATEWAY_LIVE=true and PRIVATE_KEY=0x...
 *     to use @circle-fin/x402-batching GatewayClient for real x402-compatible
 *     resources. The live path is used by op="pay_resource".
 *
 * Important distinction:
 *   op="pay" is the local Python mock x402 protocol used by this demo server.
 *   op="pay_resource" is the real Circle Gateway/x402 client path. Circle's
 *   SDK sends the initial request, receives 402, signs the EIP-3009/Gateway
 *   authorization, retries with PAYMENT-SIGNATURE, and returns the paid data.
 */
import crypto from "node:crypto";

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(Buffer.from(chunk));
  return JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
}

function nowMs() {
  return Date.now();
}

function asBool(value) {
  return ["1", "true", "yes", "y"].includes(String(value || "").toLowerCase());
}

function dryRunProof(input) {
  const quote = input.quote || {};
  const wallet = input.wallet || {};
  const payer = wallet.address || process.env.CIRCLE_WALLET_ADDRESS || "0xDRYRUN";
  const entitySecret = process.env.CIRCLE_ENTITY_SECRET || process.env.PRIVATE_KEY || "dry-run-circle-secret";
  const signature = crypto
    .createHmac("sha256", entitySecret)
    .update(`${quote.service_id}:${quote.nonce}:${quote.price}:${quote.pay_to}:${payer}`)
    .digest("hex");
  const txHash =
    "0xarc" +
    crypto
      .createHash("sha256")
      .update(`${quote.service_id}:${quote.nonce}:${payer}:${nowMs()}`)
      .digest("hex")
      .slice(5, 64);
  return {
    service_id: quote.service_id,
    nonce: quote.nonce,
    amount: quote.price,
    tx_hash: txHash,
    payer,
    pay_to: quote.pay_to,
    signature,
    settled_at: nowMs(),
    settlement_mode: "dry_run",
  };
}

async function getGatewayClient() {
  const privateKey = process.env.PRIVATE_KEY || process.env.EVM_PRIVATE_KEY;
  if (!privateKey) {
    throw new Error("Live Circle Gateway mode requires PRIVATE_KEY or EVM_PRIVATE_KEY for GatewayClient signing.");
  }
  const { GatewayClient } = await import("@circle-fin/x402-batching/client");
  const chain = process.env.ARC_NETWORK || process.env.CIRCLE_GATEWAY_CHAIN || "arcTestnet";
  return new GatewayClient({ chain, privateKey });
}

async function maybeDeposit(client, requiredMicroUSDC) {
  const autoDeposit = process.env.CIRCLE_GATEWAY_AUTO_DEPOSIT_USDC;
  if (!autoDeposit) return null;
  const balances = await client.getBalances();
  const available = BigInt(balances?.gateway?.available ?? 0n);
  const required = BigInt(requiredMicroUSDC || 0);
  if (available >= required) return { deposited: false, balances };
  const deposit = await client.deposit(String(autoDeposit));
  return { deposited: true, deposit, balances };
}

async function payResource(input) {
  const live = asBool(process.env.CIRCLE_GATEWAY_LIVE);
  if (!live) {
    const proof = dryRunProof({
      quote: {
        service_id: input.service_id || "external.resource",
        nonce: input.nonce || crypto.randomBytes(12).toString("hex"),
        price: input.expected_price || 0,
        pay_to: input.pay_to || "external",
      },
      wallet: input.wallet || {},
    });
    return {
      proof,
      status: 200,
      data: {
        dry_run: true,
        url: input.url,
        note: "Set CIRCLE_GATEWAY_LIVE=true and PRIVATE_KEY to execute a real Gateway payment.",
      },
    };
  }

  if (!input.url) throw new Error('pay_resource requires "url"');
  const client = await getGatewayClient();
  await maybeDeposit(client, input.expected_price || 0);

  if (asBool(process.env.CIRCLE_GATEWAY_CHECK_SUPPORT)) {
    const support = await client.supports(input.url);
    if (!support?.supported) {
      throw new Error(`Target URL does not report Circle Gateway support: ${input.url}`);
    }
  }

  // The SDK performs the x402 flow: initial request -> 402 -> EIP-3009/Gateway
  // signature -> retry with PAYMENT-SIGNATURE -> settled response.
  let paid;
  const requestOptions = {
    method: input.method || "GET",
    headers: input.headers || {},
    body: input.body === undefined || input.body === null ? undefined : JSON.stringify(input.body),
  };
  try {
    paid = await client.pay(input.url, requestOptions);
  } catch (err) {
    // Older SDK examples show client.pay(url). If the installed SDK does not
    // support request options, retry the documented single-argument form.
    if ((input.method || "GET") !== "GET" || input.body) throw err;
    paid = await client.pay(input.url);
  }

  const status = paid?.status ?? 200;
  const data = paid?.data ?? paid;
  const txHash =
    paid?.txHash ||
    paid?.settlement?.txHash ||
    paid?.settlementTxHash ||
    `gateway:${crypto.createHash("sha256").update(`${input.url}:${nowMs()}`).digest("hex")}`;
  const amount = Number(paid?.amount ?? input.expected_price ?? 0);
  const proof = {
    service_id: input.service_id || "external.resource",
    nonce: input.nonce || crypto.randomBytes(12).toString("hex"),
    amount,
    tx_hash: txHash,
    payer: input.wallet?.address || process.env.CIRCLE_WALLET_ADDRESS || "gateway-client",
    pay_to: input.pay_to || data?.pay_to || "external.gateway.seller",
    signature: paid?.paymentSignature || paid?.signature || "circle-gateway-payment-signature",
    settled_at: nowMs(),
    settlement_mode: "circle_gateway_live",
  };
  return { proof, status, data, gateway: { chain: process.env.ARC_NETWORK || "arcTestnet" } };
}

async function main() {
  const input = await readStdin();
  if (input.op == "ping") {
    console.log(JSON.stringify({ ok: true, mode: process.env.CIRCLE_PAYMENT_MODE || "unknown" }));
    process.exit(0);
  }
  if (input.op === "pay_resource") {
    console.log(JSON.stringify(await payResource(input)));
    return;
  }
  if (input.op === "pay") {
    if (asBool(process.env.CIRCLE_GATEWAY_LIVE) && asBool(process.env.CIRCLE_GATEWAY_REQUIRE_LIVE)) {
      throw new Error(
        'Live Circle Gateway payments require an x402 resource URL. Use op="pay_resource" / EXTERNAL_TOOL_ENDPOINTS_JSON for live settlement; local demo quotes use dry-run proofs.'
      );
    }
    console.log(JSON.stringify({ proof: dryRunProof(input) }));
    return;
  }
  if (input.op === "verify") {
    // In live seller flows, Circle Gateway middleware/facilitator settles the
    // request before the protected resource returns. For local demo proofs, keep
    // replay/amount checks in Python and only validate the bridge output shape.
    const ok = Boolean(input.proof) && Number(input.proof.amount) === Number(input.expectedPrice);
    console.log(JSON.stringify({ ok }));
    return;
  }
  console.error(`Unknown op: ${input.op}`);
  process.exit(2);
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
