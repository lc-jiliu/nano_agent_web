from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = os.environ.copy()
ENV["PYTHONPATH"] = str(ROOT) + os.pathsep + ENV.get("PYTHONPATH", "")


def wait_for_port(port: int, timeout: float = 10.0) -> None:
    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"Port {port} did not open in time")


def _json_from_url(port: int, path: str) -> dict:
    code = (
        "import json, urllib.request; "
        f"print(json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:{port}{path}'))))"
    )
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=ENV,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=20,
        check=True,
    )
    return json.loads(res.stdout)


def test_demo_runs_end_to_end_with_dashboard_and_identity(tmp_path: Path) -> None:
    port = 4412
    env = {
        **ENV,
        "PORT": str(port),
        "POLICY_MODE": "learned",
        "POLICY_STATE_PATH": str(tmp_path / "policy_state.json"),
        "PAYMENT_GATEWAY": "circle",
        "CIRCLE_PAYMENT_MODE": "dry_run",
        "CIRCLE_WALLET_ADDRESS": "0x63fec7bb91423a2a4068177063bbdf2a6ccbcd31",
        "AGENT_RESEARCH_WALLET_ADDRESS": "0x5743e9a54e43f56953241fc54a5bd694228e617a",
    }
    server = subprocess.Popen(
        [sys.executable, "-m", "nano_agent_py.server"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        wait_for_port(port)
        proc = subprocess.run(
            [sys.executable, "-m", "nano_agent_py.demo", "--budget", "0.05", "--task", "Test task"],
            cwd=ROOT,
            env={**env, "TOOL_SERVER_URL": f"http://127.0.0.1:{port}"},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
            check=True,
        )
        assert "final answer" in proc.stdout
        assert "agent economy" in proc.stdout
        assert "agent identities" in proc.stdout
        assert "dashboard" in proc.stdout
        assert "economic actions" in proc.stdout
        assert "task.reward is an assumed external customer payment" in proc.stdout
        assert "verification spend" in proc.stdout

        economy = _json_from_url(port, "/economy")
        agent = economy["agents"][0]
        assert agent["earned"] > 0
        assert agent["spent"] > 0
        assert agent["net"] > 0
        assert agent["reputation"] >= 50
        assert agent["wallet"].lower() == "0x5743e9a54e43f56953241fc54a5bd694228e617a".lower()

        identities = _json_from_url(port, "/identities")
        main_identity = next(item for item in identities["agents"] if item["agent_id"] == "agent.main")
        research_identity = next(item for item in identities["agents"] if item["agent_id"] == "agent.research")
        assert main_identity["wallet"].lower() != research_identity["wallet"].lower()

        dash = _json_from_url(port, "/dashboard/state")
        assert dash["service_events"]
        assert dash["telemetry"]

        html = subprocess.run(
            [sys.executable, "-c", f"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:{port}/dashboard').status)"],
            cwd=ROOT,
            env=ENV,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
            check=True,
        )
        assert html.stdout.strip() == "200"
        assert Path(env["POLICY_STATE_PATH"]).exists()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
