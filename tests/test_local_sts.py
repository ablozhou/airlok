import importlib.util
import secrets
import tempfile
import unittest
from functools import partial
from pathlib import Path

from airlok.connectors import FederatedConnector
from airlok.iam import IAM
from airlok.models import Permission, SecurityError
from demos.business.app import create_demo_service

ROOT = Path(__file__).resolve().parents[1]


class Orders(FederatedConnector):
    tool_id = "orders.read"

    def __init__(self):
        self.tokens = []

    def validate(self, arguments):
        return {}

    def execute_authenticated(self, context, arguments, *, access_token):
        self.tokens.append(access_token)
        return {"ok": True}


@unittest.skipUnless(importlib.util.find_spec("jwt"), "Install identity")
class LocalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "iam.toml"
        self.path.write_text((ROOT / "config/iam.local.toml").read_text())
        self.s, people = create_demo_service(self.root, policy_path=ROOT / "config/enterprise.toml")
        self.reader = people["reader"]
        self.remote = Orders()
        self.s.connectors[self.remote.tool_id] = self.remote
        self.env = {
            "AIRLOK_" + name + "_TOKEN": secrets.token_urlsafe(32)
            for name in ("OWNER", "READER", "AGENT", "REVIEWER")
        }
        self.iam = IAM.load(self.path, self.s, environ=self.env)
        self.token = self.env["AIRLOK_READER_TOKEN"]
        self.provide = partial(self.iam.sts.exchange, self.token)
        permissions = [Permission("orders.read", "order:1001")]
        self.task = self.s.create_task(people["owner"], "demo", "read", permissions)
        self.grant = self.s.delegate(
            people["owner"],
            self.task["grant_id"],
            self.reader,
            permissions,
            max_calls=1,
            max_units=0,
            ttl_seconds=30,
        )
        self.action = self.s.propose(
            self.reader,
            self.task["task_id"],
            self.grant["grant_id"],
            "orders.read",
            "order:1001",
            {},
            idempotency_key="read",
        )["action_id"]

    def test_delegated_dispatch(self):
        import jwt

        prepared = self.s.prepare(self.reader, self.action)
        args = dict(tool="orders.read", principal=self.reader, permit=prepared["permit"])
        with self.assertRaises(SecurityError):
            self.provide(**args)
        for _ in range(2):
            result = self.s.execute(self.reader, self.action, token_provider=self.provide)
            self.assertEqual(result["status"], "SUCCEEDED")
        with self.assertRaises(SecurityError):
            self.provide(**args)
        self.assertEqual(len(self.remote.tokens), 1)
        token = self.remote.tokens[0]
        self.assertNotIn(token, str(result))
        with self.assertRaises(SecurityError):
            self.iam.authenticate(token)
        keys = self.iam.sts.public_jwks()
        self.assertNotIn("d", keys["keys"][0])
        self.assertEqual(keys, IAM.load(self.path, self.s, environ=self.env).sts.public_jwks())
        key = jwt.PyJWK.from_dict(keys["keys"][0])
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["EdDSA"],
            issuer="https://airlok.example.org",
            audience="orders-service",
        )
        self.assertEqual(jwt.get_unverified_header(token)["typ"], "at+jwt")
        self.assertEqual(claims["sub"], "alice")
        self.assertEqual(claims["client_id"], "reader-worker")
        self.assertEqual(claims["grant_id"], self.grant["grant_id"])
        self.assertEqual(claims["parent_grant_id"], self.task["grant_id"])
        self.assertEqual(claims["resource"], "order:1001")
        self.assertEqual(claims["scope"], "orders.read")
        self.assertEqual(claims["delegation_depth"], 0)
        self.assertLessEqual(claims["exp"], self.grant["expires_at"])

    def test_wrong_subject(self):
        provider = partial(self.iam.sts.exchange, self.env["AIRLOK_OWNER_TOKEN"])
        self.assertEqual(
            self.s.execute(self.reader, self.action, token_provider=provider)["status"], "FAILED"
        )
        self.assertFalse(self.remote.tokens)

    def test_automatic_rotation_and_overlap(self):
        self.path.write_text(
            self.path.read_text().replace("[sts.local]", "[sts.local]\nrotation_seconds = 3600")
        )
        self.s.clock = lambda: 7199
        sts = IAM.load(self.path, self.s, environ=self.env).sts
        first = sts.public_jwks()["keys"][0]
        self.s.clock = lambda: 7201
        keys = sts.public_jwks()["keys"]
        self.assertEqual(keys[1], first)
        self.assertNotEqual(keys[0]["kid"], first["kid"])
        self.assertEqual(
            IAM.load(self.path, self.s, environ=self.env).sts.public_jwks()["keys"], keys
        )
        self.s.clock = lambda: 7261
        self.assertEqual(sts.public_jwks()["keys"], keys[:1])

    def test_bad_configuration(self):
        with self.assertRaises(ValueError):
            IAM.load(self.path, self.s, environ={})
        self.path.write_text(self.path.read_text().replace("sts.key", "signing.key"))
        with self.assertRaises(ValueError):
            IAM.load(self.path, self.s, environ=self.env)

    @unittest.skipUnless(
        all(importlib.util.find_spec(m) for m in ("fastapi", "httpx")), "Install http and test"
    )
    def test_public_jwks_and_gateway(self):
        from airlok.adapters.http import create_app
        from fastapi.testclient import TestClient

        with TestClient(create_app(self.s, authenticator=self.iam, sts=self.iam.sts)) as client:
            self.assertEqual(
                client.get("/.well-known/jwks.json").json(), self.iam.sts.public_jwks()
            )
            response = client.post(
                "/v1/actions/" + self.action + "/execute",
                headers={"Authorization": "Bearer " + self.token},
            )
            self.assertEqual(response.json()["status"], "SUCCEEDED")
            self.assertNotIn(self.remote.tokens[0], response.text)
