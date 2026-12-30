# 出站 HTTP 安全与内网兼容

本次加固覆盖 Postman API 调试、流程 API 节点、字段 API 选项、本地蓝鲸 SDK
以及 CUSTOM_API 字段。普通私网 IPv4 / IPv6 地址继续可用，不要求存量系统逐个登记网段。

## 默认行为

- 回环、链路本地、未指定、组播及保留地址被拒绝；DNS 全部解析结果均接受检查，失败时拒绝。
- RemoteApi 路径不能改变系统的协议、域名或端口。存量同 origin 的绝对路径仍可调用，
  新建、修改及导入要求相对路径。空 domain 的内置系统仍使用原默认网关。
- 仅可信 ESB/APIGW 接收自动生成的平台认证。第三方自身 Authorization / access_token 保留。
- 重定向保持可用，每一跳重新检查目标；跨 origin 跳转清除平台认证、签名及认证参数，
  不会因为跳转目标也是可信网关而重新附加认证。
- 公网目标默认校验证书；普通私网目标暂保留历史跳过证书校验的行为。
- 普通用户调用 custom_api_choices 仍为 403。

## 部署配置

这些配置由部署管理员维护，不由 RemoteSystem / RemoteApi 的业务配置授予。

| 环境变量 | 默认值 | 含义 |
| --- | --- | --- |
| `BKAPP_HTTP_TRUSTED_GATEWAYS` | `null` | JSON URL 数组，替换默认可信网关；`[]` 禁用平台认证。`null` 沿用有效的 `BK_COMPONENT_API_URL`，否则沿用 PaaS 内网/默认地址。 |
| `BKAPP_HTTP_CA_BUNDLE` | 空 | 企业 CA 文件路径，启用校验，优先于旧 TLS 兼容配置。 |
| `BKAPP_HTTP_LEGACY_TLS_ORIGINS` | `null` | `null` 保留私网目标旧 TLS 行为；JSON 精确 origin 数组仅对列出的目标保留例外；`[]` 对所有目标启用校验。 |

可信网关精确匹配协议、hostname 和有效端口，不使用包含或后缀匹配。
如果网关与其他服务共用 origin，配置中应包含网关路径，例如
`["https://gateway.internal.example/api/c/compapi/"]`；路径按边界匹配。
专用 APIGW 域名可以配置为完整 origin。不要把普通第三方 API 加入可信网关。

## 上线前确认

1. 确认第三方接口不依赖原来自动发送的 ITSM APP_TOKEN；需要平台认证的接口应通过可信网关调用。
2. 检查存量路径是否跨 origin、是否访问本机/链路本地，以及是否依赖跨 origin 转发认证。
3. 公网 HTTPS 接口需具备有效证书；企业证书应配置 CA，不会失败后自动降级。
4. 验证正在流转工单的字段选项、API 节点及后台任务；所有 Web / Worker 使用一致配置。

## 剩余风险

此版本是兼容优先的阶段修复，不是完整的出站白名单防护：普通私网访问及空域名白名单的
既有放行语义保留。DNS 检查未绑定实际连接 IP，仍需处理 DNS 重绑定；环境代理的解析和
出站范围仍依赖部署侧控制。私网 TLS 例外和旧 HTTP 网关传输凭据的风险仍需后续迁移处理。
`ieod` 外部 SDK 未随本仓库提供，需在对应部署验证其传输与认证实现。
