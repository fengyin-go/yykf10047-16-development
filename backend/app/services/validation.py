"""方法验证领域服务：CSV 核对单导入、签收/退件、修正再办与溯源。

导入分两步：
- 预览（试录）只解析、查重并给出适用性判定，不落库，方法页也无从采用；
- 提交后每条原文件行落成一条「待确认」验证记录，并把结果回写到所属检测方法页。
签收后记录才成为「已确认」，方法页才允许采用；超出当前适用范围的行走退件流程。
同一个原文件重复导入/失败重试，按原文件指纹 + 原文件行号查重，不重复落行。
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

BATCH_MODULE = "validation_import_batch"
BATCH_FIELD = "导入批次"
FILE_KEY_FIELD = "原文件标识"
FILE_LINE_FIELD = "原文件行号"
FILE_NAME_FIELD = "原文件"
DATA_LINE_FIELD = "数据行号"
RECOVERY_RAW_FIELD = "回收率原值"
RECOVERY_VALUE_FIELD = "回收率数值"
METHOD_NUMBER_FIELD = "方法编号"
RETURN_FIELD = "退件原因"

IMPORT_HEADERS = ["方法编号", "验证参数", "回收率值", "验证结论", "负责人", "附注"]
RECOVERY_HEADER = "回收率值"
ALIASES = {
    "方法编号": {"方法编号", "方法", "method", "methodno", "methodid"},
    "验证参数": {"验证参数", "参数", "parameter", "param"},
    "回收率值": {"回收率值", "回收率%", "回收率", "recovery", "recoveryrate"},
    "验证结论": {"验证结论", "结论", "conclusion"},
    "负责人": {"负责人", "经办人", "owner", "operator"},
    "附注": {"附注", "备注", "remark", "note"},
}
_NORMALISED_ALIASES = {
    field: {re.sub(r"[\s_　]+", "", name).casefold() for name in names}
    for field, names in ALIASES.items()
}

_NUMBER = r"-?\d+(?:\.\d+)?"
_FULLWIDTH = str.maketrans("０１２３４５６７８９．－％", "0123456789.-%")


def parse_recovery(raw: Any) -> float | None:
    """解析回收率：兼容 98、98%、98 % 与全角字符；解析不出返回 None。"""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = re.sub(r"[\s　]", "", str(raw)).translate(_FULLWIDTH)
    if not text:
        return None
    match = re.fullmatch(rf"({_NUMBER})%?", text)
    return float(match.group(1)) if match else None


def file_fingerprint(name: str, content: str) -> str:
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:10]
    base = str(name or "核对单").replace("\n", " ").strip() or "核对单"
    return f"{base}#{digest}"


def _decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            return content.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return content.decode("utf-8", errors="replace")


def _split_rows(text: str, delimiter: str) -> list[tuple[int, list[str]]]:
    """按实际文件行号切分；空行不进入数据行，但保留后续行的真实行号。"""
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[tuple[int, list[str]]] = []
    for values in reader:
        if any(str(value or "").strip() for value in values):
            rows.append((reader.line_num, values))
    return rows


def _resolve_header(cells: list[str]) -> tuple[dict[str, int] | None, list[str]]:
    mapping: dict[str, int] = {}
    unknown: list[str] = []
    for index, cell in enumerate(cells):
        key = re.sub(r"[\s_　]+", "", str(cell or "")).casefold()
        if not key:
            continue
        matched = next(
            (field for field, names in _NORMALISED_ALIASES.items() if key in names),
            None,
        )
        if matched:
            mapping.setdefault(matched, index)
        else:
            unknown.append(str(cell).strip())
    if METHOD_NUMBER_FIELD not in mapping or RECOVERY_HEADER not in mapping:
        return None, unknown
    return mapping, unknown


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    """预览/详情返回给界面的行视图，去掉仅供写库使用的内部字段。"""
    return {key: value for key, value in row.items() if not key.startswith("_")}


def _now() -> str:
    from app.services.method import now_text

    return now_text()


def record_description(record: dict[str, Any]) -> str:
    raw = record.get(RECOVERY_RAW_FIELD)
    return (
        f"{record.get(METHOD_NUMBER_FIELD) or '未识别方法'} 原文件第"
        f"{record.get(FILE_LINE_FIELD)}行（数据第{record.get(DATA_LINE_FIELD)}行，回收率 {raw}）"
    )


class ValidationService(BaseModuleService):
    MODULE = "validation"
    ENTITY = "方法验证"
    OPERATION_TERM = "验证确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["验证方法", "验证参数", "回收率值", "验证结论", "负责人", "附注"]
    REQUIRED_FIELDS = ["验证方法", "验证参数", "回收率值"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已退回", "已撤回"]
    ACTION_RULES = {"验证确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """导入行必须按签收流程确认：通用「验证确认」动作不再绕过范围判定。"""
        record = self.get_entry(entry_id)
        if record and record.get(FILE_KEY_FIELD):
            if action == "验证确认":
                return self.confirm_import(entry_id)
            if action == "提交确认":
                return None, "导入行提交后即为待确认，无需再次提交"
        return super().run_action(entry_id, action)

    # ---- 导入：预览 -------------------------------------------------------
    def preview_import(
        self,
        *,
        filename: str,
        content: bytes,
        method_number: str | None = None,
        delimiter: str | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_import(filename, content, method_number, delimiter)
        for row in parsed.get("行", []):
            row.pop("_内部", None)
        parsed["已导入"] = False
        parsed["提示"] = "预览仅为试录核对，尚未落库；方法页不能采用未经签收的验证行"
        return parsed

    # ---- 导入：提交 -------------------------------------------------------
    def commit_import(
        self,
        *,
        filename: str,
        content: bytes,
        method_number: str | None = None,
        delimiter: str | None = None,
    ) -> dict[str, Any]:
        parsed = self._parse_import(filename, content, method_number, delimiter)
        parsed["已导入"] = True
        if not parsed.get("已识别"):
            parsed["已导入"] = False
            return parsed
        with store.transaction(), store.edit(self.MODULE), store.edit(BATCH_MODULE):
            # 查重在事务内重新计算：并发提交同一原文件时，后到的事务能看到先到的写入。
            seen = {
                (row.get(FILE_KEY_FIELD), row.get(FILE_LINE_FIELD)): row.get("id")
                for row in store.rows(self.MODULE)
            }
            for row in parsed["行"]:
                key = (parsed["原文件标识"], row["原文件行号"])
                if key in seen:
                    row["查重结果"] = "重复行"
                    row["已有验证记录id"] = seen[key]
                    row["写入结果"] = "既有记录，不重复落行"
                else:
                    row["查重结果"] = "新行"
                    row["已有验证记录id"] = None
                    row["写入结果"] = "待提交"
            new_count = sum(1 for row in parsed["行"] if row["查重结果"] == "新行")
            parsed["统计"]["新行"] = new_count
            parsed["统计"]["重复行"] = len(parsed["行"]) - new_count
            parsed["统计"]["适用"] = sum(
                1 for row in parsed["行"]
                if row["适用性"] == "适用" and row["查重结果"] == "新行"
            )
            parsed["统计"]["不适用"] = sum(
                1 for row in parsed["行"]
                if row["适用性"] in ("超出适用范围", "无法判定")
                and row["查重结果"] == "新行"
            )
            records = store.rows(self.MODULE)
            created: list[dict[str, Any]] = []
            batch_records = store.rows(BATCH_MODULE)
            next_id = max((int(r.get("id", 0)) for r in records), default=0) + 1
            for row in parsed["行"]:
                if row.get("查重结果") != "新行":
                    existing_id = row.get("已有验证记录id")
                    if existing_id:
                        row["验证记录id"] = existing_id
                        row["写入结果"] = (
                            f"原文件第{row['原文件行号']}行已导入，对应验证记录 "
                            f"VAL-{int(existing_id):04d}，不重复落行"
                        )
                    else:
                        row["写入结果"] = f"原文件第{row['原文件行号']}行为重复行，未落库"
                    continue
                payload = row.pop("_内部")
                record = {
                    "id": next_id,
                    "status": "待确认",
                    "pending": True,
                    "abnormal": False,
                    **payload,
                    METHOD_NUMBER_FIELD: row["方法编号"],
                    BATCH_FIELD: parsed["批次编号"],
                    FILE_KEY_FIELD: parsed["原文件标识"],
                    FILE_NAME_FIELD: parsed["文件名"],
                    "原文件行号": row["原文件行号"],
                    "原文件": parsed["文件名"],
                    DATA_LINE_FIELD: row["数据行号"],
                    RECOVERY_RAW_FIELD: row["回收率原值"],
                    RECOVERY_VALUE_FIELD: row["回收率数值"],
                    "导入方法版本": row["导入方法版本"],
                    "判定方法版本": row["判定方法版本"],
                    "判定范围": row["判定范围"],
                    "适用性": row["适用性"],
                    "适用性原因": row["适用性原因"],
                    "采用状态": "未采用",
                }
                records.append(record)
                created.append(record)
                row["写入结果"] = f"已写入验证记录 VAL-{next_id:04d}"
                row["验证记录id"] = next_id
                next_id += 1
            if created:
                batch_id = max(
                    (int(r.get("id", 0)) for r in batch_records), default=0
                ) + 1
                batch_records.append({
                    "id": batch_id,
                    "批次编号": parsed["批次编号"],
                    FILE_KEY_FIELD: parsed["原文件标识"],
                    "文件名": parsed["文件名"],
                    "方法编号": parsed["默认方法编号"],
                    "新行数": len(created),
                    "重复行数": parsed["统计"]["重复行"],
                    "status": "已导入",
                    "pending": False,
                    "abnormal": False,
                    "created_at": parsed["导入时间"],
                })
                for record in created:
                    from app.services.method import sync_method_list

                    sync_method_list(record)
            else:
                parsed["写入结果"] = "同一个原文件的这些行都已存在，未重复写入验证记录"
        return parsed

    def _parse_import(
        self,
        filename: str,
        content: bytes,
        method_number: str | None,
        delimiter: str | None,
    ) -> dict[str, Any]:
        from app.services.method import (
            evaluate_recovery,
            find_method_by_number,
            method_version,
            scope_label,
        )

        text = _decode(content)
        if not text.strip():
            return {"已识别": False, "错误": "核对单内容为空", "行": [], "统计": {}}
        if delimiter:
            chosen = delimiter
        else:
            first_line = text.splitlines()[0] if text.splitlines() else ""
            chosen = "\t" if "\t" in first_line else ","
        raw_rows = _split_rows(text, chosen)
        if not raw_rows:
            return {"已识别": False, "错误": "核对单没有可读的数据行", "行": [], "统计": {}}
        header_line, header_cells = raw_rows[0]
        mapping, unknown = _resolve_header(header_cells)
        if mapping is None:
            return {
                "已识别": False,
                "错误": "核对单缺少必需列：方法编号、回收率值",
                "未知列": unknown,
                "表头行号": header_line,
                "行": [],
                "统计": {},
            }
        file_key = file_fingerprint(filename, text)
        records = store.rows(self.MODULE)
        seen = {
            (row.get(FILE_KEY_FIELD), row.get(FILE_LINE_FIELD)): row.get("id")
            for row in records
        }
        imported_at = _now()
        rows: list[dict[str, Any]] = []
        for data_index, (line_number, cells) in enumerate(raw_rows[1:], start=1):
            rows.append(self._build_row(
                line_number=line_number,
                data_line=data_index,
                cells=cells,
                mapping=mapping,
                filename=filename,
                file_key=file_key,
                default_method=method_number,
                existing=seen,
                evaluate_recovery=evaluate_recovery,
                find_method=find_method_by_number,
                method_version=method_version,
                scope_label=scope_label,
            ))
        new_count = sum(1 for row in rows if row["查重结果"] == "新行")
        duplicate_count = len(rows) - new_count
        return {
            "已识别": True,
            "文件名": filename,
            "原文件标识": file_key,
            "文件指纹": file_key.rsplit("#", 1)[-1],
            "分隔符": chosen,
            "表头行号": header_line,
            "默认方法编号": (method_number or "").strip(),
            "导入时间": imported_at,
            "批次编号": (
                f"批次-{imported_at.replace(':', '').replace('-', '')[:15]}"
                f"-{file_key.rsplit('#', 1)[-1][:6]}"
            ),
            "行": rows,
            "统计": {
                "数据行": len(rows),
                "新行": new_count,
                "重复行": duplicate_count,
                "适用": sum(
                    1 for row in rows
                    if row["适用性"] == "适用" and row["查重结果"] == "新行"
                ),
                "不适用": sum(
                    1 for row in rows
                    if row["适用性"] in ("超出适用范围", "无法判定")
                    and row["查重结果"] == "新行"
                ),
            },
        }

    def _build_row(
        self,
        *,
        line_number: int,
        data_line: int,
        cells: list[str],
        mapping: dict[str, int],
        filename: str,
        file_key: str,
        default_method: str | None,
        existing: dict,
        evaluate_recovery,
        find_method,
        method_version,
        scope_label,
    ) -> dict[str, Any]:
        def cell(field: str) -> str:
            index = mapping.get(field)
            if index is None or index >= len(cells):
                return ""
            return str(cells[index] or "").strip()

        values = {field: cell(field) for field in IMPORT_HEADERS}
        if default_method and not values[METHOD_NUMBER_FIELD]:
            values[METHOD_NUMBER_FIELD] = default_method.strip()
        recovery = parse_recovery(values[RECOVERY_HEADER])
        row_key = (file_key, line_number)
        duplicate = row_key in existing
        number = values[METHOD_NUMBER_FIELD]
        method = find_method(number)
        outcome = evaluate_recovery(method if number else None, recovery)
        if not number:
            outcome = {
                "适用性": "无法判定",
                "原因": "缺少方法编号，无法确定所属方法版本",
                "判定方法版本": "",
                "判定范围": "",
            }
        elif recovery is None:
            outcome = {
                "适用性": "无法判定",
                "原因": "回收率值无法解析为数值，请检查原文件单元格",
                "判定方法版本": method_version(method),
                "判定范围": scope_label(method),
            }
        return {
            "原文件行号": line_number,
            "数据行号": data_line,
            "原文件": filename or "核对单",
            "原文件标识": file_key,
            "方法编号": number,
            "导入方法版本": method_version(method) if method else "",
            "当前方法版本": method_version(method) if method else "",
            "当前适用范围": scope_label(method) if method else "",
            "回收率原值": values[RECOVERY_HEADER],
            "回收率数值": recovery,
            "适用性": outcome["适用性"],
            "适用性原因": outcome["原因"],
            "判定方法版本": outcome["判定方法版本"],
            "判定范围": outcome["判定范围"],
            "查重结果": "重复行" if duplicate else "新行",
            "已有验证记录id": existing.get(row_key),
            "写入结果": "既有记录，不重复落行" if duplicate else "待提交",
            "字段": values,
            "_内部": {
                "验证方法": number,
                "验证参数": values["验证参数"],
                "回收率值": values[RECOVERY_HEADER],
                "验证结论": values["验证结论"],
                "负责人": values["负责人"],
                "附注": values["附注"],
            },
        }

    # ---- 签收 / 退件 -----------------------------------------------------
    def confirm_import(
        self, entry_id: int, operator: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        from app.services.method import (
            evaluate_recovery,
            find_method_by_number,
            method_version,
            sync_method_list,
        )

        with store.transaction(), store.edit(self.MODULE):
            record = self.get_entry(entry_id)
            if record is None:
                return None, f"方法验证 {entry_id} 不存在或已归档"
            if record.get("status") != "待确认":
                return None, (
                    f"验证记录 {record.get('id')} 当前为「{record.get('status')}」，不能签收"
                )
            method = find_method_by_number(record.get(METHOD_NUMBER_FIELD, ""))
            outcome = evaluate_recovery(method, record.get(RECOVERY_VALUE_FIELD))
            record["判定方法版本"] = outcome["判定方法版本"]
            record["判定范围"] = outcome["判定范围"]
            record["适用性"] = outcome["适用性"]
            record["适用性原因"] = outcome["原因"]
            if outcome["适用性"] == "超出适用范围":
                record["status"] = "已退回"
                record["pending"] = True
                record["abnormal"] = True
                record[RETURN_FIELD] = (
                    f"{record_description(record)}：{outcome['原因']}。"
                    f"请从原文件第{record.get(FILE_LINE_FIELD)}行定位后修正再办"
                )
                record["退件人"] = operator
                record["退件时间"] = _now()
                sync_method_list(record)
                return record, f"已退件 {record[RETURN_FIELD]}"
            if outcome["适用性"] != "适用":
                return None, (
                    f"{record_description(record)}{outcome['原因']}，无法签收"
                )
            record["status"] = "已确认"
            record["pending"] = False
            record["abnormal"] = False
            record[RETURN_FIELD] = ""
            record["签收人"] = operator
            record["签收时间"] = _now()
            record["签收方法版本"] = method_version(method)
            record["签收范围"] = outcome["判定范围"]
            sync_method_list(record)
            return record, (
                f"已签收 {record_description(record)}；判定适用，"
                f"方法版本 {method_version(method)}，范围 {outcome['判定范围']}"
            )

    def revise_import(
        self,
        entry_id: int,
        *,
        recovery: str | None = None,
        remark: str | None = None,
        operator: str = "",
        source_line: int | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        from app.services.method import sync_method_list

        with store.transaction(), store.edit(self.MODULE):
            record = self.get_entry(entry_id)
            if record is None:
                return None, f"方法验证 {entry_id} 不存在或已归档"
            if record.get("status") != "已退回":
                return None, f"验证记录 {entry_id} 当前不是退件状态，无需修正再办"
            if source_line is not None and int(source_line) not in (
                record.get(FILE_LINE_FIELD), record.get(DATA_LINE_FIELD)
            ):
                return None, (
                    f"修正行号 {source_line} 与退件记录不符：该记录出自原文件第"
                    f"{record.get(FILE_LINE_FIELD)}行（数据第{record.get(DATA_LINE_FIELD)}行）"
                )
            if recovery is not None and str(recovery).strip():
                parsed = parse_recovery(recovery)
                if parsed is None:
                    return None, f"修正值「{recovery}」无法解析为数值，未保存"
                record["回收率原值"] = str(recovery).strip()
                record["回收率值"] = str(recovery).strip()
                record[RECOVERY_VALUE_FIELD] = parsed
            if remark is not None:
                record["附注"] = remark
            record["status"] = "待确认"
            record["pending"] = True
            record["abnormal"] = False
            record["修正人"] = operator
            record["修正时间"] = _now()
            record["修正说明"] = (
                f"原文件第{record.get(FILE_LINE_FIELD)}行（数据第{record.get(DATA_LINE_FIELD)}行）"
                f"修正为回收率 {record.get(RECOVERY_RAW_FIELD)}"
            )
            sync_method_list(record)
            return record, (
                f"已按原文件第{record.get(FILE_LINE_FIELD)}行修正并恢复待确认："
                f"{record_description(record)}；请重新签收"
            )

    # ---- 方法页查询辅助 ---------------------------------------------------
    def records_for_method(self, method_number: str) -> list[dict[str, Any]]:
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get(METHOD_NUMBER_FIELD) or "") == str(method_number or "")
        ]
