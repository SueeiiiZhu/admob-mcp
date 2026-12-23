import argparse
import os
import re
import sys
import json
import logging
from decimal import Decimal
from typing import Optional

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

load_dotenv()

# All logging to stderr — stdout is reserved for MCP STDIO transport
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("admob-mcp")

mcp = FastMCP(
    "AdMob-Analyst",
    host=os.getenv("MCP_HOST", "127.0.0.1"),
    port=int(os.getenv("MCP_PORT", "8000")),
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[
            "localhost:*",
            "127.0.0.1:*",
            "admob-mcp.boostvision.net",
            "admob-mcp.boostvision.net:*",
        ],
    ),
)


def _get_account_id(account_id: str = "") -> str:
    """Get account ID from parameter or env var, strip 'accounts/' prefix if present."""
    aid = (account_id or os.getenv("ADMOB_ACCOUNT_ID", "")).strip()
    if not aid:
        raise ValueError(
            "account_id not provided and ADMOB_ACCOUNT_ID env var not set. "
            "Run list_accounts first to find your account ID."
        )
    return aid


def _account_parent(account_id: str) -> str:
    """在预览或创建客户端之前校验账户资源名。"""
    from admob_api import _ensure_resource_name

    return _ensure_resource_name(_get_account_id(account_id))


def _dry_run(parent: str, api_version: str, method: str, request: dict) -> str:
    return json.dumps(
        {
            "ok": True,
            "dryRun": True,
            "account": parent.removeprefix("accounts/"),
            "apiVersion": api_version,
            "method": method,
            "request": request,
        },
        ensure_ascii=False,
        indent=2,
    )


def _parse_csv_enum(raw: str) -> list[str]:
    """Parse comma-separated enum string, auto upper-case."""
    return [item.strip().upper() for item in raw.split(",") if item.strip()]


def _tool_error(exc: Exception) -> str:
    """Format sanitized error response for MCP tools.

    Strips internal paths and sensitive details before returning to caller.
    Full stack trace is only written to stderr via logger.exception().
    """
    try:
        from googleapiclient.errors import HttpError

        if isinstance(exc, HttpError):
            return json.dumps(
                {
                    "ok": False,
                    "status": exc.resp.status,
                    "detail": exc.reason,
                },
                ensure_ascii=False,
            )
    except ImportError:
        pass

    # Sanitize: strip file system paths from error message
    msg = str(exc)
    msg = re.sub(r"[~/\\][\w~/\\\-. ]+", "<path>", msg)
    return json.dumps(
        {"ok": False, "error_type": type(exc).__name__, "detail": msg},
        ensure_ascii=False,
    )


# ── Account Management Tools ──


@mcp.tool()
def list_accounts() -> str:
    """列出所有 AdMob 发布者账户，返回账户 ID 和名称列表"""
    try:
        from auth import get_admob_service
        from admob_api import list_accounts as _list_accounts

        service = get_admob_service()
        result = _list_accounts(service)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_accounts failed")
        return _tool_error(e)


@mcp.tool()
def get_account(account_id: str) -> str:
    """获取指定 AdMob 账户的详细信息"""
    try:
        from auth import get_admob_service
        from admob_api import get_account as _get_account

        service = get_admob_service()
        result = _get_account(service, account_id)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("get_account failed")
        return _tool_error(e)


@mcp.tool()
def list_apps(account_id: str = "") -> str:
    """列出账户下所有已注册的应用"""
    try:
        from auth import get_admob_service
        from admob_api import list_apps as _list_apps

        service = get_admob_service()
        aid = _get_account_id(account_id)
        result = _list_apps(service, aid)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_apps failed")
        return _tool_error(e)


@mcp.tool()
def list_ad_units(account_id: str = "") -> str:
    """列出账户下所有广告单元（Banner、插屏、激励视频等）"""
    try:
        from auth import get_admob_service
        from admob_api import list_ad_units as _list_ad_units

        service = get_admob_service()
        aid = _get_account_id(account_id)
        result = _list_ad_units(service, aid)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_ad_units failed")
        return _tool_error(e)


