import asyncio
import importlib.util
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import airlok
from airlok import SecurityError
from demos.business.app import create_demo_service
from demos.instrumentation.orders import OrderService

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/instrumentation.toml"


class InstrumentationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.toml"
        self.config = CONFIG.read_text().replace(
            'policy = "enterprise.toml"',
            f'policy = "{(ROOT / "config/enterprise.toml").as_posix()}"',
        )
        self.path.write_text(self.config)

    def test_config_and_decorator(self):
        @airlok.guard("orders.read")
        def read(order_id=1001):
            return order_id

        @airlok.guard("orders.refund", resource="order:{order_id}", budget_field="amount")
        def refund(order_id, amount):
            self.fail("Approval required")

        old = OrderService.read
        with self.assertRaises(SecurityError):
            read()
        with airlok.instrument(self.path):
            self.assertEqual(read(), 1001)
            self.assertEqual(OrderService().read(1001)["order"], 1001)
            with self.assertRaises(SecurityError):
                OrderService().read(order_id=1002)
            with airlok.caller("executor"):
                with self.assertRaisesRegex(SecurityError, "APPROVAL_REQUIRED"):
                    refund(1001, 100)
                with self.assertRaisesRegex(SecurityError, "ACTION_LIMIT_EXCEEDED"):
                    refund(1001, 1001)
                with self.assertRaises(SecurityError):
                    refund(1001, True)
        self.assertIs(OrderService.read, old)

    def test_descriptor_wildcard_and_async_isolation(self):
        self.path.write_text(
            self.config.replace("demos.instrumentation.orders", __name__)
            .replace("OrderService", "Example")
            .replace('method = "read"', 'method = "*"\nexclude = ["health"]')
        )

        async def check(identity):
            with airlok.caller(identity):
                await asyncio.sleep(0)
                return await Example().fetch(1001)

        async def gather():
            return await asyncio.gather(check("reader"), check("executor"), return_exceptions=True)

        with airlok.instrument(self.path):
            self.assertEqual(Example.static(1001), 1001)
            self.assertEqual(Example.class_method(1001), Example)
            self.assertTrue(Example().health())
            a, b = asyncio.run(gather())
            self.assertEqual(a, 1001)
            self.assertIsInstance(b, SecurityError)
            with self.assertRaises(SecurityError):
                Example.static(1002)

    def test_rollback_missing_instrumentor(self):
        self.path.write_text(
            self.config.replace("[instrumentation]", '[instrumentation]\ninstrumentors=["unknown"]')
        )
        old = OrderService.read
        with self.assertRaises(ValueError):
            with airlok.instrument(self.path):
                self.fail()
        self.assertIs(OrderService.read, old)

    def test_extension_lifecycle(self):
        self.path.write_text(
            self.config.replace("[instrumentation]", '[instrumentation]\ninstrumentors=["orders"]')
        )
        extension = Mock()
        ep = Mock()
        ep.name = "orders"
        ep.load.return_value.return_value = extension
        with patch("airlok.instrumentation.entry_points", return_value=[ep]) as discover:
            with airlok.instrument(self.path):
                discover.assert_called_once_with(group="airlok.instrumentors")
                extension.instrument.assert_called_once()
                extension.uninstrument.assert_not_called()
        extension.uninstrument.assert_called_once()

    def test_grant_debit(self):
        service, people = create_demo_service(
            self.path.parent, policy_path=ROOT / "config/enterprise.toml"
        )
        perms = [airlok.Permission("orders.read", "order:1001")]
        task = service.create_task(people["owner"], "demo", "read", perms, max_calls=1)
        child = service.delegate(
            people["owner"], task["grant_id"], people["reader"], perms, max_calls=1, max_units=0
        )
        self.path.write_text(
            self.config.replace("[instrumentation]", "[instrumentation]\ngrant_required=true")
        )
        with airlok.instrument(self.path, service=service):
            with self.assertRaisesRegex(SecurityError, "GRANT_REQUIRED"):
                OrderService().read(1001)
            with airlok.caller("reader", grant_id=child["grant_id"]):
                OrderService().read(1001)
                with self.assertRaisesRegex(SecurityError, "BUDGET_EXCEEDED"):
                    OrderService().read(1001)
        with service.store.connection() as conn:
            counts = conn.execute(
                "SELECT used_calls FROM grants WHERE task_id=?", (task["task_id"],)
            )
            self.assertEqual([row["used_calls"] for row in counts], [1, 1])

    def test_launcher(self):
        cmd = [sys.executable, "-m", "airlok"]
        env = dict(
            os.environ, PYTHONPATH=str(ROOT / "src"), AIRLOK_INSTRUMENTATION_CONFIG=str(self.path)
        )
        for prefix, value, ok in [
            ([], "1001", True),
            (["python"], "1002", False),
            (["run", "--", "python"], "1001", True),
        ]:
            proc = subprocess.run(
                cmd + prefix + ["-m", "demos.instrumentation", value],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode == 0, ok, proc.stderr)
            self.assertEqual(bool(proc.stdout), ok)
            if not ok:
                self.assertIn(b"POLICY_DENIED", proc.stderr)

    def test_short_script_launcher(self):
        from airlok.cli import main

        script = self.path.parent / "app.py"
        script.write_text(
            "import sys\nfrom demos.instrumentation.orders import OrderService\n"
            "assert sys.argv[1:] == ['--config', 'app.toml']\n"
            "OrderService().read(1002)\n"
        )
        for prefix in ([], ["python"]):
            with self.assertRaisesRegex(SecurityError, "POLICY_DENIED"):
                main(["--config", str(self.path), *prefix, str(script), "--config", "app.toml"])


