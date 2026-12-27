<p align="center">
  <img src="docs/imgs/airlok-text.png" alt="Airlok" width="240">
</p>

<p align="center">
  <strong>Airlok — 零信任分布式多智能体安全气闸</strong><br>
  <em>Zero-Trust Distributed Multi-Agent Governance Airlock</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <a href="README.md"><img src="https://img.shields.io/badge/Language-English-blue.svg" alt="English Readme"></a>
  <a href="docs/whitepaper_cn.md"><img src="https://img.shields.io/badge/安全白皮书-中文版-brightgreen.svg" alt="Whitepaper CN"></a>
  <a href="docs/technical_architecture_cn.md"><img src="https://img.shields.io/badge/技术架构-中文版-orange.svg" alt="Architecture CN"></a>
  <a href="docs/user_guide_cn.md"><img src="https://img.shields.io/badge/用户指南-中文版-purple.svg" alt="User Guide CN"></a>
  <a href="docs/configuration_cn.md"><img src="https://img.shields.io/badge/策略配置-中文版-teal.svg" alt="Configuration CN"></a>
</p>

---

Airlok 专注于解决多 Agent 应用在进入企业生产环境与高危业务场景（如自动化财务出金、核心基础设施运维、私有数据访问）时的核心安全难题。它将大语言模型（LLM）的“规划思考”与底层的“安全授权”实施物理剥离，确保 Agent 的任何工具调用均受控于数学上可证明的权限边界、不可逾越的预算限额、无法伪造的人工审批以及单次消费的加密凭证。

当前实现为参考架构。支持 Python 原生 SDK、HTTP REST 安全网关、Model Context Protocol (MCP)、LangGraph 与 Google ADK。

## Airlok 总体架构

![Airlok 总体架构](docs/imgs/system-architecture.svg)

沿实线可以看到一次调用的路径。网关识别调用方，Airlok 核对授权链和预算，连接器再访问工具或微服务。虚线表示身份、策略和令牌服务在哪些环节参与。

[技术架构](docs/technical_architecture_cn.md) · [企业令牌交换](docs/imgs/enterprise-token-exchange.svg)

---

## 为什么企业需要 Airlok：生产落地核心痛点

当前主流多 Agent 框架（如 LangGraph、AutoGen、CrewAI）擅长于提示词编排与自主任务拆解，但普遍缺乏生产级安全控制面。当企业尝试将多 Agent 接入内部核心系统时，面临以下致命风险：

1. **混淆代理越权（Confused Deputy & Lateral Movement）**
   - **痛点**：攻击者通过间接提示词注入（Prompt Injection，如工单、邮件或网页内容），操纵具备广泛内部工具权限的辅助 Agent，横向穿透内网边界并窃取高危凭据（如 2026 年币安 60 亿美元热钱包被盗案）。
   - **Airlok 封杀**：权威主体（Principal）与项目域（Project Scope）强绑定。办公域 Agent 提议跨域访问生产签名节点直接在内核被判定为 `POLICY_DENIED`，从源头阻断跨域提权。
2. **化整为零偷逃审核（Smurfing / Salami Slicing）**
   - **痛点**：传统风控通常仅设定单笔阈值（如“单笔转账超过 1,000 元需人工审核”）。恶意 Agent 将 1,000 万元拆分为 5,000 笔 1,999 元的小额请求，在数分钟内自动化排空资金池而完全绕过单笔审批。
   - **Airlok 封杀**：**全祖先累计预算原子锁（`max_units` 与 `max_calls`）**。配额治理覆盖整棵委托子树的生命周期，所有子 Agent 的累计消耗实时汇总扣减，一旦达到上限立即强制阻断（`BUDGET_EXCEEDED`）。
3. **并发竞争穿透（Concurrency Race Condition / TOCTOU）**
   - **痛点**：异步流水线中的 Agent 在 1 毫秒内并发打出上千笔调用。传统应用“先查数据库总额、再比对阈值、再插入”的存在时差漏洞，导致并发穿透预算。
   - **Airlok 封杀**：内核调度运行于严格排他的行级数据库事务中，在同一事务内完成整条委托链的配额校验与原子扣减，杜绝并发越权。
