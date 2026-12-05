"""离线标注导入路由：文件导入、批次重新核对、验收发起和纠错依据查看。

统一资源路由里的 `/api/{module}` 是动态路径，因此本路由必须先注册，
否则 `/api/train_data/import` 会被当成读取 id=import 的样本记录。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import ActionResult, OfflineImportPayload
from app.services import offline_import, service_for
from app.store import store

router = APIRouter(prefix="/api", tags=["离线标注导入"])


@router.post("/train_data/import", response_model=ActionResult)
def import_train_data(payload: OfflineImportPayload) -> ActionResult:
    result = offline_import.import_offline(payload)
    return ActionResult(
        ok=result["ok"],
        message=result["message"],
        entry={
            "batch": result.get("batch"),
            "summary": result.get("summary"),
            "reused": result.get("reused", False),
            "items": result.get("items", []),
        } if result["ok"] else None,
    )


@router.post("/train_data/accept", response_model=ActionResult)
def accept_train_data(batch_id: int | None = None, batch_number: str | None = None) -> ActionResult:
    result = offline_import.accept_batch(batch_id=batch_id, batch_number=batch_number)
    return ActionResult(
        ok=result["ok"],
        message=result["message"],
        entry={"summary": result["summary"], "items": result["items"], "batch": result.get("batch")},
    )


@router.get("/train_data/source")
def list_source_rows(
    batch_number: str | None = None,
    file_digest: str | None = None,
    feedback_ref: str | None = None,
) -> dict[str, Any]:
    """按来源批次、文件摘要或纠错引用查找离线导入的样本行。"""
    rows = [
        row for row in store.rows(offline_import.SAMPLE_MODULE) if row.get("来源批次")
    ]
    if batch_number:
        rows = [row for row in rows if row.get("来源批次") == batch_number]
    if file_digest:
        rows = [row for row in rows if row.get("来源文件摘要") == file_digest]
    if feedback_ref:
        rows = [row for row in rows if str(row.get("纠错引用") or "") == feedback_ref]
    return {
        "items": [offline_import._sample_summary(row) for row in rows],
        "total": len(rows),
    }


@router.get("/feedback/{entry_id}/evidence")
def feedback_evidence(entry_id: int) -> dict[str, Any]:
    """纠错端打开两份依据：离线文件行与在线确认结果。"""
    service = service_for("feedback")
    if service is None:
        raise HTTPException(status_code=404, detail="纠错反馈模块未登记")
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"纠错 {entry_id} 不存在或已归档")
    return offline_import.feedback_evidence(entry)
