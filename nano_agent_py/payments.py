from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
from abc import ABC, abstractmethod
from time import time

from .types import MicroUSDC, PaymentProof, PaymentQuote


class PaymentGateway(ABC):
    @abstractmethod
    def payer(self) -> str:
        raise NotImplementedError

    @abstractmethod
    async def pay(self, quote: PaymentQuote) -> PaymentProof:
        raise NotImplementedError

    async def pay_resource(self, *, service_id: str, url: str, method: str = "GET", body: object | None = None, expected_price: MicroUSDC = 0, pay_to: str | None = None) -> dict:
        raise NotImplementedError("This payment gateway does not support direct x402 resource payment")

    @abstractmethod
    async def verify(self, proof: PaymentProof, expected_price: MicroUSDC) -> bool:
        raise NotImplementedError


class MockGateway(PaymentGateway):
    def __init__(self, label: str):
        self._address = "0xA1" + hashlib.sha256(label.encode()).hexdigest()[:38]
        self._secret = hashlib.sha256(f"secret:{label}".encode()).hexdigest()
        self._seen_nonces: set[str] = set()

    def payer(self) -> str:
        return self._address

    async def pay(self, quote: PaymentQuote) -> PaymentProof:
        await asyncio.sleep(0.02)
        tx_hash = "0x" + hashlib.sha256(
            f"{quote.service_id}:{quote.nonce}:{self._address}:{int(time()*1000)}".encode()
        ).hexdigest()
        signature = hashlib.sha256(
            f"{self._secret}:{quote.service_id}:{quote.nonce}:{quote.price}".encode()
        ).hexdigest()
        return PaymentProof(
            service_id=quote.service_id,
            nonce=quote.nonce,
            amount=quote.price,
            tx_hash=tx_hash,
            payer=self._address,
            pay_to=quote.pay_to,
            signature=signature,
            settled_at=int(time() * 1000),
        )

    async def verify(self, proof: PaymentProof, expected_price: MicroUSDC) -> bool:
        if proof.amount != expected_price:
            return False
        if proof.nonce in self._seen_nonces:
            return False
        self._seen_nonces.add(proof.nonce)
        return True


