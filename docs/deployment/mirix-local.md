# MIRIX 本机部署与 PalBot 接入

首次部署请先读 [MIRIX 安装与接入](mirix-setup.md)，本文为固定版本部署技术与运维补充；下文正式实例示例不是新 clone 自带的脚本或目录。

PalBot 使用 MIRIX `9077e4b229dd8f61c5703b431a97788c6b61acfb`。MIRIX 单独运行，PalBot 连接其 API，并用一个只读 PostgreSQL 角色读取 Core。图检索和 graph union 采用同一个服务配置。工作流程见 [决定 045](../decisions/045-秘书长期记忆接入MIRIX.md)。

## 启动依赖

用固定提交的独立副本部署。API、PostgreSQL、Redis 和 Neo4j 的卷应与其它实例分开。先设置独立的 `MIRIX_PG_PASSWORD`、`MIRIX_REDIS_PASSWORD`、`MIRIX_NEO4J_PASSWORD`、`MIRIX_JWT_SECRET_KEY`。MIRIX 的模型密钥放在服务自己的环境文件或启动环境。

Docker 模式下，从固定源码构建 `mirix_api`，用上游 `--profile graph`。上游 Compose 为 API 写了 `:latest`，也没有转发 union 开关。用覆盖文件给 API 镜像一个带版本的本地 tag，并在 `mirix_api.environment` 增加以下设置。

```yaml
MIRIX_ENABLE_GRAPH_MEMORY: "true"
MIRIX_GRAPH_UNION: "1"
MIRIX_NEO4J_VECTOR_DIM: "1536"
MIRIX_RETRIEVAL_LOG_ENABLED: "false"
MIRIX_LANGFUSE_ENABLED: "false"
```

`MIRIX_NEO4J_VECTOR_DIM` 与实际嵌入向量长度一致。生产环境仅发布 API 和只读 Core 所需的 PostgreSQL 回环端口。Redis 和 Neo4j 供服务内访问。覆盖 API 的 uvicorn 命令，追加 `--no-access-log`，避免请求 URL 中的检索词进入访问日志。为 PostgreSQL 使用 Docker 命名卷。上游示例的 Mac 绑定目录在首次启动会因所有者检查失败而只留下 `postgres` 库。启动后检查目标数据库和 `vector`、`pg_trgm`、`uuid-ossp` 扩展，`pg_isready` 单独通过不足以确认初始化完成。 [固定 Compose](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/docker-compose.yml) · [上游 PostgreSQL 初始化](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/init.sql)

也可在 Mac 上用固定源码和其 uv 环境启动 API，仅容器化三项数据库依赖。该版本的 `pyproject.toml`/`uv.lock` 缺 Neo4j 驱动。原生环境用上游 `requirements.txt` 中的驱动约束补齐，不修改 MIRIX 源码。

```sh
uv sync --locked --no-dev --no-install-project
uv pip install --python .venv/bin/python 'neo4j>=5.20,<6'
uv run --no-sync uvicorn mirix.server.rest_api:app --host 127.0.0.1 --port 8531 --no-access-log
```

原生 API 模式需显式设置隔离的 `MIRIX_DIR`、`MIRIX_IMAGES_DIR`、PG/Redis 主机与端口、`MIRIX_NEO4J_URI`。Redis Stack 提供 `FT.CREATE` 和 JSON 模块。普通 Redis 镜像即使能通过健康检查，也可能缺这些命令，服务会记录索引失败。数据库的维护凭据仅供 MIRIX 实例自身使用。

## 初始化身份和模型

