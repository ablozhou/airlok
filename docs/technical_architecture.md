<p align="center">
  <img src="imgs/airlok.png" alt="Airlok" width="96">
</p>

# Airlok Technical Architecture and Security Specification

[English](technical_architecture.md) | [Simplified Chinese](technical_architecture_cn.md)

[Multi-agent workflow, control-plane components and integration gaps](agent_workflow.md)

Applies to the current repository implementation. This document describes implemented system behavior, mathematical security contracts, and deployment responsibilities.

---

## 1. Architectural Overview and Design Philosophy

![Airlok system architecture](imgs/system-architecture.svg)

Follow the solid arrows from the caller to the target. The gateway identifies the caller, Airlok checks the grant and budget, and the connector invokes the tool. Dashed lines show where identity, policy and token services participate. The planes group responsibilities and may run in one process.

### How the workflow progresses

Employees, agents and microservices share business workflows. The host assigns work, delivers messages and advances the process. Airlok governs operations routed through it, such as reading data, delegating authority, changing business records and sending results. Stages may repeat or be skipped. A service can also use Airlok without an agent.

![Enterprise participants, workflow stages, Airlok controls and connected systems](imgs/architecture-overview.svg)

[Mermaid source](mermaid/architecture-overview.mmd)

**Integration boundaries** depend on the host. The trusted host binds identity and task grants through the SDK, HTTP gateway or MCP. The host must explicitly route messages, model calls and final replies through these controls. Asterisks mark A2A delivery, downstream token exchange and PII detection, which require connectors, identity services or detector configuration. See [security integrations](security_integrations.md).

### Agent loop and Airlok control points

Solid arrows trace the agent's execution path. Dashed arrows show where Airlok intervenes. A direct reply skips tool execution but still passes through output checks. When the model proposes a tool call, Airlok checks the grant chain, resource policy, budget and approval before dispatch. Tool results are scanned for injected instructions before they reenter context.

![Agent reasoning and execution loop with identity, input, authorization, review, isolation, output and audit controls](imgs/enterprise-integration.svg)

[Mermaid source](mermaid/enterprise-integration.mmd)

