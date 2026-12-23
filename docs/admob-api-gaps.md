# AdMob API 限制清单

前七节记录 v1beta 的 discovery 文档和实际 RPC 结果。第八节单独说明 v1alpha 的能力和验证范围。

以下脚本可查看 v1beta 的 discovery 文档。

```bash
python3 -c "import urllib.request, json; \
  data = json.loads(urllib.request.urlopen('https://admob.googleapis.com/\$discovery/rest?version=v1beta').read()); \
  print(json.dumps(data['resources']['accounts']['resources'], indent=2))" \
  | grep -E '"(methods|create|list|get|patch|delete|stop|batchCreate)"'
```

## 1. v1beta 缺少的方法

| 资源 | 暴露的方法 | **缺失的方法** | 影响 |
|---|---|---|---|
| `adUnits` | `list`, `create` | `delete` | v1alpha 提供标准广告单元的 `batchDelete`，清理测试数据时见第八节 |
| `mediationAbExperiments` | `create`, `stop` | `list` / `get` / `delete` | 无法实现 `list_mediation_ab_experiments` MCP 工具；事后查实验状态只能走 AdMob 控制台或 `AD_SOURCE_INSTANCE` 维度的报表 |
| `adUnitMappings` | `create`, `batchCreate`, `list` | `update` / `delete` | 测试残留只能在 AdMob 控制台手动删（参考 issue #1） |
| `mediationGroups` | `list`, `create`, `patch` | `delete` | 测试用 group 同样无法删除，建议测试时 displayName 加 `_DELETE_ME` 标记 |

> v1（非 beta）API 覆盖更少：`mediationAbExperiments` 资源在 v1 完全不存在。

## 2. v1beta `mediationGroups.list` 的 filter 限制

服务端 `filter` 仅支持以下三个字段：

- `STATE`
- `PLATFORM`
- `FORMAT`

**会被拒**为 `Invalid field name` 的字段：

- `AD_UNIT_ID`
- `MEDIATION_GROUP_ID`
- `displayName`

`displayName` 过滤只能客户端做。本仓库 `list_mediation_groups` 提供 `display_name_contains` 参数，逐页过滤、`max_items` 计后置命中数。

## 3. `mediationGroups.patch` 的 update_mask 限制

此前的请求可以更新顶层字段 `displayName`、`state`、`targeting`。将整个 `mediationGroupLines` 作为 mask 时，API 拒绝了请求，报错为 *"Update mask contains fields that do not exist..."*。

AdMob v1beta 官方 discovery 文档列出了以下 `updateMask` 路径，**尚未在真实 API 上验证**。工具的 `update_mask` 参数会原样传递这些路径。

- `mediation_group_lines["{line_id}"]`
- `mediation_group_lines["{line_id}"].ad_unit_mappings["{ad_unit_id}"]`
- `mediation_group_lines["{line_id}"].cpm_micros`
- `mediation_group_lines["{line_id}"].cpm_mode`
- `mediation_group_lines["{line_id}"].state`
- `mediation_group_lines["{line_id}"].display_name`
- `targeting.ad_unit_ids`

请求体中 `mediationGroupLines` 的键与 mask 中的 `line_id` 必须一致。修改已有线路时用实际 ID，新增线路时每条用不同的负整数作为占位 ID，如 `"-1"`、`"-2"`。

下面的示例预览将一条已有 `MANUAL` 线路的 CPM 调为 1.50 美元的请求。向用户展示并取得确认后再传 `dry_run=False` 执行。

```python
update_mediation_group(
    mediation_group_id="0000000000000001",
    body_json='{"mediationGroupLines":{"1234567890123456":{"cpmMicros":"1500000"}}}',
    update_mask='mediation_group_lines["1234567890123456"].cpm_micros',
    account_id="pub-0000000000000000",
)
```

