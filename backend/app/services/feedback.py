"""纠错反馈领域服务：确认后回扫离线样本来源凭据，并对外提供重审依据。"""
from __future__ import annotations

from app.services import offline_import
from app.services.base import BaseModuleService
from app.store import store


class FeedbackService(BaseModuleService):
    MODULE = "feedback"
    ENTITY = "纠错"
    OPERATION_TERM = "纠错确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "纠错编号", "原预测项", "正确结果", "合同编号", "条款编号", "片段版本",
        "纠正原因", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["纠错编号", "原预测项", "正确结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"纠错确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size
        )
        return [self._with_references(row) for row in items], total

    def _with_references(self, row):
        enriched = dict(row)
        refs = {str(row.get("纠错编号") or ""), str(row.get("id"))}
        enriched["引用行数"] = sum(
            1 for sample in store.rows(offline_import.SAMPLE_MODULE)
            if str(sample.get("纠错引用") or "") in refs
        )
        return enriched

    def _run_action(self, entry_id, action):
        if action not in self.ACTION_RULES:
            return super()._run_action(entry_id, action)
        with store.edit_many(self.MODULE, offline_import.SAMPLE_MODULE, offline_import.BATCH_MODULE):
            entry, message = self._apply_feedback_action(entry_id, action)
            if entry is None:
                return None, message
            if action == self.OPERATION_TERM:
                changed, touched = offline_import.reconcile_feedback_inplace(entry)
                rejected = offline_import.mark_feedback_review_inplace(entry)
            else:
                # 撤回/退回时，仍待接续的行继续挂起，但不再需要重审提示。
                changed, rejected, touched = 0, 0, []
            offline_import.refresh_affected_batches(touched)
            message = self._confirmation_message(entry, action, changed, rejected)
            return entry, message

    def _apply_feedback_action(self, entry_id, action):
        # 复用基类骨架，但保持在当前多模块事务里。
        return BaseModuleService._run_action(self, entry_id, action)

    @staticmethod
    def _confirmation_message(entry, action, changed: int, rejected: int) -> str:
        if action != "纠错确认":
            return f"纠错已{action}"
        message = "纠错已纠错确认"
        if changed:
            message += f"；已按来源凭据重新核对 {changed} 行离线样本"
        else:
            message += "；来源凭据中没有需要改判的文件行"
        if rejected:
            message += f"；{rejected} 行存在冲突，已打开供经办人重审"
        return message
