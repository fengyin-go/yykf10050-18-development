"""离线人工标签导入：来源凭据核对、采用、冲突保留与验收。

业务约定
--------
- 离线文件按字节计算 SHA-256，同字节文件只写入一次；重复导入不会新增样本，
  也不会改动既有样本权重。
- 文件行以「合同编号 + 条款编号 + 片段版本 + 纠错引用」核对；纠错引用必须指向
  存在的纠错记录，且该纠错已经确认。
- 已具备有效依据且核对一致的行才标记为「已采用」，之后才能进入训练样本验收。
- 纠错依据尚未确认时行保持「待接续」，保留在样本库中并可凭来源批次查到，
  但不得进入验收。
- 在线确认与文件行相反（标签不同）或指向不同合同/条款/片段版本/原文时，
  不自动采用：保留文件旧标注值与在线结果，行转为「冲突待重审」。
"""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
from typing import Any

from app.store import store

BATCH_MODULE = "import_batch"
SAMPLE_MODULE = "train_data"
REVIEW_MODULE = "review"
FEEDBACK_MODULE = "feedback"

ADOPTED = "已采用"
PENDING = "待接续"
CONFLICT = "冲突待重审"
ACCEPTED = "已验收"
NOT_ACCEPTED = "未验收"
REVIEWING = "待重审"

# 文件表头允许的写法，统一映射到领域字段。
FIELD_ALIASES: dict[str, set[str]] = {
    "合同编号": {"合同编号", "合同号", "合同", "contract", "contract_no", "contractno"},
    "条款编号": {"条款编号", "条款号", "条款", "clause", "clause_no", "clauseno"},
    "片段版本": {"片段版本", "原文版本", "版本", "版本号", "version", "segment_version"},
    "条款原文": {"条款原文", "原文", "条款内容", "内容", "text", "clause_text"},
    "标注结果": {"标注结果", "人工标签", "标签", "风险等级", "label", "risk"},
    "复核编号": {"复核编号", "复核", "来源复核", "review", "review_no"},
    "纠错引用": {"纠错引用", "纠错编号", "纠错", "feedback", "feedback_ref"},
    "样本编号": {"样本编号", "样本号", "sample", "sample_no"},
    "样本权重": {"样本权重", "权重", "weight"},
    "标注人员": {"标注人员", "标注人", "annotator"},
    "负责人": {"负责人", "owner"},
    "附注": {"附注", "备注", "remark"},
}



class ImportRejected(Exception):
    """文件无法导入时返回可读原因，调用方不落任何记录。"""


def _normalize_header(value: str) -> str:
    return value.strip().lstrip("﻿").casefold()


_ALIAS_INDEX = {
    _normalize_header(alias): field
    for field, aliases in FIELD_ALIASES.items()
    for alias in aliases
}


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportRejected("离线文件编码无法识别，请使用 UTF-8 或 GB18030")


def _rows_from_csv(text: str) -> list[dict[str, Any]]:
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration as exc:
        raise ImportRejected("离线文件为空") from exc
    mapped = [_ALIAS_INDEX.get(_normalize_header(cell)) for cell in header]
    if not any(mapped):
        raise ImportRejected("离线文件缺少可识别的表头（合同编号、条款编号、片段版本、条款原文、标注结果）")
    rows: list[dict[str, Any]] = []
    for line_no, cells in enumerate(reader, start=2):
        if not any(str(cell).strip() for cell in cells):
            continue
        row: dict[str, Any] = {"来源行号": line_no}
        for index, field in enumerate(mapped):
            if field is None:
                continue
            row[field] = cells[index].strip() if index < len(cells) else ""
        rows.append(row)
    return rows


