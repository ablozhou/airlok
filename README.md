<p align="center">
  <img src="docs/imgs/airlok-text.png" alt="Airlok" width="240">
</p>

<p align="center">
  <strong>Airlok — Zero-Trust Distributed Multi-Agent Governance Airlock</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <a href="README_CN.md"><img src="https://img.shields.io/badge/Language-Simplified%20Chinese-blue.svg" alt="Simplified Chinese Readme"></a>
  <a href="docs/whitepaper.md"><img src="https://img.shields.io/badge/Whitepaper-Security%20Value-brightgreen.svg" alt="Whitepaper"></a>
  <a href="docs/technical_architecture.md"><img src="https://img.shields.io/badge/Architecture-Specification-orange.svg" alt="Architecture"></a>
  <a href="docs/user_guide.md"><img src="https://img.shields.io/badge/User%20Guide-Quickstart-purple.svg" alt="User Guide"></a>
  <a href="docs/configuration.md"><img src="https://img.shields.io/badge/Config-TOML%20Policy-teal.svg" alt="Configuration"></a>
</p>

---

Airlok solves the fundamental security, delegation, and governance bottlenecks when multi-agent applications operate in enterprise production environments and mission-critical workflows (such as automated treasury disbursements, infrastructure management, and governed data pipelines). It physically decouples large language model (LLM) task planning from deterministic security authorization, ensuring that every tool invocation is bounded by mathematically proven permissions, unbypassable budget ceilings, spoof-proof human-in-the-loop approvals, and single-use cryptographic permits.

The current implementation is a reference architecture. Supports Python native SDK, HTTP REST Gateway, Model Context Protocol (MCP), LangGraph, and Google ADK.

## Airlok system architecture

![Airlok system architecture](docs/imgs/system-architecture.svg)

Follow the solid arrows from the caller to the target. The gateway identifies the caller, Airlok checks the grant and budget, and the connector invokes the tool. Dashed lines show where identity, policy and token services participate.

[Technical architecture](docs/technical_architecture.md) · [Enterprise token exchange](docs/imgs/enterprise-token-exchange.svg)

---

## Why Enterprises Need Airlok: Production Multi-Agent Pain Points

Mainstream multi-agent frameworks (such as LangGraph, AutoGen, and CrewAI) excel at prompt orchestration and autonomous task decomposition, but lack an authoritative, zero-trust security control plane. When enterprises connect autonomous agents to core backends, they face severe operational and financial vulnerabilities:

1. **The Confused Deputy & Lateral Movement**
   - **The Vulnerability**: Attackers manipulate internal developer or support agents via indirect prompt injection (embedded in tickets, emails, or web content). The compromised agent weaponizes its broad corporate tools to pivot across internal network firewalls and harvest privileged credentials (as demonstrated in the historic October 2026 Binance $6B hot-wallet heist).
   - **Airlok Defense**: Cryptographic principal binding with immutable project scopes. An agent in `office-dev` proposing actions against `core-settlement` is rejected immediately at the kernel level with `POLICY_DENIED`, blocking lateral traversal at the root.
2. **Smurfing and Salami Slicing Attacks**
   - **The Vulnerability**: Traditional guardrails only enforce single-transaction thresholds (e.g., "require human review if amount > $1,000"). A compromised agent circumvents this by splitting a $10M drain into 5,000 automated micro-withdrawals of $1,999 each, emptying reserves in minutes without ever triggering single-action human review.
   - **Airlok Defense**: **Ancestral Cumulative Budget Locks (`max_units` and `max_calls`)**. Budget quotas govern the entire lifecycle of a task delegation tree. All child agent expenditures are charged atomically against ancestral ceilings; exceeding the cumulative quota triggers an immediate `BUDGET_EXCEEDED` block.
3. **Concurrency Race Conditions (TOCTOU)**
   - **The Vulnerability**: Asynchronous LLM agents fire hundreds of parallel tool requests in milliseconds. Naive database checks ("query total -> check ceiling -> insert") suffer from time-of-check to time-of-use (TOCTOU) race conditions, allowing concurrent calls to slip through before balances update.
   - **Airlok Defense**: In-transaction row-level serialization. Kernel dispatches execute within isolated database transactions, locking and updating ancestral budgets atomically before external side effects occur.
4. **Approval Spoofing and Self-Approval**
   - **The Vulnerability**: Agents are coerced through prompt injection into faking approval webhook callbacks, or agents with broad roles self-approve their own high-risk actions.
   - **Airlok Defense**: Kernel-level **Anti-Self-Approval**. Non-human agent principals are physically prohibited from reviewing actions (`REVIEWER_REQUIRED`), ensuring separation of duties by mandating independent human sign-off in an authenticated console.