@mcp.tool()
def create_ad_unit(body_json: str, account_id: str = "", dry_run: bool = True) -> str:
    """创建广告单元（v1beta 写操作）。需要账户白名单和 admob.monetization scope。

    body_json 是 AdUnit 的 JSON 对象字符串，字段如下。
      - appId 为应用 ID，格式为 ca-app-pub-XXX~YYY
      - displayName 最多 80 个字符
      - adFormat 可选 APP_OPEN、BANNER、INTERSTITIAL、NATIVE、REWARDED、
        REWARDED_INTERSTITIAL。旧格式 BANNER_INTERSTITIAL 已停止新建
      - adTypes 为数组，元素可为 RICH_MEDIA 或 VIDEO
      - rewardSettings 仅在 adFormat 为 REWARDED 时可设置，包含
        unitAmount（int64 字符串）和 unitType（字符串）
      - name 为资源名，adUnitId 为只读输出

    默认只在本地预览。请向用户展示请求，得到确认后再用 dry_run=False 调用。
    未开通白名单的账户会收到 403。测试单元可用 batch_delete_ad_units 清理。"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import create_ad_unit as _create

        parent = _account_parent(account_id)
        body = _parse_json_arg("body_json", body_json)
        if dry_run:
            return _dry_run(parent, "v1beta", "adUnits.create", body)
        result = _create(get_admob_service_v1beta(), parent, body)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("create_ad_unit failed")
        return _tool_error(e)


@mcp.tool()
def batch_delete_ad_units(
    ad_unit_ids_json: str, account_id: str = "", dry_run: bool = True,
) -> str:
    """仅用于清理标准广告单元测试数据（v1alpha）。ad_unit_ids_json 是完整 adUnitId 的 JSON 数组。

    每次先列出账户的广告单元。任一 ID 未知或 displayName 不含 _DELETE_ME 就拒绝整批。
    默认向服务端发送 dryRun=true 校验。请向用户展示待删 ID 和结果，得到确认后再用 dry_run=False 调用。
    超时或 5xx 后可能已部分或全部成功，必须先用 list_ad_units 回读，禁止自动重试。"""
    try:
        from auth import get_admob_service_v1alpha
        from admob_api import batch_delete_ad_units as _delete

        parent = _account_parent(account_id)
        ids = json.loads(ad_unit_ids_json)
        if not isinstance(ids, list) or not ids or not all(
            isinstance(unit_id, str) and unit_id.strip() for unit_id in ids
        ):
            raise ValueError("ad_unit_ids_json must be a non-empty JSON array of ad unit IDs")
        result = _delete(get_admob_service_v1alpha(), parent, ids, dry_run=dry_run)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("batch_delete_ad_units failed")
        return _tool_error(e)


# ── v1alpha AdMob Network Waterfall ──


@mcp.tool()
def list_waterfall_ad_units(
    account_id: str = "",
    app_id: str = "",
    display_name_contains: str = "",
    max_items: int = 100,
) -> str:
    """列出 AdMob Network 瀑布流广告单元（v1alpha）。

    客户端按 app_id 精确匹配、按 display_name_contains 忽略大小写匹配子串。
    max_items 限制过滤后的总条数，返回 count、truncated 和 nextPageToken。"""
    try:
        from auth import get_admob_service_v1alpha
        from admob_api import list_waterfall_ad_units as _list

        parent = _account_parent(account_id)
        if max_items < 0:
            raise ValueError("max_items must be non-negative")
        result = _list(
            get_admob_service_v1alpha(), parent, app_id=app_id.strip(),
            display_name_contains=display_name_contains, max_items=max_items,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_waterfall_ad_units failed")
        return _tool_error(e)


def _parse_waterfall_units(ad_units_json: str) -> list[dict]:
    items = json.loads(ad_units_json)
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise ValueError("ad_units_json must be a JSON array of 1 to 100 ad units")
    if not all(isinstance(item, dict) for item in items):
        raise ValueError("Each AdMobNetworkWaterfallAdUnit must be a JSON object")
    return items


@mcp.tool()
def batch_create_waterfall_ad_units(
    ad_units_json: str, account_id: str = "", dry_run: bool = True,
) -> str:
    """批量创建 AdMob Network 瀑布流广告单元（v1alpha）。

    ad_units_json 是 1 至 100 个 AdMobNetworkWaterfallAdUnit 对象的 JSON 数组，工具自动添加 parent。
    默认只在本地预览。请向用户展示请求，得到确认后再用 dry_run=False 调用。
    超时或 5xx 后可能已部分或全部成功，必须先用 list_waterfall_ad_units 回读，禁止自动重试。"""
    try:
        from auth import get_admob_service_v1alpha
        from admob_api import batch_create_waterfall_ad_units as _create

        parent = _account_parent(account_id)
        units = _parse_waterfall_units(ad_units_json)
        body = {
            "requests": [
                {"parent": parent, "adMobNetworkWaterfallAdUnit": unit} for unit in units
            ],
        }
        if dry_run:
            return _dry_run(parent, "v1alpha", "adMobNetworkWaterfallAdUnits.batchCreate", body)
        result = _create(get_admob_service_v1alpha(), parent, body)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("batch_create_waterfall_ad_units failed")
        return _tool_error(e)


@mcp.tool()
def batch_update_waterfall_ad_units(
    ad_units_json: str, update_mask: str, account_id: str = "", dry_run: bool = True,
) -> str:
    """批量更新 AdMob Network 瀑布流广告单元（v1alpha）。本工具自行限制每批 1 至 100 项。

    ad_units_json 是 AdMobNetworkWaterfallAdUnit 对象的 JSON 数组，每项须有本账户的完整 name。
    update_mask 必填，空值会替换整个对象。可用 display_name、cpm_floor_settings、
    cpm_floor_settings.global_floor_micros、cpm_floor_settings.region_cpm_floors，用逗号分隔。
    默认只在本地预览。请向用户展示请求，得到确认后再用 dry_run=False 调用。
    超时或 5xx 后可能已部分或全部成功，必须先用 list_waterfall_ad_units 回读，禁止自动重试。"""
    try:
        from auth import get_admob_service_v1alpha
        from admob_api import batch_update_waterfall_ad_units as _update

        parent = _account_parent(account_id)
        units = _parse_waterfall_units(ad_units_json)
        if not update_mask or not all(path.strip() for path in update_mask.split(",")):
            raise ValueError("update_mask must specify fields to update")
        name_pattern = re.compile(re.escape(parent) + r"/adMobNetworkWaterfallAdUnits/[^/\s]+")
        for unit in units:
            name = unit.get("name")
            if not isinstance(name, str) or not name_pattern.fullmatch(name):
                raise ValueError("Each name must identify a waterfall ad unit in this account")
        body = {
            "requests": [{"adMobNetworkWaterfallAdUnit": unit} for unit in units],
            "updateMask": update_mask,
        }
        if dry_run:
            return _dry_run(parent, "v1alpha", "adMobNetworkWaterfallAdUnits.batchUpdate", body)
        result = _update(get_admob_service_v1alpha(), parent, body)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("batch_update_waterfall_ad_units failed")
        return _tool_error(e)


# ── Report Tools ──


@mcp.tool()
def fetch_network_report(
    days: int = 7,
    dimensions: str = "DATE",
    metrics: str = "",
    account_id: str = "",
    currency: str = "USD",
    max_rows: int = 100000,
    include_today: bool = False,
    timezone: str = "",
) -> str:
    """生成 AdMob 网络报告。
    维度(dimensions): DATE, MONTH, WEEK, AD_UNIT, APP, AD_TYPE, COUNTRY, FORMAT, PLATFORM（逗号分隔）。
    指标(metrics): ESTIMATED_EARNINGS, IMPRESSIONS, CLICKS, AD_REQUESTS, IMPRESSION_CTR, IMPRESSION_RPM, MATCHED_REQUESTS, MATCH_RATE, SHOW_RATE（逗号分隔，留空使用默认全部指标）。
    日期范围默认截止到昨天（AdMob 当天数据未结算、不完整）；include_today=True 才纳入今天的部分数据。
    日期边界默认按账户报表时区(reportingTimeZone)判定「今天/昨天」（聚合始终按账户报表时区）；timezone 传 IANA 时区名可覆盖边界计算。
    比率类指标（IMPRESSION_CTR / MATCH_RATE / SHOW_RATE）返回 0–1 的小数，需自行 ×100 换算成百分比。"""
    try:
        from auth import get_admob_service
        from admob_api import generate_network_report

        service = get_admob_service()
        aid = _get_account_id(account_id)
        dim_list = _parse_csv_enum(dimensions)
        met_list = _parse_csv_enum(metrics) or None

        result = generate_network_report(
            service,
            aid,
            days=days,
            dimensions=dim_list,
            metrics=met_list,
            currency_code=currency,
            max_rows=max_rows,
            include_today=include_today,
            timezone=timezone.strip() or None,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("fetch_network_report failed")
        return _tool_error(e)


@mcp.tool()
def fetch_mediation_report(
    days: int = 7,
    dimensions: str = "DATE,AD_SOURCE",
    metrics: str = "",
    account_id: str = "",
    currency: str = "USD",
    max_rows: int = 100000,
    include_today: bool = False,
    timezone: str = "",
) -> str:
    """生成 AdMob 中介报告，按广告源查看表现。
    维度(dimensions): DATE, MONTH, WEEK, AD_SOURCE, AD_SOURCE_INSTANCE, AD_UNIT, APP, COUNTRY, FORMAT, PLATFORM（逗号分隔）。
    指标(metrics): ESTIMATED_EARNINGS, IMPRESSIONS, CLICKS, MATCHED_REQUESTS, OBSERVED_ECPM（逗号分隔，留空使用默认指标）。
    日期范围默认截止到昨天（AdMob 当天数据未结算、不完整）；include_today=True 才纳入今天的部分数据。
    日期边界默认按账户报表时区(reportingTimeZone)判定「今天/昨天」（聚合始终按账户报表时区）；timezone 传 IANA 时区名可覆盖边界计算。"""
    try:
        from auth import get_admob_service
        from admob_api import generate_mediation_report

        service = get_admob_service()
        aid = _get_account_id(account_id)
        dim_list = _parse_csv_enum(dimensions)
        met_list = _parse_csv_enum(metrics) or None

        result = generate_mediation_report(
            service,
            aid,
            days=days,
            dimensions=dim_list,
            metrics=met_list,
            currency_code=currency,
            max_rows=max_rows,
            include_today=include_today,
            timezone=timezone.strip() or None,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("fetch_mediation_report failed")
        return _tool_error(e)


@mcp.tool()
def fetch_revenue(
    days: int = 7,
    account_id: str = "",
    currency: str = "USD",
    include_today: bool = False,
    timezone: str = "",
) -> str:
    """快捷查询：获取指定天数的每日广告收入汇总，返回每日明细和总计。
    日期范围默认截止到昨天（AdMob 当天数据未结算、不完整）；include_today=True 才纳入今天的部分数据。
    日期边界默认按账户报表时区(reportingTimeZone)判定「今天/昨天」；timezone 传 IANA 时区名可覆盖边界计算。"""
    try:
        from auth import get_admob_service
        from admob_api import generate_network_report

        service = get_admob_service()
        aid = _get_account_id(account_id)

        report = generate_network_report(
            service,
            aid,
            days=days,
            dimensions=["DATE"],
            metrics=["ESTIMATED_EARNINGS"],
            currency_code=currency,
            include_today=include_today,
            timezone=timezone.strip() or None,
        )

        total = sum(
            Decimal(row.get("ESTIMATED_EARNINGS", "0"))
            for row in report["rows"]
        )
        result = {
            "total_earnings": str(total),
            "currency": currency,
            "days": days,
            "matching_row_count": report["matching_row_count"],
            "warnings": report["warnings"],
            "daily_breakdown": report["rows"],
        }
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("fetch_revenue failed")
        return _tool_error(e)


# ── Mediation 管理工具（白名单接口）──


def _parse_json_arg(name: str, raw: str) -> dict:
    """Parse a JSON object string argument; raise ValueError with a helpful message."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError(f"{name} must be a non-empty JSON object string")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"{name} is not valid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise ValueError(f"{name} must be a JSON object")
    return obj


