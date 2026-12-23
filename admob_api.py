from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

# Cache reporting timezone per account resource name to avoid an extra
# accounts.get RPC on every report call. None means "unknown / fall back to
# server local timezone".
_REPORTING_TZ_CACHE: dict[str, Optional[str]] = {}


def list_accounts(service) -> list[dict]:
    """List all AdMob publisher accounts (handles pagination)."""
    accounts = []
    request = service.accounts().list()
    while request is not None:
        resp = request.execute()
        accounts.extend(resp.get("account", []))
        request = service.accounts().list_next(request, resp)
    return accounts


def get_account(service, account_id: str) -> dict:
    """Get a specific account by ID."""
    name = _ensure_resource_name(account_id, "accounts")
    return service.accounts().get(name=name).execute()


def get_reporting_timezone(service, account_id: str) -> Optional[str]:
    """Return the account's reporting timezone (IANA name), cached per account.

    AdMob aggregates report data by the account's reporting timezone, so date
    boundaries must be computed in that zone — using the server's local time
    can shift the whole range by a day. Returns None if the account exposes no
    timezone or the lookup fails, letting callers fall back to local time.
    """
    name = _ensure_resource_name(account_id, "accounts")
    if name in _REPORTING_TZ_CACHE:
        return _REPORTING_TZ_CACHE[name]
    try:
        tz = get_account(service, account_id).get("reportingTimeZone") or None
    except Exception:
        tz = None
    _REPORTING_TZ_CACHE[name] = tz
    return tz


def list_apps(service, account_id: str) -> list[dict]:
    """List all apps under an account (handles pagination)."""
    parent = _ensure_resource_name(account_id, "accounts")
    apps = []
    request = service.accounts().apps().list(parent=parent)
    while request is not None:
        resp = request.execute()
        apps.extend(resp.get("apps", []))
        request = service.accounts().apps().list_next(request, resp)
    return apps


def list_ad_units(service, account_id: str) -> list[dict]:
    """List all ad units under an account (handles pagination)."""
    parent = _ensure_resource_name(account_id, "accounts")
    ad_units = []
    request = service.accounts().adUnits().list(parent=parent)
    while request is not None:
        resp = request.execute()
        ad_units.extend(resp.get("adUnits", []))
        request = service.accounts().adUnits().list_next(request, resp)
    return ad_units


def create_ad_unit(service, account_id: str, body: dict) -> dict:
    """创建广告单元（v1beta 写操作）。需要账户白名单和 admob.monetization scope。

    AdUnit 包含 appId、displayName、adFormat、adTypes 和可选的 rewardSettings。
    name 为资源名，adUnitId 为只读输出。测试数据可用 v1alpha batchDelete 清理。
    """
    parent = _ensure_resource_name(account_id, "accounts")
    return (
        service.accounts()
        .adUnits()
        .create(parent=parent, body=body)
        .execute(num_retries=0)
    )


def batch_delete_ad_units(
    service, account_id: str, ad_unit_ids: list[str], dry_run: bool = True,
) -> dict:
    """仅允许批量删除带 _DELETE_ME 标记的标准广告单元，预检也要核对全部 ID。"""
    parent = _ensure_resource_name(account_id)
    names = {
        unit.get("adUnitId"): unit.get("displayName") or ""
        for unit in list_ad_units(service, parent)
    }
    for unit_id in ad_unit_ids:
        if unit_id not in names:
            raise ValueError("Unknown ad unit ID in this account")
        if "_DELETE_ME" not in names[unit_id]:
            raise ValueError("Every ad unit displayName must contain _DELETE_ME")
    body = {"adUnitIds": ad_unit_ids, "dryRun": dry_run}
    return (
        service.accounts()
        .adUnits()
        .batchDelete(parent=parent, body=body)
        .execute(num_retries=0)
    )


def list_waterfall_ad_units(
    service,
    account_id: str,
    app_id: str = "",
    display_name_contains: str = "",
    max_items: int = 100,
) -> dict:
    """逐页筛选 v1alpha 瀑布流广告单元，按匹配条数截断。"""
    parent = _ensure_resource_name(account_id)
    resource = service.accounts().adMobNetworkWaterfallAdUnits()
    request = resource.list(parent=parent)
    needle = display_name_contains.strip().lower()
    units = []
    truncated = False
    next_token = None
    while request is not None:
        resp = request.execute()
        matches = [
            unit for unit in resp.get("adMobNetworkWaterfallAdUnits", [])
            if (not app_id or unit.get("appId") == app_id)
            and needle in (unit.get("displayName") or "").lower()
        ]
        if max_items and len(units) + len(matches) >= max_items:
            remaining = max_items - len(units)
            units.extend(matches[:remaining])
            next_token = resp.get("nextPageToken")
            truncated = bool(next_token) or len(matches) > remaining
            break
        units.extend(matches)
        request = resource.list_next(request, resp)
    return {
        "adMobNetworkWaterfallAdUnits": units,
        "count": len(units),
        "truncated": truncated,
        "nextPageToken": next_token,
    }