5. **Permit Replay and Double-Spending**
   - **The Vulnerability**: Network timeouts or intercepted authorization tokens are replayed, resulting in duplicate fund disbursements or unintended duplicate operations on downstream APIs.
   - **Airlok Defense**: **Single-Use Signed Ed25519 Permits**. The state machine atomically transitions to `DISPATCHED` before calling external tools. Reusing an already-consumed permit triggers an instant `PERMIT_REPLAY` interception and security alert.
6. **The Compliance Black Box**
   - **The Vulnerability**: Standard application logs (JSONL/text) can be tampered with or silently truncated by privileged administrators, failing SOX, SOC2, and financial regulatory audit mandates.
   - **Airlok Defense**: **In-Transaction Hash-Chained Audit Trail** and external Ed25519 signed checkpoint anchoring (WORM storage), providing non-repudiable mathematical proof of historical execution integrity.
7. **Execution Environment Escape and Host Jailbreak (Sandbox Jailbreak & Host Compromise)**
   - **The Vulnerability**: When agents execute dynamic code (Python, Bash, Node, SQL data pipelines), prompt injection exploits coerce the agent into spawning malicious system calls, performing internal network port scanning, reading host credentials (`/etc/passwd`, cloud metadata services `169.254.169.254`, K8s ServiceAccount tokens), or escaping privileged Docker containers to compromise the underlying host and enterprise infrastructure.
   - **Airlok Defense**: **Dual-Track Ephemeral Sandboxing & MicroVM Hardware Isolation**. Dynamic untrusted code execution is physically decoupled from the host runtime: `DockerRunner` enforces physical network disconnection (`network_disabled=True`), strict zero-bind-mount policies (no host directories, no Docker socket), immutable SHA-256 base image pinning, and cgroups resource ceilings with millisecond-level teardown; `MicroVMRunner` (Kata Containers / gVisor) provides an independent guest kernel to terminate syscall escape attempts, guarded by cryptographic `RuntimeQualification` token attestation to eliminate host jailbreak and side-channel leakage.

> For the full analysis of how Airlok deterministically severs prompt injection from tool invocation, see the [Security Value & Framework Comparison Whitepaper](docs/whitepaper.md).

---

## Core Value Propositions and Architectural Pillars

| Architectural Pillar | Technical Implementation | Business & Security Value |
| :--- | :--- | :--- |
| **Physical Planning/Auth Decoupling** | Models propose action arguments; the kernel deterministically validates policy, budgets, and approval | Eliminates unauthorized tool execution caused by model hallucinations or prompt injection |
| **Monotonic Delegation Attenuation** | $\text{Perm}(Child) \subseteq \text{Perm}(Parent)$; permissions and budgets can only shrink | Guarantees that sub-agents can never expand privileges beyond their parent sponsor |
| **RBAC + Full 4-Tuple ABAC** | Combines scoped role bindings with subject/resource/arg/environment attributes; pluggable **Google CEL, AWS Cedar, and Microsoft Regorus (OPA)** | Enables fine-grained, context-aware policy decisions using any of the three major cloud rule languages |
| **Ancestral Cumulative Budget Locks** | Shared lifecycle quotas (`max_units` and `max_calls`) atomically charged across all ancestors | Eliminates micro-transaction Smurfing/Salami-slicing attacks and concurrency race conditions |
| **Kernel-Level Anti-Self-Approval** | Hardcoded kernel refusal of agent principals calling review endpoints; mandates separate approval groups | Enforces true human-in-the-loop separation of duties; prevents agents from self-authorizing |
| **Single-Use Cryptographic Permits** | Ed25519-signed short-lived permits bound to irreversible state machine transitions | Prevents replay attacks, credential theft reuse, and double-spending on downstream APIs |
| **Tamper-Proof Audit Chaining** | In-transaction SHA-256 hash chaining of every state change with external signed checkpoints | Delivers mathematically verifiable, non-repudiable audit logs required by regulatory compliance |
| **Ephemeral Sandboxes & MicroVM Isolation** | `DockerRunner` (air-gapped, zero-mount, digest-pinned) and `MicroVMRunner` (guest kernel, qualification token) | Eliminates code execution escapes, host privilege escalations, and reverse exfiltration channels |
| **Recursive Secret Redaction** | `safe_result` sanitizes payloads before leaving execution sandboxes, wiping keys to `[REDACTED]` | Prevents accidental leakage of private keys or credentials through debug logs or tool errors |
| **Integration options** | Python instrumentation, inbound HTTP sidecar, SDK, MCP, LangGraph and Google ADK | Configure selected calls without editing business functions, or integrate the full task lifecycle through the SDK |

