"""检测方法领域服务：方法版本、适用范围、验证依据采用与核销。

方法页负责三件事：
1. 更正适用范围（同时推进方法版本）；
2. 从「已签收」的验证行里选一行采用，采用时按当前版本/范围重新核验；
3. 经办人按实际签收的原文件行号核销验证依据。

采用记录保存方法版本、原文件出处和解析后的数值，之后范围再变也能追溯。
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

SCOPE_MIN_FIELD = "适用范围下限"
SCOPE_MAX_FIELD = "适用范围上限"
ADOPTIONS_FIELD = "采用验证记录"
CANDIDATE_FIELD = "验证记录清单"

_NUMBER = r"-?\d+(?:\.\d+)?"
_RANGE_PATTERN = re.compile(rf"({_NUMBER})\s*(?:%|～|~|–|—|-|至|到)\s*({_NUMBER})")


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def record_number(entry_id: int) -> str:
    return f"VAL-{int(entry_id):04d}"


def method_version(method: dict[str, Any] | None) -> str:
    version = str((method or {}).get("方法版本") or "").strip()
    return version or "V1"


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace("%", "").strip())
    except (TypeError, ValueError):
        return None


def scope_bounds(method: dict[str, Any] | None) -> tuple[float | None, float | None]:
    """适用范围上下限：优先用结构化字段，缺省时从适用范围文本解析。"""
    if not method:
        return None, None
    low = _number(method.get(SCOPE_MIN_FIELD))
    high = _number(method.get(SCOPE_MAX_FIELD))
    if low is not None and high is not None:
        return low, high
    match = _RANGE_PATTERN.search(str(method.get("适用范围") or ""))
    if match:
        parsed_low, parsed_high = float(match.group(1)), float(match.group(2))
        if parsed_low > parsed_high:
            parsed_low, parsed_high = parsed_high, parsed_low
        return parsed_low, parsed_high
    return low, high


def scope_label(method: dict[str, Any] | None) -> str:
    low, high = scope_bounds(method)
    if low is None or high is None:
        text = str((method or {}).get("适用范围") or "").strip()
        return text or "未设置适用范围"
    return f"{_format_number(low)}–{_format_number(high)}"


def _format_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def bump_version(version: str) -> str:
    match = re.search(r"(\d+)$", version or "")
    if not match:
        return "V2"
    prefix = version[: match.start()]
    return f"{prefix}{int(match.group(1)) + 1}"


def find_method_by_number(number: str) -> dict[str, Any] | None:
    target = str(number or "").strip()
    if not target:
        return None
    return next(
        (row for row in store.rows("method") if str(row.get("方法编号") or "").strip() == target),
        None,
    )


def evaluate_recovery(
    method: dict[str, Any] | None, value: float | None
) -> dict[str, Any]:
    """按方法当前版本与范围判定一行回收率，返回可写入记录的判定快照。"""
    if method is None:
        return {
            "适用性": "无法判定",
            "原因": "方法编号未登记，无法确定所属方法版本",
            "判定方法版本": "",
            "判定范围": "",
        }
    low, high = scope_bounds(method)
    verdict = {
        "判定方法版本": method_version(method),
        "判定范围": scope_label(method),
    }
    if value is None:
        verdict.update({"适用性": "无法判定", "原因": "回收率值无法解析为数值"})
        return verdict
    if low is None or high is None:
        verdict.update({"适用性": "无法判定", "原因": "方法未设置适用范围（下限/上限）"})
        return verdict
    if value < low or value > high:
        verdict.update({
            "适用性": "超出适用范围",
            "原因": f"回收率 {_format_number(value)} 超出 {method.get('方法编号')} 当前适用范围 {scope_label(method)}",
        })
        return verdict
    verdict.update({"适用性": "适用", "原因": ""})
    return verdict


def is_stale(record: dict[str, Any], method: dict[str, Any] | None) -> bool:
    """签收时的方法版本/范围是否已和当前方法不一致。"""
    if method is None:
        return True
    return (
        record.get("判定方法版本") != method_version(method)
        or record.get("判定范围") != scope_label(method)
    )


def stale_reason(record: dict[str, Any], method: dict[str, Any] | None) -> str:
    current_version = method_version(method)
    current_scope = scope_label(method)
    return (
        f"该行按 {record.get('判定方法版本') or '未判定'} / "
        f"{record.get('判定范围') or '未判定'} 签收，当前方法为 "
        f"{current_version} / {current_scope}，旧的通过标志不能作为新资格，需重新签收"
    )


def method_list_entry(record: dict[str, Any]) -> dict[str, Any]:
    """把验证行投影成方法采用清单里的一条，保留出处与解析值。"""
    return {
        "验证记录编号": record_number(record["id"]),
        "验证记录id": record["id"],
        "方法编号": record.get("方法编号", ""),
        "所属方法版本": record.get("判定方法版本") or record.get("导入方法版本", ""),
        "原文件标识": record.get("原文件标识", ""),
        "原文件行号": record.get("原文件行号"),
        "数据行号": record.get("数据行号"),
        "原文件": record.get("原文件", ""),
        "回收率原值": record.get("回收率原值", record.get("回收率值", "")),
        "回收率数值": record.get("回收率数值"),
        "导入状态": record.get("status", ""),
        "退件原因": record.get("退件原因", ""),
        "采用状态": record.get("采用状态", "未采用"),
        "采用版本": record.get("采用版本", ""),
        "采用人": record.get("采用人", ""),
        "采用时间": record.get("采用时间", ""),
        "核销状态": record.get("核销状态", ""),
        "核销行号": record.get("核销行号"),
        "核销人": record.get("核销人", ""),
        "核销时间": record.get("核销时间", ""),
    }


def sync_method_list(record: dict[str, Any]) -> bool:
    """把一条验证行的最新状态回写到所属方法的采用清单；需在写事务内调用。"""
    method = find_method_by_number(record.get("方法编号", ""))
    if method is None:
        return False
    projected = method_list_entry(record)
    with store.edit("method"):
        entries = method.setdefault(CANDIDATE_FIELD, [])
        existing = next(
            (item for item in entries if item.get("验证记录id") == record["id"]), None
        )
        if existing is None:
            entries.append(projected)
        else:
            # 保留已经发生的采用/核销信息，只刷新导入与签收结果。
            adoption_keys = {
                "采用状态", "采用版本", "采用人", "采用时间",
                "核销状态", "核销行号", "核销人", "核销时间",
            }
            for key, value in projected.items():
                if key in adoption_keys and key in existing:
                    continue
                existing[key] = value
    return True


class MethodService(BaseModuleService):
    MODULE = "method"
    ENTITY = "检测方法"
    OPERATION_TERM = "方法确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["方法编号", "方法版本", "方法来源", "适用范围", "检出限值", "负责人", "附注"]
    REQUIRED_FIELDS = ["方法编号", "方法来源", "适用范围"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"方法确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_create(self, entry):
        entry.setdefault("方法版本", "V1")
        if not entry.get("方法版本"):
            entry["方法版本"] = "V1"
        entry.setdefault(ADOPTIONS_FIELD, [])
        entry.setdefault(CANDIDATE_FIELD, [])
        low, high = scope_bounds(entry)
        entry[SCOPE_MIN_FIELD] = low
        entry[SCOPE_MAX_FIELD] = high

    # ---- 方法页读取 -----------------------------------------------------
    def verification_overview(self, method_id: int) -> dict[str, Any] | None:
        method = self.get_entry(method_id)
        if method is None:
            return None
        version = method_version(method)
        number = str(method.get("方法编号") or "")
        records = [
            row for row in store.rows("validation")
            if str(row.get("方法编号") or "") == number
        ]
        list_entries = method.get(CANDIDATE_FIELD, [])
        list_by_id = {
            item.get("验证记录id"): item for item in list_entries
        }
        adopted_ids = {
            item.get("验证记录id") for item in method.get(ADOPTIONS_FIELD, [])
        }
        pending: list[dict[str, Any]] = []
        adoptable: list[dict[str, Any]] = []
        adopted: list[dict[str, Any]] = []
        re_sign: list[dict[str, Any]] = []
        for record in records:
            projected = method_list_entry(record)
            projected["当前方法版本"] = version
            projected["当前适用范围"] = scope_label(method)
            projected["采用状态"] = list_by_id.get(record["id"], {}).get(
                "采用状态", record.get("采用状态", "未采用")
            )
            stale = is_stale(record, method)
            projected["判定已过期"] = stale
            if record.get("status") in ("待确认", "已退回", "草稿"):
                pending.append(projected)
                continue
            if record.get("status") != "已确认":
                continue
            if record["id"] in adopted_ids:
                if stale:
                    projected["需重新签收原因"] = stale_reason(record, method)
                    re_sign.append(projected)
                else:
                    adopted.append(projected)
                continue
            if stale:
                projected["需重新签收原因"] = stale_reason(record, method)
                re_sign.append(projected)
                continue
            verdict = evaluate_recovery(method, record.get("回收率数值"))
            projected["当前判定"] = verdict
            if verdict["适用性"] == "适用":
                adoptable.append(projected)
            else:
                projected["需重新签收原因"] = verdict["原因"]
                re_sign.append(projected)
        return {
            "method": method,
            "方法版本": version,
            "适用范围": scope_label(method),
            "可采用验证记录": adoptable,
            "待签收验证记录": pending,
            "需重新签收": re_sign,
            "采用验证记录": adopted,
            "采用清单": method.get(ADOPTIONS_FIELD, []),
        }

    # ---- 范围更正 -------------------------------------------------------
    def correct_scope(
        self,
        method_id: int,
        *,
        适用范围: str | None = None,
        下限: float | None = None,
        上限: float | None = None,
        经办人: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        with store.transaction(), store.edit(self.MODULE):
            method = self.get_entry(method_id)
            if method is None:
                return None, f"检测方法 {method_id} 不存在或已归档"
            old_version = method_version(method)
            old_label = scope_label(method)
            text = (适用范围 or "").strip() if 适用范围 is not None else None
            new_low, new_high = 下限, 上限
            if text is not None and (new_low is None or new_high is None):
                parsed_low, parsed_high = scope_bounds({"适用范围": text})
                new_low = parsed_low if new_low is None else new_low
                new_high = parsed_high if new_high is None else new_high
            if new_low is None or new_high is None:
                return None, "更正范围需要同时给出适用范围下限和上限"
            if float(new_low) > float(new_high):
                new_low, new_high = new_high, new_low
            new_label = f"{_format_number(float(new_low))}–{_format_number(float(new_high))}"
            if text is None:
                text = f"回收率 {new_label}"
            if new_label == old_label and text == str(method.get("适用范围") or ""):
                return method, "适用范围未变化，未生成新方法版本"
            new_version = bump_version(old_version)
            method["适用范围"] = text
            method[SCOPE_MIN_FIELD] = float(new_low)
            method[SCOPE_MAX_FIELD] = float(new_high)
            method["方法版本"] = new_version
            note = f"[范围更正 {old_label} → {new_label}，{old_version} → {new_version}]"
            method["附注"] = (str(method.get("附注") or "").strip() + " " + note).strip()
            if 经办人:
                method["最近更正人"] = 经办人
            message = (
                f"检测方法 {method.get('方法编号')} 适用范围已更正为 {new_label}"
                f"（{old_version} → {new_version}）；此前按旧版本签收的验证行需重新签收后才能采用"
            )
            return method, message

    # ---- 采用验证依据 -----------------------------------------------------
    def adopt(
        self, method_id: int, validation_id: int, operator: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        with store.transaction():
            with store.edit(self.MODULE):
                method = self.get_entry(method_id)
                if method is None:
                    return None, f"检测方法 {method_id} 不存在或已归档"
                record = next(
                    (row for row in store.rows("validation") if row["id"] == validation_id),
                    None,
                )
                if record is None:
                    return None, f"验证记录 {validation_id} 不存在或已归档"
                origin = (
                    f"{record.get('原文件标识') or '原文件'} 第{record.get('原文件行号')}行"
                )
                if str(record.get("方法编号") or "") != str(method.get("方法编号") or ""):
                    return None, (
                        f"验证记录 {record_number(validation_id)} 属于方法 "
                        f"{record.get('方法编号') or '未识别'}，不能用于方法 {method.get('方法编号')}"
                    )
                if record.get("status") != "已确认":
                    return None, (
                        f"验证记录 {record_number(validation_id)}（{origin}，回收率 "
                        f"{record.get('回收率原值')}）尚未正式签收，预览或导入本身不能让方法直接采用；"
                        f"请先在方法验证页签收"
                    )
                already = next(
                    (
                        item for item in method.get(ADOPTIONS_FIELD, [])
                        if item.get("验证记录id") == validation_id
                    ),
                    None,
                )
                version = method_version(method)
                label = scope_label(method)
                if already is not None:
                    if is_stale(record, method):
                        return None, (
                            f"验证记录 {record_number(validation_id)} 此前已按 "
                            f"{already.get('所属方法版本') or '旧版本'} / "
                            f"{already.get('适用范围') or '旧范围'} 采用；方法现为 "
                            f"{version} / {label}，旧资格已失效。"
                            f"{stale_reason(record, method)}"
                        )
                    return None, (
                        f"验证记录 {record_number(validation_id)} 已在本方法采用清单中，不能重复采用"
                    )
                if is_stale(record, method):
                    return None, (
                        f"验证记录 {record_number(validation_id)}（{origin}，回收率 "
                        f"{record.get('回收率原值')}）{stale_reason(record, method)}"
                    )
                verdict = evaluate_recovery(method, record.get("回收率数值"))
                if verdict["适用性"] != "适用":
                    return None, (
                        f"验证记录 {record_number(validation_id)}（{origin}，回收率 "
                        f"{record.get('回收率原值')}）{verdict['原因']}，不能采用"
                    )
                adopted_at = now_text()
                adoption = {
                    "验证记录编号": record_number(validation_id),
                    "验证记录id": validation_id,
                    "所属方法编号": method.get("方法编号"),
                    "所属方法版本": version,
                    "适用范围": label,
                    "原文件标识": record.get("原文件标识", ""),
                    "原文件行号": record.get("原文件行号"),
                    "数据行号": record.get("数据行号"),
                    "原文件": record.get("原文件", ""),
                    "回收率原值": record.get("回收率原值"),
                    "回收率数值": record.get("回收率数值"),
                    "采用人": operator,
                    "采用时间": adopted_at,
                    "核销状态": "待核销",
                    "核销人": "",
                    "核销时间": "",
                    "核销行号": None,
                }
                method.setdefault(ADOPTIONS_FIELD, []).append(adoption)
                with store.edit("validation"):
                    record["采用状态"] = "已采用"
                    record["采用方法编号"] = method.get("方法编号")
                    record["采用版本"] = version
                    record["采用人"] = operator
                    record["采用时间"] = adopted_at
                    record["核销状态"] = "待核销"
                entries = method.setdefault(CANDIDATE_FIELD, [])
                for item in entries:
                    if item.get("验证记录id") == validation_id:
                        item.update({
                            "采用状态": "已采用",
                            "采用版本": version,
                            "采用人": operator,
                            "采用时间": adopted_at,
                            "核销状态": "待核销",
                            "所属方法版本": version,
                        })
                message = (
                    f"已采用验证记录 {record_number(validation_id)}：{origin}，"
                    f"回收率 {record.get('回收率原值')}（{record.get('回收率数值')}），"
                    f"方法版本 {version}，范围 {label}"
                )
                return method, message

    # ---- 核销验证依据 -----------------------------------------------------
    def verify_adoption(
        self,
        method_id: int,
        validation_id: int,
        line_number: int,
        operator: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        with store.transaction(), store.edit(self.MODULE):
            method = self.get_entry(method_id)
            if method is None:
                return None, f"检测方法 {method_id} 不存在或已归档"
            adoption = next(
                (
                    item for item in method.get(ADOPTIONS_FIELD, [])
                    if item.get("验证记录id") == validation_id
                ),
                None,
            )
            if adoption is None:
                return None, (
                    f"验证记录 {record_number(validation_id)} 尚未被方法 {method.get('方法编号')} 采用，无法核销"
                )
            if adoption.get("核销状态") == "已核销":
                return None, (
                    f"验证记录 {record_number(validation_id)} 已于 {adoption.get('核销时间')} 核销，不能重复核销"
                )
            actual_line = adoption.get("原文件行号")
            data_line = adoption.get("数据行号")
            if line_number not in (actual_line, data_line):
                return None, (
                    f"核销行号 {line_number} 与已采用记录不符：该记录出自"
                    f"原文件第{actual_line}行（数据第{data_line}行），请按实际签收行号核销"
                )
            at = now_text()
            adoption["核销状态"] = "已核销"
            adoption["核销行号"] = actual_line
            adoption["签收行号"] = line_number
            adoption["核销人"] = operator
            adoption["核销时间"] = at
            entries = method.setdefault(CANDIDATE_FIELD, [])
            for item in entries:
                if item.get("验证记录id") == validation_id:
                    item.update({
                        "采用状态": "已核销",
                        "核销状态": "已核销",
                        "核销行号": actual_line,
                        "核销人": operator,
                        "核销时间": at,
                    })
            with store.edit("validation"):
                record = next(
                    (row for row in store.rows("validation") if row["id"] == validation_id),
                    None,
                )
                if record is not None:
                    record["核销状态"] = "已核销"
                    record["核销行号"] = actual_line
                    record["核销人"] = operator
                    record["核销时间"] = at
            return method, (
                f"已按原文件第{actual_line}行（数据第{data_line}行）核销验证记录 "
                f"{record_number(validation_id)}"
            )
