# MIRIX 长期记忆 · 安装与接入

PalBot 集成 [MIRIX](https://github.com/Mirix-AI/MIRIX) 作为独立长期记忆服务。**clone PalBot 或 uv sync 不会安装或启动 MIRIX。** 不启用记忆时，PalBot 的后台任务、会话及上下文压缩仍可正常工作。

本指南面向首次部署者和能执行本机命令的 AI 助手。PalBot v0.1.0 已有固定版本联机合成验收；下面的从零部署步骤根据该版本源码及已有部署经验整理，不是已经在干净机器复验的一键安装脚本。实际运行前先核对本机环境，按[详细技术说明](mirix-local.md)处理版本与服务差异。

## 1. 准备独立服务

需要 Docker / Docker Compose（或本机 uv API 配合数据库容器），以及支持生成与嵌入的模型服务。PalBot 对话模型使用 Responses；MIRIX 的生成与 embedding 是不同接口。使用兼容 OpenAI 服务时分别验证 Chat Completions 和 Embeddings，嵌入维度以实际响应为准。

选择一个新的、专用 MIRIX 目录；若已有实例先核实它的版本、身份和数据，不能直接覆盖或迁移。

```sh
git clone https://github.com/Mirix-AI/MIRIX.git
cd MIRIX
git checkout --detach 9077e4b229dd8f61c5703b431a97788c6b61acfb
```

固定源码依据：[上游 Compose](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/docker-compose.yml) · [环境示例](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/docker/env.example) · [上游 README](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/README.md)

## 2. 启动 API 与数据库

MIRIX 由 API、PostgreSQL、Redis Stack 和可选 Neo4j 图服务组成；Dashboard 用于初始化账户、创建 API Key 与查看记忆。推荐启用图记忆（与 PalBot 的现有联机验收配置一致）。

AI 操作说明：读取上述固定 Compose 和 docker/env.example，按本机 Docker 版本构造专用 Compose 覆盖文件或独立本地 Compose；不要直接启动 latest 镜像。以下是必须完成的配置合同：

| 项目 | 配置要求 |
| --- | --- |
| PostgreSQL | 上游服务 mirix_db。使用独立命名卷和 init.sql，确保实际目标库与 vector、pg_trgm、uuid-ossp 扩展存在；只允许回环访问给 PalBot 的 Core 连接。 |
| Redis | Redis Stack，保留认证及 FT.CREATE / JSON 支持；内部访问。 |
| Neo4j | 上游 graph profile，5.26 及 APOC；内部访问，与其他实例卷隔离。 |
| API | 从固定源码构建，使用带版本的本地 image tag；API 回环端口默认 8531。 |
| Dashboard | 如需初始化账户，用固定源码版本 Dashboard，回环端口默认 5173。 |
| 实例隔离 | 检查上游固定 container_name、network name、主机端口，确保不与现有服务冲突；不要沿用已有卷或删除其他容器。 |

在独立的私有 env 文件中生成并保存 MIRIX_PG_PASSWORD、MIRIX_REDIS_PASSWORD、MIRIX_NEO4J_PASSWORD、MIRIX_JWT_SECRET_KEY；另填写用户实际模型服务的 OPENAI_API_KEY、OPENAI_API_BASE 等适用字段。不要在输出中展示密钥。

图模式下，API 环境应包含下列设置（注意上游 Compose 不会自动转发全部字段，需在实际 API environment 明确声明）：

```yaml
MIRIX_ENABLE_GRAPH_MEMORY: "true"
MIRIX_GRAPH_UNION: "1"
MIRIX_NEO4J_VECTOR_DIM: "1536" # 必须改为实际 embedding 维度
MIRIX_RETRIEVAL_LOG_ENABLED: "false"
MIRIX_LANGFUSE_ENABLED: "false"
```

检查容器有效配置，确保 API 命令关闭 access log；将 Redis 和 Neo4j 的公开端口移除。不要输出包含秘密的完整 docker compose config 或 inspect 结果。使用已审查的 Compose 文件与 env 启动构建（若启用图记忆，包含 --profile graph）；确切文件名与项目名由本机部署确定。健康检查：

```sh
curl -fsS http://127.0.0.1:8531/health
```

如修改了 API 端口，使用实际端口。进一步验证 PostgreSQL 目标库、Redis 索引与 Neo4j 初始化，不能仅凭 /health 判断记忆可用。Docker 命名卷、原生 API 备选方案及图配置细节见 [MIRIX 本机部署](mirix-local.md)。

## 3. 初始化身份、模型与记忆 Agent

1. 在独立 Dashboard 注册/登录，或按 API 的 OpenAPI 文档调用 POST /admin/auth/register、POST /admin/auth/login。首次注册是新实例 bootstrap；已有实例不要再创建不必要的管理员。
2. 使用该客户端自己的 Dashboard JWT 创建 API Key（POST /clients/{client_id}/api-keys）。原始 Key 只返回一次，安全保存。记录真实 client ID、organization_id、read_scopes；通过实际 API/DB 查询取得，不从显示名或用户名推断。选定稳定 user_id，写入与检索使用同一个值。
3. 在同一客户端身份下调用 POST /agents/meta/initialize。请求体 config 包含 llm_config、embedding_config、meta_agent_config。具体字段及模型类型按固定源码的 README、samples/run_client.py、OpenAPI 与 schemas 核对。生成模型与 embedding 都必须可用；模型 endpoint、API key 及 embedding_dim 应真实匹配服务。图 frame 提取另外读取 MIRIX 进程环境的 OPENAI_API_BASE/OPENAI_API_KEY。
4. 选择 core_memory_agent、episodic_memory_agent、semantic_memory_agent、resource_memory_agent、knowledge_vault_memory_agent；不启用 procedural_memory_agent 或 MIRIX AutoDream 调度（PalBot 自己维护 Skills 与上下文 Dream）。Core blocks 可参照上游初始化示例，记录返回的实际 meta_agent_id。不要用默认值猜测。初始化可能返回已有 agent；核对其实际配置，未经用户确认不覆盖已有记忆 Agent。

对应 API 源码：[rest_api.py（固定版）](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py)；服务本机 /docs 可查看实际请求 schema。

## 4. 创建 Core 只读连接

PalBot 通过 API 完成记忆同步与搜索，另通过 PostgreSQL 读取指定 user/org/scope 的完整 Core 快照。**API Key 与只读 PG DSN 都需要提供。** 在 MIRIX 已完成初始化的专用数据库中，由数据库管理员创建仅有 LOGIN 权限的独立角色，为其授予目标数据库 CONNECT、public schema USAGE、public.block SELECT，设置 default_transaction_read_only=on。不要使用管理员 DSN，不授予写权限或其他表权限。根据实际数据库名、角色名及密码配置；先验证读取和权限限制，注意数据库其他默认角色权限。

## 5. 在 PalBot 中启用记忆

将实际身份写入 ~/.palbot/config.toml，保留已有模型配置：

```toml
memory_enabled = true
memory_base_url = "http://127.0.0.1:8531"
memory_user_id = "your-stable-user-id"
memory_organization_id = "actual-organization-id"
memory_read_scopes = ["actual-read-scope"]
memory_namespace = "local-mirix-v1"
memory_meta_agent_id = "actual-meta-agent-id"
memory_bm25_enabled = true
memory_passive_enabled = true
```

以上 ID / scope 都是占位符，使用第 3 步真实结果。若更换实例、用户、命名空间，先核对原同步状态的绑定关系，不直接复用旧 Cursor。

PalBot 的本地 .env 或进程环境填写：

```dotenv
MIRIX_API_KEY=your-mirix-api-key
MIRIX_CORE_PG_DSN=your-read-only-postgresql-dsn
```

不在普通 TOML 放置秘密，不把数据库超级用户凭据交给 PalBot。重启 PalBot 后查看本地日志中的 memory.config；enabled 仅表示本地配置已加载，不是记忆连通性证明。

## 6. 真实验收

先用独立测试身份和用户同意的合成材料验证：

- API add_sync 的消息列表、user_id、meta_agent_id 与 session_tag=conversation 对应真实身份，确认 processed 回执；再通过 /memory/search 分别验证 embedding 与 BM25，找到独有测试标签。
- 只读 Core 返回指定范围内的内容；错 user/org/scope 不应返回该身份资料。图模式检查 Neo4j 实际记录与检索路径；不要只看服务健康。
- 在测试 PalBot 会话说「请记住：我的合成项目代号是……」，查看 memory.remember_queued、memory.remember_acknowledged 等日志，等待实际回执，然后用不直接包含该事实的独立短期上下文进行回忆对照，确认确实调用记忆检索或读到 Core。受理不等于写入完成。
- 日常同步查看 memory.sync_target、memory.add_acknowledged、memory.sync_advanced；检索查看 memory.search_route。失败时先看脱敏日志及[排障说明](mirix-local.md#正式实例排障)，不清库或重置已有 Cursor。

既有真实合成验收：[V1 记忆验证](../research/palbot-mirix-memory-v1-validation.md)。长期记忆的处理由 MIRIX 及所配置模型服务执行，可能有提取与召回延迟；配置缺失或服务异常时 PalBot 会按实际失败路径降级。用户应知晓相关记忆内容会发往所选服务。

## 给 AI 的交付要求

最终报告固定版本、实际部署方式、API 健康、模型/embedding 验证、身份与只读权限检查、真实记忆闭环及未通过的项目。不输出 Token、DSN、完整配置、原始私人会话。若本机环境或权限不足，停在对应阶段并报告，不能声称完成了安装。
