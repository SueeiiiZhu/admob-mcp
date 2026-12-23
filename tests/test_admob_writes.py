import asyncio
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from googleapiclient.discovery import build, build_from_document
from googleapiclient.http import HttpMockSequence
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.fastmcp.server import Settings

# Both server.py and FastMCP load .env at import time.
with patch("dotenv.load_dotenv"), patch.dict(Settings.model_config, env_file=None):
    import server


ACCOUNT_ID = "pub-0000000000000000"
PARENT = f"accounts/{ACCOUNT_ID}"
AD_UNIT_ID = "ca-app-pub-0000000000000000/0000000000"
SECOND_AD_UNIT_ID = "ca-app-pub-0000000000000000/0000000001"
UNKNOWN_AD_UNIT_ID = "ca-app-pub-0000000000000000/0000000002"
GROUP_ID = "0000000000000001"
LINE_ID = "1234567890123456"
AD_UNIT = {
    "appId": "ca-app-pub-0000000000000000~0000000000",
    "displayName": "离线测试",
    "adFormat": "REWARDED",
    "adTypes": ["RICH_MEDIA", "VIDEO"],
    "rewardSettings": {"unitAmount": "5", "unitType": "金币"},
}
WATERFALL = {
    "appId": AD_UNIT["appId"],
    "displayName": "离线 Waterfall",
    "format": "BANNER",
    "adTypes": ["RICH_MEDIA"],
    "mappingSetting": {"primaryAdUnitId": AD_UNIT_ID},
}
WATERFALL_NAME = f"{PARENT}/adMobNetworkWaterfallAdUnits/0000000001"
CUSTOM_TARGETING = {
    "expressions": [{
        "key": "region",
        "valueExpressions": [
            {"operatorType": "IN", "valueType": "STRING", "stringValues": ["north"]},
        ],
    }],
}


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    monkeypatch.delenv("ADMOB_ACCOUNT_ID", raising=False)
    monkeypatch.setattr("auth._get_credentials", lambda: pytest.fail("Unexpected credential lookup"))
    monkeypatch.setattr("httplib2.Http.request", lambda *a, **kw: pytest.fail("Unexpected HTTP request"))


def mock_admob(monkeypatch, response, status=200, *, version="v1beta", pages=()):
    replies = [({"status": "200"}, json.dumps(page)) for page in pages]
    replies.append(({"status": str(status)}, json.dumps(response)))
    http = HttpMockSequence(replies)
    if version == "v1alpha":
        # Discovery revision 20261216, restricted to the methods and schemas used here.
        fixture = Path(__file__).parent / "fixtures" / "admob.v1alpha.json"
        service = build_from_document(fixture.read_text(encoding="utf-8"), http=http)
    else:
        service = build(
            "admob", version, http=http, static_discovery=True, cache_discovery=False,
        )
    monkeypatch.setattr(f"auth.get_admob_service_{version}", lambda: service)
    return http


def assert_request(call, method, path, body=None, **query):
    uri, sent_method, sent_body, _ = call
    url = urlsplit(uri)
    assert sent_method == method
    assert url.path == path
    assert parse_qs(url.query, keep_blank_values=True) == {
        "alt": ["json"], **{key: [value] for key, value in query.items()},
    }
    assert (json.loads(sent_body) if sent_body is not None else None) == body


def assert_preview(result, version, method, request):
    assert json.loads(result) == {
        "ok": True, "dryRun": True, "account": ACCOUNT_ID,
        "apiVersion": version, "method": method, "request": request,
    }


def test_alpha_uses_dynamic_discovery():
    import auth

    with patch("auth.build") as build_client, patch("auth._get_credentials") as credentials:
        assert auth.get_admob_service_v1alpha() is build_client.return_value
        build_client.assert_called_once_with(
            "admob", "v1alpha", credentials=credentials.return_value, static_discovery=False,
        )


def test_create_ad_unit(monkeypatch):
    created = {**AD_UNIT, "adUnitId": AD_UNIT_ID}
    preview = server.create_ad_unit(json.dumps(AD_UNIT), account_id=ACCOUNT_ID)
    assert_preview(preview, "v1beta", "adUnits.create", AD_UNIT)
    http = mock_admob(monkeypatch, created)

    result = server.create_ad_unit(json.dumps(AD_UNIT), account_id=ACCOUNT_ID, dry_run=False)

    assert result == json.dumps(created, ensure_ascii=False, indent=2)
    [call] = http.request_sequence
    assert_request(call, "POST", f"/v1beta/{PARENT}/adUnits", AD_UNIT)


