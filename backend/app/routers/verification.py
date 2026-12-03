"""回收率核对单导入与检测方法采用/核销的专用接口。

通用资源路由只做列表和状态动作；这里承载需要跨模块事务的业务流程：
先预览核对单，再提交落库；方法页按当前版本与范围采用、按原文件行号核销。
"""
from __future__ import annotations

import base64
import binascii  # noqa: F401  保留给调用方校验 base64 时的错误分支
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services import service_for
from app.services.validation import public_row
from app.store import store

router = APIRouter(tags=["方法验证导入"])


class ImportPayload(BaseModel):
    filename: str = Field(default="核对单.csv")
    content: str | None = None
    content_base64: str | None = None
    method_number: str | None = None
    delimiter: str | None = None


class ConfirmPayload(BaseModel):
    operator: str | None = None
    经办人: str | None = None


class ScopePayload(BaseModel):
    适用范围: str | None = None
    下限: float | None = None
    上限: float | None = None
    operator: str | None = None
    经办人: str | None = None


class AdoptPayload(BaseModel):
    validation_id: int | None = None
    验证记录id: int | None = None
    operator: str | None = None
    经办人: str | None = None


class VerifyPayload(BaseModel):
    line_number: int | None = None
    行号: int | None = None
    operator: str | None = None
    经办人: str | None = None


class RevisePayload(BaseModel):
    回收率值: str | None = None
    附注: str | None = None
    line_number: int | None = None
    行号: int | None = None
    operator: str | None = None
    经办人: str | None = None


def _validation():
    service = service_for("validation")
    if service is None:  # pragma: no cover - 注册表在导入模块时已初始化
        raise HTTPException(status_code=500, detail="方法验证服务未注册")
    return service


def _method():
    service = service_for("method")
    if service is None:  # pragma: no cover
        raise HTTPException(status_code=500, detail="检测方法服务未注册")
    return service


def _content(payload: ImportPayload) -> bytes:
    if payload.content_base64:
        try:
            return base64.b64decode(payload.content_base64, validate=False)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="核对单内容不是合法的 base64") from exc
    return (payload.content or "").encode("utf-8")


def _public_import(parsed: dict[str, Any]) -> dict[str, Any]:
    result = dict(parsed)
    result["行"] = [public_row(row) for row in parsed.get("行", [])]
    return result


def _name(payload) -> str:
    return payload.operator or payload.经办人 or ""


@router.post("/api/validation/imports/preview")
def preview_import(payload: ImportPayload) -> dict[str, Any]:
    """试录预览：只解析与判定，不落库，也不会让方法页产生可采用的记录。"""
    parsed = _validation().preview_import(
        filename=payload.filename,
        content=_content(payload),
        method_number=payload.method_number,
        delimiter=payload.delimiter,
    )
    return _public_import(parsed)


@router.post("/api/validation/imports")
def commit_import(payload: ImportPayload) -> dict[str, Any]:
    """确认导入：新行落成待确认验证记录，并把导入结果回写所属方法页。"""
    parsed = _validation().commit_import(
        filename=payload.filename,
        content=_content(payload),
        method_number=payload.method_number,
        delimiter=payload.delimiter,
    )
    return _public_import(parsed)


@router.get("/api/validation/imports/batches")
def import_batches() -> dict[str, Any]:
    from app.services.validation import BATCH_MODULE

    items = list(store.rows(BATCH_MODULE))
    return {"items": items, "total": len(items)}


@router.get("/api/validation/{entry_id}/source")
def validation_source(entry_id: int) -> dict[str, Any]:
    record = _validation().get_entry(entry_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"方法验证 {entry_id} 不存在或已归档")
    detail = public_row(record)
    detail["字段"] = record.get("字段", {})
    return detail


@router.post("/api/validation/{entry_id}/confirm", response_model=ActionResult)
def confirm_import(entry_id: int, payload: ConfirmPayload) -> ActionResult:
    """按当前方法版本与范围签收一条导入行；超范围时退件并指回原文件行号。"""
    record, message = _validation().confirm_import(entry_id, operator=_name(payload))
    return ActionResult(ok=record is not None, message=message, entry=record)


@router.post("/api/validation/{entry_id}/revise", response_model=ActionResult)
def revise_import(entry_id: int, payload: RevisePayload) -> ActionResult:
    """退件后按原文件行号修正回收率，恢复待确认并等待重新签收。"""
    record, message = _validation().revise_import(
        entry_id,
        recovery=payload.回收率值,
        remark=payload.附注,
        operator=_name(payload),
        source_line=payload.line_number or payload.行号,
    )
    return ActionResult(ok=record is not None, message=message, entry=record)


@router.get("/api/method/{method_id}/verifications")
def method_verifications(method_id: int) -> dict[str, Any]:
    overview = _method().verification_overview(method_id)
    if overview is None:
        raise HTTPException(status_code=404, detail=f"检测方法 {method_id} 不存在或已归档")
    return overview


@router.post("/api/method/{method_id}/scope", response_model=ActionResult)
def correct_scope(method_id: int, payload: ScopePayload) -> ActionResult:
    method, message = _method().correct_scope(
        method_id,
        适用范围=payload.适用范围,
        下限=payload.下限,
        上限=payload.上限,
        经办人=_name(payload),
    )
    return ActionResult(ok=method is not None, message=message, entry=method)


@router.post("/api/method/{method_id}/adoptions", response_model=ActionResult)
def adopt_validation(method_id: int, payload: AdoptPayload) -> ActionResult:
    validation_id = payload.validation_id or payload.验证记录id
    if validation_id is None:
        return ActionResult(ok=False, message="缺少要采用的验证记录id")
    method, message = _method().adopt(method_id, validation_id, operator=_name(payload))
    return ActionResult(ok=method is not None, message=message, entry=method)


@router.post(
    "/api/method/{method_id}/adoptions/{validation_id}/verify",
    response_model=ActionResult,
)
def verify_adoption(
    method_id: int, validation_id: int, payload: VerifyPayload
) -> ActionResult:
    line_number = payload.line_number or payload.行号
    if line_number is None:
        return ActionResult(ok=False, message="缺少核销用的原文件行号")
    method, message = _method().verify_adoption(
        method_id, validation_id, int(line_number), operator=_name(payload)
    )
    return ActionResult(ok=method is not None, message=message, entry=method)