---

## How Airlok fits into enterprise workflows

Employees, agents and microservices can all start work. The business application chooses what happens next. At each configured boundary, Airlok checks who may act on which resources, whether approval is required and who may receive the result. Each column pairs a business activity with its controls.

![Employees, agents and microservices interacting with Airlok and enterprise systems across five stages of work](docs/imgs/architecture-overview.svg)

[Mermaid source](docs/mermaid/architecture-overview.mmd)

For example, a service can handle an employee request itself or delegate research to an agent. Resource checks apply when reading data, independent approval gates high-risk actions, and disclosure checks run before delivery. These controls cover only calls routed through Airlok.

[Agent loop and control points](docs/agent_workflow.md) · [Technical architecture](docs/technical_architecture.md) · [Security integrations](docs/security_integrations.md)

### IAM and token issuance

![IAM and token issuance](docs/imgs/iam-architecture.svg)

[Configuration and sequence diagrams](docs/iam.md)

### 1. Traditional Multi-Agent Workflow: Business & Data Planes Conflated (No Control Plane)

In this setup, the worker agent holds production credentials. If external content tricks it into selecting the wrong tool, the tool still runs with those credentials.

![Traditional agent workflow and exposed credentials](docs/imgs/traditional-workflow.svg)

[Mermaid source](docs/mermaid/traditional-workflow.mmd)

---

### 2. Who decides whether an action can run?

**Airlok sits on the execution path for governed actions.** It can run in-process through the SDK or behind a gateway. The application still plans and assigns work. Before each dispatch, Airlok rechecks identity, the grant chain, resource policy, approval status and budget.

![Airlok allows, holds or blocks an action before dispatch to another agent, an MCP tool, a business API or a code sandbox](docs/imgs/governed-architecture.svg)

[Mermaid source](docs/mermaid/governed-architecture.mmd)

- **Allow.** The kernel consumes the single-use permit, charges budgets along the grant chain and records dispatch in one transaction. The connector calls the downstream system after commit.
- **Hold.** Execution pauses for independent review. After approval, the caller requests execution again with the same `action_id` and the kernel repeats its checks.
- **Block.** An unauthorized action, an exhausted budget or an invalid permit stops dispatch before any downstream call.

**Integration and execution have different roles.** LangGraph and Google ADK can use tool adapters. Other clients can use the HTTP gateway or MCP. Airlok’s MCP server exposes proposal, status and execution tools. Calling a downstream MCP tool or delivering a message to another agent requires an appropriate connector. Trusted connectors access business APIs and databases with their own credentials. Sandboxes handle code that requires isolation.

The host controls local reasoning and calls outside Airlok. To prevent bypass, restrict direct network access to production systems and keep production credentials with connectors.