@pytest.mark.parametrize("body_json", ["{", "[]"])
def test_create_ad_unit_rejects_invalid_body_without_http(monkeypatch, body_json):
    http = mock_admob(monkeypatch, {})

    error = json.loads(server.create_ad_unit(body_json, account_id=ACCOUNT_ID))

    assert error["ok"] is False
    assert error["error_type"] == "ValueError"
    assert "body_json" in error["detail"]
    assert http.request_sequence == []


def test_create_ad_unit_forbidden(monkeypatch):
    http = mock_admob(monkeypatch, {"error": {"message": "Permission denied"}}, status=403)

    error = json.loads(server.create_ad_unit(json.dumps(AD_UNIT), account_id=ACCOUNT_ID, dry_run=False))

    assert len(http.request_sequence) == 1
    assert error["ok"] is False
    assert error["status"] == 403


@pytest.mark.parametrize("options", [{}, {"api_version": "v1alpha"}])
def test_create_mediation_group(monkeypatch, options):
    version = options.get("api_version", "v1beta")
    targeting = {"platform": "ANDROID", "format": "REWARDED", "adUnitIds": [AD_UNIT_ID]}
    if version == "v1alpha":
        targeting["customTargetingExpression"] = CUSTOM_TARGETING
    body = {"displayName": "测试组", "targeting": targeting, "mediationGroupLines": {}}
    args = {"body_json": json.dumps(body), "account_id": ACCOUNT_ID, **options}
    preview = server.create_mediation_group(**args)
    assert_preview(preview, version, "mediationGroups.create", body)
    created = {**body, "mediationGroupId": GROUP_ID}
    http = mock_admob(monkeypatch, created, version=version)

    assert json.loads(server.create_mediation_group(**args, dry_run=False)) == created
    [call] = http.request_sequence
    assert_request(call, "POST", f"/{version}/{PARENT}/mediationGroups", body)


@pytest.mark.parametrize("options", [{}, {"api_version": "v1alpha"}])
@pytest.mark.parametrize(
    "mask, body",
    [
        ("", {"displayName": "测试组"}),
        (
            'mediation_group_lines["1234567890123456"].cpm_micros',
            {"mediationGroupLines": {LINE_ID: {"cpmMicros": "1500000"}}},
        ),
        (
            'mediation_group_lines["-1"]',
            {
                "mediationGroupLines": {
                    "-1": {
                        "displayName": "新线路",
                        "adSourceId": "0000000000000000",
                        "cpmMode": "LIVE",
                    },
                },
            },
        ),
        (
            f'mediation_group_lines["{LINE_ID}"].ad_unit_mappings["{AD_UNIT_ID}"]',
            {
                "mediationGroupLines": {
                    LINE_ID: {
                        "adUnitMappings": {
                            AD_UNIT_ID: (
                                f"accounts/{ACCOUNT_ID}/adUnits/0000000000"
                                "/adUnitMappings/0000000000"
                            ),
                        },
                    },
                },
            },
        ),
        (
            f'mediation_group_lines["{LINE_ID}"].cpm_mode',
            {"mediationGroupLines": {LINE_ID: {"cpmMode": "MANUAL"}}},
        ),
        (
            f'mediation_group_lines["{LINE_ID}"].state',
            {"mediationGroupLines": {LINE_ID: {"state": "DISABLED"}}},
        ),
        (
            f'mediation_group_lines["{LINE_ID}"].display_name',
            {"mediationGroupLines": {LINE_ID: {"displayName": "测试线路"}}},
        ),
        ("targeting.ad_unit_ids", {"targeting": {"adUnitIds": [AD_UNIT_ID]}}),
    ],
)
def test_update_mediation_group_forwards_mask_and_body(monkeypatch, options, mask, body):
    version = options.get("api_version", "v1beta")
    args = {
        "mediation_group_id": GROUP_ID, "body_json": json.dumps(body),
        "update_mask": mask, "account_id": ACCOUNT_ID, **options,
    }
    query = {"updateMask": mask} if mask else {}
    preview = server.update_mediation_group(**args)
    assert_preview(preview, version, "mediationGroups.patch", {**body, **query})
    http = mock_admob(monkeypatch, body, version=version)

    assert json.loads(server.update_mediation_group(**args, dry_run=False)) == body
    [call] = http.request_sequence
    assert_request(call, "PATCH", f"/{version}/{PARENT}/mediationGroups/{GROUP_ID}", body, **query)


