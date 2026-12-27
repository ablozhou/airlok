# IAM adapters and token exchange

![IAM and token issuance](imgs/iam-architecture.svg)

## 1. Choose the trust boundaries

Use [iam.example.toml](../config/iam.example.toml) alongside the [authorization policy](../config/enterprise.toml). Keep these files and verification keys under administrator control. The policy remains authoritative for identities, permissions, delegation, approval and budgets. An IAM binding maps a verified identity to a policy alias. Never map a shared workload to an unrestricted human account.

| Section | Function | Required inputs |
| --- | --- | --- |
| `[oauth]` | Keycloak or JWT access token authentication | Issuer, audience, public JWKS and exact subject/client bindings |
| `[spire]` | Offline SPIRE JWT-SVID authentication | Trust domain, audience, public SPIFFE bundle and exact SPIFFE ID bindings |
| `[local_tokens]` | Standalone authentication | Policy aliases mapped to environment variable names |
| `[sts.local]` | Embedded signing after authorized dispatch | Separate Ed25519 key, issuer and tool routes |
| `[sts.external]` | Connector-side RFC 8693 exchange | OAuth input, HTTPS endpoint, confidential client, public JWKS and tool routes |

At least one authentication provider is required. Use local_tokens alone or enable OAuth, SPIRE or both. A request uses one Bearer credential. This does not establish simultaneous human and workload authentication. Use separate keys and audiences. A JWT-SVID alone cannot act as the OAuth subject for the external STS client.

### 1.1. Switch issuers

In [the hybrid example](../config/iam.example.toml), set `provider = "local"` or `provider = "external"` under `[sts]`. Both share routes and max_lifetime. Restart the gateway after changing configuration. Only the selected issuer loads signing material or STS credentials. Incoming identity providers remain active independently. Configure downstream trust for the selected issuer before switching. There is no automatic failover. Legacy flat external settings under [sts] still select external. Omitting [sts] disables token exchange.

For standalone operation copy [iam.local.toml](../config/iam.local.toml) to a private directory. Provide a unique, random, single-line ASCII credential of at least 32 characters for every listed environment variable. Set the HTTPS issuer and a persistent key_file path, relative to the IAM file or absolute. First start creates a raw Ed25519 key when absent. Keep the directory private, use a writable persistent volume for initial provisioning and keep the key separate from signing.key. All replicas of one issuer need the same key. Do not store it in a container image. Replacing it requires coordinating downstream trust and allowing old tokens to expire. The optional rotation mode also publishes the previous public key during overlap.

### 1.2. Verify a local token

Pin the issuer and the gateway's `GET /.well-known/jwks.json` URL in the downstream service. Select the public key by kid, require EdDSA, typ at+jwt, the expected audience, issuer, expiration and the exact tool, scope, tenant, project and resource. Verify the action binding before effects. The action_digest hashes Airlok's canonical action specification, not the HTTP body. Enforce operation idempotency using issuer and jti. Offline verification cannot detect subsequent revocation or prevent replay by itself.

The subject identifies the root grant owner. The actor identifies the current principal by its Airlok key. The issuer bounds expiration by the input credential when exp exists, the permit, all grants and max_lifetime. The token is terminal (delegation_depth zero). Agent-to-agent delegation continues through the grant API. The embedded issuer has no public OAuth token endpoint.

## 2. Configure and install

Copy the example outside the repository and replace placeholder values. Public key files resolve relative to the IAM file. Supply the client secret through the named environment variable using a secret manager. Do not put tokens or private keys in TOML, tool arguments or images.

```powershell
python -m pip install -e ".[http]"
$env:AIRLOK_POLICY_FILE = "config/enterprise.toml"
$env:AIRLOK_IAM_FILE = "C:\airlok-config\iam.toml"
python -m airlok iam validate $env:AIRLOK_IAM_FILE
python -m airlok iam install $env:AIRLOK_IAM_FILE
python -m demos.http_gateway
```

Validation checks the schema offline. Installation runs pip in the current environment with a fixed dependency list selected by the sections. It never installs servers or arbitrary packages from TOML. For prebuilt images install `.[http,iam]` at build time. Mount the IAM file and public keys read-only at runtime. The gateway checks bindings, key files and required secrets at startup. Missing or invalid IAM settings stop startup when the variable is set. Unset it to retain the original static-token demo. Terminate TLS before sending Bearer credentials.

For a custom host, construct the service with a configured policy and trusted connectors, then wire the adapters explicitly.