[Technical architecture](docs/technical_architecture.md#11-multi-agent-lifecycle--physical-three-plane-separation-architecture) · [Action lifecycle](docs/whitepaper.md#3-seven-stage-microscopic-lifecycle-intervention)

---

## Systemic Comparison: Existing Security Paradigms vs Airlok Unique Value

| Dimension | 1. Prompt Filters & Guardrails (Llama Guard / NeMo) | 2. API Gateways & IAM (Kong / AWS IAM / OAuth2) | 3. Framework HITL (LangGraph Interruption) | 4. Virtual Sandboxes (Docker / gVisor / E2B) | **5. Airlok Governance Kernel** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Defense Nature** | Probabilistic text classifier | Static roles & long-lived tokens | In-process script logic | OS/syscall & network/fs isolation | **Deterministic authorization & state machine admission** |
| **Jailbreak Immunity** | Vulnerable to adversarial encoding & roleplay | Ignores natural language; allows execution if token valid | Bypassed if agent modifies memory state | Isolates OS calls; does not inspect business logic | **Immune by design**: Unapproved tool execution is physically impossible without kernel permit |
| **Delegation Quotas** | Stateless; no delegation concept | Single-account rate limits; no subtree aggregation | Manual script counting; race condition prone | CPU/memory/disk limits only; no business unit locks | **All-Ancestor Atomic Quota Lock**: Subtree aggregation and row-level locks prevent smurfing |
| **Human-in-the-Loop** | Text blocking only; no async review flows | No native approval suspension state machines | Soft-coded in-process; vulnerable to agent self-approval | No business review mechanism | **Kernel-Enforced Anti-Self-Approval**: Hard-blocks non-human identities from approval APIs |
| **Credential Lifecycle** | N/A | Static long-lived API keys & tokens | Stored in agent memory or env vars | Injected into container env vars; readable by agent | **Zero Credential Exposure + Single-Use Permits**: No production secrets in agent memory |
| **Audit Trails** | Plaintext logs; tamper-vulnerable | URL/HTTP status codes only; no decision lineage | Unstructured application logs | Container stdout logs | **SHA-256 Merkle Chain**: Cryptographically tamper-evident lifecycle audit trail |

> For an exhaustive architectural analysis contrasting Airlok against legacy Guardrails, API Gateways, in-process HITL, and system sandboxes, see [Whitepaper Section 4: Comparison with Existing Security Paradigms](docs/whitepaper.md#4-comparison-with-existing-security-paradigms).

---

## Structured Security Logging & Tamper-Proof Audit Chaining

Airlok delivers end-to-end security auditability and observability engineered for enterprise compliance (SOC 2 Type II, SOX, ISO 27001):

1. **Structured Single-Line JSON Logging (SIEM-Native)**:
   - Formats log entries with authenticated four-tuple principals, task contexts, security event types, and metadata recursively sanitized via `safe_result`, wiping private keys to `[REDACTED]`.
   - Native integration with enterprise SOC and log analytics platforms (Splunk, Datadog, Elasticsearch, OpenTelemetry).
2. **In-Transaction SHA-256 Merkle Hash Chaining**:
   - Task creation, delegation, tool proposals, budget reservations, human review approvals, permit dispatch, and execution results are linked by SHA-256 digests in exclusive database transactions.
   - Any historical tampering, deletion, or reordering invalidates the cryptographic chain and triggers `AUDIT_CHAIN_INVALID`.
3. **External Cryptographic Checkpoint Anchoring (WORM Non-Repudiation)**:
   - Issues Ed25519-signed checkpoint tokens (`create_checkpoint`) capturing the exact audit state for storage in external write-once-read-many (WORM) storage.
   - Even privileged database administrators (DBAs / Root) cannot tamper with audit logs undetected; compliance auditors verify chain integrity offline via `verify_checkpoint()`.
4. **Transactional Outbox Engine (At-Least-Once Delivery)**:
   - Employs a transactional outbox model with distributed lease locking to ensure reliable, at-least-once streaming of audit events to central SIEMs despite network interruptions.

---

## Runnable Demos and Walkthrough Scenarios

### Python instrumentation and inbound HTTP

After configuring the targets, run `airlok app.py` or prefix the existing command with `airlok`, as in `airlok python app.py`.

See [setup, trust boundaries and expected results](docs/interception.md). The existing business demo covers the full approval lifecycle.

| Example | What to check |
| --- | --- |
| [Python instrumentation](demos/instrumentation/orders.py) | The same order lookup runs directly or under a TOML policy. |
| [Decorator](demos/instrumentation/decorated.py) | An explicit guard blocks an unauthorized order. |
| [HTTP sidecar](demos/sidecar/__main__.py) | Four requests reach the proxy. Only one reaches the service. |

The repository includes four self-contained, end-to-end runnable demonstration packages:

```text
demos/
├── security_attack/    # Binance 10,000 BTC heist reproduction & zero-trust lateral defense
├── security_pipeline/  # Enterprise security pipeline (Model Armor, PII scrubbing, OTel)
├── business/           # Multi-agent e-commerce refund workflow (delegation, HITL, idempotency)
└── http_gateway/       # HTTP REST governance gateway & automated test client
```

### 1. Binance 10,000 BTC Attack & Defense Simulation (Recommended)
Simulates the 2026 Binance $6B heist: comparing naive agent compromise vs. Airlok zero-trust defense:
```bash
# Default interactive step-by-step confirmation (manually reject 10,000 BTC drain in Stage 7)
python -m demos.security_attack

# Fully automated non-interactive execution
python -m demos.security_attack --auto

# Compare against naive vulnerable setup (keys exfiltrated, 10,000 BTC drained)
python -m demos.security_attack --mode naive
```

### 2. Enterprise Security Pipeline
Demonstrates input injection filtering, safe field disclosure, external exfiltration blocking, and signed audit checkpoints:
```bash
python -m demos.security_pipeline
```

### 3. Multi-Agent E-Commerce Refund Workflow
Demonstrates multi-agent delegation: customer service reads order, subordinate requests refund, independent human reviews, and execution proceeds idempotently:
```bash
python -m demos.business --interactive
```

### 4. HTTP Remote Security Gateway & Test Client
Provides an authenticated REST API control plane for non-Python agents (Go, Rust, Node.js):
```bash
# Start the HTTP governance gateway
python -m demos.http_gateway

# In a separate terminal, run the automated test client flow
python -m demos.http_gateway --client
```

---

## Quickstart

Requires Python 3.11+. Run from the repository root:

### Windows PowerShell

```powershell
# 1. Create and activate virtual environment
python -m venv .venv

# 2. Install base package
.\.venv\Scripts\python.exe -m pip install -e .

# 3. Verify environment and policy rules
.\.venv\Scripts\python.exe -m airlok doctor
.\.venv\Scripts\python.exe -m airlok policy validate config/enterprise.toml

# 4. Run the security attack simulation
.\.venv\Scripts\python.exe -m demos.security_attack --auto
```

### Linux / macOS

```bash
# 1. Create and activate virtual environment
python3 -m venv .venv

# 2. Install base package
./.venv/bin/python -m pip install -e .

# 3. Verify environment and policy rules
./.venv/bin/python -m airlok doctor
./.venv/bin/python -m airlok policy validate config/enterprise.toml

# 4. Run the security attack simulation
./.venv/bin/python -m demos.security_attack --auto
```

### Optional Extras Installation

Install framework integrations as needed:
```bash
# Install all optional dependencies (HTTP, OpenTelemetry, JWT, PostgreSQL, Google ADK, LangGraph, MCP)
pip install -e '.[http,otel,identity,postgres,adk,langgraph,mcp]'
```

---

## Docker deployment

The repository includes a container image and Compose definition for the HTTP gateway:

```bash
export AIRLOK_OWNER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AIRLOK_REVIEWER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AIRLOK_AGENT_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"

docker compose up --build -d
curl http://127.0.0.1:8080/docs
docker compose logs -f airlok
```

Stop containers while retaining the persistent state volume:

```bash
docker compose down
```

The example uses one SQLite instance and must not run multiple replicas. Production identity, TLS, and a highly available database require additional integration.

## Kubernetes deployment

Manifests are provided in `deploy/kubernetes/`. Create the policy ConfigMap and bearer Secret before applying them:

```bash
# Local-cluster example: build the image and load it into the cluster
docker build -t airlok:local .
# kind load docker-image airlok:local
# minikube image load airlok:local

kubectl create namespace airlok
kubectl -n airlok create configmap airlok-policy \
  --from-file=enterprise.toml=config/enterprise.toml
kubectl -n airlok create secret generic airlok-tokens \
  --from-literal=owner="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  --from-literal=reviewer="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  --from-literal=executor="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"

kubectl apply -f deploy/kubernetes/
kubectl -n airlok rollout status deployment/airlok-gateway
kubectl -n airlok get service airlok-gateway
```

The manifests run one replica, persist SQLite data on a volume, mount policy read-only, and use a non-root restricted container. Expose the service through a TLS-enabled Ingress or load balancer for external access.

---

## Documentation Navigation

- [IAM adapters and token exchange](docs/iam.md) ([example configuration](config/iam.example.toml))

| Document | Primary Focus & Value |
| :--- | :--- |
| **[Security Value Whitepaper](docs/whitepaper.md)** | Architectural philosophy (deterministic kernel vs probabilistic defense), 7-stage microscopic interventions, and in-depth matrix against legacy solutions |
| **[User Guide](docs/user_guide.md)** | Step-by-step setup, core concepts (Principal, Grant, Permit), personal/enterprise mode, and error troubleshooting |
| **[Technical Architecture & Security Specification](docs/technical_architecture.md)** | Zero-trust state machine, monotonic attenuation contracts, five-tier privilege hierarchy, and Kubernetes topologies |
| **[Configuration Reference](docs/configuration.md)** | Standard TOML policy authoring (with native `#` comments), entity dictionaries (Domain / Project / Role / Policy) |
| **[Ecosystem Integrations & Observability](docs/security_integrations.md)** | Google ADK / LangGraph / MCP adapters, Model Armor content safety, JWT/OIDC authentication, and OpenTelemetry |
| **[Attack & Defense Simulation Walkthrough](docs/security_attack_demo.md)** | Technical replay of the 2026 $6B Binance heist, confused deputy exploitation, and Airlok mitigation |

---

## License & Attribution

Licensed under [Apache-2.0](LICENSE). Copyright and attribution notices are documented in [NOTICE](NOTICE).