4. **审批伪造与自我核准（Approval Spoofing & Anti-Self-Approval）**
   - **痛点**：Agent 被诱导生成审批通过的虚假回调，或者持有过宽权限的 Agent 自行批准自身提议的高危动作。
   - **Airlok 封杀**：内核级**反自我审批（Anti-Self-Approval）**。非人类 Agent 主体调用审批接口在物理层被硬编码拦截（`REVIEWER_REQUIRED`），必须由独立合规主管在安全控制台完成签署。
5. **凭证二次重放与双花（Permit Replay）**
   - **痛点**：网络重试或恶意拦截者重复提交已被执行的高危转账凭据，导致资金重复流出。
   - **Airlok 封杀**：**单次消费 Ed25519 签名许可（Single-Use Permit）**。状态机在外部调用前即原子跃迁至 `DISPATCHED`，重复出示已消费凭证直接触发 `PERMIT_REPLAY` 拦截并报警。
6. **合规审计黑盒（Compliance Audit Black Hole）**
   - **痛点**：传统应用黑盒日志易被特权管理员篡改或擦除，无法满足金融、SOC2 与 SOX 等严苛审计合规要求。
   - **Airlok 封杀**：**事务内单向哈希链（Hash-Chained Audit Trail）** 与外部 Ed25519 签名检查点锚定（WORM 存储），实现全生命周期不可篡改审计追踪。
7. **执行环境逃逸与宿主机越狱（Execution Jailbreak & Host Compromise）**
   - **痛点**：当 Agent 具备代码生成与执行能力（如自动化数据清洗、运行 Bash/Python 脚本、SQL 分析）时，提示词注入诱导恶意代码执行系统调用、扫描内网、读取宿主机敏感凭据（如 `/etc/passwd`、云元数据服务 `http://169.254.169.254`、K8s ServiceAccount Token），甚至利用特权挂载逃逸接管宿主机与云基础设施。
   - **Airlok 封杀**：**双轨最低资源受控沙盒与 MicroVM 硬件级物理隔离**。动态不可信代码从业务宿主进程完全剥离：`DockerRunner` 强制物理断网（`network_disabled=True`）、绝对禁止挂载宿主机目录与 Docker Socket、镜像哈希严格不可变绑定，毫秒级销毁；对极端高危代码执行进一步路由至 `MicroVMRunner`（Kata Containers / gVisor），基于硬件虚拟化提供独立 Guest Kernel 隔离，并辅以 `RuntimeQualification` 资质防伪校验，彻底封死宿主机越狱与侧信道逃逸。

> 深入了解 Airlok 如何从底层确定性切断提示词注入与业务越权，详情参考 [核心安全价值与多 Agent 框架治理白皮书](docs/whitepaper_cn.md)。

---

## 核心技术卖点与架构支柱