class CircleNanopaymentsGateway(PaymentGateway):
    """Circle Gateway Nanopayments integration adapter.

    Circle's current Nanopayments examples are Node/TypeScript SDK-first
    (`@circle-fin/x402-batching`). The Python agent therefore supports two
    modes:

    1. dry_run (default): deterministic local payment proofs for development.
    2. gateway_bridge: call a small Node bridge command that uses Circle's SDK.

    This class intentionally does NOT require CIRCLE_NANOPAYMENTS_URL or
    CIRCLE_VERIFY_URL. Those URL placeholders are only relevant to a
    self-hosted x402 facilitator design, not the Circle Gateway quickstart path.
    """

    def __init__(self, label: str):
        self.label = label
        env_prefix = label.upper().replace(".", "_")
        # Wallet selection is deliberately label-aware. The main agent may use
        # CIRCLE_WALLET_ADDRESS, while delegated agents should use their own
        # wallet (for example AGENT_RESEARCH_WALLET_ADDRESS or the second wallet
        # created by the Circle wallet setup script). This keeps the demo from
        # collapsing into a single shared wallet economy.
        default_wallet = os.environ.get("CIRCLE_WALLET_ADDRESS") if label == "agent.main" else None
        if label == "agent.research":
            default_wallet = os.environ.get("AGENT_RESEARCH_WALLET_ADDRESS") or os.environ.get("CIRCLE_SECOND_WALLET_ADDRESS")
        self.wallet_address = (
            os.environ.get(f"{env_prefix}_WALLET_ADDRESS")
            or default_wallet
            or ("0xC1" + hashlib.sha256(label.encode()).hexdigest()[:38])
        )
        self.wallet_id = (
            os.environ.get(f"{env_prefix}_WALLET_ID")
            or (os.environ.get("CIRCLE_WALLET_ID", "") if label == "agent.main" else "")
        )
        self.wallet_set_id = os.environ.get("CIRCLE_WALLET_SET_ID", "")
        self.api_key = os.environ.get("CIRCLE_API_KEY", "")
        self.entity_secret = os.environ.get("CIRCLE_ENTITY_SECRET", "")
        self.network = os.environ.get("ARC_NETWORK", "arcTestnet")
        self.chain_id = os.environ.get("ARC_CHAIN_ID", "5042002")
        self.rpc_url = os.environ.get("ARC_RPC_URL", "https://rpc.testnet.arc.network")
        self.usdc_address = os.environ.get("ARC_USDC_ADDRESS", "0x3600000000000000000000000000000000000000")
        self.mode = os.environ.get("CIRCLE_PAYMENT_MODE", "dry_run").lower()
        self.bridge_cmd = os.environ.get("CIRCLE_GATEWAY_BRIDGE_CMD", "").strip()
        self._seen_nonces: set[str] = set()

    def payer(self) -> str:
        return self.wallet_address

    def _local_signature(self, quote: PaymentQuote) -> str:
        secret = (self.entity_secret or "dry-run-circle-secret").encode()
        payload = f"{quote.service_id}:{quote.nonce}:{quote.price}:{quote.pay_to}:{self.wallet_address}".encode()
        return hmac.new(secret, payload, hashlib.sha256).hexdigest()

    def _dry_run_proof(self, quote: PaymentQuote) -> PaymentProof:
        signature = self._local_signature(quote)
        tx_hash = "0xarc" + hashlib.sha256(
            f"{quote.service_id}:{quote.nonce}:{self.wallet_address}:{int(time()*1000)}".encode()
        ).hexdigest()[5:64]
        return PaymentProof(
            service_id=quote.service_id,
            nonce=quote.nonce,
            amount=quote.price,
            tx_hash=tx_hash,
            payer=self.wallet_address,
            pay_to=quote.pay_to,
            signature=signature,
            settled_at=int(time() * 1000),
        )

    async def pay(self, quote: PaymentQuote) -> PaymentProof:
        if self.mode == "gateway_bridge":
            return await self._pay_via_node_bridge(quote)
        return self._dry_run_proof(quote)

    async def _pay_via_node_bridge(self, quote: PaymentQuote) -> PaymentProof:
        if not self.bridge_cmd:
            raise RuntimeError("CIRCLE_PAYMENT_MODE=gateway_bridge requires CIRCLE_GATEWAY_BRIDGE_CMD")
        payload = {
            "op": "pay",
            "quote": quote.__dict__,
            "wallet": {
                "address": self.wallet_address,
                "walletId": self.wallet_id,
                "walletSetId": self.wallet_set_id,
                "network": self.network,
                "chainId": self.chain_id,
                "rpcUrl": self.rpc_url,
                "usdcAddress": self.usdc_address,
            },
        }
        proc = await asyncio.to_thread(
            subprocess.run,
            self.bridge_cmd,
            input=json.dumps(payload),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=True,
            timeout=60,
            env=os.environ.copy(),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Circle bridge failed: {proc.stderr.strip()}")
        try:
            out = json.loads(proc.stdout)
            proof_payload = out["proof"]
            allowed = PaymentProof.__dataclass_fields__
            return PaymentProof(**{k: v for k, v in proof_payload.items() if k in allowed})
        except Exception as exc:
            raise RuntimeError(f"Circle bridge returned invalid JSON: {proc.stdout!r}") from exc

    async def pay_resource(self, *, service_id: str, url: str, method: str = "GET", body: object | None = None, expected_price: MicroUSDC = 0, pay_to: str | None = None) -> dict:
        if self.mode != "gateway_bridge":
            raise RuntimeError("Circle Gateway resource payments require CIRCLE_PAYMENT_MODE=gateway_bridge")
        if not self.bridge_cmd:
            raise RuntimeError("CIRCLE_PAYMENT_MODE=gateway_bridge requires CIRCLE_GATEWAY_BRIDGE_CMD")
        payload = {
            "op": "pay_resource",
            "service_id": service_id,
            "url": url,
            "method": method,
            "body": body,
            "expected_price": expected_price,
            "pay_to": pay_to,
            "wallet": {
                "address": self.wallet_address,
                "walletId": self.wallet_id,
                "walletSetId": self.wallet_set_id,
                "network": self.network,
                "chainId": self.chain_id,
                "rpcUrl": self.rpc_url,
                "usdcAddress": self.usdc_address,
            },
        }
        proc = await asyncio.to_thread(
            subprocess.run,
            self.bridge_cmd,
            input=json.dumps(payload),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=True,
            timeout=120,
            env=os.environ.copy(),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Circle Gateway resource payment failed: {proc.stderr.strip()}")
        try:
            out = json.loads(proc.stdout)
            allowed = PaymentProof.__dataclass_fields__
            proof = PaymentProof(**{k: v for k, v in out["proof"].items() if k in allowed})
            return {"proof": proof, "data": out.get("data"), "status": out.get("status", 200), "gateway": out.get("gateway", {})}
        except Exception as exc:
            raise RuntimeError(f"Circle Gateway bridge returned invalid JSON: {proc.stdout!r}") from exc

    async def verify(self, proof: PaymentProof, expected_price: MicroUSDC) -> bool:
        if proof.amount != expected_price or proof.nonce in self._seen_nonces:
            return False
        if self.mode == "gateway_bridge" and self.bridge_cmd:
            ok = await self._verify_via_node_bridge(proof, expected_price)
        else:
            ok = True
        if ok:
            self._seen_nonces.add(proof.nonce)
        return ok

    async def _verify_via_node_bridge(self, proof: PaymentProof, expected_price: MicroUSDC) -> bool:
        payload = {"op": "verify", "proof": proof.__dict__, "expectedPrice": expected_price}
        proc = await asyncio.to_thread(
            subprocess.run,
            self.bridge_cmd,
            input=json.dumps(payload),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=True,
            timeout=60,
            env=os.environ.copy(),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Circle bridge verify failed: {proc.stderr.strip()}")
        out = json.loads(proc.stdout)
        return bool(out.get("ok", False))


class CompositeVerifier(PaymentGateway):
    def __init__(self, *gateways: PaymentGateway):
        self.gateways = gateways

    def payer(self) -> str:
        return self.gateways[0].payer()

    async def pay(self, quote: PaymentQuote) -> PaymentProof:
        return await self.gateways[0].pay(quote)

    async def verify(self, proof: PaymentProof, expected_price: MicroUSDC) -> bool:
        for gateway in self.gateways:
            if await gateway.verify(proof, expected_price):
                return True
        return False


def gateway_from_env(label: str, *, verifier: bool = False) -> PaymentGateway:
    mode = os.environ.get("PAYMENT_GATEWAY", "mock").lower()
    if mode == "circle":
        circle = CircleNanopaymentsGateway(label)
        if verifier:
            return CompositeVerifier(circle, MockGateway(f"{label}.fallback"))
        return circle
    return MockGateway(label)


def new_nonce() -> str:
    return secrets.token_hex(12)
