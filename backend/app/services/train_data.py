"""训练样本领域服务：内置离线导入样本行，验收只接收已具备有效依据的采用行。"""
from __future__ import annotations

from app.services import offline_import
from app.services.base import BaseModuleService
from app.store import store


class TrainDataService(BaseModuleService):
    MODULE = "train_data"
    ENTITY = "训练样本"
    OPERATION_TERM = "样本确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "样本编号", "条款原文", "标注结果", "合同编号", "条款编号", "片段版本",
        "采用状态", "验收状态", "标注人员", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["样本编号", "条款原文", "标注结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"样本确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(self, entry_id, action):
        entry = self.get_entry(entry_id)
        if (
            action == self.OPERATION_TERM
            and entry is not None
            and entry.get("来源批次")
        ):
            return self._accept_imported(entry_id)
        return super().run_action(entry_id, action)

    def _accept_imported(self, entry_id):
        with store.edit_many(self.MODULE, offline_import.BATCH_MODULE):
            entry, message = offline_import.accept_sample_inplace(entry_id)
            if entry is not None:
                offline_import.refresh_affected_batches([entry])
            return entry, message

    def domain_snapshot(self):
        snapshot = super().domain_snapshot()
        rows = [row for row in self.list_entries(size=1_000_000)[0]]
        snapshot["imported"] = sum(1 for row in rows if row.get("来源批次"))
        snapshot["adopted"] = sum(1 for row in rows if row.get("采用状态") == "已采用")
        snapshot["accepted"] = sum(1 for row in rows if row.get("验收状态") == "已验收")
        snapshot["conflicts"] = sum(1 for row in rows if row.get("采用状态") == "冲突待重审")
        return snapshot