_MG_DEFAULT_FIELDS = (
    "mediationGroups("
    "name,mediationGroupId,displayName,state,mediationAbExperimentState,targeting"
    "),nextPageToken"
)


def _compose_mg_filter(
    state: str,
    platform: str,
    ad_format: str,
    extra: str,
) -> Optional[str]:
    """Compose AdMob mediationGroups list filter from convenience args + raw expr.

    AdMob v1beta only supports STATE / PLATFORM / FORMAT as filter fields; any
    other field (e.g. AD_UNIT_ID, MEDIATION_GROUP_ID) is rejected with HTTP 400.
    """
    parts: list[str] = []
    if state:
        parts.append(f'STATE = "{state.strip().upper()}"')
    if platform:
        parts.append(f'PLATFORM = "{platform.strip().upper()}"')
    if ad_format:
        parts.append(f'FORMAT = "{ad_format.strip().upper()}"')
    if extra:
        parts.append(f"({extra.strip()})")
    return " AND ".join(parts) if parts else None


@mcp.tool()
def list_mediation_groups(
    account_id: str = "",
    state: str = "",
    platform: str = "",
    ad_format: str = "",
    filter_expr: str = "",
    display_name_contains: str = "",
    page_size: int = 50,
    max_items: int = 100,
    fields: str = "",
    full_response: bool = False,
) -> str:
    """列出 Mediation Groups（中介组），含分页/过滤/字段裁剪。需要白名单权限。

    便捷过滤（会自动 AND 拼接到 filter，AdMob 仅支持以下字段）：
      - state: ENABLED | DISABLED
      - platform: ANDROID | IOS
      - ad_format: BANNER | INTERSTITIAL | REWARDED | REWARDED_INTERSTITIAL | NATIVE | APP_OPEN

    其他参数：
      - filter_expr: 原始 AdMob 过滤表达式，会与上面便捷条件 AND 拼接。注意 AdMob v1beta
        实测仅支持 STATE / PLATFORM / FORMAT 字段，AD_UNIT_ID / MEDIATION_GROUP_ID 等
        会被拒绝为 "Invalid field name"。
      - display_name_contains: 客户端 displayName 子串过滤（大小写不敏感）。AdMob
        服务端过滤不支持 displayName，因此该过滤在分页时逐页应用，max_items 计的是
        过滤后的命中条数。
      - page_size: 单次 RPC 页大小，默认 50
      - max_items: 跨页总条数上限，默认 100；返回结果含 truncated 与 nextPageToken；
        大账户（>500 groups）配合 full_response=True 一次取回会超过工具结果上限，请保持
        默认 max_items 或自行翻页
      - fields: 自定义 FieldMask；留空则使用默认裁剪（去掉沉重的 mediationGroupLines）
      - full_response: True 时返回完整字段（忽略 fields 参数）"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import list_mediation_groups as _list

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        composed_filter = _compose_mg_filter(
            state, platform, ad_format, filter_expr,
        )
        if full_response:
            fields_arg: Optional[str] = None
        else:
            fields_arg = fields.strip() or _MG_DEFAULT_FIELDS

        result = _list(
            service, aid,
            filter_expr=composed_filter,
            page_size=page_size or None,
            max_items=max_items or None,
            fields=fields_arg,
            display_name_contains=display_name_contains.strip() or None,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_mediation_groups failed")
        return _tool_error(e)


def _validate_group_id(mediation_group_id: str) -> None:
    if not re.fullmatch(r"[0-9]+", mediation_group_id):
        raise ValueError("mediation_group_id must contain only digits")


@mcp.tool()
def get_mediation_group(mediation_group_id: str, account_id: str = "") -> str:
    """按纯数字 ID 回读完整中介组（v1alpha），包含线路和自定义定向。找不到时返回错误。"""
    try:
        from auth import get_admob_service_v1alpha
        from admob_api import get_mediation_group as _get

        parent = _account_parent(account_id)
        _validate_group_id(mediation_group_id)
        result = _get(get_admob_service_v1alpha(), parent, mediation_group_id)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("get_mediation_group failed")
        return _tool_error(e)


def _mediation_service_factory(api_version: str):
    from auth import get_admob_service_v1alpha, get_admob_service_v1beta

    if api_version == "v1beta":
        return get_admob_service_v1beta
    if api_version == "v1alpha":
        return get_admob_service_v1alpha
    raise ValueError("api_version must be v1beta or v1alpha")


@mcp.tool()
def create_mediation_group(
    body_json: str,
    account_id: str = "",
    api_version: str = "v1beta",
    dry_run: bool = True,
) -> str:
    """创建 Mediation Group。需要 admob.monetization scope（写权限）。

    默认只在本地预览。请向用户展示请求，得到确认后再用 dry_run=False 调用。
    api_version 默认 v1beta。仅 v1alpha 支持 targeting.customTargetingExpression，示例值如下。
      {"expressions":[{"key":"region","valueExpressions":[
        {"operatorType":"IN","valueType":"STRING","stringValues":["north"]}]}]}

    body_json 关键字段（MediationGroup）：
      - displayName (str)
      - state ("ENABLED" | "DISABLED")
      - targeting:
          {"platform":"ANDROID|IOS",
           "format":"BANNER|INTERSTITIAL|REWARDED|REWARDED_INTERSTITIAL|NATIVE|APP_OPEN",
           "adUnitIds":["ca-app-pub-XXX/123", ...]}        # ⚠ 短字符串，非 resource name
      - mediationGroupLines: **map<string, MediationGroupLine>**（不是数组），
        每条新线路的键必须是不同的负整数占位 ID（如 "-1"、"-2"），
        AdMob 返回时会替换为自动生成的线路 ID。
        每条 MediationGroupLine 的 adUnitMappings 也是 map<string, string>，
        **key = 完整 ca-app-pub-XXX/123，value = 对应 mapping 的 resource name**。
        targeted ad unit 的格式必须与 targeting.format 一致，否则 400。
        允许传空 map `{}`，AdMob 会自动加一条默认 AdMob Network line。"""
    try:
        from admob_api import create_mediation_group as _create

        parent = _account_parent(account_id)
        get_service = _mediation_service_factory(api_version)
        body = _parse_json_arg("body_json", body_json)
        if dry_run:
            return _dry_run(parent, api_version, "mediationGroups.create", body)
        result = _create(get_service(), parent, body)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("create_mediation_group failed")
        return _tool_error(e)


@mcp.tool()
def update_mediation_group(
    mediation_group_id: str,
    body_json: str,
    update_mask: str = "",
    account_id: str = "",
    api_version: str = "v1beta",
    dry_run: bool = True,
) -> str:
    """更新 Mediation Group（PATCH）。需要 admob.monetization scope。

    默认只在本地预览。请向用户展示请求，得到确认后再用 dry_run=False 调用。
    api_version 默认 v1beta。仅 v1alpha 支持 targeting.customTargetingExpression，示例见
    create_mediation_group。v1alpha 文档未列出该字段的专用 update_mask。

    mediation_group_id 为组 ID（不含 accounts/.../mediationGroups/ 前缀）。
    update_mask 为逗号分隔的字段路径。此前将整个 `mediationGroupLines` 字段
    作为 mask 时，API 拒绝了请求。v1beta 官方文档列出的以下路径尚未在真实 API 上验证。

      - mediation_group_lines["{line_id}"]
      - mediation_group_lines["{line_id}"].ad_unit_mappings["{ad_unit_id}"]
      - mediation_group_lines["{line_id}"].cpm_micros
      - mediation_group_lines["{line_id}"].cpm_mode
      - mediation_group_lines["{line_id}"].state
      - mediation_group_lines["{line_id}"].display_name
      - targeting.ad_unit_ids

    body_json 中 mediationGroupLines 的键必须与 mask 中的 line_id 相同。
    每条新线路使用不同的负整数作为占位 ID。以下示例预览把已有 MANUAL 线路的
    CPM 调为 1.50 美元的请求。

        update_mediation_group(
            mediation_group_id="0000000000000001",
            body_json='{"mediationGroupLines":{"1234567890123456":{"cpmMicros":"1500000"}}}',
            update_mask='mediation_group_lines["1234567890123456"].cpm_micros',
            account_id="pub-0000000000000000",
        )

    cpmMode 仅完整支持 MANUAL 和 LIVE。cpmMicros 是以微美元为单位的 int64
    字符串，最低 "10000"（0.01 美元），LIVE 模式会忽略该值。
    线路 state 的 REMOVED 仅用于输入，移除后无法恢复。"""
    try:
        from admob_api import update_mediation_group as _update

        parent = _account_parent(account_id)
        _validate_group_id(mediation_group_id)
        get_service = _mediation_service_factory(api_version)
        body = _parse_json_arg("body_json", body_json)
        if dry_run:
            request = {**body, "updateMask": update_mask} if update_mask else body
            return _dry_run(parent, api_version, "mediationGroups.patch", request)
        result = _update(
            get_service(), parent, mediation_group_id, body,
            update_mask=update_mask or None,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("update_mediation_group failed")
        return _tool_error(e)


@mcp.tool()
def create_mediation_ab_experiment(
    mediation_group_id: str,
    body_json: str,
    account_id: str = "",
) -> str:
    """在指定 Mediation Group 下创建 A/B 实验。需要 admob.monetization scope。

    body_json 关键字段（MediationAbExperiment）：
      - displayName (str)
      - treatmentMediationLines: **list of {mediationGroupLine: MediationGroupLine}**
        （注意每条 line 必须包一层 `mediationGroupLine`），且**不要**给 line 写 `id`，
        AdMob 会自动分配；写了会报 "Treatment mediation lines shouldn't specify an Id"
      - treatmentTrafficPercentage: 字符串 "1"–"99"
      - variantLeader: "CONTROL" | "TREATMENT" | "VARIANT_LEADER_UNSPECIFIED"
        （实验自然结束时默认胜出方）

    ⚠ controlMediationLines 是 readOnly 字段，AdMob 会自动从 parent group 当前 lines
    继承，**不要**在 body 里传，否则 schema 会报 unknown field。

    最小 body 示例：
      {"displayName":"exp1",
       "treatmentMediationLines":[{"mediationGroupLine":{"displayName":"l","adSourceId":"...","cpmMode":"LIVE","state":"ENABLED"}}],
       "treatmentTrafficPercentage":"1",
       "variantLeader":"CONTROL"}"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import create_mediation_ab_experiment as _create

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        body = _parse_json_arg("body_json", body_json)
        result = _create(service, aid, mediation_group_id, body)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("create_mediation_ab_experiment failed")
        return _tool_error(e)


