"""方法验证核对单导入、签收、采用与核销的业务测试。

每个测试使用独立的 SQLite 文件，避免与运行时数据串味。
"""
from __future__ import annotations

import base64
import os
from contextlib import closing
from pathlib import Path
import tempfile

import pytest
from fastapi.testclient import TestClient

from app.seed import SEED_ROWS
from app.services import SERVICES
from app.services.method import find_method_by_number
from app.store import store

SHEET_HEADER = "方法编号,验证参数,回收率值,验证结论,负责人,附注\n"


@pytest.fixture()
def client(monkeypatch):
    """把共享 store 指向临时库，并按种子数据初始化，再跑一个隔离的客户端。"""
    handle, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(handle)
    os.unlink(path)
    database = Path(path)
    monkeypatch.setattr(store, "path", database)
    with closing(store.connect()) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
        )
        db.executemany(
            "INSERT OR IGNORE INTO modules VALUES (?,?)",
            [
                (name, __import__("json").dumps(rows, ensure_ascii=False))
                for name, rows in SEED_ROWS.items()
            ],
        )
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
    database.unlink(missing_ok=True)


def sheet(*rows: tuple[str, str, str]):
    body = SHEET_HEADER
    for number, recovery, note in rows:
        body += f"{number},加标回收,{recovery},待复核,林岚,{note}\n"
    return body.encode("utf-8-sig")


def payload(content: bytes, method_number: str = "M7") -> dict:
    return {
        "filename": "回收率核对单.csv",
        "content_base64": base64.b64encode(content).decode(),
        "method_number": method_number,
    }


def method_id(client, number: str = "M7") -> int:
    for row in client.get("/api/method?size=200").json()["items"]:
        if row["方法编号"] == number:
            return row["id"]
    raise AssertionError(f"没有方法 {number}")


def test_preview_reads_two_lines_without_persisting(client):
    response = client.post(
        "/api/validation/imports/preview", json=payload(sheet(("M7", "98", "第一行"), ("M7", "105", "第二行")))
    )
    preview = response.json()
    assert preview["已识别"] is True
    assert preview["已导入"] is False
    assert [row["回收率数值"] for row in preview["行"]] == [98.0, 105.0]
    assert [row["原文件行号"] for row in preview["行"]] == [2, 3]
    assert preview["行"][0]["适用性"] == "适用"
    assert preview["行"][1]["适用性"] == "超出适用范围"
    # 预览不落库，方法页也没有可采用记录。
    assert client.get("/api/validation?size=200").json()["total"] == 3
    overview = client.get(f"/api/method/{method_id(client)}/verifications").json()
    assert overview["可采用验证记录"] == []


def test_preview_then_commit_writes_method_list(client):
    committed = client.post(
        "/api/validation/imports", json=payload(sheet(("M7", "98", "第一行"), ("M7", "105", "第二行")))
    ).json()
    assert committed["已导入"] is True
    ids = [row["验证记录id"] for row in committed["行"]]
    overview = client.get(f"/api/method/{method_id(client)}/verifications").json()
    assert {row["验证记录id"] for row in overview["待签收验证记录"]} == set(ids)
    assert overview["可采用验证记录"] == []


def test_unconfirmed_row_cannot_be_adopted(client):
    committed = client.post(
        "/api/validation/imports", json=payload(sheet(("M7", "98", "第一行")))
    ).json()
    validation_id = committed["行"][0]["验证记录id"]
    result = client.post(
        f"/api/method/{method_id(client)}/adoptions", json={"validation_id": validation_id}
    ).json()
    assert result["ok"] is False
    assert "尚未正式签收" in result["message"]


def test_out_of_range_row_is_returned_with_source_line(client):
    committed = client.post(
        "/api/validation/imports",
        json=payload(sheet(("M7", "98", "第一行"), ("M7", "105", "第二行")), "M7"),
    ).json()
    rows = {row["回收率数值"]: row["验证记录id"] for row in committed["行"]}
    assert client.post(f"/api/validation/{rows[98.0]}/confirm", json={"operator": "林岚"}).json()["entry"]["status"] == "已确认"
    returned = client.post(f"/api/validation/{rows[105.0]}/confirm", json={"operator": "林岚"}).json()
    assert returned["ok"] is True
    assert returned["entry"]["status"] == "已退回"
    assert "第3行" in returned["entry"]["退件原因"]


def test_adopt_keeps_version_line_and_parsed_value(client):
    committed = client.post(
        "/api/validation/imports", json=payload(sheet(("M7", "98%", "第一行")))
    ).json()
    validation_id = committed["行"][0]["验证记录id"]
    assert client.post(f"/api/validation/{validation_id}/confirm", json={"operator": "林岚"}).json()["ok"] is True
    adopted = client.post(
        f"/api/method/{method_id(client)}/adoptions",
        json={"validation_id": validation_id, "operator": "林岚"},
    ).json()
    assert adopted["ok"] is True
    sheet_row = adopted["entry"]["采用验证记录"][0]
    assert sheet_row["所属方法版本"] == "V1"
    assert sheet_row["原文件行号"] == 2
    assert sheet_row["回收率原值"] == "98%"
    assert sheet_row["回收率数值"] == 98.0