def batch_create_waterfall_ad_units(service, account_id: str, body: dict) -> dict:
    """批量创建 AdMob Network 瀑布流广告单元（v1alpha）。"""
    parent = _ensure_resource_name(account_id)
    return (
        service.accounts()
        .adMobNetworkWaterfallAdUnits()
        .batchCreate(parent=parent, body=body)
        .execute(num_retries=0)
    )


def batch_update_waterfall_ad_units(service, account_id: str, body: dict) -> dict:
    """批量更新 AdMob Network 瀑布流广告单元（v1alpha）。"""
    parent = _ensure_resource_name(account_id)
    return (
        service.accounts()
        .adMobNetworkWaterfallAdUnits()
        .batchUpdate(parent=parent, body=body)
        .execute(num_retries=0)
    )


def _ensure_resource_name(account_id: str, prefix: str = "accounts") -> str:
    """Normalize account_id to resource name format with validation."""
    raw = account_id.strip()
    if not raw:
        raise ValueError("account_id must not be empty")
    if raw.startswith(f"{prefix}/"):
        suffix = raw[len(prefix) + 1:]
        if not suffix or "/" in suffix:
            raise ValueError(f"invalid {prefix} resource name: {account_id}")
        return raw
    if "/" in raw:
        raise ValueError(f"invalid {prefix} id: {account_id}")
    return f"{prefix}/{raw}"


def _today_in(tz: Optional[str]) -> date:
    """Current calendar date in the given IANA timezone, or local date.

    Falls back to the server's local date if tz is empty or unresolvable
    (e.g. missing tz database), so a bad timezone never breaks reporting.
    """
    if tz:
        try:
            return datetime.now(ZoneInfo(tz)).date()
        except Exception:
            pass
    return date.today()


def _make_date_range(
    days: int, include_today: bool = False, tz: Optional[str] = None
) -> dict:
    """Create date range dict for the last N days (inclusive on both ends).

    By default the range ENDS YESTERDAY: AdMob does not finalize the current
    day's data (earnings are unsettled and impressions/requests lag), so
    including today systematically understates totals. Pass include_today=True
    to extend the end to today for near-real-time (but partial) figures.

    `tz` is the IANA reporting timezone used to decide which calendar day
    "today"/"yesterday" is; it should match the account's reporting timezone
    so boundaries align with how AdMob aggregates. None uses server local time.
    """
    if days < 1:
        raise ValueError("days must be >= 1")
    end = _today_in(tz)
    if not include_today:
        end = end - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    return {
        "startDate": {"year": start.year, "month": start.month, "day": start.day},
        "endDate": {"year": end.year, "month": end.month, "day": end.day},
    }


def generate_network_report(
    service,
    account_id: str,
    days: int = 7,
    dimensions: Optional[list[str]] = None,
    metrics: Optional[list[str]] = None,
    currency_code: str = "USD",
    max_rows: int = 100000,
    include_today: bool = False,
    timezone: Optional[str] = None,
) -> dict:
    """Generate AdMob network report. Returns rows and footer metadata.

    By default the date range excludes today (incomplete data); see
    _make_date_range. Pass include_today=True for partial current-day figures.

    timezone: IANA timezone used to pick which calendar days the range covers
    (today/yesterday boundaries). None (default) auto-resolves the account's
    reporting timezone so boundaries match how AdMob settles data. Aggregation
    itself always follows the account's reporting timezone — reportSpec.timeZone
    is intentionally NOT set, since the API currently only accepts
    "America/Los_Angeles" there and defaults to the account zone otherwise.
    """
    if dimensions is None:
        dimensions = ["DATE"]
    if metrics is None:
        metrics = [
            "ESTIMATED_EARNINGS",
            "IMPRESSIONS",
            "CLICKS",
            "AD_REQUESTS",
            "IMPRESSION_CTR",
            "IMPRESSION_RPM",
            "MATCHED_REQUESTS",
            "MATCH_RATE",
            "SHOW_RATE",
        ]

    parent = _ensure_resource_name(account_id, "accounts")
    tz = timezone if timezone is not None else get_reporting_timezone(service, account_id)
    report_spec = {
        "dateRange": _make_date_range(days, include_today, tz),
        "dimensions": dimensions,
        "metrics": metrics,
        "localizationSettings": {"currencyCode": currency_code},
        "maxReportRows": max_rows,
    }
    response = (
        service.accounts()
        .networkReport()
        .generate(parent=parent, body={"reportSpec": report_spec})
        .execute()
    )
    return _parse_report_response(response)