1. 通过独立实例的本地 Dashboard 或 `POST /admin/auth/register` 建立初始账户。用 Dashboard JWT 在 `/clients/{client_id}/api-keys` 为该实例创建 API key。PalBot 用 `X-API-Key` 请求服务。
2. 配置生成模型和嵌入模型。OpenAI 兼容端点分别测试 `/chat/completions` 和 `/embeddings`，确认嵌入长度。PalBot 常规模型的 Responses 能力独立于上述两项。图的 frame 提取从 MIRIX 进程环境读取 `OPENAI_API_BASE` 与 `OPENAI_API_KEY`，Meta Agent 中的 `model_endpoint` 只覆盖它自己的生成调用。使用兼容中转时把服务环境中的地址也设为实际供应商，避免图提取回落到默认 OpenAI 地址。两处模型都可能接收提取材料和检索所需文本。用合成样本完成隔离验证后再启用真实数据。 [图语言模型调用](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/services/lightrag_extractor.py#L25-L51)
3. 用 `POST /agents/meta/initialize` 初始化专用 Meta agent，记录其响应 ID。配置 Core、Episodic、Semantic、Resource、Vault；PalBot 已用 Skills 管理程序性经验，普通 add 使用 `session_tag=conversation`。从该客户端的实际组织和读取权限取 `organization_id` 和 `read_scopes`。HTTP 根据 API key 判断组织，Core SQL 根据配置中的组织和范围读取。
4. 在完成 MIRIX 数据库迁移后，另建一个 PostgreSQL 登录角色。给它连接专用库、使用 `public` schema、读取 `public.block` 的权限即可。建议该角色默认只读。在 PalBot 的用户 TOML 填组织、owner、scope、Meta agent ID 和命名空间，字段见 [样例配置](../../config.example.toml)。仅在 PalBot .env 填 `MIRIX_API_KEY` 与 `MIRIX_CORE_PG_DSN`。新库涉及不同后端身份时，先核对同步状态的绑定。

## 验收

`GET /health` 只说明 API 启动。检查 MIRIX 启动日志中 Neo4j 初始化和 Redis 索引，然后通过薄适配层做一次合成试验。add 刻意省略批次级 `occurred_at`。为同一虚构项目提交不同日期、一个独有标签和一条长期偏好。验证 `processed` 后确实在普通检索或 graph_fact 找到独有标签，检查图数据库出现实际记录和读取日志，确认指定范围的只读连接能看见 Core，且用户没有产生 Procedural 条目。再用同一 Query 切换 BM25，保留各条路返回的类型、时间和来源。

离线回归使用假传输和数据库连接，运行 `sh scripts/test_background_workflow.sh tests/test_memory.py tests/test_config.py`。真实配置和结果按 [task-106](../tasks/task-106.md) 记录。检索和 Core 读取属于派生资料，实际记忆可见性可能晚于对话或压缩进度。

后台 add 读超时为 300 秒。若失去回执，PalBot 保留原 Cursor 并有界退避。前台自动准备默认总等待 30 秒，可用 `memory_passive_enabled = false` 仅保留 Core 与主动查找。BM25 是独立增强开关。先用 [V1 实测](../research/palbot-mirix-memory-v1-validation.md) 的等待、召回和引用指标对照，再调用户配置。

## 正式实例排障

在当前实例的 Compose 部署目录查看健康状态和有界日志。以下示例沿用本地部署约定，其中 `mirixctl` 是该实例的运维脚本。

```sh
cd ~/.palbot/mirix
./mirixctl status
docker compose --env-file deploy.env logs --timestamps --since 30m --tail 200 api
docker compose --env-file deploy.env logs --timestamps --tail 100 postgres redis neo4j
```

PalBot 的 `memory.sync_target` 说明登记，`memory.add_acknowledged` 说明收到 HTTP 回执，`memory.sync_advanced` 说明本地 Cursor 已推进。用本地会话、字节区间和时间窗口对应 MIRIX 的阶段日志。主动与自动召回的 `memory.search_route` 记录两路 HTTP 检索，Graph Union 可以在 API 日志看到。PalBot 的 `log_level = "DEBUG"` 可查看主动、被动的脱敏限长 Query 及有界结果 ID，排查后恢复 INFO。Neo4j 的服务内文件位于容器 `/logs`。上游图日志可能含衍生词项，应按私有资料处理。[正式实例实测](../research/palbot-observability-v2-independent-review.md#正式-mirix-日志现场)

### Docker 日志轮转

正式 Compose 的 API、PostgreSQL、Redis 和 Neo4j 均配置 `json-file`，每个容器最多保留三份、每份约 10 MB。Docker 在创建容器时读取日志配置。API 已有限额，三个依赖服务的配置已写入本机 Compose，会在下次计划维护重建依赖容器时生效。轮转上限适用于 Docker 的 stdout/stderr 日志。Neo4j 在容器 `/logs` 另有内部文件。

在计划维护时，先停止 PalBot，再在 `~/.palbot/mirix` 重建依赖容器并保留既有命名卷。

```sh
docker compose --env-file deploy.env up -d --force-recreate --wait postgres redis neo4j
./mirixctl status
docker compose --env-file deploy.env ps -q api postgres redis neo4j | xargs docker inspect --format '{{.Name}} {{json .HostConfig.LogConfig}}'
```

确认 API 与数据库恢复健康后再启动 PalBot。数据库持久卷应继续挂载到原服务。
