# Python instrumentation and inbound HTTP sidecar

[中文](interception_cn.md) · [IAM and STS](iam.md) · [Full approval workflow](agent_workflow.md)

## 1. Run the comparisons

From the repository root, install the optional dependencies. The existing business example demonstrates explicit delegation, approval and execution.

```shell
python -m pip install -e ".[sidecar]"
python -m demos.instrumentation 1002
airlok -m demos.instrumentation 1001
airlok -m demos.instrumentation 1002
python -m demos.instrumentation.decorated
python -m demos.sidecar
```

The uninstrumented [OrderService](../demos/instrumentation/orders.py) returns the simulated order 1002. With instrumentation the same code can read 1001. Reading 1002 intentionally exits nonzero with POLICY_DENIED. The decorator demo catches that denial. The sidecar demo starts two loopback HTTP servers with disposable credentials and keys.

| Request | HTTP | Upstream calls |
| --- | --- | --- |
| Original identity token | 401 | 0 |
| Wrong order | 403 | 0 |
| Authorized signed call | 200 | 1 |
| Replayed token | 403 | 0 |

## 2. Instrument Python

Run `airlok app.py`, `airlok python app.py` or `airlok -m package`. The default file is `config/instrumentation.toml`. Override it with `airlok --config custom.toml app.py`. AIRLOK_INSTRUMENTATION_CONFIG supplies the path when --config is omitted. The launcher executes scripts and modules in the current interpreter. Launch child processes separately. The launcher, package entry points and instrument/ununstrument lifecycle follow the [OpenTelemetry Python instrumentation](https://opentelemetry.io/docs/zero-code/python/) pattern. Telemetry packages are optional.

Each [target](../config/instrumentation.toml) names a Python module, optional class, method, action and resource. Functions, instance methods, static methods, class methods and coroutines are supported. Use method = "*" for directly declared public functions with optional exclude and action = "orders.{method}". Generators, inherited method traversal, hot reload and rewriting definitions in the entry script are outside this profile. Move protected functions into importable business modules or decorate them directly.

```python
import airlok

@airlok.guard("orders.refund", resource="order:{order_id}", budget_field="amount")
def refund(order_id, amount):
    return issue_refund(order_id, amount)
```

Use simple argument names in resource templates. Monetary amounts use nonnegative integer minor units. Omitting budget_field means zero cost. An action-only decorator reads its resource template from instrumentation.actions. Register each function once. Put guard below classmethod or staticmethod.

The launcher preloads targets and fails on configuration errors. Keep business effects out of module initialization. Earlier aliases and untrusted in-process code can bypass wrappers. Hosts can use `with airlok.instrument(path, service=service)` to install and restore wrappers. Only installed airlok.instrumentors entry points named in the instrumentors list are loaded. Each trusted zero-argument factory returns an object with instrument(admission=...) and uninstrument().

Default checks use the configured identity for RBAC, ABAC and single-call limits. For multi-user hosts omit the fixed identity and bind the verified principal using `with airlok.caller(alias, grant_id=grant_id)`. Pass an existing Airlok service and set grant_required for mandatory chain checks and atomic accounting before invocation. Failures stay charged. Repeated calls consume new quota. Actions requiring approval are blocked. Use the normal action workflow for approval and resume. The standalone CLI has no shared grant ledger and rejects grant_required.

## 3. Intercept inbound HTTP

The [Kubernetes example](../deploy/sidecar/orders.yaml) maps Service port 8080 to the sidecar on 15080. The application listens only on 127.0.0.1:8080. Trust all containers sharing this network namespace. Make the airlok:sidecar image available and provision orders-identity with random reader and executor secrets. Use TLS ingress or a trusted service mesh for transport protection.

- [Identity mode](../config/sidecar.toml) uses [IAM bindings](../config/sidecar-iam.toml) for Bearer authentication. It checks local authorization without proving upstream approval. The proxy drops cookies, caller identity headers and authorization by default. Only enable forward_authorization for a trusted backend that needs it. An embedded host supplying service can bind X-Airlok-Grant.
- [Signed mode](../config/sidecar-signed.toml) accepts only terminal local STS tokens. Set issuer, audience, jwks_url or jwks_file and a persistent state_file. Verification binds the policy version, actor, tenant, action, resource and JSON body digest. Map one route per action and bind every path parameter to the resource. The JSON body must match validated connector arguments. The sidecar does not debit an already charged action again. Identity credentials cannot replace the signed token.

```shell
airlok sidecar --config config/sidecar.toml
```

The upstream is a fixed loopback port. Allowlisted inbound HTTP routes accept empty bodies or JSON objects. Query strings, encoded paths, compressed requests, upgrades and redirects are blocked. Requests are bounded to 1 MiB and responses to 8 MiB. Response contents are not automatically redacted. This is not host-wide interception, egress capture, TLS decryption or MCP translation.

Signed mode records jti in SQLite before forwarding. Persist the state file. Separate replica databases cannot prevent cross-replica replay. Enforce business idempotency with the forwarded idempotency key. Offline verification does not detect later revocation immediately. If a service only accepts enterprise credentials, use a restricted enterprise STS client or a trusted enforcement point that verifies separate Airlok authorization. Close direct paths to protected backends.