def test_get_mediation_group_returns_full_group(monkeypatch):
    group = {
        "mediationGroupId": GROUP_ID,
        "targeting": {"customTargetingExpression": CUSTOM_TARGETING},
        "mediationGroupLines": {LINE_ID: {"cpmMicros": "1500000"}},
    }
    http = mock_admob(monkeypatch, {"mediationGroups": [group]}, version="v1alpha")

    assert json.loads(server.get_mediation_group(GROUP_ID, ACCOUNT_ID)) == group
    [call] = http.request_sequence
    assert_request(
        call, "GET", f"/v1alpha/{PARENT}/mediationGroups",
        filter=f'IN(MEDIATION_GROUP_ID, "{GROUP_ID}")',
    )


def test_get_mediation_group_not_found(monkeypatch):
    http = mock_admob(monkeypatch, {}, version="v1alpha")
    error = json.loads(server.get_mediation_group(GROUP_ID, ACCOUNT_ID))
    assert error["ok"] is False
    assert "not found" in error["detail"]
    assert len(http.request_sequence) == 1


@pytest.mark.parametrize("limit,truncated", [(1, True), (2, False), (100, False)])
def test_list_waterfall_ad_units_filters_before_limit(monkeypatch, limit, truncated):
    second = {**WATERFALL, "displayName": "WATERFALL 2"}
    first_page = {
        "adMobNetworkWaterfallAdUnits": [
            {**WATERFALL, "appId": "ca-app-pub-0000000000000000~0000000001"},
            {**WATERFALL, "displayName": "其他"},
        ],
        "nextPageToken": "page2",
    }
    http = mock_admob(
        monkeypatch, {"adMobNetworkWaterfallAdUnits": [WATERFALL, second]},
        version="v1alpha", pages=[first_page],
    )

    result = server.list_waterfall_ad_units(ACCOUNT_ID, WATERFALL["appId"], "water", limit)

    assert json.loads(result) == {
        "adMobNetworkWaterfallAdUnits": [WATERFALL, second][:limit],
        "count": min(2, limit), "truncated": truncated, "nextPageToken": None,
    }
    first, last = http.request_sequence
    path = f"/v1alpha/{PARENT}/adMobNetworkWaterfallAdUnits"
    assert_request(first, "GET", path)
    assert_request(last, "GET", path, pageToken="page2")


def test_list_waterfall_ad_units_stops_at_limit(monkeypatch):
    page = {"adMobNetworkWaterfallAdUnits": [WATERFALL], "nextPageToken": "page2"}
    http = mock_admob(monkeypatch, page, version="v1alpha")
    result = json.loads(server.list_waterfall_ad_units(ACCOUNT_ID, max_items=1))
    assert result == {**page, "count": 1, "truncated": True}
    assert len(http.request_sequence) == 1


def test_batch_create_waterfall_ad_units(monkeypatch):
    monkeypatch.setenv("ADMOB_ACCOUNT_ID", PARENT)
    units = [WATERFALL, {**WATERFALL, "displayName": "测试 2"}]
    body = {
        "requests": [
            {"parent": PARENT, "adMobNetworkWaterfallAdUnit": unit} for unit in units
        ],
    }
    preview = server.batch_create_waterfall_ad_units(json.dumps(units))
    assert_preview(preview, "v1alpha", "adMobNetworkWaterfallAdUnits.batchCreate", body)
    created = {"adMobNetworkWaterfallAdUnits": units}
    http = mock_admob(monkeypatch, created, version="v1alpha")

    result = server.batch_create_waterfall_ad_units(json.dumps(units), dry_run=False)

    assert json.loads(result) == created
    [call] = http.request_sequence
    assert_request(call, "POST", f"/v1alpha/{PARENT}/adMobNetworkWaterfallAdUnits:batchCreate", body)


def test_batch_update_waterfall_ad_units(monkeypatch):
    units = [
        {
            "name": WATERFALL_NAME, "displayName": "测试",
            "cpmFloorSettings": {"globalFloorMicros": "1500000"},
        },
        {
            "name": f"{PARENT}/adMobNetworkWaterfallAdUnits/0000000002", "displayName": "测试 2",
            "cpmFloorSettings": {"globalFloorMicros": "2000000"},
        },
    ]
    mask = "display_name,cpm_floor_settings.global_floor_micros"
    body = {
        "requests": [{"adMobNetworkWaterfallAdUnit": unit} for unit in units],
        "updateMask": mask,
    }
    preview = server.batch_update_waterfall_ad_units(json.dumps(units), mask, ACCOUNT_ID)
    assert_preview(preview, "v1alpha", "adMobNetworkWaterfallAdUnits.batchUpdate", body)
    updated = {"admobNetworkWaterfallAdUnits": units}
    http = mock_admob(monkeypatch, updated, version="v1alpha")

    result = server.batch_update_waterfall_ad_units(json.dumps(units), mask, ACCOUNT_ID, dry_run=False)

    assert json.loads(result) == updated
    [call] = http.request_sequence
    assert_request(call, "POST", f"/v1alpha/{PARENT}/adMobNetworkWaterfallAdUnits:batchUpdate", body)


