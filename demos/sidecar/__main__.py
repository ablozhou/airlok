"""Run a loopback-only HTTP service behind a real Airlok sidecar."""

from contextlib import contextmanager
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time

import httpx
import uvicorn

from airlok import Permission
from airlok.adapters.sidecar import create_sidecar
from airlok.connectors import FederatedConnector
from airlok.iam import IAM
from demos.business.app import create_demo_service

CONFIG = Path(__file__).resolve().parents[2] / "config"


@contextmanager
def servers(directory, iam):
    calls = []

    class OrdersHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"order_id":1001,"status":"open"}')

        def log_message(self, *args):
            pass

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), OrdersHandler) as upstream,
        socket.socket() as listener,
    ):
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        (directory / "keys.json").write_text(json.dumps(iam.sts.public_jwks()))
        config = directory / "inbound.toml"
        config.write_text(f"""[sidecar]
policy = "enterprise.toml"
project = "demo"
listen_port = {port}
upstream_port = {upstream.server_port}
state_file = "replay.sqlite"
[sidecar.signed]
issuer = "https://airlok.example.org"
audience = "orders-service"
jwks_file = "keys.json"
[[sidecar.routes]]
method = "GET"
path = "/orders/{{order_id}}"
action = "orders.read"
resource = "order:{{order_id}}"
""")
        app = create_sidecar(config)
        proxy = uvicorn.Server(
            uvicorn.Config(app, ws="none", log_level="error", access_log=False, proxy_headers=False)
        )
        worker = threading.Thread(target=upstream.serve_forever, daemon=True)
        sidecar = threading.Thread(target=proxy.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        sidecar.start()
        try:
            until = time.monotonic() + 10
            while not proxy.started:
                if not sidecar.is_alive() or time.monotonic() > until:
                    raise RuntimeError("Sidecar did not start")
                time.sleep(0.02)
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                yield client, calls
        finally:
            proxy.should_exit = True
            upstream.shutdown()
            worker.join(timeout=5)
            sidecar.join(timeout=5)


class ReadOrder(FederatedConnector):
    tool_id = "orders.read"

    def __init__(self):
        self.client = None
        self.statuses = []

    def validate(self, arguments):
        if arguments:
            raise ValueError("No request body expected")
        return {}

    def execute_authenticated(self, context, arguments, *, access_token):
        headers = {"Authorization": "Bearer " + access_token}
        # Negative controls are confined to this temporary local fixture.
        wrong = self.client.get("/orders/1002", headers=headers)
        allowed = self.client.get("/orders/1001", headers=headers)
        replay = self.client.get("/orders/1001", headers=headers)
        self.statuses = [r.status_code for r in (wrong, allowed, replay)]
        return allowed.raise_for_status().json()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("enterprise.toml", "iam.local.toml"):
            (root / name).write_bytes((CONFIG / name).read_bytes())
        service, people = create_demo_service(root, policy_path=root / "enterprise.toml")
        tool = ReadOrder()
        service.connectors[tool.tool_id] = tool
        env = {
            "AIRLOK_" + name + "_TOKEN": secrets.token_urlsafe(32)
            for name in ("OWNER", "AGENT", "READER", "REVIEWER")
        }
        iam = IAM.load(root / "iam.local.toml", service, environ=env)
        token = env["AIRLOK_READER_TOKEN"]
        reader = iam.authenticate(token)
        permissions = [Permission(tool.tool_id, "order:1001")]
        task = service.create_task(people["owner"], "demo", "Read one order", permissions)
        grant = service.delegate(
            people["owner"], task["grant_id"], reader, permissions, max_calls=1, max_units=0
        )
        action = service.propose(
            reader,
            task["task_id"],
            grant["grant_id"],
            tool.tool_id,
            "order:1001",
            {},
            idempotency_key="read-1001",
        )
        with servers(root, iam) as (client, calls):
            tool.client = client
            direct = client.get("/orders/1001", headers={"Authorization": "Bearer " + token})
            result = service.execute(
                reader, action["action_id"], token_provider=partial(iam.sts.exchange, token)
            )
            statuses = [direct.status_code, *tool.statuses]
            if (
                statuses != [401, 403, 200, 403]
                or calls != ["/orders/1001"]
                or result["status"] != "SUCCEEDED"
            ):
                raise RuntimeError(f"Unexpected dispatch: {statuses}, upstream calls={len(calls)}")
            for label, status in zip(
                ["Identity token only", "Wrong resource", "Signed dispatch", "Replay"], statuses
            ):
                print(f"{label}: HTTP {status}")
            print("Upstream calls:", len(calls))


if __name__ == "__main__":
    main()