def test_scope_correction_invalidates_old_pass_flag(client):
    committed = client.post(
        "/api/validation/imports", json=payload(sheet(("M7", "98", "第一行")))
    ).json()
    validation_id = committed["行"][0]["验证记录id"]
    client.post(f"/api/validation/{validation_id}/confirm", json={"operator": "林岚"})
    first = client.post(
        f"/api/method/{method_id(client)}/adoptions", json={"validation_id": validation_id}
    ).json()
    assert first["ok"] is True

    corrected = client.post(
        f"/api/method/{method_id(client)}/scope",
        json={"适用范围": "回收率 90–110"},
    ).json()
    assert corrected["ok"] is True
    retry = client.post(
        f"/api/method/{method_id(client)}/adoptions", json={"validation_id": validation_id}
    ).json()
    assert retry["ok"] is False
    assert "旧资格已失效" in retry["message"]
    overview = client.get(f"/api/method/{method_id(client)}/verifications").json()
    assert overview["方法版本"] == "V2"
    assert validation_id in {row["验证记录id"] for row in overview["需重新签收"]}


def test_retry_same_file_does_not_duplicate_rows(client):
    body = sheet(("M7", "98", "第一行"), ("M7", "105", "第二行"))
    first = client.post("/api/validation/imports", json=payload(body, "M7")).json()
    assert first["统计"]["新行"] == 2
    second = client.post("/api/validation/imports", json=payload(body, "M7")).json()
    assert second["统计"]["新行"] == 0
    assert second["统计"]["重复行"] == 2
    assert {row["验证记录id"] for row in second["行"]} == {
        row["验证记录id"] for row in first["行"]
    }
    assert client.get("/api/validation?size=200").json()["total"] == 5
    assert client.get("/api/validation/imports/batches").json()["total"] == 1


def test_returned_row_revised_from_source_line_then_adopted(client):
    committed = client.post(
        "/api/validation/imports",
        json=payload(sheet(("M7", "98", "第一行"), ("M7", "105", "第二行")), "M7"),
    ).json()
    rows = {row["回收率数值"]: row["验证记录id"] for row in committed["行"]}
    target = rows[105.0]
    client.post(f"/api/validation/{rows[98.0]}/confirm", json={"operator": "林岚"})
    returned = client.post(f"/api/validation/{target}/confirm", json={"operator": "林岚"}).json()
    assert returned["entry"]["status"] == "已退回"
    wrong = client.post(
        f"/api/validation/{target}/revise",
        json={"回收率值": "102", "line_number": 1},
    ).json()
    assert wrong["ok"] is False
    assert "第3行" in wrong["message"]
    revised = client.post(
        f"/api/validation/{target}/revise",
        json={"回收率值": "102", "line_number": 3, "operator": "林岚"},
    ).json()
    assert revised["ok"] is True
    assert revised["entry"]["status"] == "待确认"
    # 范围放宽后重新签收、采用都能成功，采用记录仍带原文件行号。
    client.post(f"/api/method/{method_id(client)}/scope", json={"适用范围": "回收率 90–110"})
    signed = client.post(f"/api/validation/{target}/confirm", json={"operator": "林岚"}).json()
    assert signed["entry"]["status"] == "已确认"
    adopted = client.post(
        f"/api/method/{method_id(client)}/adoptions", json={"validation_id": target}
    ).json()
    assert adopted["ok"] is True
    record = adopted["entry"]["采用验证记录"][0]
    assert record["原文件行号"] == 3
    assert record["所属方法版本"] == "V2"
    assert record["回收率数值"] == 102.0


def test_verify_uses_actual_source_line(client):
    committed = client.post(
        "/api/validation/imports", json=payload(sheet(("M7", "98", "第一行")))
    ).json()
    validation_id = committed["行"][0]["验证记录id"]
    client.post(f"/api/validation/{validation_id}/confirm", json={"operator": "林岚"})
    client.post(
        f"/api/method/{method_id(client)}/adoptions", json={"validation_id": validation_id}
    )
    wrong = client.post(
        f"/api/method/{method_id(client)}/adoptions/{validation_id}/verify",
        json={"line_number": 3},
    ).json()
    assert wrong["ok"] is False
    assert "第2行" in wrong["message"]
    ok = client.post(
        f"/api/method/{method_id(client)}/adoptions/{validation_id}/verify",
        json={"line_number": 2, "operator": "林岚"},
    ).json()
    assert ok["ok"] is True
    assert ok["entry"]["采用验证记录"][0]["核销状态"] == "已核销"
    source = client.get(f"/api/validation/{validation_id}/source").json()
    assert source["核销行号"] == 2


def test_generic_action_does_not_bypass_confirmation(client):
    committed = client.post(
        "/api/validation/imports", json=payload(sheet(("M7", "105", "超范围")))
    ).json()
    validation_id = committed["行"][0]["验证记录id"]
    result = client.post(
        f"/api/validation/{validation_id}/actions", json={"action": "验证确认"}
    ).json()
    assert result["ok"] is True
    assert result["entry"]["status"] == "已退回"
    overview = client.get(f"/api/method/{method_id(client)}/verifications").json()
    assert overview["可采用验证记录"] == []


def test_method_page_lookup_accepts_number(client):
    method = find_method_by_number("M7")
    assert method is not None
    assert method["适用范围下限"] == 95
    assert SERVICES["method"].verification_overview(method["id"])["采用清单"] == []