@pytest.mark.parametrize("options", [{}, {"dry_run": False}])
def test_batch_delete_checks_all_pages_and_forwards_dry_run(monkeypatch, options):
    ids = [AD_UNIT_ID, SECOND_AD_UNIT_ID]
    pages = [
        {"adUnits": [{"adUnitId": ids[0], "displayName": "one_DELETE_ME"}], "nextPageToken": "page2"},
        {"adUnits": [{"adUnitId": ids[1], "displayName": "_DELETE_ME two"}]},
    ]
    http = mock_admob(monkeypatch, {}, version="v1alpha", pages=pages)

    assert json.loads(server.batch_delete_ad_units(json.dumps(ids), ACCOUNT_ID, **options)) == {}
    first, second, delete = http.request_sequence
    path = f"/v1alpha/{PARENT}/adUnits"
    assert_request(first, "GET", path)
    assert_request(second, "GET", path, pageToken="page2")
    assert_request(delete, "POST", f"{path}:batchDelete", {
        "adUnitIds": ids, "dryRun": options.get("dry_run", True),
    })


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("ids", [
    [SECOND_AD_UNIT_ID], [UNKNOWN_AD_UNIT_ID],
    [AD_UNIT_ID, SECOND_AD_UNIT_ID], [AD_UNIT_ID, UNKNOWN_AD_UNIT_ID],
])
def test_batch_delete_refuses_entire_unsafe_batch(monkeypatch, dry_run, ids):
    page = {"adUnits": [
        {"adUnitId": AD_UNIT_ID, "displayName": "test_DELETE_ME"},
        {"adUnitId": SECOND_AD_UNIT_ID, "displayName": "test_delete_me"},
    ]}
    http = mock_admob(monkeypatch, page, version="v1alpha")

    error = json.loads(server.batch_delete_ad_units(json.dumps(ids), ACCOUNT_ID, dry_run=dry_run))

    assert error["ok"] is False
    [only_read] = http.request_sequence
    assert_request(only_read, "GET", f"/v1alpha/{PARENT}/adUnits")


def test_batch_delete_rechecks_marker_after_preview(monkeypatch):
    marked = {"adUnits": [{"adUnitId": AD_UNIT_ID, "displayName": "test_DELETE_ME"}]}
    renamed = {"adUnits": [{"adUnitId": AD_UNIT_ID, "displayName": "keep"}]}
    http = mock_admob(monkeypatch, renamed, version="v1alpha", pages=[marked, {}])
    raw = json.dumps([AD_UNIT_ID])

    assert json.loads(server.batch_delete_ad_units(raw, ACCOUNT_ID)) == {}
    result = server.batch_delete_ad_units(raw, ACCOUNT_ID, dry_run=False)

    assert json.loads(result)["ok"] is False
    assert [method for _, method, _, _ in http.request_sequence] == ["GET", "POST", "GET"]


@pytest.mark.parametrize(
    "raw",
    ["[]", json.dumps([{"name": WATERFALL_NAME}] * 101), "{}", "[null]", "{"],
    ids=["empty", "over-limit", "not-array", "not-object", "invalid-json"],
)
@pytest.mark.parametrize("dry_run", [True, False])
def test_waterfall_rejects_invalid_batches_before_auth(raw, dry_run):
    create = server.batch_create_waterfall_ad_units(raw, ACCOUNT_ID, dry_run=dry_run)
    update = server.batch_update_waterfall_ad_units(raw, "display_name", ACCOUNT_ID, dry_run=dry_run)
    assert json.loads(create)["ok"] is False
    assert json.loads(update)["ok"] is False