def generate_mediation_report(
    service,
    account_id: str,
    days: int = 7,
    dimensions: Optional[list[str]] = None,
    metrics: Optional[list[str]] = None,
    currency_code: str = "USD",
    max_rows: int = 100000,
    include_today: bool = False,
    timezone: Optional[str] = None,
) -> dict:
    """Generate AdMob mediation report. Returns rows and footer metadata.

    By default the date range excludes today (incomplete data); see
    _make_date_range. Pass include_today=True for partial current-day figures.

    timezone: IANA timezone used to pick which calendar days the range covers
    (today/yesterday boundaries). None (default) auto-resolves the account's
    reporting timezone so boundaries match how AdMob settles data. Aggregation
    itself always follows the account's reporting timezone — reportSpec.timeZone
    is intentionally NOT set, since the API currently only accepts
    "America/Los_Angeles" there and defaults to the account zone otherwise.
    """
    if dimensions is None:
        dimensions = ["DATE", "AD_SOURCE"]
    if metrics is None:
        metrics = [
            "ESTIMATED_EARNINGS",
            "IMPRESSIONS",
            "CLICKS",
            "MATCHED_REQUESTS",
            "OBSERVED_ECPM",
        ]

    parent = _ensure_resource_name(account_id, "accounts")
    tz = timezone if timezone is not None else get_reporting_timezone(service, account_id)
    report_spec = {
        "dateRange": _make_date_range(days, include_today, tz),
        "dimensions": dimensions,
        "metrics": metrics,
        "localizationSettings": {"currencyCode": currency_code},
        "maxReportRows": max_rows,
    }
    response = (
        service.accounts()
        .mediationReport()
        .generate(parent=parent, body={"reportSpec": report_spec})
        .execute()
    )
    return _parse_report_response(response)


# ── Mediation Group / A/B Experiment / Ad Unit Mapping ──


def _ensure_nested_name(account_id: str, *segments: str) -> str:
    """Build resource name like accounts/{aid}/adUnits/{auid}/adUnitMappings/{amid}.

    `segments` is a sequence of (collection, id) pairs flattened, e.g.
    ('adUnits', 'app/...', 'adUnitMappings', '12345').
    """
    if len(segments) % 2 != 0:
        raise ValueError("segments must come in (collection, id) pairs")
    base = _ensure_resource_name(account_id, "accounts")
    parts = [base]
    for collection, ident in zip(segments[0::2], segments[1::2]):
        ident = (ident or "").strip()
        if not ident or "/" in ident:
            raise ValueError(f"invalid {collection} id: {ident}")
        parts.append(f"{collection}/{ident}")
    return "/".join(parts)


def list_mediation_groups(
    service,
    account_id: str,
    filter_expr: Optional[str] = None,
    page_size: Optional[int] = None,
    max_items: Optional[int] = None,
    fields: Optional[str] = None,
    display_name_contains: Optional[str] = None,
) -> dict:
    """List mediation groups with pagination control. Requires admob.readonly scope.

    Args:
        filter_expr: AdMob list filter, e.g. 'STATE = "ENABLED" AND PLATFORM = "ANDROID"'.
            Supported fields: AD_UNIT_ID, STATE, FORMAT, PLATFORM. Function: IS_ANY_OF.
        page_size: Server-side page size (caps per-RPC payload).
        max_items: Total items cap across all pages; stops paging once reached.
            When display_name_contains is set, max_items counts post-filter matches.
        fields: Partial-response FieldMask, e.g.
            "mediationGroups(name,displayName,state,targeting),nextPageToken".
        display_name_contains: Client-side substring filter (case-insensitive) on
            displayName. AdMob server-side filter does not support displayName,
            so this is applied per-page during pagination.

    Returns dict with keys: mediationGroups, count, truncated, nextPageToken.
    `truncated` is True when more results exist beyond what was returned.
    """
    parent = _ensure_resource_name(account_id, "accounts")
    groups: list[dict] = []
    kwargs = {"parent": parent}
    if filter_expr:
        kwargs["filter"] = filter_expr
    if page_size:
        kwargs["pageSize"] = page_size
    if fields:
        kwargs["fields"] = fields

    needle = (display_name_contains or "").strip().lower() or None

    next_token: Optional[str] = None
    truncated = False
    request = service.accounts().mediationGroups().list(**kwargs)
    while request is not None:
        resp = request.execute()
        page_items = resp.get("mediationGroups", [])
        if needle is not None:
            page_items = [
                g for g in page_items
                if needle in (g.get("displayName") or "").lower()
            ]
        if max_items is not None and len(groups) + len(page_items) >= max_items:
            remaining = max_items - len(groups)
            groups.extend(page_items[:remaining])
            next_token = resp.get("nextPageToken")
            truncated = bool(next_token) or len(page_items) > remaining
            break
        groups.extend(page_items)
        request = service.accounts().mediationGroups().list_next(request, resp)

    return {
        "mediationGroups": groups,
        "count": len(groups),
        "truncated": truncated,
        "nextPageToken": next_token,
    }