| 技术支柱 | 实现机制 | 业务价值 |
| :--- | :--- | :--- |
| **规划与授权物理分离** | 模型只负责提议 ActionSpec 业务参数；内核裁决权限、预算与审批 | 彻底根除因大模型幻觉或提示词注入造成的越权灾难 |
| **单调权限衰减契约** | $\text{Perm}(Child) \subseteq \text{Perm}(Parent)$，数学上只缩不扩 | 无论 Agent 分叉派生多少层子任务，子级绝对无法超越父级权限 |
| **RBAC + 全四元组 ABAC** | 兼容作用域角色绑定与主体/资源/参数/环境属性；可插拔 **Google CEL / AWS Cedar / Microsoft Regorus (OPA)** | 零学习迁移成本对接三大云开源规则语言，实现细粒度上下文动态准入 |
| **全祖先累计预算锁** | 任务树共享 `max_units` 与 `max_calls`，事务内原子排他扣减 | 彻底封杀小额高频蚂蚁搬家攻击与并发竞争穿透漏洞 |
| **内核级反自我审批** | 硬编码阻断任何非人类 Agent 调用审批；强制要求独立审批组 | 杜绝智能体自导自演，建立真正可信的人机协同安全闭环 |
| **单次消费短效许可** | 基于 Ed25519 签名的秒级 Permit，绑定状态机不可逆跃迁 | 彻底杜绝重放攻击与下游网络重试导致的手续费/资金双花 |
| **事务内防篡改审计链** | 每条状态变更链接前项 SHA-256 哈希，支持外部签名检查点 | 提供满足金融与监管合规的数学级不可抵赖证据链条 |
| **受控瞬态沙箱与 MicroVM 隔离** | `DockerRunner`（物理断网、零宿主挂载、镜像锁定）与 `MicroVMRunner`（独立 Guest 内核、防伪资质） | 彻底根除代码执行环境逃逸、宿主机提权越狱与数据反向外泄通道 |
| **输出深度递归脱敏** | `safe_result` 在报文离开沙箱前强制清洗私钥为 `[REDACTED]` | 彻底切断通过工具调试日志或错误堆栈外泄核心机密的通路 |
| **接入方式** | Python 自动插桩、HTTP 入站 Sidecar、SDK、MCP、LangGraph 和 Google ADK | 选定调用可通过配置接入，完整任务生命周期可通过 SDK 集成 |

---

## Airlok 如何参与企业工作流

员工、Agent 或微服务都可以发起任务。业务系统决定下一步做什么，Airlok 在接入点检查谁有权操作哪些资源、是否需要审批，以及结果可以交给谁。按列阅读下图，每一列是一类业务活动及其对应的控制措施。

![员工、Agent 和微服务在五个工作阶段与 Airlok 及企业系统的交互](docs/imgs/architecture-overview.svg)

[Mermaid 源码](docs/mermaid/architecture-overview.mmd)

例如，员工在业务系统发起请求，微服务可以自行处理，也可以委托 Agent 查询资料。访问数据时检查资源权限，执行高风险操作前等待独立审批，交付结果前检查敏感信息。只有接入 Airlok 的调用才经过这些检查。

[Agent 运行循环与介入点](docs/agent_workflow_cn.md) · [技术架构](docs/technical_architecture_cn.md) · [安全集成](docs/security_integrations_cn.md)

### 身份认证与令牌签发

![身份认证与令牌签发](docs/imgs/iam-architecture.svg)

[配置与调用时序](docs/iam_cn.md)

### 1. 传统多 Agent 协同：业务面与数据面混同（缺乏控制面）

在这种架构中，执行 Agent 持有生产凭据。如果外部内容诱导它调用了错误的工具，工具仍会以该凭据的权限访问生产系统。

![传统多 Agent 工作流与凭据暴露风险](docs/imgs/traditional-workflow.svg)

[Mermaid 源码](docs/mermaid/traditional-workflow.mmd)

---

### 2. 接入 Airlok 后，谁决定动作能否执行？

**Airlok 位于受控动作的执行路径中。** 它可以作为进程内 SDK 运行，也可以通过网关提供服务。业务框架继续负责规划和派工。每次向下游派发前，Airlok 都会复核身份、委托链、资源策略、审批状态和预算。

![Airlok 逐次决定放行、待审或拦截，再按动作类型交给其他 Agent、MCP 工具、业务 API 或代码沙箱](docs/imgs/governed-architecture.svg)

[Mermaid 源码](docs/mermaid/governed-architecture.mmd)

- **放行**时，内核在同一事务中核销单次许可、扣减委托链预算并记录派发。事务提交后，连接器才调用下游。
- **待审**时，动作暂停。独立审核人批准后，调用方用原 `action_id` 再次请求执行，内核重新校验。
- **拦截**时，越权、超额或许可失效的动作不会发往下游。

**接入与执行有不同的职责。** LangGraph、Google ADK 等框架可通过工具适配器接入，其他客户端可使用 HTTP 网关或 MCP。Airlok 的 MCP 服务提供动作提议、状态查询和执行入口。要调用下游 MCP 工具或向其他 Agent 投递消息，宿主还需配置相应的连接器。业务 API 和数据库由持有凭据的连接器访问，只有需要隔离运行的代码才交给沙箱。