def test_waterfall_accepts_100_items_without_credentials():
    raw = json.dumps([{"name": WATERFALL_NAME + str(i)} for i in range(100)])
    create = server.batch_create_waterfall_ad_units(json.dumps([WATERFALL] * 100), ACCOUNT_ID)
    update = server.batch_update_waterfall_ad_units(raw, "display_name", ACCOUNT_ID)
    assert len(json.loads(create)["request"]["requests"]) == 100
    assert len(json.loads(update)["request"]["requests"]) == 100


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("mask,name", [
    ("", WATERFALL_NAME),
    ("  ", WATERFALL_NAME),
    ("display_name", None),
    ("display_name", "accounts/pub-0000000000000001/adMobNetworkWaterfallAdUnits/0000000001"),
    ("display_name", f"{PARENT}/adMobNetworkWaterfallAdUnits/"),
    ("display_name", f"{PARENT}/adUnits/0000000001"),
    ("display_name", WATERFALL_NAME + "/extra"),
])
def test_waterfall_update_rejects_bad_mask_or_name_before_auth(mask, name, dry_run):
    raw = json.dumps([{"name": WATERFALL_NAME}, {"name": name} if name else {}])
    result = server.batch_update_waterfall_ad_units(raw, mask, ACCOUNT_ID, dry_run=dry_run)
    assert json.loads(result)["ok"] is False


def test_missing_waterfall_update_mask_rejected_by_mcp():
    args = {"ad_units_json": json.dumps([{"name": WATERFALL_NAME}]), "account_id": ACCOUNT_ID}
    with pytest.raises(ToolError, match="update_mask"):
        asyncio.run(server.mcp.call_tool("batch_update_waterfall_ad_units", args))


@pytest.mark.parametrize("dry_run", [True, False])
def test_invalid_inputs_rejected_before_auth(dry_run):
    kwargs = {"account_id": ACCOUNT_ID, "dry_run": dry_run}
    for result in (
        server.create_mediation_group("{}", api_version="v1", **kwargs),
        server.update_mediation_group(GROUP_ID, "{}", api_version="", **kwargs),
        server.update_mediation_group("1x", "{}", **kwargs),
        server.get_mediation_group('1") OR IN(STATE, "ENABLED', ACCOUNT_ID),
        server.get_mediation_group("１２", ACCOUNT_ID),
        server.batch_delete_ad_units("[]", **kwargs),
        server.batch_delete_ad_units("[null]", **kwargs),
        server.create_ad_unit("{}", dry_run=dry_run),
        server.create_mediation_group("{}", account_id="accounts/bad/id", dry_run=dry_run),
    ):
        assert json.loads(result)["ok"] is False


@pytest.mark.parametrize("tool, args", [
    (server.batch_create_waterfall_ad_units, [json.dumps([WATERFALL])]),
    (server.batch_update_waterfall_ad_units, [json.dumps([{"name": WATERFALL_NAME}]), "display_name"]),
])
def test_5xx_does_not_retry_batch_write(monkeypatch, tool, args):
    http = mock_admob(monkeypatch, {"error": {"message": "Unavailable"}}, status=503, version="v1alpha")
    error = json.loads(tool(*args, account_id=ACCOUNT_ID, dry_run=False))
    assert error["status"] == 503
    [call] = http.request_sequence
    assert call[1] == "POST"


def test_5xx_does_not_retry_delete(monkeypatch):
    page = {"adUnits": [{"adUnitId": AD_UNIT_ID, "displayName": "test_DELETE_ME"}]}
    http = mock_admob(
        monkeypatch, {"error": {"message": "Unavailable"}}, status=503, version="v1alpha",
        pages=[page],
    )
    result = server.batch_delete_ad_units(json.dumps([AD_UNIT_ID]), ACCOUNT_ID, dry_run=False)
    assert json.loads(result)["status"] == 503
    assert [method for _, method, _, _ in http.request_sequence] == ["GET", "POST"]


def test_registered_tools():
    tools = asyncio.run(server.mcp.list_tools())
    schemas = {tool.name: tool.inputSchema for tool in tools}
    assert "update_mask" in schemas["batch_update_waterfall_ad_units"]["required"]
    assert sorted(tool.name for tool in tools) == [
        "batch_create_ad_unit_mappings",
        "batch_create_waterfall_ad_units",
        "batch_delete_ad_units",
        "batch_update_waterfall_ad_units",
        "create_ad_unit",
        "create_ad_unit_mapping",
        "create_mediation_ab_experiment",
        "create_mediation_group",
        "fetch_mediation_report",
        "fetch_network_report",
        "fetch_revenue",
        "get_account",
        "get_mediation_group",
        "list_accounts",
        "list_ad_sources",
        "list_ad_unit_mappings",
        "list_ad_units",
        "list_adapters",
        "list_apps",
        "list_mediation_groups",
        "list_waterfall_ad_units",
        "stop_mediation_ab_experiment",
        "update_mediation_group",
    ]