def _rows_from_json(text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ImportRejected("离线文件既不是可读取的 JSON，也不是 CSV") from exc
    if not isinstance(payload, list):
        raise ImportRejected("离线 JSON 文件应为对象数组")
    rows: list[dict[str, Any]] = []
    for line_no, item in enumerate(payload, start=2):
        if not isinstance(item, dict):
            raise ImportRejected(f"第 {line_no - 1} 条记录不是对象")
        row: dict[str, Any] = {"来源行号": line_no}
        for key, value in item.items():
            field = _ALIAS_INDEX.get(_normalize_header(str(key)))
            if field:
                row[field] = str(value).strip() if value is not None else ""
        rows.append(row)
    return rows


def parse_offline_rows(data: bytes) -> list[dict[str, Any]]:
    text = _decode(data)
    if text.lstrip().startswith("["):
        rows = _rows_from_json(text)
    else:
        rows = _rows_from_csv(text)
    if not rows:
        raise ImportRejected("离线文件没有数据行")
    missing_lines = [
        str(row["来源行号"]) for row in rows
        if not row.get("合同编号") or not row.get("条款编号") or not row.get("片段版本")
        or not row.get("条款原文") or not row.get("标注结果")
    ]
    if missing_lines:
        raise ImportRejected(
            "以下文件行缺少合同编号、条款编号、片段版本、条款原文或标注结果：第 "
            + "、".join(missing_lines) + " 行"
        )
    return rows


def file_bytes(payload) -> bytes:
    encoded = getattr(payload, "content_base64", None)
    text = getattr(payload, "text", None)
    if encoded:
        try:
            return base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ImportRejected("文件内容不是有效的 base64 编码") from exc
    if text is not None:
        return text.encode("utf-8")
    raise ImportRejected("未提供离线文件内容")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _identity_key(identity: tuple[Any, ...]) -> str:
    return "|".join(str(part) for part in identity)


def sample_identity(row: dict[str, Any]) -> tuple[Any, ...]:
    """训练样本的一行身份：合同 + 片段版本 + 具体条款 + 准确的纠错引用。

    只按合同区分同号条款，乙合同已核验行才能独立采用；片段版本让换过原文
    的同一条款成为新身份，不会覆盖旧标签。
    """
    return (
        str(row.get("合同编号") or "").strip(),
        str(row.get("片段版本") or "").strip(),
        str(row.get("条款编号") or "").strip(),
        str(row.get("纠错引用") or "").strip(),
    )


def _feedback_matches(ref: str, feedback: dict[str, Any]) -> bool:
    ref = str(ref or "").strip()
    if not ref:
        return False
    return ref == str(feedback.get("纠错编号") or "") or ref == str(feedback.get("id"))


def _resolve_feedback(ref: str) -> dict[str, Any] | None:
    if not ref:
        return None
    candidates = [
        row for row in store.rows(FEEDBACK_MODULE) if _feedback_matches(ref, row)
    ]
    if not candidates:
        return None
    confirmed = [row for row in candidates if row.get("status") == "已确认"]
    pool = confirmed or candidates
    return max(pool, key=lambda row: int(row.get("id", 0)))


def _resolve_review(ref: str) -> dict[str, Any] | None:
    if not ref:
        return None
    return next(
        (row for row in store.rows(REVIEW_MODULE)
         if str(row.get("复核编号") or "") == ref or str(row.get("id")) == ref),
        None,
    )


def _differences(sample: dict[str, Any], feedback: dict[str, Any]) -> list[str]:
    """按合同、片段版本与准确纠错引用逐项核对文件行和在线确认。"""
    reasons: list[str] = []
    for field in ("合同编号", "条款编号", "片段版本"):
        online = str(feedback.get(field) or "").strip()
        if online and online != str(sample.get(field) or "").strip():
            reasons.append(f"{field}不一致：文件为「{sample.get(field)}」，在线为「{online}」")
    online_text = str(feedback.get("条款原文") or "").strip()
    if online_text and online_text != str(sample.get("条款原文") or "").strip():
        reasons.append("在线确认指向不同原文")
    online_label = str(feedback.get("正确结果") or "").strip()
    if online_label and online_label != str(sample.get("标注结果") or "").strip():
        reasons.append(f"在线确认与文件标注相反：文件为「{sample.get('标注结果')}」，在线为「{online_label}」")
    return reasons


def evaluate_sample(sample: dict[str, Any]) -> dict[str, Any]:
    """依据当前纠错/复核记录重新判定文件行的可用状态。"""
    old_label = str(sample.get("标注结果") or "")
    ref = str(sample.get("纠错引用") or "")
    feedback = _resolve_feedback(ref)
    online_label = str((feedback or {}).get("正确结果") or "")

    review_ref = str(sample.get("复核编号") or "")
    review = _resolve_review(review_ref)
    if review_ref and review is None:
        return {
            "采用状态": PENDING,
            "验收状态": "待接续",
            "在线标注结果": online_label,
            "旧标注结果": old_label,
            "核对说明": "复核资料不存在，待确认依据不得进入验收",
        }
    if feedback is None:
        return {
            "采用状态": PENDING,
            "验收状态": "待接续",
            "在线标注结果": "",
            "旧标注结果": old_label,
            "核对说明": "纠错引用不准确或不存在，待确认依据不得进入验收",
        }
    if feedback.get("status") != "已确认":
        return {
            "采用状态": PENDING,
            "验收状态": "待接续",
            "在线标注结果": online_label,
            "旧标注结果": old_label,
            "核对说明": "纠错依据尚未确认，待接续原导入",
        }
    if review_ref and review.get("status") != "已确认":
        return {
            "采用状态": PENDING,
            "验收状态": "待接续",
            "在线标注结果": online_label,
            "旧标注结果": old_label,
            "核对说明": "复核资料尚未完成审批，不能作为有效依据",
        }
    reasons = _differences(sample, feedback)
    if reasons:
        return {
            "采用状态": CONFLICT,
            "验收状态": REVIEWING,
            "在线标注结果": online_label,
            "旧标注结果": old_label,
            "核对说明": "；".join(reasons) + "；保留文件旧值与在线结果供重审",
            "冲突原因": reasons,
        }
    return {
        "采用状态": ADOPTED,
        "验收状态": NOT_ACCEPTED,
        "在线标注结果": online_label,
        "旧标注结果": old_label,
        "核对说明": "合同、片段版本与纠错引用核对一致",
    }


def _apply_verdict(sample: dict[str, Any], *, preserve_accepted: bool = True) -> bool:
    """把判定结果写回样本，返回是否有变化。"""
    if preserve_accepted and sample.get("验收状态") == ACCEPTED:
        return False
    verdict = evaluate_sample(sample)
    changed = False
    for field in ("采用状态", "验收状态", "在线标注结果", "旧标注结果", "核对说明"):
        if sample.get(field) != verdict[field]:
            sample[field] = verdict[field]
            changed = True
    if "冲突原因" in verdict:
        sample["冲突原因"] = verdict["冲突原因"]
    else:
        sample.pop("冲突原因", None)
    if sample.get("采用状态") == CONFLICT:
        sample["abnormal"] = True
    elif sample.get("验收状态") == ACCEPTED:
        sample["abnormal"] = False
    return changed


def _sample_summary(sample: dict[str, Any], message: str = "") -> dict[str, Any]:
    return {
        "id": sample.get("id"),
        "样本编号": sample.get("样本编号"),
        "合同编号": sample.get("合同编号"),
        "条款编号": sample.get("条款编号"),
        "片段版本": sample.get("片段版本"),
        "来源批次": sample.get("来源批次"),
        "来源行号": sample.get("来源行号"),
        "纠错引用": sample.get("纠错引用"),
        "标注结果": sample.get("标注结果"),
        "旧标注结果": sample.get("旧标注结果"),
        "在线标注结果": sample.get("在线标注结果"),
        "样本权重": sample.get("样本权重"),
        "采用状态": sample.get("采用状态"),
        "验收状态": sample.get("验收状态"),
        "核对说明": sample.get("核对说明"),
        "message": message,
    }


def _batch_summary(samples: list[dict[str, Any]]) -> dict[str, int]:
    def count(state: str) -> int:
        return sum(1 for row in samples if row.get("采用状态") == state)

    return {
        "行数": len(samples),
        "采用行数": count(ADOPTED),
        "待接续行数": count(PENDING),
        "冲突行数": count(CONFLICT),
        "已验收行数": sum(1 for row in samples if row.get("验收状态") == ACCEPTED),
    }


def _batch_status(summary: dict[str, int]) -> tuple[str, bool, bool]:
    conflicts = summary["冲突行数"]
    pending = summary["待接续行数"]
    if conflicts:
        return "待重审", True, True
    if pending:
        return "待接续", True, False
    if summary["采用行数"] == summary["行数"] and summary["行数"]:
        return "已采用", False, False
    return "已导入", True, False


def _samples_of_batch(batch_number: str) -> list[dict[str, Any]]:
    return [
        row for row in store.rows(SAMPLE_MODULE)
        if str(row.get("来源批次") or "") == batch_number
    ]


def _refresh_batch(batch: dict[str, Any], samples: list[dict[str, Any]]) -> dict[str, Any]:
    summary = _batch_summary(samples)
    status, pending, abnormal = _batch_status(summary)
    batch.update(
        status=status,
        pending=pending,
        abnormal=abnormal,
        行数=summary["行数"],
        采用行数=summary["采用行数"],
        待接续行数=summary["待接续行数"],
        冲突行数=summary["冲突行数"],
        已验收行数=summary["已验收行数"],
    )
    return batch


def reconcile_sample(sample: dict[str, Any]) -> bool:
    """在事务内按最新纠错状态复核单行。"""
    return _apply_verdict(sample)


def reconcile_feedback_inplace(feedback: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    """纠错确认后，从样本来源凭据回扫引用它的文件行。

    确认后可用行转「已采用」；不确认的行回到「待接续」。已验收的行保留
    采用身份，不因后续纠错状态变化被自动撤销。复核资料是否审批完成也在这里
    一并重判，所以复核确认后无需重新导入。
    """
    changed = 0
    touched: list[dict[str, Any]] = []
    feedback_ref_fields = {
        str(feedback.get("纠错编号") or ""), str(feedback.get("id"))
    }
    for sample in store.rows(SAMPLE_MODULE):
        if str(sample.get("纠错引用") or "") not in feedback_ref_fields:
            continue
        if sample.get("验收状态") == ACCEPTED:
            continue
        if _apply_verdict(sample):
            changed += 1
        touched.append(sample)
    return changed, touched


def mark_feedback_review_inplace(feedback: dict[str, Any]) -> int:
    """把引用该纠错且处于冲突的样本行打开为待重审状态。"""
    returned = 0
    refs = {str(feedback.get("纠错编号") or ""), str(feedback.get("id"))}
    for sample in store.rows(SAMPLE_MODULE):
        if str(sample.get("纠错引用") or "") not in refs:
            continue
        if sample.get("采用状态") == CONFLICT:
            sample["验收状态"] = REVIEWING
            returned += 1
    return returned


def refresh_affected_batches(samples: list[dict[str, Any]]) -> None:
    """样本状态变化后，同步其来源批次的汇总与待办标记。"""
    affected = {
        str(sample.get("来源批次") or "") for sample in samples if sample.get("来源批次")
    }
    for batch in store.rows(BATCH_MODULE):
        number = str(batch.get("批次编号") or "")
        if number not in affected:
            continue
        _refresh_batch(batch, _samples_of_batch(number))


def feedback_evidence(feedback: dict[str, Any]) -> dict[str, Any]:
    """纠错端打开两份依据：离线文件行 + 在线确认，供经办人重审。"""
    refs = {str(feedback.get("纠错编号") or ""), str(feedback.get("id"))}
    rows = []
    for sample in store.rows(SAMPLE_MODULE):
        if str(sample.get("纠错引用") or "") not in refs:
            continue
        verdict = evaluate_sample(sample)
        reasons = _differences(sample, feedback) if feedback.get("status") == "已确认" else [
            "纠错依据尚未确认" if feedback.get("status") != "已确认" else "纠错引用不准确"
        ]
        rows.append({
            "file_row": _sample_summary(sample),
            "online_confirmation": {
                "纠错编号": feedback.get("纠错编号"),
                "合同编号": feedback.get("合同编号"),
                "条款编号": feedback.get("条款编号"),
                "片段版本": feedback.get("片段版本"),
                "条款原文": feedback.get("条款原文"),
                "原预测项": feedback.get("原预测项"),
                "正确结果": feedback.get("正确结果"),
                "status": feedback.get("status"),
            },
            "consistent": not reasons,
            "differences": reasons,
            "current_state": verdict["采用状态"],
            "can_adopt": verdict["采用状态"] == ADOPTED,
        })
    return {
        "feedback": feedback,
        "file_rows": rows,
        "summary": {
            "引用行数": len(rows),
            "一致行数": sum(1 for row in rows if row["consistent"]),
            "冲突行数": sum(1 for row in rows if row["current_state"] == CONFLICT),
        },
    }


def accept_sample_inplace(entry_id: int, *, batch_message: bool = True) -> tuple[dict[str, Any] | None, str]:
    """在已有事务内把符合条件的样本送入验收。"""
    sample = store.find(SAMPLE_MODULE, entry_id)
    if sample is None:
        return None, f"训练样本 {entry_id} 不存在或已归档"
    if not sample.get("来源批次"):
        return None, "该样本没有离线导入来源，不能进入验收"
    if sample.get("验收状态") == ACCEPTED:
        return sample, "训练样本已验收，采用身份保持不变"
    _apply_verdict(sample, preserve_accepted=False)
    state = sample.get("采用状态")
    if state == ADOPTED:
        sample["验收状态"] = ACCEPTED
        sample["status"] = "已确认"
        sample["pending"] = False
        sample["abnormal"] = False
        return sample, "训练样本已进入验收"
    if state == CONFLICT:
        return None, (
            "该样本在线确认与文件行不一致，保留文件旧值与在线结果，须经办人重审"
        )
    batch = str(sample.get("来源批次") or "")
    prefix = f"仍待接续原导入批次 {batch}" if batch_message and batch else "仍待接续原导入"
    return None, f"{prefix}：纠错依据尚未确认，不能进入验收"


def accept_sample(entry_id: int) -> tuple[dict[str, Any] | None, str]:
    with store.edit(SAMPLE_MODULE):
        return accept_sample_inplace(entry_id)


def accept_batch(*, batch_id: int | None = None, batch_number: str | None = None) -> dict[str, Any]:
    """发起训练样本验收：逐行判定，符合条件的进入验收，其余保留接续/重审提示。"""
    batches = store.rows(BATCH_MODULE)
    batch = None
    if batch_id is not None:
        batch = next((row for row in batches if int(row.get("id", 0)) == batch_id), None)
    elif batch_number:
        batch = next((row for row in batches if row.get("批次编号") == batch_number), None)
    if batch is None and batch_id is not None:
        return {
            "ok": False,
            "message": f"导入批次 {batch_id} 不存在",
            "batch": None,
            "summary": {"验收行数": 0, "待接续行数": 0, "冲突行数": 0},
            "items": [],
        }

    with store.edit_many(BATCH_MODULE, SAMPLE_MODULE):
        if batch is not None:
            batch = store.find(BATCH_MODULE, batch["id"])
            samples = _samples_of_batch(batch["批次编号"])
        else:
            samples = [
                row for row in store.rows(SAMPLE_MODULE) if row.get("来源批次")
            ]
        items = []
        accepted = 0
        for sample in samples:
            _apply_verdict(sample, preserve_accepted=False)
            state = sample.get("采用状态")
            if state == ADOPTED:
                if sample.get("验收状态") != ACCEPTED:
                    sample["验收状态"] = ACCEPTED
                    sample["status"] = "已确认"
                    sample["pending"] = False
                    sample["abnormal"] = False
                accepted += 1
                message = "已进入验收"
            elif state == CONFLICT:
                sample["验收状态"] = REVIEWING
                message = "冲突行保留文件旧值与在线结果，交经办人重审"
            else:
                message = f"仍待接续原导入批次 {sample.get('来源批次')}"
            items.append(_sample_summary(sample, message))
        if batch is not None:
            _refresh_batch(batch, samples)
        else:
            refresh_affected_batches(samples)
        summary = {
            "验收行数": accepted,
            "待接续行数": sum(1 for item in items if item["采用状态"] == PENDING),
            "冲突行数": sum(1 for item in items if item["采用状态"] == CONFLICT),
        }
        return {
            "ok": accepted > 0,
            "message": (
                f"训练样本验收完成：{accepted} 行进入验收"
                if accepted else "没有可进入验收的训练样本行"
            ),
            "batch": batch,
            "summary": summary,
            "items": items,
        }


def _find_batch_by_digest(digest_value: str) -> dict[str, Any] | None:
    return next(
        (
            row for row in store.rows(BATCH_MODULE)
            if row.get("文件摘要") == digest_value and row.get("status") != "已撤回"
        ),
        None,
    )


def import_offline(payload) -> dict[str, Any]:
    """导入离线标注文件；以文件字节摘要保证只写入一次。"""
    data = file_bytes(payload)
    try:
        digest_value = digest(data)
        rows = parse_offline_rows(data)
    except ImportRejected as exc:
        return {"ok": False, "reused": False, "message": str(exc), "items": []}

    existing = _find_batch_by_digest(digest_value)
    if existing is not None:
        with store.edit_many(BATCH_MODULE, SAMPLE_MODULE):
            batch = store.find(BATCH_MODULE, existing["id"])
            samples = _samples_of_batch(batch["批次编号"])
            for sample in samples:
                _apply_verdict(sample)
            _refresh_batch(batch, samples)
        return {
            "ok": True,
            "reused": True,
            "message": (
                f"相同字节文件已导入（批次 {batch['批次编号']}），未重复写入样本，权重不变"
            ),
            "batch": batch,
            "summary": _batch_summary(samples),
            "items": [_sample_summary(row) for row in samples],
        }

    source_review = str(getattr(payload, "source_review", "") or "").strip()
    if source_review:
        review = _resolve_review(source_review)
        if review is None or review.get("status") != "已确认":
            return {
                "ok": False,
                "reused": False,
                "message": "来源复核资料尚未完成审批，不能导入离线人工标签",
                "items": [],
            }

    samples: list[dict[str, Any]] = []
    reused_samples: list[dict[str, Any]] = []
    with store.edit_many(BATCH_MODULE, SAMPLE_MODULE):
        batch_rows = store.rows(BATCH_MODULE)
        batch_id = _next_id(batch_rows)
        batch_number = f"IMP-{batch_id:04d}"
        batch = {
            "id": batch_id,
            "批次编号": batch_number,
            "文件名": str(getattr(payload, "filename", "") or "离线标注文件"),
            "文件摘要": digest_value,
            "文件字节数": len(data),
            "来源复核": source_review,
            "导入人": str(getattr(payload, "operator", "") or ""),
            "行数": 0,
            "采用行数": 0,
            "待接续行数": 0,
            "冲突行数": 0,
            "已验收行数": 0,
            "负责人": str(getattr(payload, "operator", "") or ""),
            "附注": "",
            "status": "待接续",
            "pending": True,
            "abnormal": False,
        }
        batch_rows.append(batch)

        sample_rows = store.rows(SAMPLE_MODULE)
        next_id = _next_id(sample_rows)
        existing_numbers = {
            str(row.get("样本编号") or "") for row in sample_rows if row.get("样本编号")
        }
        existing_identities = {
            sample_identity(row) for row in sample_rows if row.get("来源批次")
        }
        for index, row in enumerate(rows, start=1):
            identity = sample_identity(row)
            if identity in existing_identities:
                # 合同 + 片段版本 + 准确纠错引用已存在样本身份：不新增样本，也不叠加权重。
                reused_samples.append({
                    "身份": _identity_key(identity),
                    "合同编号": row["合同编号"],
                    "条款编号": row["条款编号"],
                    "片段版本": row["片段版本"],
                    "纠错引用": row.get("纠错引用", ""),
                })
                continue
            sample_number = row.get("样本编号") or f"TR-{batch_number}-{index:03d}"
            if sample_number in existing_numbers:
                sample_number = f"TR-{batch_number}-{index:03d}"
            weight_raw = str(row.get("样本权重") or "").strip()
            try:
                weight = float(weight_raw) if weight_raw else 1.0
            except ValueError:
                return {
                    "ok": False,
                    "reused": False,
                    "message": f"第 {row['来源行号']} 行样本权重不是数值",
                    "items": [],
                }
            sample = {
                "id": next_id,
                "样本编号": sample_number,
                "条款原文": row["条款原文"],
                "标注结果": row["标注结果"],
                "合同编号": row["合同编号"],
                "条款编号": row["条款编号"],
                "片段版本": row["片段版本"],
                "来源批次": batch_number,
                "来源行号": row["来源行号"],
                "来源文件摘要": digest_value,
                "来源复核": source_review,
                "复核编号": str(row.get("复核编号") or ""),
                "纠错引用": str(row.get("纠错引用") or ""),
                "样本权重": weight,
                "标注人员": str(row.get("标注人员") or ""),
                "负责人": str(row.get("负责人") or ""),
                "附注": str(row.get("附注") or ""),
                "status": "待确认",
                "pending": True,
                "abnormal": False,
            }
            sample.update(evaluate_sample(sample))
            sample["abnormal"] = sample.get("采用状态") == CONFLICT
            sample_rows.append(sample)
            samples.append(sample)
            existing_numbers.add(sample_number)
            existing_identities.add(identity)
            next_id += 1

        _refresh_batch(batch, samples)

    summary = _batch_summary(samples)
    message = (
        f"离线文件已导入批次 {batch['批次编号']}："
        f"采用 {summary['采用行数']} 行，待接续 {summary['待接续行数']} 行，"
        f"冲突 {summary['冲突行数']} 行"
    )
    if reused_samples:
        message += f"；{len(reused_samples)} 行已存在样本身份，未重复写入"
    return {
        "ok": True,
        "reused": False,
        "message": message,
        "batch": batch,
        "summary": summary,
        "reused_rows": reused_samples,
        "items": [_sample_summary(row) for row in samples],
    }


def reconcile_batch(batch_id: int) -> tuple[dict[str, Any] | None, str]:
    """不重发文件，仅按当前纠错/复核状态重新核对批次内文件行。"""
    with store.edit_many(BATCH_MODULE, SAMPLE_MODULE):
        batch = store.find(BATCH_MODULE, batch_id)
        if batch is None:
            return None, f"导入批次 {batch_id} 不存在"
        samples = _samples_of_batch(batch["批次编号"])
        for sample in samples:
            _apply_verdict(sample)
        _refresh_batch(batch, samples)
        summary = _batch_summary(samples)
        return batch, (
            f"批次 {batch['批次编号']} 已重新核对：采用 {summary['采用行数']} 行，"
            f"待接续 {summary['待接续行数']} 行，冲突 {summary['冲突行数']} 行"
        )
