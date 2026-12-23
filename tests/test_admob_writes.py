import asyncio
import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from googleapiclient.discovery import build
from googleapiclient.http import HttpMockSequence
from mcp.server.fastmcp.server import Settings

# Both server.py and FastMCP load .env at import time.
with patch("dotenv.load_dotenv"), patch.dict(Settings.model_config, env_file=None):
    import server


ACCOUNT_ID = "pub-0000000000000000"
AD_UNIT_ID = "ca-app-pub-0000000000000000/0000000000"
LINE_ID = "1234567890123456"
AD_UNIT = {
    "appId": "ca-app-pub-0000000000000000~0000000000",
    "displayName": "离线测试",
    "adFormat": "REWARDED",
    "adTypes": ["RICH_MEDIA", "VIDEO"],
    "rewardSettings": {"unitAmount": "5", "unitType": "金币"},
}


def mock_admob(monkeypatch, response, status=200):
    http = HttpMockSequence([({"status": str(status)}, json.dumps(response))])
    service = build(
        "admob", "v1beta", http=http, static_discovery=True, cache_discovery=False,
    )
    monkeypatch.setattr("auth.get_admob_service_v1beta", lambda: service)
    return http


def test_create_ad_unit(monkeypatch):
    created = {**AD_UNIT, "adUnitId": AD_UNIT_ID}
    http = mock_admob(monkeypatch, created)

    result = server.create_ad_unit(json.dumps(AD_UNIT), account_id=ACCOUNT_ID)

    assert result == json.dumps(created, ensure_ascii=False, indent=2)
    [(uri, method, body, _)] = http.request_sequence
    assert method == "POST"
    assert urlsplit(uri).path == f"/v1beta/accounts/{ACCOUNT_ID}/adUnits"
    assert json.loads(body) == AD_UNIT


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

    error = json.loads(server.create_ad_unit(json.dumps(AD_UNIT), account_id=ACCOUNT_ID))

    assert len(http.request_sequence) == 1
    assert error["ok"] is False
    assert error["status"] == 403


@pytest.mark.parametrize(
    "mask, body",
    [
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
def test_update_mediation_group_forwards_mask_and_body(monkeypatch, mask, body):
    group_id = "0000000000000001"
    http = mock_admob(monkeypatch, body)

    result = server.update_mediation_group(
        mediation_group_id=group_id,
        body_json=json.dumps(body),
        update_mask=mask,
        account_id=ACCOUNT_ID,
    )

    assert json.loads(result) == body
    [(uri, method, sent_body, _)] = http.request_sequence
    url = urlsplit(uri)
    assert method == "PATCH"
    assert url.path == f"/v1beta/accounts/{ACCOUNT_ID}/mediationGroups/{group_id}"
    assert parse_qs(url.query)["updateMask"] == [mask]
    assert json.loads(sent_body) == body


def test_registered_tools():
    tools = asyncio.run(server.mcp.list_tools())
    assert sorted(tool.name for tool in tools) == [
        "batch_create_ad_unit_mappings",
        "create_ad_unit",
        "create_ad_unit_mapping",
        "create_mediation_ab_experiment",
        "create_mediation_group",
        "fetch_mediation_report",
        "fetch_network_report",
        "fetch_revenue",
        "get_account",
        "list_accounts",
        "list_ad_sources",
        "list_ad_unit_mappings",
        "list_ad_units",
        "list_adapters",
        "list_apps",
        "list_mediation_groups",
        "stop_mediation_ab_experiment",
        "update_mediation_group",
    ]