- `cpmMode` 仅完整支持 `MANUAL` 和 `LIVE`。`LIVE` 会忽略 `cpmMicros`。
- `cpmMicros` 是以微美元为单位的 int64 字符串，最低为 `"10000"`（0.01 美元）。
- 线路的 `state` 值 `REMOVED` 仅用于输入，移除后无法恢复。

## 4. `adUnitMappings` 字段坑

- `state` 只接受 `"ENABLED"`，传 `"DISABLED"` 会被拒为 invalid enum
- `batchCreate` 请求项字段名是 `parent`（**不是** `adUnitId`），形如 `accounts/pub-XXX/adUnits/123`
- 按 (`adapterId` + `adUnitConfigurations`) 去重：配置完全相同的二次创建会复用旧 mapping id 仅更新 displayName，不创建新行

## 5. `mediationAbExperiments` 字段坑

### `create` 请求
- `controlMediationLines` 是 **readOnly**：AdMob 自动从 parent group 当前 lines 继承，body 里写它会报 unknown field
- `treatmentMediationLines` 是 **list**（不是 map），且每条**必须**包一层 `mediationGroupLine`：
  ```json
  [{"mediationGroupLine": {"displayName": "...", "adSourceId": "...", "cpmMode": "LIVE", "state": "ENABLED"}}]
  ```
- treatment line **不能**写 `id`，AdMob 自动生成；写了会报 *"Treatment mediation lines shouldn't specify an Id"*
- `treatmentTrafficPercentage` 是字符串 `"1"`–`"99"`

### `stop` 请求
- 路径只到集合层 `accounts/{aid}/mediationGroups/{gid}/mediationAbExperiments`，**不带** experiment id（每个 group 同时只允许一个实验）
- `variantChoice` 枚举值是：
  - `VARIANT_CHOICE_A`：保留对照组
  - `VARIANT_CHOICE_B`：采用实验组写回 group
  - 文档里偶尔出现的 `CHOOSE_CONTROL` / `CHOOSE_TREATMENT` 是错的

## 6. 报告接口的日期范围与单位坑

`fetch_network_report` / `fetch_mediation_report` / `fetch_revenue` 共用 `_make_date_range`：

- **默认排除当天**：AdMob 当天数据未结算（收入未定、曝光/请求有延迟），纳入后整体偏低。实测当天收入/曝光约为平日的 ~65%。本仓库默认 `endDate = 昨天`，`days` 从昨天往前算；要看今天的部分数据传 `include_today=True`。
- **时区**：日期边界（今天/昨天）按**账户报表时区**（`accounts.get` 的 `reportingTimeZone`，本仓库自动获取并按 account 缓存）判定，避免用 server 本地时区导致整段 dateRange 偏移一天。`timezone` 参数可覆盖边界计算所用时区，拿不到/解析失败时回退本地时区。
  - **坑**：`reportSpec.timeZone` 字段当前**只接受 `America/Los_Angeles`**（discovery doc 明确警告），传账户真实时区如 `Asia/Shanghai` 会被拒。因此本仓库**不设置** `reportSpec.timeZone`——聚合本就默认按账户报表时区，时区只用于客户端选定日历日。
- **比率指标是 0–1 小数**：`IMPRESSION_CTR` / `MATCH_RATE` / `SHOW_RATE` 走 `doubleValue`，返回 `0.045` 这类小数（=4.5%），不是百分比，需自行 ×100。货币类（`ESTIMATED_EARNINGS` / `IMPRESSION_RPM` / `OBSERVED_ECPM`）走 `microsValue`，已在解析时 /1e6 转成字符串小数。

## 7. 写权限的 OAuth scope

读接口够用 `admob.readonly` 就行；以下接口必须额外授权 `admob.monetization`：

- `adUnits` 的 `create`（MCP 工具 `create_ad_unit`，需账户白名单）
- `mediationGroups`：`create`, `patch`
- `mediationAbExperiments`：`create`, `stop`
- `adUnitMappings`：`create`, `batchCreate`

