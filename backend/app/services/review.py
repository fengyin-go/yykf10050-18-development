"""人工复核领域服务：复核确认后回扫引用该复核资料的离线导入行。"""
from __future__ import annotations

from app.services import offline_import
from app.services.base import BaseModuleService
from app.store import store


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "人工复核"
    OPERATION_TERM = "复核确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["复核编号", "原评估结果", "复核意见", "最终结论", "负责人", "附注"]
    REQUIRED_FIELDS = ["复核编号", "原评估结果", "复核意见"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"复核确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id, action):
        if action != self.OPERATION_TERM:
            return super()._run_action(entry_id, action)
        with store.edit_many(self.MODULE, offline_import.SAMPLE_MODULE, offline_import.BATCH_MODULE):
            entry, message = BaseModuleService._run_action(self, entry_id, action)
            if entry is None:
                return None, message
            touched = [
                sample for sample in store.rows(offline_import.SAMPLE_MODULE)
                if str(sample.get("复核编号") or "") == str(entry.get("复核编号") or "")
                and sample.get("验收状态") != offline_import.ACCEPTED
            ]
            changed = sum(1 for sample in touched if offline_import.reconcile_sample(sample))
            offline_import.refresh_affected_batches(touched)
            if changed:
                message += f"；已按来源凭据重新核对 {changed} 行离线样本"
            return entry, message
