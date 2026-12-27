# IAM 适配器与令牌签发

[English](iam.md) · [技术架构](technical_architecture_cn.md) · [企业配置](../config/iam.example.toml) · [独立配置](../config/iam.local.toml)

![身份认证与令牌签发](imgs/iam-architecture.svg)

## 1. 选择身份和签发方式

外部身份映射到 Airlok 的本地身份别名。角色、工具、资源、委托深度、审批和预算仍由[授权策略](../config/enterprise.toml)控制。配置文件、密钥和信任源应由管理员管理。

| 配置段 | 用途 | 输入 |
| --- | --- | --- |
| local_tokens | 独立运行 | 身份别名对应的环境变量名 |
| oauth | Keycloak 或通用 JWT 验证 | 签发方、受众、公钥、主体与客户端映射 |
| spire | 离线验证 JWT-SVID | 信任域、SPIFFE 公钥包和身份映射 |
| sts.local | 授权后本地签名 | 独立 Ed25519 密钥和签发方 |
| sts.external | RFC 8693 令牌交换 | HTTPS 端点、客户端凭证与验签公钥 |

独立身份模式使用 local_tokens。企业身份模式可同时配置 OAuth 与 SPIRE，每个请求只接受一种 Bearer 凭证。两者应使用独立密钥和受众。当前外部 STS 需要 OAuth 输入令牌。本地 STS 可以使用上述任一种身份来源。

## 2. 安装与切换

复制配置到服务专用目录。把示例中的地址、身份和密钥路径换成实际值。独立模式下给每个环境变量设置独立的高强度随机凭证，至少 32 个 ASCII 字符，不能包含空白。私钥和凭证不得写入源码、镜像或工具参数。

```powershell
python -m pip install -e ".[http]"
$env:AIRLOK_POLICY_FILE = "config/enterprise.toml"
$env:AIRLOK_IAM_FILE = "C:\airlok-config\iam.toml"
python -m airlok iam validate $env:AIRLOK_IAM_FILE
python -m airlok iam install $env:AIRLOK_IAM_FILE
python -m demos.http_gateway
```

validate 离线检查配置结构。install 只安装所选适配器所需的 Python 依赖。预构建镜像可安装 `.[http,iam]`。启动时检查身份绑定、信任源和密钥。设置 IAM 文件后，加载失败会终止启动。入口需要 TLS 保护。

在企业配置的 `[sts]` 下将 `provider` 设为 `"local"` 或 `"external"`。先确保下游信任新签发方，再重启网关。两个模式共享路由和最大有效期，只有选中的模式会加载对应的签名材料或客户端凭证。故障时禁止自动切换。旧版扁平外部配置仍可读取。省略整个 sts 部分可关闭令牌交换。

## 3. 公钥与轮换

Keycloak 要求载荷 typ 为 Bearer，通用 JWT 要求头部 typ 为 at+jwt 或 application/at+jwt。两者都校验 iss、aud、sub、iat、exp、jti 和客户端映射，默认最长 900 秒。SPIRE 使用带 jwt-svid 用途的公钥包，由工作负载自行获取 JWT-SVID。暂不直接订阅 Workload API。

OAuth 和外部 STS 在各自配置段选择 `jwks_file` 或固定 HTTPS 地址 `jwks_url`，私有 CA 可设置 `ca_file`。SPIRE 使用 `bundle_file`。默认缓存 300 秒，按请求刷新，可通过 `refresh_seconds` 调整。遇到未知 kid 会提前刷新，连续请求有 5 秒冷却。过期且无法刷新时拒绝验证。密钥地址不会从令牌中读取。

本地 STS 从 `key_file` 读取或首次创建独立密钥。相对路径以配置文件所在目录为基准。多副本需要共享安全持久目录并同步时钟。签名密钥必须与内部执行许可密钥分开。可在 `[sts.local]` 设置 `rotation_seconds = 86400`，按 UTC 时间段首次使用时创建带周期编号的新密钥。公钥端点在切换后的最大令牌寿命内同时发布上一周期公钥。旧私钥文件由管理员在确认过期后清理。启用轮换或修改周期前应等原模式下的令牌过期。

## 4. 连接器如何获得令牌

实现 `FederatedConnector.execute_authenticated(context, arguments, *, access_token)`，只把令牌发送给受信任的目标 API。普通 Connector 直接执行。示例网关的订单连接器属于普通连接器。自定义网关可使用以下方式接入。

```python
from airlok.iam import IAM
from airlok.adapters.http import create_app

iam = IAM.load("iam.toml", service)
app = create_app(service, authenticator=iam, delegates=iam.delegates, sts=iam.sts)
```

外部模式使用 client_secret_basic。客户端需启用标准交换。输入权限必须包含路由所需的 scope，输出必须是同一主体、仅指定受众、权限集合完全匹配、有效期不超过输入令牌的签名 JWT。请移除默认附带的额外 scope。

本地签发的 JWT 仅供本次下游调用。sub 指根授权所有人，act.sub 指当前执行主体，jti 对应执行 ID。有效期受原凭证、各级授权、执行许可和配置上限共同限制。下游应固定签发方和 `GET /.well-known/jwks.json` 地址，校验 EdDSA 签名、类型、受众、有效期、租户、项目、工具、资源和动作摘要，并使用签发方与 jti 保证幂等。动作摘要对应 Airlok 规范化动作定义。离线验签无法感知后续撤销。Agent 继续委托要调用 Grant API，当前没有公开的 OAuth 换令牌端点。

执行许可与预算检查先于换令牌。若派发后换令牌失败，系统记录 FAILED，不调用业务接口，已记账的调用次数和额度仍会保留。重复提交同一个动作不会重新执行。

### 连接器执行分支

![连接器派发分支](imgs/connector-dispatch.svg)

### 企业令牌交换

Agent 提交动作时携带自己的身份令牌和 Grant ID。执行时，Airlok 先核销内部执行许可，再用身份令牌向企业 STS 换取权限受限的访问令牌。下游令牌只交给连接器。

![Agent、网关、策略引擎、企业 STS、连接器与微服务的调用时序](imgs/enterprise-token-exchange.svg)

## 5. Keycloak 联调

安装 `.[http,iam]` 后，在仓库根目录执行 `python -m tests.keycloak_live`。需要可用的 Docker Compose 和空闲的本地 18443 端口。脚本生成临时 TLS 证书、客户端密钥和测试 Realm，验证真实客户端凭证登录、远程 JWKS 和 RFC 8693 交换，退出时清理本次测试项目。仅供开发环境使用。
