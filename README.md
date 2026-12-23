# AdMob MCP Server

基于 [Model Context Protocol](https://modelcontextprotocol.io/) 的 AdMob 分析服务，让 Claude 直接查询你的 AdMob 广告收益数据。

## 功能

提供以下 MCP Tools：

### 报告与基础查询

| Tool | 说明 |
|------|------|
| `list_accounts` | 列出所有 AdMob 发布者账户 |
| `get_account` | 获取指定账户详情 |
| `list_apps` | 列出账户下所有应用 |
| `list_ad_units` | 列出所有广告单元 |
| `fetch_network_report` | 生成网络报告（收入、展示、点击等，支持自定义维度和指标） |
| `fetch_mediation_report` | 生成中介报告（按广告源查看表现） |
| `fetch_revenue` | 快捷查询：按日汇总广告收入 |

### 广告单元与 Mediation 管理（v1beta / v1alpha）

| Tool | 说明 |
|------|------|
| `create_ad_unit` | 创建标准广告单元（v1beta，默认预览） |
| `batch_delete_ad_units` | 清理带 `_DELETE_ME` 标记的标准测试广告单元（v1alpha，默认服务端校验） |
| `list_waterfall_ad_units` | 按应用 ID 和名称子串筛选瀑布流广告单元（v1alpha） |
| `batch_create_waterfall_ad_units` | 批量创建瀑布流广告单元，每批 1–100 项（v1alpha，默认预览） |
| `batch_update_waterfall_ad_units` | 批量更新瀑布流广告单元，须指定 `update_mask`（v1alpha，默认预览） |
| `list_mediation_groups` | 列出账户下的 Mediation Group（v1beta） |
| `get_mediation_group` | 按数字 ID 回读完整中介组，包含线路和自定义定向（v1alpha） |
| `create_mediation_group` | 创建中介组（默认 v1beta，可选 v1alpha，默认预览） |
| `update_mediation_group` | 更新中介组（PATCH，默认 v1beta，可选 v1alpha，默认预览） |
| `create_mediation_ab_experiment` | 在指定 Group 下创建 A/B 实验（写）|
| `stop_mediation_ab_experiment` | 停止 A/B 实验并选择要保留的变体（写）|
| `list_ad_unit_mappings` | 列出某 Ad Unit 下的第三方广告源映射 |
| `create_ad_unit_mapping` | 创建单个 Ad Unit Mapping（写）|
| `batch_create_ad_unit_mappings` | 批量创建 Ad Unit Mappings（写）|
| `list_ad_sources` | 列出账户可用的 Ad Source（含 adSourceId）|
| `list_adapters` | 列出指定 Ad Source 下的 Adapter 元数据 |

> 部分接口需要 AdMob 团队为账户开通白名单。读取使用 `admob.readonly`，写入需要
> `admob.monetization` scope，旧 token 仅含读权限的请重新运行 `python auth_flow.py` 重新授权。
>
> ⚠ AdMob v1beta 的 `mediationAbExperiments` 没有 list/get，`adUnitMappings` 没有 update/delete。
> 此前将 `update_mediation_group` 的 `update_mask` 设为整个 `mediationGroupLines` 字段时，API 拒绝了请求。
> 官方文档列出的按线路 ID 更新的路径尚未在真实 API 上验证。
> 单条线路调价、v1alpha 自定义定向示例和实测范围见 [AdMob API 限制清单](docs/admob-api-gaps.md)。

### 写入前先确认

**先用默认的 `dry_run=True`，向用户展示账户、目标和完整请求，得到明确确认后才用相同参数加 `dry_run=False` 再次调用。**

- 表中标注「默认预览」的五个工具只在本地解析和校验，须提供 `account_id` 或设置 `ADMOB_ACCOUNT_ID`，无需凭据，也不会发送 HTTP 请求。中介组创建和更新使用 `api_version="v1alpha"` 时才支持 `targeting.customTargetingExpression`。
- `batch_delete_ad_units` 的两种模式都需要凭据。工具先列出账户的标准广告单元，任一 ID 未知或名称不含 `_DELETE_ME` 就拒绝整批。预检向服务端发送 `dryRun: true`，确认后才发送 `dryRun: false`。
- 超时或收到 5xx 时，操作可能已部分或全部成功。禁止自动重试，先用 `list_waterfall_ad_units`、`list_ad_units` 或 `get_mediation_group` 回读核对。
- A/B 实验和 Ad Unit Mapping 的写工具仍直接执行，不接受 `dry_run` 参数。

## 前置条件

- Python >= 3.10
- Google Cloud 项目，已启用 [AdMob API](https://console.cloud.google.com/apis/library/admob.googleapis.com)
- OAuth 2.0 Client ID（Desktop 类型）

## 安装

```bash
# 克隆项目
git clone git@github.com:SueeiiiZhu/admob-mcp.git
cd admob-mcp

# 创建虚拟环境并安装依赖
python -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate

pip install -e .
```

或使用 [uv](https://docs.astral.sh/uv/)（推荐）：

```bash
uv venv
source .venv/bin/activate
uv pip install -e .
```

### 依赖清单

| 包名 | 用途 |
|------|------|
| `mcp[cli]` | MCP SDK + CLI 工具（含 uvicorn、starlette） |
| `google-api-python-client` | Google API 客户端（AdMob API v1、v1beta、v1alpha） |
| `google-auth` | Google OAuth2 认证 |
| `google-auth-oauthlib` | OAuth2 授权流程（仅首次授权时需要） |
| `python-dotenv` | 从 `.env` 文件加载环境变量 |

## 配置

### 1. 获取 OAuth 授权令牌

首次使用需要完成 OAuth 授权：

```bash
# 将 OAuth Client ID 密钥放到 credentials 目录
cp /path/to/client_secret.json credentials/client_secret.json

# 运行授权流程（会打开浏览器）
python auth_flow.py
```

授权完成后会生成 `credentials/token.pickle`。

如果你已有 `token.pickle` 文件，直接复制即可：

```bash
cp /path/to/token.pickle credentials/token.pickle
```

### 2. 设置环境变量

```bash
cp .env.example .env
```

编辑 `.env`：

```env
# 必填
GOOGLE_TOKEN_FILE=credentials/token.pickle
ADMOB_ACCOUNT_ID=pub-XXXXXXXXXXXXXXXX

# 可选（HTTP 模式）
MCP_HOST=127.0.0.1
MCP_PORT=8000
```

## 运行

### stdio 模式（默认，用于 Claude Desktop / Claude Code）

```bash
python server.py
```

### HTTP 模式（用于远程调用 / 常驻后台）

```bash
python server.py --transport streamable-http
# 监听 http://127.0.0.1:8000/mcp
```

### SSE 模式（旧版兼容）

```bash
python server.py --transport sse
```

## 接入 Claude

### Claude Code（`.mcp.json`）

```json
{
  "mcpServers": {
    "admob": {
      "type": "stdio",
      "command": ".venv/bin/python",
      "args": ["server.py"],
      "env": {
        "GOOGLE_TOKEN_FILE": "credentials/token.pickle",
        "ADMOB_ACCOUNT_ID": "pub-XXXXXXXXXXXXXXXX"
      }
    }
  }
}
```

### Claude Desktop

将以下内容添加到 `claude_desktop_config.json`：

```json
{
  "mcpServers": {
    "admob": {
      "command": "/absolute/path/to/admob-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/admob-mcp/server.py"],
      "env": {
        "GOOGLE_TOKEN_FILE": "/absolute/path/to/credentials/token.pickle",
        "ADMOB_ACCOUNT_ID": "pub-XXXXXXXXXXXXXXXX"
      }
    }
  }
}
```

### HTTP 模式接入

先启动 HTTP 服务，然后配置：

```json
{
  "mcpServers": {
    "admob": {
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

## 系统服务部署

`examples/` 目录提供了启动配置模板：

- `admob-mcp.service` — systemd（Linux）
- `com.admob-mcp.plist` — launchd（macOS）
- `claude_desktop_config.json` — Claude Desktop

## 调试

```bash
# MCP Inspector（交互式测试）
npx @modelcontextprotocol/inspector python server.py

# FastMCP 开发模式
fastmcp dev server.py:mcp
```

## 许可证

MIT