def get_mediation_group(service, account_id: str, mediation_group_id: str) -> dict:
    """通过 v1alpha 的 ID 过滤回读完整中介组，不裁剪线路或定向字段。"""
    result = list_mediation_groups(
        service, account_id, filter_expr=f'IN(MEDIATION_GROUP_ID, "{mediation_group_id}")',
    )
    for group in result["mediationGroups"]:
        if group.get("mediationGroupId") == mediation_group_id:
            return group
    raise ValueError(f"Mediation group {mediation_group_id} not found")


def create_mediation_group(service, account_id: str, body: dict) -> dict:
    """Create a mediation group. Requires admob.monetization scope.

    body schema (MediationGroup): displayName, targeting, mediationGroupLines, state, ...
    Use a distinct negative integer as the placeholder key for each new line.
    """
    parent = _ensure_resource_name(account_id, "accounts")
    return (
        service.accounts()
        .mediationGroups()
        .create(parent=parent, body=body)
        .execute(num_retries=0)
    )


def update_mediation_group(
    service,
    account_id: str,
    mediation_group_id: str,
    body: dict,
    update_mask: Optional[str] = None,
) -> dict:
    """Patch a mediation group. Requires admob.monetization scope.

    Pass comma-separated paths in `update_mask`. The API previously rejected the
    bare `mediationGroupLines` mask. v1beta documents the following paths, which
    have not yet been verified against the live API.

      - mediation_group_lines["{line_id}"]
      - mediation_group_lines["{line_id}"].ad_unit_mappings["{ad_unit_id}"]
      - mediation_group_lines["{line_id}"].cpm_micros
      - mediation_group_lines["{line_id}"].cpm_mode
      - mediation_group_lines["{line_id}"].state
      - mediation_group_lines["{line_id}"].display_name
      - targeting.ad_unit_ids

    Use the same line ID in the mask and body, with a distinct negative integer
    for each new line. This example sets one existing MANUAL line to USD 1.50 CPM.

        update_mediation_group(
            service, "pub-0000000000000000", "0000000000000001",
            body={"mediationGroupLines": {"1234567890123456": {"cpmMicros": "1500000"}}},
            update_mask='mediation_group_lines["1234567890123456"].cpm_micros',
        )
    """
    name = _ensure_nested_name(account_id, "mediationGroups", mediation_group_id)
    kwargs = {"name": name, "body": body}
    if update_mask:
        kwargs["updateMask"] = update_mask
    return service.accounts().mediationGroups().patch(**kwargs).execute(num_retries=0)


def create_mediation_ab_experiment(
    service,
    account_id: str,
    mediation_group_id: str,
    body: dict,
) -> dict:
    """Create an A/B experiment under a mediation group. Requires admob.monetization scope.

    body schema (MediationAbExperiment): displayName, controlMediationLines,
    treatmentMediationLines, treatmentTrafficPercentage, variantLeader, ...
    """
    parent = _ensure_nested_name(
        account_id, "mediationGroups", mediation_group_id
    )
    return (
        service.accounts()
        .mediationGroups()
        .mediationAbExperiments()
        .create(parent=parent, body=body)
        .execute()
    )


def stop_mediation_ab_experiment(
    service,
    account_id: str,
    mediation_group_id: str,
    variant_choice: Optional[str] = None,
) -> dict:
    """Stop the running A/B experiment under a mediation group.

    AdMob v1beta exposes stop at the collection level
    `accounts/{aid}/mediationGroups/{gid}/mediationAbExperiments` (no experiment id
    in the path) — only one experiment can run per group at a time, so the API
    operates on whatever is currently RUNNING.

    `variant_choice` is the StopMediationAbExperimentRequest.variantChoice enum:
    "VARIANT_CHOICE_A" (keep original/control lines),
    "VARIANT_CHOICE_B" (promote treatment lines), or None.

    Requires admob.monetization scope.
    """
    group = _ensure_nested_name(
        account_id, "mediationGroups", mediation_group_id,
    )
    name = f"{group}/mediationAbExperiments"
    body = {"variantChoice": variant_choice} if variant_choice else {}
    return (
        service.accounts()
        .mediationGroups()
        .mediationAbExperiments()
        .stop(name=name, body=body)
        .execute()
    )