The [multi-agent example](agent_workflow.md#1-follow-a-refund-through-two-agents) shows how lookup, delegation, independent review and execution fit together.

<details>
<summary>Inspect Airlok components and internal data flow</summary>

![Airlok adapters, governance, storage and execution components](imgs/kernel-components.svg)

[Mermaid source](mermaid/kernel-components.mmd)

</details>

### 1.1 Multi-Agent Lifecycle & Physical Three-Plane Separation Architecture

In enterprise deployments, multi-agent pipelines collaborate dynamically (lead planning, task decomposition, tool calls, and result aggregation). The fundamental architectural shift introduced by Airlok is the **physical separation of Business Planning, Authoritative Control, and Governed Execution**:

#### Architecture Pattern 1: Traditional Multi-Agent Workflow (Conflated Business & Data Planes, No Control Plane)

The planner delegates work to a worker that holds production credentials. Without an independent authorization check on tool calls, injected instructions can cause the worker to exercise privileges beyond the task's scope.

![Traditional agent workflow and exposed credentials](imgs/traditional-workflow.svg)

[Mermaid source](mermaid/traditional-workflow.mmd)

---

#### Architecture Pattern 2: Airlok Governed Architecture: Three Planes and Lifecycle Interception Flow

With Airlok, organizations enforce three clear operational boundaries: the **Enterprise Multi-Agent System**, the **Newly Deployed Airlok Control Plane**, and the **Governed Execution & Isolation Sandbox Plane (MicroVM / Docker Hardware Isolation)**. Through distinct node geometries (rounded rectangles for agents, standard rectangles for kernel modules, double borders for connectors and sandboxes, and cylinders for databases) and styled arrows, the diagram concisely depicts how Airlok intervenes across every critical step:

![Airlok checks across planning, authorization and execution](imgs/action-interception.svg)

[Mermaid source](mermaid/action-interception.mmd)

> **Node Geometry & Arrow Semantics**:
> - **Node Shape Distinction**:
>   - **Three Large Dashed Boxes**: Blue dashed boundary enclosing enterprise multi-agent workflows; Green dashed boundary enclosing the Airlok zero-trust control plane; Orange dashed boundary enclosing governed connectors and isolation sandboxes.
>   - **Rounded Rectangles `( ... )`**: Cognitive agents (reasoning only; zero production credentials).
>   - **Standard Rectangles `[ ... ]`**: Authoritative Airlok kernel governance checkpoints and audit engines.
>   - **Double-Bordered Boxes `[[ ... ]]`**: Governed business connector (isolated key vault) and **Execution Sandbox (MicroVM / Docker hardware isolation environment)**.
>   - **Diamonds `{ ... }`**: Policy rule decision gates (direct dispatch vs human review) and invocation routing.
>   - **Cylinders `[( ... )]`**: Enterprise core databases and banking/cloud backends, as well as the **tamper-proof audit store (SHA-256 Merkle / WORM storage)**.
>   - **Pill Shapes `([ ... ])`**: External systems and human actors (enterprise users, human compliance reviewers, MCP tool protocol layers, and external enterprise SIEM / SOC platforms).
> - **Arrow Style Distinction**:
>   - **Thin Solid Arrows (`──>`)**: Native business dataflow (natural language reasoning, sub-agent decomposition, and final response delivery).
>   - **Dashed Arrows (`┈┈>`)**: Airlok non-invasive interception layer (transparent MCP redirection, Principal registration, safe result delivery, and asynchronous SIEM log streaming).
>   - **Thick Double Arrows (`══>`)**: Authoritative control plane enforcement, production/sandbox execution, and atomic in-transaction audit chaining (state machine transitions, human compliance sign-off, and permit-authorized execution).

#### Key Security Intervention Checkpoints:
1. **Planning and Admission (G1)**: The lead agent is cryptographically bound to an authenticated four-tuple `Principal` with explicit project scopes, shutting down unauthorized lateral movement at the root.
2. **Monotonic Attenuation (G2)**: When sub-tasks are delegated, permissions and budgets obey the monotonic convergence contract $\text{Scope}(Child) \subseteq \text{Scope}(Parent)$, eliminating privilege escalation by sub-agents.
3. **Proposal & Version Locking (G3)**: Intercepts tool calls, validates JSON schemas, and binds optimistic concurrency control versions (`expected_version`) to prevent in-flight parameter manipulation.
4. **All-Ancestor Quota Locking (G4)**: Executes inside an exclusive database transaction to atomically check and decrement cumulative budgets (`max_units` and `max_calls`) across the entire delegation hierarchy, defeating smurfing and concurrency TOCTOU race conditions.
5. **Kernel Anti-Self-Approval (G5/G6)**: High-risk operations (such as disbursements or infrastructure modifications) physically reject non-human agent callers (`REVIEWER_REQUIRED`), mandating sign-off by authenticated human compliance officers in independent sessions.
6. **Single-Use Ed25519 Permit Lock (G7)**: Emits short-lived cryptographic execution permits and atomically advances state to `DISPATCHED` prior to dispatching external calls, eliminating network replay attacks and double spending.
7. **Governed Connector Isolation & Redaction (G8)**: Production database credentials and payment keys remain isolated inside registered connectors; tool results undergo recursive secret redaction before returning to agent memory.
8. **Tamper-Evident Merkle Auditing (G9)**: Every lifecycle event is chained via SHA-256 Merkle hashes, producing immutable records that satisfy SOC 2, ISO 27001, and financial regulatory standards.

---

### IAM and token issuance

![IAM and token issuance](imgs/iam-architecture.svg)

### Delegation across agents

![Agent delegation](imgs/agent-delegation.svg)

The host transfers grant IDs. Each agent supplies its own credential. See [connector dispatch and STS selection](iam.md).

### Enterprise token exchange

The agent submits its own identity token and grant ID when it proposes an action. On execution, Airlok consumes an internal permit before exchanging the identity token for a scoped access token. Only the connector receives the downstream token.

![Agent, gateway, policy engine, enterprise STS, connector and microservice](imgs/enterprise-token-exchange.svg)

## 2. Agent Identity Binding and Cryptographic Principal Fingerprints

### 2.1 The Immutable Principal Tuple

In Airlok, an agent is neither a loose session identifier nor a shared service token. Instead, it is treated as a **first-class entity bound cryptographically and verified against an immutable policy snapshot**.

Every task creation, delegation, action proposal, and execution consumption must present an authoritative `Principal`:

```python
@dataclass(frozen=True)
class Principal:
    tenant_id: str                          # Physical tenant isolation boundary
    subject_id: str                         # Legal human responsible subject (User/Human)
    workload_id: str                        # Workload template and execution profile
    agent_id: str | None = None             # Specific unique agent instance identifier
    project_ids: tuple[str, ...] = ("default",) # Permitted project namespaces
    roles: tuple[str, ...] = ("operator",)      # Bound RBAC role assignments
```

Every Principal has a deterministic, globally unique fingerprint derived via SHA-256:

$$\text{Principal.key} = \text{SHA-256}(\text{tenant\_id} \parallel \text{subject\_id} \parallel \text{workload\_id} \parallel (\text{agent\_id} \lor \text{""}))$$

### 2.2 Startup Configuration Snapshot & Identity Integrity

Identities are loaded at startup from an immutable configuration snapshot and strictly validated using Pydantic schemas. Self-claimed identities in request payloads are disregarded:
- **Strict Mutuality between Agents and Humans**: `workload.kind == "agent"` and `identity.agent_id is not None` are logically equivalent and enforced. Agent workloads must have a unique `agent_id`; human workloads are forbidden from carrying an `agent_id`.
- **Human Accountability Binding**: An agent's `subject_id` must bind directly to an authentic human user (e.g., Alice), ensuring every automated action traces back to a legally accountable human sponsor.
- **Global Fingerprint Uniqueness**: Duplicate `(user_id, workload_id, agent_id)` combinations are strictly forbidden across the policy snapshot, eliminating confused deputy substitution attacks.

---

## 3. Five-Tier Privilege Hierarchy

Airlok enforces a 5-tier privilege hierarchy from physical workload profile down to invocation budgets. Permissions can only narrow monotonically at each tier:

![Five tiers of authorization and delegation limits](imgs/privilege-hierarchy.svg)

[Mermaid source](mermaid/privilege-hierarchy.mmd)

### 3.1 Mathematical Contract of Effective Permissions

For any principal $P$ attempting an action $T$ on resource $R$, the effective permission set $\text{EffectivePermissions}(P, T, R)$ is defined as the strict intersection across all five tiers:

$$\text{EffectivePermissions} = \text{RoleBindings}(P) \cap \text{WorkloadCeiling}(P) \cap \text{ResourcePolicy}(T, R) \cap \bigcap_{G \in \text{Ancestors}} \text{GrantPermissions}(G)$$

- **Explicit Deny Precedence**: Any matching rule with `effect = "deny"` takes absolute precedence and terminates evaluation immediately.
- **Exact Identification**: Tool and resource identifiers are compared strictly as literal strings; `*` does not act as a regex wildcard, preventing path traversal through pattern ambiguity.

---

## 4. Defense Against Advanced AI Agent Attack Vectors

In hot-wallet disbursements, large-scale financial transfers, and privileged DevOps operations, attackers attempt sophisticated exploitation chains. Airlok provides five purpose-built defenses:

![Five attack vectors and their corresponding defenses](imgs/attack-defenses.svg)

[Mermaid source](mermaid/attack-defenses.mmd)

### 4.1 Detailed Defense Mechanisms

1. **Defense 1: Ancestral Cumulative Budget Lock (`max_units` and `max_calls`)**
   - Naive guardrails evaluate risk only on individual transactions. Attackers bypass this by issuing thousands of micro-transactions under the human-review threshold (e.g., 5,000 withdrawals of 1.99 BTC).
   - Airlok grants govern **the cumulative budget across the entire task lifecycle**. Sub-agents share their parent's budget quota. The moment cumulative usage reaches the ceiling, the kernel halts execution with `BUDGET_EXCEEDED`.
2. **Defense 2: In-Transaction Atomicity (Anti-TOCTOU)**
   - Systems that execute "query sum -> check -> insert" asynchronously suffer from time-of-check to time-of-use (TOCTOU) race conditions when concurrent requests hit simultaneously.
   - Airlok dispatches operations within strict, serialized database transactions. Ancestor budgets are locked and updated atomically, preventing concurrent balance drain.
3. **Defense 3: Cryptographic Boundaries and Recursive Redaction**
   - Developer workstation agents in `office-dev` are strictly isolated from `core-settlement`. Cross-project action proposals fail immediately with `POLICY_DENIED`.
   - Before any tool output leaves the execution sandbox, `safe_result` recursively scrubs responses, replacing raw private keys, seed phrases, and secrets with `[REDACTED]`.
4. **Defense 4: Anti-Self-Approval and Separation of Duties**
   - Policies enforce `human_required = true` with eligible reviewer group bindings.
   - The kernel hardcodes a physical rejection of any agent principal attempting to review proposals (`REVIEWER_REQUIRED`), ensuring only designated human officers can authorize high-risk actions.
5. **Defense 5: Single-Use Signed Ed25519 Permits**
   - Every dispatched execution requires a cryptographically signed, short-lived Ed25519 Permit.
   - The kernel transitions the state machine to `DISPATCHED` before invoking external tools. Reusing an already-dispatched permit immediately triggers a `PERMIT_REPLAY` security alert.

---

## 5. Action State Machine and Execution Lifecycle

Tool invocations follow a deterministic, unidirectional state machine:

![Action states from proposal to execution and reconciliation](imgs/action-lifecycle.svg)

[Mermaid source](mermaid/action-lifecycle.mmd)

### 5.1 Execution Status Semantics

| State | Security Semantics and Invariants |
| :--- | :--- |
| `PREPARED` | Action proposal created, arguments and policy version digested; no physical side effects. |
| `APPROVAL_REQUIRED` | High-risk action suspended pending independent human review in an authorized console. |
| `DISPATCHED` | Permit consumed, ancestor budgets charged atomically, external connector invocation initiated. |
| `SUCCEEDED` | Connector completed successfully; outputs sanitized via `safe_result` before storage. |
| `FAILED` | Connector raised `NoEffectError` proving no external state was modified; charged budget refunded. |
| `UNKNOWN` | Network connection severed or downstream service timed out; **blind retries are forbidden**. |

- **Replay Prevention**: The database does not use soft boolean flags. Uniqueness is enforced through primary keys and immutable state transitions. Calling `execute` with an existing `idempotency_key` returns the recorded execution result without triggering repeated tool invocations.
- **Downstream Reconciliation**: When an action enters `UNKNOWN`, the task owner acquires a mutual-exclusion lease and invokes `reconcile_execution`. The connector performs read-only downstream queries to verify whether the effect occurred before altering status.

### 5.2 Governed Execution Sandboxes: Docker and MicroVM Hardware Isolation

In dynamic agent workflows, agents frequently generate and execute untrusted Python code, shell scripts, or parsing routines (e.g. data analysis, patch verification, web data processing). Executing arbitrary code directly in the agent host process or shared Pod container exposes host environment variables (cloud credentials, Kubernetes SA tokens) and risks kernel 0-day container escapes.

Airlok enforces a **dual-track governed execution boundary**:
- **Structured Business APIs and Asset Transfers**: Dispatched through **Governed Connectors**; agents retain zero secrets in memory.
- **Dynamic Code and Shell Execution (`sandbox.exec` / `sandbox.microvm`)**: Mandatory redirection to **Governed Isolation Sandboxes**.

#### 1. Container-Level Networkless Isolation (Docker Runner: `sandbox.exec`)
- **Strict Network Isolation**: Containers launch with `--network none` enforced at the driver level, preventing reverse shells, telemetry exfiltration, or lateral network traversal.
- **Zero Host Mounts**: Prohibits mounting host directories or shared workspaces, eliminating symlink traversal attacks across tenant boundaries.
- **Immutable Image Hash Pinning**: Container images must specify explicit cryptographic digests (`image@sha256:...`), preventing image poisoning and supply-chain tampering.
- **Resource Limits and Watchdog Circuit Breakers**: Strictly bounds memory, CPU cores, and execution timeouts (`timeout_seconds`), preventing infinite loops and compute denial-of-service.

#### 2. Hardware-Level MicroVM Isolation (MicroVM Runner: `sandbox.microvm`)
For multi-tenant cloud environments or mission-critical workloads, Airlok qualifies OCI runtimes including Kata Containers (QEMU / Cloud-Hypervisor / Firecracker) and gVisor (`runsc`):
- **Hardware-Assisted Virtualization (VT-x / AMD-V)**: Allocates a dedicated guest kernel per sandbox instance.
- **Kernel-Level Escape Immunity**: Even if malicious code compromises the sandbox Linux kernel, it cannot breach the hypervisor barrier to access the host physical kernel.
- **Operator Attestation (`RuntimeQualification`)**: Cryptographically binds daemon configurations, SHA-256 runtime digests, and expiration timestamps, preventing unauthorized runtime downgrade.

Outputs from both Docker and MicroVM sandboxes are filtered through the **Recursive Redaction Engine**, sanitizing private keys, API keys, and access tokens before returning to agent memory.

---

## 6. Tamper-Proof Audit Chain and Cryptographic Anchoring

### 6.1 In-Transaction Hash-Chained Audit Events

All action proposals, approval decisions, and dispatch events are written to the `audit_events` table within the same local database transaction. Each event contains a cryptographic link to its predecessor:

$$\text{record\_hash} = \text{SHA-256}(\text{prev\_hash} \parallel \text{event\_id} \parallel \text{timestamp} \parallel \text{task\_id} \parallel \text{principal} \parallel \text{kind} \parallel \text{metadata})$$

Any unauthorized row modification, deletion, or reordering breaks the mathematical hash chain and is detected during verification.

### 6.2 Cryptographic Checkpoint Anchoring

To defend against privileged database administrators attempting tail truncation attacks:
- `create_checkpoint()` captures the current chain head hash `head_hash` and total event count `sequence_count`, signing them with an independent audit private key via Ed25519.
- The signed checkpoint is published asynchronously to external write-once-read-many (WORM) storage or external timestamping authorities.
- `verify_checkpoint()` verifies the entire audit log against the signed anchor in milliseconds.

---

## 7. Cloud-Native Kubernetes Deployment Topologies

The physical deployment topology determines security isolation, signing key surface, latency, and operational coupling:

![Kubernetes sidecar, central gateway and secure node pool deployments](imgs/kubernetes-deployment.svg)

[Mermaid source](mermaid/kubernetes-deployment.mmd)

### 7.1 Topology Comparison Matrix

| Evaluation Dimension | Pattern A: Same-Pod Sidecar | Pattern B: Central Gateway Service (Recommended) | Pattern C: Dedicated Secure Node Pool |
| :--- | :--- | :--- | :--- |
| **Isolation Level** | Moderate (Shared Pod network and IPC namespace) | **High** (Pod-level network, process, and namespace boundary) | **Maximum** (Physical hypervisor and hardware-isolated kernel) |
| **Signing Key Surface** | Multiplies across all worker pod replicas | **Centralized & Protected** (Keys confined to restricted namespace) | **Hardware Anchored** (Keys bound to TEE / HSM modules) |
| **Network Latency** | Extremely Low (< 0.5ms via loopback or UDS) | Low (2ms ~ 5ms internal cluster hop via mTLS) | Moderate (5ms ~ 15ms including VM cold boot) |
| **Resource Overhead** | High (Sidecar count scales linearly with agent pods) | **Minimal** (Shared elastic Deployment with HPA) | High (Requires dedicated physical node pools) |
| **Lifecycle Coupling** | Coupled (Sidecar updates trigger rolling pod restarts) | **Fully Decoupled** (Control plane upgrades zero-impact to agents) | **Fully Decoupled** (Compute separated from control plane) |
| **Multi-Language Support** | Good (Interception via localhost REST endpoints) | **Excellent** (Standard HTTP REST API, gRPC, and MCP) | **Excellent** (Standard control plane scheduling interfaces) |

### 7.2 Production Recommendations

1. **Enterprise Microservices & Multi-Agent Collaboration**:
   - **Pattern B (Central Gateway Service)** is recommended.
   - Business agents access the gateway over mTLS without managing local storage or keys. Security officers can push policy snapshot updates without interrupting running agents.
2. **Untrusted Code Execution (Devin / AutoDev Code Interpreters)**:
   - Combine with **Pattern C (Dedicated Secure Node Pool)**.
   - Route arbitrary Bash and Python code execution to tainted worker nodes running Kata Containers or gVisor (runsc) to prevent container escape and lateral network scanning.

---

## 8. Security Boundaries and Non-Goals

To maintain objective threat modeling, Airlok establishes clear security boundaries:

1. **Same-Process Trust Assumptions**:
   - When using the Python SDK in a single-process application, the host process is assumed to be trusted. If malicious code achieves arbitrary memory manipulation within the host, it can bypass in-process wrappers. High-assurance environments must run agents in isolated containers behind an independent gateway.
2. **Backend Credential Isolation**:
   - Downstream enterprise resources (databases, third-party payment providers) must be configured to accept requests exclusively from the Airlok gateway. Agents must not retain direct credentials to downstream systems.
3. **Defense-in-Depth for Content Inspection**:
   - Local rule guards and remote services (e.g., Google Model Armor) provide probabilistic safety filtering. Complete security relies on the combination of strict identity boundaries, immutable budgets, and mandatory human authorization.
4. **Administrative Audit Protections**:
   - The cryptographic hash chain guarantees tamper-evidence against application-level attacks. Defending against cloud infrastructure administrators with root storage access requires exporting signed checkpoints to external WORM audit archives.