只有 readonly token 时调写接口会报 `403 insufficient_scopes`。换 scope 重跑 `auth_flow.py` 重新授权。

## 8. v1alpha 的瀑布流与中介组

本节依据 AdMob v1alpha discovery 文档（revision `20261216`）。客户端库只内置 v1 和 v1beta 文档，v1alpha 使用 `static_discovery=False` 动态获取公开文档。仅在本地预览时不会构建客户端。

**验证范围**　已有一个账户实测 `mediationGroups.list` 和 `adMobNetworkWaterfallAdUnits.list` 能返回数据，已有中介组包含 `targeting.customTargetingExpression`。所有 v1alpha 写入（包括删除的服务端预检）都只做过离线请求测试，尚未在真实账户上验证。

### 中介组回读和定向

`get_mediation_group` 通过 `mediationGroups.list` 和 `IN(MEDIATION_GROUP_ID, "0000000000000001")` 回读指定组，不裁剪 `mediationGroupLines` 或 `targeting`。只接受纯数字 ID，找不到时返回错误。

`create_mediation_group` 和 `update_mediation_group` 默认仍用 v1beta。指定 `api_version="v1alpha"` 才能使用 `targeting.customTargetingExpression`。下面的请求体片段匹配自定义键 `region` 的值 `north`。

```json
{
  "targeting": {
    "customTargetingExpression": {
      "expressions": [{
        "key": "region",
        "valueExpressions": [{"operatorType": "IN", "valueType": "STRING", "stringValues": ["north"]}]
      }]
    }
  }
}
```

v1alpha 的 `mediationGroups.patch` 文档列出了第三节的线路路径和 `targeting.ad_unit_ids`，未列出自定义定向的专用 mask。预览的 `request` 包含指定的 `updateMask`，实际 PATCH 把它放在查询参数中。Mediation Pro 的用户价值分层和中介组优先级均没有对应字段。中介组仍无删除接口。

### 批量管理瀑布流广告单元

- `list_waterfall_ad_units` 逐页按 `appId` 精确匹配、按 `displayName` 忽略大小写匹配子串。`max_items` 统计过滤后的命中项。
- `batch_create_waterfall_ad_units` 接受 1–100 个 `AdMobNetworkWaterfallAdUnit` 对象。工具为每个 `requests[]` 项填入 `parent` 和 `adMobNetworkWaterfallAdUnit`。指定 `mappingSetting.primaryAdUnitId` 后，广告单元可能创建成功但映射失败，须检查返回的 `mappingSetting.adUnitMappingId`。
- `batch_update_waterfall_ad_units` 由工具限制每批最多 100 项。每项的 `name` 须为本账户下的 `accounts/{publisherId}/adMobNetworkWaterfallAdUnits/{id}`。整批共用请求体顶层的 `updateMask`，支持 `display_name`、`cpm_floor_settings`、`cpm_floor_settings.global_floor_micros` 和 `cpm_floor_settings.region_cpm_floors`。空 mask 会替换整个对象，工具会拒绝。
- 瀑布流广告单元没有删除接口。`adUnits.batchDelete` 仅适用于标准广告单元。

### 预览、测试数据清理与失败回读

创建标准广告单元、创建或更新中介组、批量创建或更新瀑布流广告单元均默认在本地预览，无需凭据。先向用户展示请求并取得确认，再以 `dry_run=False` 执行。

`batch_delete_ad_units` 只用于清理测试数据。传入完整 `adUnitId` 的 JSON 数组。每次先列出账户的标准广告单元，任何 ID 未知或 `displayName` 不含区分大小写的 `_DELETE_ME` 都会阻止整批删除。默认发送 `dryRun: true` 做服务端校验，用户确认后传 `dry_run=False` 才会发送 `dryRun: false`。

批量写入超时或收到 5xx 后可能已部分或全部成功，禁止自动重试。先用 `list_waterfall_ad_units` 或 `list_ad_units` 回读，核对结果后再决定是否需要补写。