def list_ad_unit_mappings(
    service,
    account_id: str,
    ad_unit_id: str,
    filter_expr: Optional[str] = None,
    page_size: Optional[int] = None,
) -> list[dict]:
    """List ad unit mappings under an ad unit (handles pagination)."""
    parent = _ensure_nested_name(account_id, "adUnits", ad_unit_id)
    mappings: list[dict] = []
    kwargs = {"parent": parent}
    if filter_expr:
        kwargs["filter"] = filter_expr
    if page_size:
        kwargs["pageSize"] = page_size
    request = service.accounts().adUnits().adUnitMappings().list(**kwargs)
    while request is not None:
        resp = request.execute()
        mappings.extend(resp.get("adUnitMappings", []))
        request = (
            service.accounts()
            .adUnits()
            .adUnitMappings()
            .list_next(request, resp)
        )
    return mappings


def create_ad_unit_mapping(
    service,
    account_id: str,
    ad_unit_id: str,
    body: dict,
) -> dict:
    """Create an ad unit mapping. Requires admob.monetization scope.

    body schema (AdUnitMapping): displayName, adapterId, adUnitConfigurations(map), state.
    """
    parent = _ensure_nested_name(account_id, "adUnits", ad_unit_id)
    return (
        service.accounts()
        .adUnits()
        .adUnitMappings()
        .create(parent=parent, body=body)
        .execute()
    )


def batch_create_ad_unit_mappings(
    service,
    account_id: str,
    requests: list[dict],
) -> dict:
    """Batch create ad unit mappings under an account.

    Each item in `requests` is a CreateAdUnitMappingRequest:
      {"parent": "accounts/{aid}/adUnits/{auid}", "adUnitMapping": { ... }}
    """
    parent = _ensure_resource_name(account_id, "accounts")
    body = {"requests": requests}
    return (
        service.accounts()
        .adUnitMappings()
        .batchCreate(parent=parent, body=body)
        .execute()
    )


def list_ad_sources(service, account_id: str) -> list[dict]:
    """List ad sources available to the account (handles pagination)."""
    parent = _ensure_resource_name(account_id, "accounts")
    sources: list[dict] = []
    request = service.accounts().adSources().list(parent=parent)
    while request is not None:
        resp = request.execute()
        sources.extend(resp.get("adSources", []))
        request = service.accounts().adSources().list_next(request, resp)
    return sources


def list_adapters(service, account_id: str, ad_source_id: str) -> list[dict]:
    """List adapters under an ad source (handles pagination)."""
    parent = _ensure_nested_name(account_id, "adSources", ad_source_id)
    adapters: list[dict] = []
    request = service.accounts().adSources().adapters().list(parent=parent)
    while request is not None:
        resp = request.execute()
        adapters.extend(resp.get("adapters", []))
        request = (
            service.accounts().adSources().adapters().list_next(request, resp)
        )
    return adapters


def _parse_report_response(response: list[dict]) -> dict:
    """Parse AdMob report response into clean row dicts with footer metadata.

    The API returns a list: [{header}, {row}, {row}, ..., {footer}].
    Each row has dimensionValues and metricValues as dicts keyed by name.
    microsValue fields are converted to Decimal string for precision.
    Returns dict with 'rows', 'matching_row_count', and 'warnings'.
    """
    rows = []
    footer = {}
    for element in response:
        if "row" in element:
            row = element["row"]
            entry = {}
            for key, val in row.get("dimensionValues", {}).items():
                entry[key] = val.get("value", "")
                display = val.get("displayLabel")
                if display and display != entry[key]:
                    entry[f"{key}_LABEL"] = display
            for key, val in row.get("metricValues", {}).items():
                if "integerValue" in val:
                    entry[key] = int(val["integerValue"])
                elif "doubleValue" in val:
                    entry[key] = val["doubleValue"]
                elif "microsValue" in val:
                    entry[key] = str(
                        Decimal(val["microsValue"]) / Decimal("1000000")
                    )
                else:
                    entry[key] = str(val)
            rows.append(entry)
        elif "footer" in element:
            footer = element["footer"]

    return {
        "rows": rows,
        "matching_row_count": int(footer.get("matchingRowCount", len(rows))),
        "warnings": footer.get("warnings", []),
    }