本地推理和未接入的调用仍由宿主控制。要防止绕过检查，应限制 Agent 直连生产系统的网络权限，并将生产凭据保留在连接器一侧。

[技术架构与安全规范](docs/technical_architecture_cn.md#11-多-agent-业务生命周期与三面物理隔离架构) · [动作生命周期](docs/whitepaper_cn.md#3-全生命周期微观介入机制介入多-agent-的每个环节)

---

## 体系化横向对比：现有安全方案的结构性缺陷 vs Airlok 独特价值

| 维度 / 防护技术 | 1. 提示词与内容过滤器<br>(Llama Guard / NeMo Guardrails) | 2. 传统 API 网关 / IAM<br>(Kong / AWS IAM / OAuth2) | 3. Agent 框架自带 HITL<br>(LangGraph Interruption) | 4. 虚拟化沙箱<br>(Docker / gVisor / E2B) | **5. Airlok 治理内核** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **防御本质** | 概率性自然语言分类模型 | 静态角色与长效令牌验证 | 进程内存中的脚本级逻辑分支 | OS/系统调用与网络/文件隔离 | **确定性跨主体授权与状态机准入** |
| **能否防越狱/注入** | 易被多轮催眠、编码绕过、同形字击穿 | 无法识别自然语言攻击；Agent 持有 Token 即可调用 | 无法防范；Agent 篡改图状态即可绕过 | 无法防范；逃逸只防系统调用，不防业务越权 | **从根源免疫**：即便大模型完全被攻破，无内核授权依然无法物理调用工具 |
| **多层委托配额** | 无状态，无子任务/委托概念 | 仅支持按单账号的静态 Rate Limit，无委托子树聚合 | 依赖开发者在上下文中自行手写计数逻辑，并发下易穿透 | 仅限 CPU/内存/磁盘配额，无业务维度的金额/数量预算 | **全祖先累计预算锁**：自动回溯整棵 Agent 任务树，行级事务原子扣减防 Smurfing |
| **人在回路 (HITL)** | 仅阻断文本输出，不支持异步合规审批流 | 无原生 HITL 审批挂起与状态机机制 | 软编码在同一应用进程内，Agent 容易通过伪造参数自审 | 无业务审批能力 | **内核级物理反自我审批**：强制分离执行 Agent 与人类审批员，防自导自演 |
| **凭据生命周期** | 不涉及凭据管理 | 静态 Bearer Token / API Key，泄露后持续有效 | 凭据常驻在 Agent 宿主内存或环境变量中 | 凭据仍需注入到容器环境变量中，Agent 拥有读取权限 | **零凭据驻留 + 单次 Ed25519 许可**：Agent 内存无真实业务凭据，一次性消费防重放 |
| **审计合规能力** | 纯文本 Prompt/Response 日志，易被篡改 | 仅记录 URL/HTTP 状态码，无法复现 Agent 决策链 | 分散的应用日志，缺乏密码学防篡改保证 | 容器标准输出日志，无法对应业务因果链 | **SHA-256 Merkle 审计链**：不可篡改记录“提议-审批-许可-执行”全生命周期链路 |

> 关于与各类现有安全方案（内容过滤器、传统 API 网关、框架内置 HITL、系统调用沙箱）的深度技术剖析与局限性推导，详情参考 [白皮书第 4 节：与现有安全方案的对比](docs/whitepaper_cn.md#4-与现有安全方案的对比结构性缺陷-vs-airlok-独特价值)。

---

## 结构化安全日志与不可篡改审计链（企业合规与可观测性）

Airlok 针对金融、政企与关键基础设施严苛的合规监管（SOC 2 Type II、SOX、ISO 27001），构建了覆盖全生命周期的双轨审计与安全可观测性底座：

1. **单行结构化 JSON 日志（SIEM 原生摄取）**：
   - 包含权威四元组身份、任务上下文、安全事件类型与经过 `safe_result` 递归脱敏的元数据，私钥与高危凭据物理擦除为 `[REDACTED]`。
   - 原生对接企业 SOC 与日志汇聚平台（Splunk、Datadog、Elasticsearch、OpenTelemetry）。
2. **事务内 SHA-256 Merkle 单向哈希链（防篡改存证）**：
   - 任务准入、委托、提议、配额原子锁、人工审批、单次许可签发与沙箱执行结果，均在同一数据库排他行级事务中串联前项哈希生成事件。
   - 任何事后后向篡改、删除或重新排序，均在数学上导致哈希链失真并触发 `AUDIT_CHAIN_INVALID`。
3. **外部 Ed25519 签名检查点锚定（WORM 介质防抵赖）**：
   - 支持将当前任务审计状态计算摘要并签署为不可伪造的检查点 Token（`create_checkpoint`），独立存储在外部只读存储（WORM）或冷归档中。
   - 即使具有宿主机最高特权的数据库管理员（DBA / Root）篡改底层表，外部合规审计员仍可通过 `verify_checkpoint()` 离线证实历史被截断或篡改。
4. **事务安全 Outbox 投递引擎（At-Least-Once Delivery）**：
   - 采用数据库事务 Outbox 模式，配合分布式租约防并发抢占，确保网络抖动或下游宕机时安全事件不丢不漏，以至少一次保证可靠送达外部审计中心。

---

## 核心实战演练与演示场景

### Python 自动插桩与 HTTP 入站拦截

配置好插桩目标后，用 `airlok app.py` 启动，或在原命令前加上 `airlok`，例如 `airlok python app.py`。

参见[运行命令、预期结果和安全边界](docs/interception_cn.md)。原有业务示例继续展示完整的审批流程。

| 示例 | 观察重点 |
| --- | --- |
| [自动插桩](demos/instrumentation/orders.py) | 对比同一段订单查询代码启用 TOML 策略前后的行为 |
| [装饰器](demos/instrumentation/decorated.py) | 显式声明权限，拒绝无权访问的订单 |
| [HTTP Sidecar](demos/sidecar/__main__.py) | 四次请求到达代理，只有一次到达业务服务 |

仓库内置 4 个自包含的端到端可运行演示场景，完整覆盖从攻防实战到企业业务落地：

```text
demos/
├── security_attack/    # 币安 10,000 BTC 攻防实战复盘 (混淆代理与横向穿透封杀)
├── security_pipeline/  # 企业安全流水线 (Model Armor 内容门禁、数据脱敏、OTel 监控)
├── business/           # 电商售后退款多 Agent 业务协同 (分层委托、人机审批、幂等验证)
└── http_gateway/       # HTTP REST 治理网关与多角色测试客户端 (多语言 Agent 接入)
```

### 1. 币安 10,000 BTC 热钱包攻防演练（推荐必测）
真实复盘 2026 年币安 60 亿美元热钱包被盗案，对比查看无防护沦陷 vs Airlok 零信任全链路封杀：
```bash
# 默认分步交互运行 (在 Stage 7 亲手驳回恶意 10,000 BTC 出金)
python -m demos.security_attack

# 全自动无人值守跑完
python -m demos.security_attack --auto

# 对比查看无 Airlok 防护时的沦陷过程 (私钥泄露，10,000 BTC 被清空)
python -m demos.security_attack --mode naive
```

### 2. 企业综合安全流水线
串联输入提示词注入拦截、财务数据受控披露、未授权外发阻断与审计签名：
```bash
python -m demos.security_pipeline
```

### 3. 电商退款多 Agent 协同与独立审批
演示客服 Agent、退款 Agent、独立合规审批员在严格权限隔离下的业务协同：
```bash
python -m demos.business --interactive
```

### 4. HTTP 安全网关与多角色测试客户端
为非 Python 语言 Agent（Go、Rust、Node.js）提供基于 Bearer Token 的 REST API 治理端点：
```bash
# 启动 HTTP 网关
python -m demos.http_gateway

# 运行自动化多角色测试客户端调用流
python -m demos.http_gateway --client
```

---

## 快速开始

要求 Python 3.11+。从仓库根目录执行以下命令：

### Windows PowerShell

```powershell
# 1. 创建并激活虚拟环境
python -m venv .venv

# 2. 安装基础依赖
.\.venv\Scripts\python.exe -m pip install -e .

# 3. 验证环境与策略规则
.\.venv\Scripts\python.exe -m airlok doctor
.\.venv\Scripts\python.exe -m airlok policy validate config/enterprise.toml

# 4. 运行攻防演练
.\.venv\Scripts\python.exe -m demos.security_attack --auto
```

### Linux / macOS

```bash
# 1. 创建并激活虚拟环境
python3 -m venv .venv

# 2. 安装基础依赖
./.venv/bin/python -m pip install -e .

# 3. 验证环境与策略规则
./.venv/bin/python -m airlok doctor
./.venv/bin/python -m airlok policy validate config/enterprise.toml

# 4. 运行攻防演练
./.venv/bin/python -m demos.security_attack --auto
```

### 可选扩展组件安装

根据生产集成需求，按需安装扩展模块：
```bash
# 安装完整生态依赖 (HTTP 网关、OpenTelemetry 监控、JWT 认证、PostgreSQL 存储、Google ADK)
pip install -e '.[http,otel,identity,postgres,adk,langgraph,mcp]'
```

---

## Docker 部署

仓库提供了生产网关镜像示例。状态数据存放在持久卷中，策略文件只读挂载：

```bash
# 生成三个互不相同的长期运行令牌
export AIRLOK_OWNER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AIRLOK_REVIEWER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AIRLOK_AGENT_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"

docker compose up --build -d
curl http://127.0.0.1:8080/docs
docker compose logs -f airlok
```

停止容器并保留数据：

```bash
docker compose down
```

示例使用 SQLite 单实例持久化；不要运行多个副本。生产身份、TLS 和高可用数据库应在替换静态 Bearer 配置后另行接入。

## Kubernetes 部署

部署清单位于 `deploy/kubernetes/`。先在目标集群创建策略 ConfigMap 和三个 Bearer Secret：

```bash
# 本地集群示例：先构建镜像，并按集群类型加载镜像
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

清单固定为 1 个副本，使用持久卷保存 SQLite、只读策略挂载、非 root 容器、只读根文件系统和默认拒绝外部网络策略。集群外访问请通过受管 Ingress 或负载均衡器，并启用 TLS。

---

## 文档导航

- [IAM 适配器与令牌交换](docs/iam_cn.md) · [配置示例](config/iam.example.toml)

| 文档模块 | 重点内容与业务价值 |
| :--- | :--- |
| **[核心安全价值白皮书](docs/whitepaper_cn.md)** | 架构哲学（确定性准入 vs 概率性防御）、7 阶段微观介入机制、与现有安全方案（Guardrails、API 网关、沙箱）的深度横向对比 |
| **[用户上手指南](docs/user_guide_cn.md)** | 从零安装、核心概念（Principal、Grant、Permit）、SDK 工作流、受控沙箱与安全审计实战 |
| **[技术架构与安全规范](docs/technical_architecture_cn.md)** | 零信任执行状态机、委托权限衰减数学契约、五重攻击封杀推导、Kubernetes 生产部署拓扑 |
| **[策略与配置参考手册](docs/configuration_cn.md)** | 标准 TOML 策略编写参考（支持原生 `#` 注释），领域实体（Domain / Project / Role / Policy）完整字典 |
| **[生态集成与可观测性指南](docs/security_integrations_cn.md)** | Google ADK / LangGraph / MCP 适配器、Model Armor 内容安全插件、JWT 身份与 OpenTelemetry 监控 |
| **[攻防演练复盘指南](docs/security_attack_demo_cn.md)** | 2026 币安 60 亿美元被盗案技术复盘，混淆代理横向穿透与 Airlok 零信任防御实操 |

---

## 开源许可证与版权

本项目采用 [Apache-2.0](LICENSE) 许可证开源。版权与署名声明见 [NOTICE](NOTICE)。
