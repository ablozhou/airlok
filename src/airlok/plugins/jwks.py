"""Request-driven verification key refresh from one administrator-pinned source."""

import json
import ssl
import threading
import time

import jwt

LIMIT = 512 * 1024


def tls_context(cfg, root):
    return ssl.create_default_context(cafile=str(root / cfg.ca_file)) if cfg.ca_file else True


class KeySource:
    def __init__(self, cfg, root, *, spire=False):
        self._path = (
            root / cfg.bundle_file if spire else root / cfg.jwks_file if cfg.jwks_file else None
        )
        self._url = None if spire else cfg.jwks_url
        self._tls = tls_context(cfg, root) if self._url else True
        self._use = "jwt-svid" if spire else "sig"
        self._algorithms = {"RS256", "ES256", "PS256"} if spire else {cfg.algorithm}
        self._interval = cfg.refresh_seconds
        self._lock = threading.Lock()
        self._keys = self._read()
        self._expires = time.monotonic() + self._interval
        self._retry = 0

    def _load(self):
        if self._path:
            with self._path.open("rb") as stream:
                data = stream.read(LIMIT + 1)
        else:
            import httpx

            with httpx.Client(
                timeout=5, trust_env=False, follow_redirects=False, verify=self._tls
            ) as client:
                with client.stream(
                    "GET", self._url, headers={"Accept-Encoding": "identity"}
                ) as response:
                    if response.status_code != 200:
                        raise ValueError("JWKS unavailable")
                    data = bytearray()
                    for chunk in response.iter_bytes(chunk_size=8192):
                        data.extend(chunk)
                        if len(data) > LIMIT:
                            break
        if len(data) > LIMIT:
            raise ValueError("JWKS too large")
        return json.loads(data)["keys"]

    def _read(self):
        keys = {}
        for entry in self._load():
            if entry.get("use", "sig") != self._use:
                continue
            if "alg" in entry and entry["alg"] not in self._algorithms:
                continue
            kid = entry.get("kid")
            if (
                not isinstance(kid, str)
                or not kid
                or kid in keys
                or "d" in entry
                or entry.get("kty") not in ("RSA", "EC", "OKP")
                or "verify" not in entry.get("key_ops", ["verify"])
            ):
                raise ValueError("Invalid public verification key")
            key = jwt.PyJWK.from_dict(entry)
            if key.algorithm_name in self._algorithms:
                keys[kid] = key
        if not keys:
            raise ValueError("No matching public keys")
        return keys

    def snapshot(self, kid):
        if kid is not None and (not isinstance(kid, str) or not 1 <= len(kid) <= 512):
            raise ValueError("Invalid key ID")
        with self._lock:
            now = time.monotonic()
            expired = now >= self._expires
            if expired or (kid is not None and kid not in self._keys):
                if now >= self._retry:
                    self._retry = now + 5
                    self._keys = self._read()
                    self._expires = time.monotonic() + self._interval
                elif expired:
                    raise ValueError("Expired JWKS")
            return self._keys
