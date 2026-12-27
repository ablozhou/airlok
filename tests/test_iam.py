import importlib.util
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import ANY, patch
from urllib.parse import parse_qs

from airlok.cli import main
from airlok.iam import IAM, IAMConfig
from airlok.models import SecurityError
from demos.business.app import create_demo_service

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/iam.example.toml"
POLICY = ROOT / "config/enterprise.toml"


class ConfigTests(unittest.TestCase):
    def test_schema_and_install_allowlist(self):
        cfg = IAMConfig.load(CONFIG)
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertEqual(main(["iam", "install", str(CONFIG)]), 0)
            self.assertEqual(
                run.call_args.args[0][1:], ["-m", "pip", "install", *cfg.requirements()]
            )
        for changes in (
            {"plugin": "evil"},
            {"sts": None, "oauth": None, "spire": None},
            {"sts": {**cfg.sts.model_dump(), "endpoint": "http://untrusted"}},
            {"spire": {**cfg.spire.model_dump(), "trust_domain": "another.org"}},
            {"oauth": {**cfg.oauth.model_dump(), "bindings": cfg.oauth.bindings * 2}},
        ):
            with self.assertRaises(ValueError):
                IAMConfig.model_validate({**cfg.model_dump(), **changes})


@unittest.skipUnless(
    all(importlib.util.find_spec(m) for m in ("jwt", "httpx")), "Install iam extra"
)
class FederationTests(unittest.TestCase):
    def setUp(self):
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.jwt = jwt
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "iam.toml"
        self.path.write_text(CONFIG.read_text())
        self.service, self.people = create_demo_service(self.root, policy_path=POLICY)
        self.env = {
            "AIRLOK_STS_SECRET": "sensitive",
            "AIRLOK_POLICY_FILE": str(POLICY),
            "AIRLOK_IAM_FILE": str(self.path),
            "AIRLOK_STATE_DIR": str(self.root),
        }
        self.keys = {}
        for kid, name, use in (
            ("k", "realm-public.json", "sig"),
            ("s", "spire-bundle.json", "jwt-svid"),
        ):
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self.keys[kid] = key
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
            jwk.update(kid=kid, use=use, alg="RS256")
            (self.root / name).write_text(json.dumps({"keys": [jwk]}))
        self.iam = IAM.load(self.path, self.service, environ=self.env)
        now = int(time.time())
        self.parent = dict(
            iss="https://id.example.org/realms/airlok",
            aud="airlok",
            azp="portal",
            typ="Bearer",
            iat=now,
            exp=now + 250,
            sub="employee-1",
            jti="t1",
            scope="orders.read",
        )
        self.svid = dict(
            aud="airlok-agents", sub="spiffe://example.org/agents/refund", exp=now + 100
        )
        self.child = dict(self.parent, aud="orders-service", exp=now + 100, jti="t2")

    def sign(self, claims, kid="k", typ="JWT"):
        return self.jwt.encode(
            claims, self.keys[kid], algorithm="RS256", headers={"kid": kid, "typ": typ}
        )

    def test_authentication(self):
        self.assertEqual(self.iam.authenticate(self.sign(self.parent)), self.people["owner"])
        self.assertEqual(self.iam.authenticate(self.sign(self.svid, "s")), self.people["executor"])
        for token in (
            self.sign(dict(self.parent, typ="ID")),
            self.sign(dict(self.parent, azp="bad")),
            self.sign(self.svid),
            self.sign(dict(self.svid, aud="other"), "s"),
            self.sign(dict(self.svid, sub="spiffe://evil/agents/refund"), "s"),
            self.sign(dict(self.svid, exp=1), "s"),
            self.sign(self.svid, "s", "at+jwt"),
        ):
            with self.assertRaises(SecurityError):
                self.iam.authenticate(token)

    def test_pinned_https_rotation(self):
        import httpx
        import json

        cfg = (
            CONFIG.read_text()
            .split("[spire]")[0]
            .replace(
                'jwks_file = "realm-public.json"', 'jwks_url = "https://keys.example.org/keys"'
            )
        )
        self.path.write_text(cfg)
        calls = []
        data = json.loads((self.root / "realm-public.json").read_text())

        def fetch(req):
            calls.append(str(req.url))
            return httpx.Response(200, json=data)

        client = httpx.Client
        with patch(
            "httpx.Client",
            side_effect=lambda **kw: client(transport=httpx.MockTransport(fetch), **kw),
        ):
            iam = IAM.load(self.path, self.service)
            self.keys["new"] = self.keys["s"]
            data["keys"] = [
                dict(
                    json.loads((self.root / "spire-bundle.json").read_text())["keys"][0],
                    kid="new",
                    use="sig",
                )
            ]
            self.assertEqual(iam.authenticate(self.sign(self.parent, "new")), self.people["owner"])
            for kid in ("k", "s"):
                with self.assertRaises(SecurityError):
                    iam.authenticate(self.sign(self.parent, kid))
            self.assertEqual(calls, ["https://keys.example.org/keys"] * 2)

    def test_file_refresh_failure_and_recovery(self):
        source = self.iam.providers[0]._key_source
        path = self.root / "realm-public.json"
        original = path.read_text()
        path.write_text('{"keys":[]}')
        token = self.sign(self.parent)
        with patch("airlok.plugins.jwks.time.monotonic", return_value=source._expires + 1) as clock:
            with self.assertRaises(SecurityError):
                self.iam.authenticate(token)
            path.write_text(original)
            with self.assertRaises(SecurityError):
                self.iam.authenticate(token)
            clock.return_value += 6
            self.assertEqual(self.iam.authenticate(token), self.people["owner"])

    def test_change_provider_only(self):
        from airlok.plugins.local_sts import LocalSTS
        from airlok.plugins.federation import EnterpriseSTS

        self.assertFalse((self.root / "sts.key").exists())
        self.path.write_text(
            CONFIG.read_text().replace('provider = "external"', 'provider = "local"')
        )
        local = IAM.load(self.path, self.service, environ={})
        self.assertIsInstance(local.sts, LocalSTS)
        self.assertEqual(len(IAMConfig.load(self.path).requirements()), 1)
        limit = int(time.time()) + 15
        token = self.sign(dict(self.parent, exp=limit))
        self.assertEqual(
            local.sts._subject_expiry(token, self.people["owner"], ["orders.read"]), limit
        )
        with self.assertRaises(SecurityError):
            local.sts._subject_expiry(token, self.people["owner"], ["orders.refund"])
        self.assertEqual(
            local.sts._subject_expiry(
                self.sign(self.svid, "s"), self.people["executor"], ["orders.refund"]
            ),
            self.svid["exp"],
        )
        self.path.write_text(CONFIG.read_text())
        with self.assertRaises(ValueError):
            IAM.load(self.path, self.service, environ={})
        self.assertIsInstance(
            IAM.load(self.path, self.service, environ=self.env).sts, EnterpriseSTS
        )

    def test_generic_access_token_and_missing_secret(self):
        with self.assertRaises(ValueError):
            IAM.load(self.path, self.service, environ={})
        self.path.write_text(CONFIG.read_text().replace('"keycloak"', '"jwt"').split("[spire]")[0])
        iam = IAM.load(self.path, self.service, environ={})
        self.assertIsNone(iam.sts)
        self.assertEqual(
            iam.authenticate(self.sign(self.parent, typ="at+jwt")), self.people["owner"]
        )
        with self.assertRaises(SecurityError):
            iam.authenticate(self.sign(self.parent))

    def test_exchange(self):
        import httpx
        from airlok.plugins.federation import ACCESS

        token = self.sign(self.parent)
        exchange = self.iam.sts.exchange
        calls = []

        def handle(req):
            calls.append(req)
            return httpx.Response(
                200,
                json=dict(
                    access_token=self.sign(self.child),
                    issued_token_type=ACCESS,
                    token_type="Bearer",
                ),
            )

        client = httpx.Client
        with patch(
            "httpx.Client",
            side_effect=lambda **kw: client(transport=httpx.MockTransport(handle), **kw),
        ):
            for who, tool, subject in (
                ("executor", "orders.read", token),
                ("owner", "orders.refund", token),
                ("owner", "orders.read", self.sign(dict(self.parent, scope="other"))),
            ):
                with self.assertRaises(SecurityError):
                    exchange(subject, principal=self.people[who], tool=tool)
            self.assertFalse(calls)
            self.assertEqual(
                exchange(token, principal=self.people["owner"], tool="orders.read"),
                self.sign(self.child),
            )
            self.assertEqual(parse_qs(calls[0].content.decode())["subject_token"], [token])
            self.assertTrue(calls[0].headers["Authorization"].startswith("Basic "))
            for change in (
                dict(scope="orders.read admin"),
                dict(aud=["orders-service", "other"]),
                dict(sub="other"),
                dict(exp=self.parent["exp"] + 1),
                dict(iss="https://evil"),
            ):
                with (
                    patch.dict(self.child, change),
                    self.assertRaisesRegex(SecurityError, "TOKEN_EXCHANGE_FAILED"),
                ):
                    exchange(token, principal=self.people["owner"], tool="orders.read")

    @unittest.skipUnless(
        all(importlib.util.find_spec(m) for m in ("fastapi", "uvicorn")), "Install http"
    )
    def test_gateway(self):
        from fastapi.testclient import TestClient
        from demos.http_gateway import app_factory, GatewayConfigurationError

        with self.assertRaises(GatewayConfigurationError):
            app_factory({**self.env, "AIRLOK_IAM_FILE": "missing.toml"})
        with TestClient(app_factory(self.env)) as client:
            body = dict(
                project_id="demo",
                title="test",
                permissions=[dict(tool="orders.read", resource="order:1001")],
            )
            for token, status in (
                (self.sign(self.parent), 201),
                (self.sign(self.svid, "s"), 403),
                ("x" * 32, 401),
            ):
                resp = client.post(
                    "/v1/tasks", json=body, headers={"Authorization": "Bearer " + token}
                )
                self.assertEqual(resp.status_code, status)

    @unittest.skipUnless(importlib.util.find_spec("fastapi"), "Install http")
    def test_authorized_connector_only_and_replay(self):
        from fastapi.testclient import TestClient
        from airlok.adapters.http import create_app
        from airlok.connectors import FederatedConnector
        from airlok.models import Permission

        received = []

        class Remote(FederatedConnector):
            tool_id = "orders.read"

            def validate(self, arguments):
                return {}

            def execute_authenticated(self, context, arguments, *, access_token):
                received.append(access_token)
                return {"ok": True}

        self.service.connectors["orders.read"] = Remote()
        owner = self.people["owner"]
        task = self.service.create_task(
            owner, "demo", "read", [Permission("orders.read", "order:1001")]
        )
        app = create_app(self.service, authenticator=self.iam, sts=self.iam.sts)
        parent = self.sign(self.parent)
        with TestClient(app) as client, patch.object(self.iam.sts, "exchange") as exchange:
            for i, status in enumerate(("SUCCEEDED", "FAILED")):
                action = self.service.propose(
                    owner,
                    task["task_id"],
                    task["grant_id"],
                    "orders.read",
                    "order:1001",
                    {},
                    idempotency_key=f"call-{i}",
                )
                url = "/v1/actions/" + action["action_id"] + "/execute"
                exchange.return_value = "downstream-secret"
                if i:
                    exchange.side_effect = SecurityError("TOKEN_EXCHANGE_FAILED")
                for _ in range(2):
                    response = client.post(url, headers={"Authorization": "Bearer " + parent})
                    self.assertEqual(response.json()["status"], status)
                    self.assertNotIn("downstream-secret", response.text)
                    self.assertNotIn(parent, response.text)
                self.assertEqual(exchange.call_count, i + 1)
                exchange.assert_called_with(parent, tool="orders.read", principal=owner, permit=ANY)
                self.assertEqual(received, ["downstream-secret"])