```python
from airlok.iam import IAM
from airlok.adapters.http import create_app

iam = IAM.load("iam.toml", service)
app = create_app(service, authenticator=iam, delegates=iam.delegates, sts=iam.sts)
```

The demo uses simulated local order connectors. Its configured policy must define owner, reader, executor and reviewer. The delegates list only registers target aliases. Calling workloads still need tasks.delegate and the requested permissions. The parent grant must allow another hop.

## 3. Provider profiles

- Keycloak requires a realm issuer, matching audience, payload typ Bearer and azp or client_id. Use the actual subject identifier. The generic jwt profile requires header typ at+jwt or application/at+jwt. Both require iss, aud, sub, iat, exp and jti. The default lifetime limit is 900 seconds. Configure the intended API audience and grant only the application roles appropriate to the subject/client pair. Token roles and scopes do not automatically become Airlok permissions.
- SPIRE requires a trusted SPIFFE bundle with use jwt-svid and keyed RS256, ES256 or PS256 public keys. A missing token kid is supported with one eligible key. The workload obtains its own JWT-SVID from SPIRE. Airlok checks the signature, audience, expiration and exact bound SPIFFE ID. No live Workload API subscription, X.509-SVID or mTLS is provided.
- Choose either jwks_file or a pinned HTTPS jwks_url for each OAuth and external STS trust source. Use ca_file for a private CA. These sources and the SPIRE bundle reload on demand after refresh_seconds (default 300). Unknown key IDs trigger an early reload with a five-second cooldown. Expired caches fail closed when refresh fails. No token-supplied URL is used.

Set rotation_seconds = 86400 under [sts.local] to roll keys on demand in UTC time buckets. The interval must exceed max_lifetime and be at least one hour. Each bucket gets a numbered key file. The previous public key stays in JWKS for max_lifetime seconds after a boundary. Securely retire expired private files operationally. Let existing tokens expire before changing rotation mode or interval.

## 4. Exchange only for trusted downstream connectors

Implement airlok.connectors.FederatedConnector with validate and execute_authenticated(context, arguments, *, access_token). Use that token only with the configured downstream API over TLS. Never log, persist or return it. Local Connector implementations receive no token. The gateway supplies a request-local exchange callback. SDK hosts may pass token_provider to service.execute or dispatch.

```python
from functools import partial

principal = iam.authenticate(subject_token)
result = service.execute(
    principal, action_id, token_provider=partial(iam.sts.exchange, subject_token)
)
```

Airlok verifies the execution permit, grant chain, current policy, approval and budget before exchange. A missing provider blocks federated dispatch. An exchange rejected after dispatch consumes the recorded call and units, marks the attempt FAILED and skips the business connector. The same action will not retry automatically.

For external exchange configure a confidential client with client_secret_basic and standard token exchange. The input token must include all route scopes. For Keycloak include the requesting client in the input audience and configure client scopes and audience mappers to return exactly the route scopes and a single target audience. Disable unrelated default scopes for this profile. The STS must issue signed JWT access tokens with the same subject, trusted issuer and an expiration no later than the input token and within the configured lifetime. Opaque tokens and subject remapping are unsupported.

The route limits OAuth scopes and audience. An external bearer token does not carry Airlok's complete grant chain, resource constraints, remaining budget or revocation state. Keep tokens inside trusted connectors and enforce resource restrictions downstream. Do not expose the exchange client as a public token vending endpoint.

### Connector dispatch

![Connector dispatch](imgs/connector-dispatch.svg)

### Enterprise token exchange

The agent submits its own identity token and grant ID when it proposes an action. On execution, Airlok consumes an internal permit before exchanging the identity token for a scoped access token. Only the connector receives the downstream token.

![Agent, gateway, policy engine, enterprise STS, connector and microservice](imgs/enterprise-token-exchange.svg)

## 5. Live Keycloak check

Install `.[http,iam]` and run `python -m tests.keycloak_live` from the repository root with Docker Compose and localhost port 18443 available. The development fixture generates temporary TLS material, clients and realm, then tests client credentials, HTTPS JWKS verification and token exchange before tearing down its isolated project.

## 6. References

- [RFC 8693](https://www.rfc-editor.org/rfc/rfc8693.html)
- [Keycloak token exchange](https://www.keycloak.org/securing-apps/token-exchange)
- [JWT-SVID](https://github.com/spiffe/spiffe/blob/main/standards/JWT-SVID.md)
- [SPIFFE bundle](https://github.com/spiffe/spiffe/blob/main/standards/SPIFFE_Trust_Domain_and_Bundle.md)