class Example:
    async def fetch(self, order_id):
        return order_id

    @classmethod
    def class_method(cls, order_id):
        return cls

    @staticmethod
    def static(order_id):
        return order_id

    def health(self):
        return True


@unittest.skipUnless(
    all(importlib.util.find_spec(k) for k in ("httpx", "starlette", "jwt")), "Install sidecar"
)
class SidecarTests(unittest.TestCase):
    def setUp(self):
        from starlette.testclient import TestClient
        from airlok.adapters.sidecar import create_sidecar

        self.requests = []
        received = self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                received.append((self.path, self.headers))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            do_POST = do_GET

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = self.root / "sidecar.toml"
        self.port = server.server_port
        for file in ["enterprise.toml", "sidecar-iam.toml", "iam.local.toml"]:
            (self.root / file).write_bytes((ROOT / "config" / file).read_bytes())
        self.env = {
            "AIRLOK_" + k + "_TOKEN": secrets.token_urlsafe(32)
            for k in ["READER", "AGENT", "OWNER", "REVIEWER"]
        }
        self.cfg.write_text(
            (ROOT / "config/sidecar.toml").read_text().replace("8080", str(self.port))
        )
        self.client = TestClient(create_sidecar(self.cfg, environ=self.env))
        self.addCleanup(self.client.close)
        self.headers = {"Authorization": "Bearer " + self.env["AIRLOK_READER_TOKEN"]}

    def test_real_upstream(self):
        with self.client as c:
            res = c.get("/orders/1001", headers={**self.headers, "X-User": "owner"})
            self.assertEqual(res.json(), {"ok": True})
            self.assertEqual(c.get("/orders/1001").status_code, 401)
            self.assertEqual(c.get("/orders/1002", headers=self.headers).status_code, 403)
            self.assertEqual(c.get("/orders/1001?admin=1", headers=self.headers).status_code, 400)
            self.assertEqual(c.get("/orders/%31%30%30%31", headers=self.headers).status_code, 400)
            headers = {"Authorization": "Bearer " + self.env["AIRLOK_AGENT_TOKEN"]}
            res = c.post("/orders/1001/refund", headers=headers, json={"amount": 20})
            self.assertEqual(res.json()["error"], "APPROVAL_REQUIRED")
            self.assertEqual(
                c.post(
                    "/orders/1001/refund", headers=headers, json={"order_id": "other"}
                ).status_code,
                400,
            )
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn("Authorization", self.requests[0][1])
        self.assertNotIn("X-User", self.requests[0][1])

    def test_signed_dispatch(self):
        from starlette.testclient import TestClient
        from airlok.adapters.sidecar import create_sidecar
        from airlok.iam import IAM
        from airlok.connectors import FederatedConnector
        from functools import partial

        service, people = create_demo_service(self.root, policy_path=self.root / "enterprise.toml")
        iam = IAM.load(self.root / "iam.local.toml", service, environ=self.env)
        (self.root / "keys.json").write_text(json.dumps(iam.sts.public_jwks()))
        self.cfg.write_text(
            (ROOT / "config/sidecar-signed.toml")
            .read_text()
            .replace("8080", str(self.port))
            .replace("/var/lib/airlok/", "")
            .replace(
                'jwks_url = "https://airlok.example.org/.well-known/jwks.json"',
                'jwks_file = "keys.json"',
            )
        )
        tokens = []

        class Remote(FederatedConnector):
            tool_id = "orders.read"

            def validate(self, args):
                return args

            def execute_authenticated(self, ctx, args, *, access_token):
                tokens.append(access_token)
                return {"ok": True}

        service.connectors["orders.read"] = Remote()
        owner = people["owner"]
        task = service.create_task(
            owner, "demo", "read", [airlok.Permission("orders.read", "order:1001")]
        )
        action = service.propose(
            owner,
            task["task_id"],
            task["grant_id"],
            "orders.read",
            "order:1001",
            {},
            idempotency_key="op",
        )
        service.execute(
            owner,
            action["action_id"],
            token_provider=partial(iam.sts.exchange, self.env["AIRLOK_OWNER_TOKEN"]),
        )
        headers = {"Authorization": "Bearer " + tokens[0]}
        with TestClient(create_sidecar(self.cfg)) as c:
            self.assertEqual(c.get("/orders/1001", headers=self.headers).status_code, 401)
            self.assertEqual(c.get("/orders/1002", headers=headers).status_code, 403)
            self.assertEqual(c.get("/orders/1001", headers=headers).status_code, 200)
        with TestClient(create_sidecar(self.cfg)) as c:
            self.assertEqual(
                c.get("/orders/1001", headers=headers).json()["error"], "DISPATCH_REPLAY"
            )
        self.assertEqual(len(self.requests), 1)
