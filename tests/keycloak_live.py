"""Run explicitly with python -m tests.keycloak_live. Uses an ephemeral Compose project."""

from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import json
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import tempfile
import time
import uuid

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from airlok.iam import IAM
from demos.business.app import create_demo_service

ROOT = Path(__file__).resolve().parents[1]
ISSUER = "https://127.0.0.1:18443/realms/airlok"
OIDC = ISSUER + "/protocol/openid-connect"


def fixture(root):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=2))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    (root / "test.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root / "test.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    portal, secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)

    def audience(target):
        return dict(
            name=target,
            protocol="openid-connect",
            protocolMapper="oidc-audience-mapper",
            config={"included.client.audience": target, "access.token.claim": "true"},
        )

    def client(name, password, lifetime, target):
        return dict(
            clientId=name,
            protocol="openid-connect",
            enabled=True,
            publicClient=False,
            clientAuthenticatorType="client-secret",
            secret=password,
            standardFlowEnabled=False,
            serviceAccountsEnabled=name == "portal",
            defaultClientScopes=["orders.read"],
            optionalClientScopes=[],
            attributes={
                "access.token.lifespan": str(lifetime),
                "standard.token.exchange.enabled": str(name == "airlok").lower(),
            },
            protocolMappers=[
                audience(target),
                dict(
                    name="subject",
                    protocol="openid-connect",
                    protocolMapper="oidc-sub-mapper",
                    config={"access.token.claim": "true"},
                ),
            ],
        )

    subject = str(uuid.uuid4())
    realm = dict(
        realm="airlok",
        enabled=True,
        accessTokenLifespan=300,
        clientScopes=[
            dict(
                name="orders.read",
                protocol="openid-connect",
                attributes={"include.in.token.scope": "true"},
            )
        ],
        clients=[
            client("portal", portal, 300, "airlok"),
            client("airlok", secret, 60, "orders-service"),
            dict(clientId="orders-service", protocol="openid-connect", bearerOnly=True),
        ],
        users=[
            dict(
                id=subject,
                username="service-account-portal",
                enabled=True,
                serviceAccountClientId="portal",
            )
        ],
    )
    (root / "airlok-realm.json").write_text(json.dumps(realm))
    for f in root.iterdir():
        f.chmod(0o644)
    config = (ROOT / "config/iam.example.toml").read_text()
    config = config[: config.index("[spire]")] + config[config.index("[sts]") :]
    config = config.replace("https://id.example.org/realms/airlok", ISSUER).replace(
        "employee-1", subject
    )
    config = config.replace(
        'jwks_file = "realm-public.json"', f'jwks_url = "{OIDC}/certs"\nca_file = "test.crt"'
    )
    (root / "iam.toml").write_text(config)
    return portal, secret


def run(root, portal, secret):
    tls = ssl.create_default_context(cafile=str(root / "test.crt"))
    with httpx.Client(verify=tls, trust_env=False, timeout=5) as client:
        for _ in range(90):
            try:
                if client.get(OIDC + "/certs").status_code == 200:
                    break
            except httpx.TransportError:
                pass
            time.sleep(2)
        else:
            raise RuntimeError("Keycloak readiness timed out")
        token = (
            client.post(
                OIDC + "/token", auth=("portal", portal), data={"grant_type": "client_credentials"}
            )
            .raise_for_status()
            .json()["access_token"]
        )
    service, people = create_demo_service(root, policy_path=ROOT / "config/enterprise.toml")
    iam = IAM.load(root / "iam.toml", service, environ={"AIRLOK_STS_SECRET": secret})
    principal = iam.authenticate(token)
    if principal != people["owner"] or not iam.sts.exchange(
        token, tool="orders.read", principal=principal
    ):
        raise RuntimeError("Unexpected identity or missing access token")
    print("Keycloak authentication and RFC 8693 exchange passed")


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        portal, secret = fixture(root)
        env = dict(os.environ, AIRLOK_KC_DIR=root.as_posix())
        cmd = [
            "docker",
            "compose",
            "-p",
            "airlok-test-" + uuid.uuid4().hex[:10],
            "-f",
            str(ROOT / "deploy/keycloak/compose.yaml"),
        ]
        subprocess.run(cmd + ["config", "--quiet"], check=True, env=env)
        subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, check=True, env=env)
        try:
            subprocess.run(cmd + ["up", "-d"], check=True, env=env)
            run(root, portal, secret)
        finally:
            subprocess.run(cmd + ["down", "-v"], check=True, env=env)


if __name__ == "__main__":
    main()