@mcp.tool()
def stop_mediation_ab_experiment(
    mediation_group_id: str,
    variant_choice: str = "",
    account_id: str = "",
) -> str:
    """停止指定 Mediation Group 上正在运行的 A/B 实验。需要 admob.monetization scope。

    AdMob v1beta 的 stop 端点路径只到 `mediationAbExperiments`，不带 experiment id
    （每个 group 同一时刻仅允许 1 个实验在跑），因此无需也不能传 experiment_id。

    variant_choice 可选枚举：
      - 'VARIANT_CHOICE_A'：保留对照组（control，原 lines）
      - 'VARIANT_CHOICE_B'：采用实验组（treatment lines）写回 group
      - 留空：不指定（仅在实验已自然结束时合法）"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import stop_mediation_ab_experiment as _stop

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        result = _stop(
            service, aid, mediation_group_id,
            variant_choice=variant_choice or None,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("stop_mediation_ab_experiment failed")
        return _tool_error(e)


@mcp.tool()
def list_ad_unit_mappings(
    ad_unit_id: str,
    filter_expr: str = "",
    page_size: int = 0,
    account_id: str = "",
) -> str:
    """列出指定 Ad Unit 下所有 Ad Unit Mappings（第三方广告源映射）。
    ad_unit_id 为广告单元 ID（不含 accounts/.../adUnits/ 前缀）。
    filter_expr 例: 'STATE = "ENABLED"' 或 'ADAPTER_ID = "...". """
    try:
        from auth import get_admob_service_v1beta
        from admob_api import list_ad_unit_mappings as _list

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        result = _list(
            service, aid, ad_unit_id,
            filter_expr=filter_expr or None,
            page_size=page_size or None,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_ad_unit_mappings failed")
        return _tool_error(e)


@mcp.tool()
def create_ad_unit_mapping(
    ad_unit_id: str,
    body_json: str,
    account_id: str = "",
) -> str:
    """创建单个 Ad Unit Mapping。需要 admob.monetization scope。

    body_json 关键字段（AdUnitMapping）：
      - displayName (str)
      - adapterId (str)
      - adUnitConfigurations: map<string,string>，key 是 adapter 元数据里的
        adapterConfigMetadataId（如 AdMob Network Android 是 "118"），不是 label 名
      - state: 仅支持 "ENABLED"，AdMob v1beta 没有 "DISABLED" 枚举

    ⚠ AdMob 会按 (adapterId + adUnitConfigurations) 做去重——配置完全相同时二次创建
    会复用旧 mapping 的 id 并仅更新 displayName，不会创建新行。"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import create_ad_unit_mapping as _create

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        body = _parse_json_arg("body_json", body_json)
        result = _create(service, aid, ad_unit_id, body)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("create_ad_unit_mapping failed")
        return _tool_error(e)


@mcp.tool()
def batch_create_ad_unit_mappings(
    requests_json: str,
    account_id: str = "",
) -> str:
    """批量创建 Ad Unit Mappings。需要 admob.monetization scope。

    requests_json 为 JSON 数组，每项必须形如：
      {"parent":"accounts/pub-XXX/adUnits/123","adUnitMapping":{...}}

    ⚠ 字段名是 `parent`（**不是** `adUnitId`）。`adUnitMapping.state` 只接受
    "ENABLED"，传 "DISABLED" 会被拒绝为 invalid enum。同 create_ad_unit_mapping，
    AdMob 按 (adapterId + adUnitConfigurations) 去重，相同配置会复用旧 id。"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import batch_create_ad_unit_mappings as _batch

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        raw = (requests_json or "").strip()
        if not raw:
            raise ValueError("requests_json must be a non-empty JSON array")
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError("requests_json must be a JSON array")
        result = _batch(service, aid, items)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("batch_create_ad_unit_mappings failed")
        return _tool_error(e)


@mcp.tool()
def list_ad_sources(account_id: str = "") -> str:
    """列出账户可用的 Ad Sources（如 AdMob Network、Meta、AppLovin 等），
    返回的 adSourceId 用于查询 adapters 和构造 mediation lines。"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import list_ad_sources as _list

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        result = _list(service, aid)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_ad_sources failed")
        return _tool_error(e)


@mcp.tool()
def list_adapters(ad_source_id: str, account_id: str = "") -> str:
    """列出指定 Ad Source 下的 Adapters（按平台/广告格式划分）。
    返回 adapterId 与 adapterConfigMetadata（构造 AdUnitMapping.adUnitConfigurations 时需要的 key）。"""
    try:
        from auth import get_admob_service_v1beta
        from admob_api import list_adapters as _list

        service = get_admob_service_v1beta()
        aid = _get_account_id(account_id)
        result = _list(service, aid, ad_source_id)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("list_adapters failed")
        return _tool_error(e)


def _build_streamable_http_app(mcp_path: str = "/mcp"):
    """Build a raw ASGI app with Streamable HTTP transport.

    Uses is_json_response_enabled=True so POST responses return
    application/json instead of text/event-stream, which is required
    for Claude Code's MCP HTTP client.
    """
    import asyncio
    import uuid

    from starlette.requests import Request
    from starlette.responses import Response
    from mcp.server.streamable_http import StreamableHTTPServerTransport

    _sessions: dict[str, StreamableHTTPServerTransport] = {}
    _tasks: dict[str, asyncio.Task] = {}

    # Get the underlying low-level server from FastMCP
    _server = mcp._mcp_server

    async def _run_mcp_session(
        transport: StreamableHTTPServerTransport,
        session_id: str,
        ready_event: asyncio.Event,
    ):
        try:
            async with transport.connect() as (read_stream, write_stream):
                ready_event.set()
                await _server.run(
                    read_stream,
                    write_stream,
                    _server.create_initialization_options(),
                )
        except Exception:
            logger.exception("MCP session %s crashed", session_id)
        finally:
            ready_event.set()
            _sessions.pop(session_id, None)
            _tasks.pop(session_id, None)

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
            return

        if scope["type"] != "http":
            return

        request = Request(scope, receive, send)

        if scope["path"] != mcp_path:
            resp = Response("Not Found", status_code=404)
            await resp(scope, receive, send)
            return

        if request.method not in ("GET", "POST", "DELETE"):
            resp = Response("Method Not Allowed", status_code=405)
            await resp(scope, receive, send)
            return

        session_id = request.headers.get("mcp-session-id")

        if request.method == "GET":
            if session_id and session_id in _sessions:
                transport = _sessions[session_id]
                await transport.handle_request(scope, receive, send)
                return

        if request.method == "POST":
            if session_id and session_id in _sessions:
                transport = _sessions[session_id]
                await transport.handle_request(scope, receive, send)
                return

            # New session
            new_session_id = str(uuid.uuid4())
            transport = StreamableHTTPServerTransport(
                mcp_session_id=new_session_id,
                is_json_response_enabled=True,
            )
            _sessions[new_session_id] = transport
            ready_event = asyncio.Event()
            _tasks[new_session_id] = asyncio.create_task(
                _run_mcp_session(transport, new_session_id, ready_event)
            )
            await ready_event.wait()
            await transport.handle_request(scope, receive, send)
            return

        if request.method == "DELETE":
            if session_id and session_id in _sessions:
                transport = _sessions.pop(session_id, None)
                task = _tasks.pop(session_id, None)
                if transport:
                    transport.terminate()
                    await transport.handle_request(scope, receive, send)
                if task:
                    task.cancel()
                return

        resp = Response("Bad Request", status_code=400)
        await resp(scope, receive, send)

    return app


def main():
    parser = argparse.ArgumentParser(description="AdMob MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="Transport mode (default: stdio)",
    )
    parser.add_argument(
        "--host", default=None, help="Host override for HTTP transports",
    )
    parser.add_argument(
        "--port", type=int, default=None, help="Port override for HTTP transports",
    )
    args = parser.parse_args()

    if args.transport == "streamable-http":
        import uvicorn

        host = args.host or os.getenv("MCP_HOST", "127.0.0.1")
        port = args.port or int(os.getenv("MCP_PORT", "8000"))
        app = _build_streamable_http_app()
        logger.info("Starting Streamable HTTP transport on %s:%d/mcp", host, port)
        uvicorn.run(app, host=host, port=port)
    else:
        mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
