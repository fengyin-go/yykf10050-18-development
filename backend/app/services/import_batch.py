"""离线导入批次领域服务：批次记录、逐行重新核对与验收发起。"""
from __future__ import annotations

from app.services import offline_import
from app.services.base import BaseModuleService


class ImportBatchService(BaseModuleService):
    MODULE = "import_batch"
    ENTITY = "导入批次"
    OPERATION_TERM = "批次核对"
    ACTION_HOLD = None
    LIST_FIELDS = ["批次编号", "文件名", "来源复核", "采用行数", "待接续行数", "冲突行数", "负责人", "附注"]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["已导入", "待接续", "待重审", "已采用", "已撤回"]
    ACTION_RULES = {"重新核对": "已采用", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values):
        # 批次只能由离线导入接口生成，不允许手工登记空批次。
        return None, ["批次编号"]

    def _run_action(self, entry_id, action):
        if action == "重新核对":
            batch, message = offline_import.reconcile_batch(entry_id)
            if batch is None:
                return None, message
            return batch, message
        if action == "发起验收":
            result = offline_import.accept_batch(batch_id=entry_id)
            return result.get("batch"), result["message"]
        return super()._run_action(entry_id, action)

