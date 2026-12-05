"""离线标注导入、依据核对、验收和冲突保留的跨模块测试。"""
from __future__ import annotations

import base64

import pytest

from app.schemas import OfflineImportPayload
from app.services import offline_import, service_for
from app.store import store

HEADER = "合同编号,条款编号,片段版本,条款原文,标注结果,纠错引用,样本编号,样本权重\n"
ROW_A = "C-A,CL-A,v1,甲方可单方变更价格,中,FD-A,TR-A,2.5\n"
ROW_B = "C-B,CL-B,v1,乙方义务应延期履行,中,FD-B,TR-B,1\n"


def _payload(rows: str = ROW_A + ROW_B, filename: str = "labels.csv") -> OfflineImportPayload:
    data = (HEADER + rows).encode("utf-8")
    return OfflineImportPayload(
        filename=filename, content_base64=base64.b64encode(data).decode()
    )


def _actions(module: str, action: str):
    return service_for(module).run_action


def _seed_feedback(rows):
    with store.edit("feedback"):
        store.rows("feedback").clear()
        store.rows("feedback").extend(rows)


def _confirmed(ref: str, label: str, number: str, contract: str, clause: str, version: str, text: str):
    return {
        "id": int(number), "纠错编号": ref, "原预测项": "低", "正确结果": label,
        "合同编号": contract, "条款编号": clause, "片段版本": version,
        "条款原文": text, "纠正原因": "", "负责人": "", "附注": "",
        "status": "已确认", "pending": False, "abnormal": False,
    }


@pytest.fixture()
def base_feedback(fresh_store):
    with fresh_store.edit("feedback"):
        fresh_store.rows("feedback").clear()
        fresh_store.rows("feedback").extend([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
            _confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
        ])
    yield fresh_store


def _sample(number: str):
    return next(
        (row for row in store.rows("train_data") if row.get("样本编号") == number), None
    )


class TestOfflineImport:
    def test_import_adopts_verified_rows(self, base_feedback):
        result = offline_import.import_offline(_payload())
        assert result["ok"]
        assert result["summary"]["采用行数"] == 2
        assert _sample("TR-A")["采用状态"] == offline_import.ADOPTED
        assert _sample("TR-B")["采用状态"] == offline_import.ADOPTED
        assert all(item["验收状态"] != "已验收" for item in result["items"])

    def test_same_number_clause_in_two_contracts(self, fresh_store):
        # 同号条款：合同 + 纠错引用区分身份，已核验的乙行独立采用。
        _seed_feedback([
            _confirmed("FD-A", "中", "7", "C-A", "CL-1", "v1", "条款原文甲"),
            _confirmed("FD-B", "中", "8", "C-B", "CL-1", "v1", "条款原文乙"),
        ])
        rows = (
            "C-A,CL-1,v1,条款原文甲,中,FD-A,TR-A,1\n"
            "C-B,CL-1,v1,条款原文乙,中,FD-B,TR-B,1\n"
        )
        result = offline_import.import_offline(_payload(rows))
        assert result["summary"]["采用行数"] == 2
        first = _sample("TR-A")
        second = _sample("TR-B")
        assert first["合同编号"] == "C-A" and second["合同编号"] == "C-B"
        assert first["采用状态"] == second["采用状态"] == offline_import.ADOPTED

    def test_pending_reference_stays_pending(self, fresh_store):
        _seed_feedback([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
            dict(_confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
                 status="待确认", pending=True, abnormal=True),
        ])
        result = offline_import.import_offline(_payload())
        assert result["summary"]["采用行数"] == 1
        assert result["summary"]["待接续行数"] == 1
        assert _sample("TR-A")["采用状态"] == offline_import.ADOPTED
        assert _sample("TR-B")["采用状态"] == offline_import.PENDING
        # 待确认依据的甲行可凭来源查回，但不能验收。
        found = offline_import.import_offline(_payload())["items"]
        assert any(item["样本编号"] == "TR-B" for item in found)

    def test_unknown_reference_stays_pending(self, fresh_store):
        _seed_feedback([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
        ])
        result = offline_import.import_offline(_payload())
        assert _sample("TR-B")["采用状态"] == offline_import.PENDING
        assert result["summary"]["采用行数"] == 1

    def test_unknown_review_blocks_import(self, fresh_store):
        with store.edit("review"):
            store.rows("review").clear()
        payload = _payload()
        payload.source_review = "REVI-0003"
        result = offline_import.import_offline(payload)
        assert not result["ok"]
        assert "审批" in result["message"]

    def test_same_bytes_written_once(self, base_feedback):
        first = offline_import.import_offline(_payload())
        second = offline_import.import_offline(_payload())
        assert second["reused"]
        identities = [
            row for row in store.rows("train_data") if row.get("来源批次")
        ]
        assert len(identities) == 2
        assert _sample("TR-A")["样本权重"] == 2.5
        assert _sample("TR-B")["样本权重"] == 1.0

    def test_bad_file_rejected(self, fresh_store):
        payload = OfflineImportPayload(filename="bad.csv", content_base64="!!!")
        with pytest.raises(offline_import.ImportRejected):
            offline_import.file_bytes(payload)

    def test_identity_does_not_reimport_other_file(self, base_feedback):
        # 不同字节但同一行身份：不新增样本、不叠加权重。乙权重保持 1。
        row = "C-B,CL-B,v1,乙方义务应延期履行,中,FD-B,TR-B,1\n"
        different = base64.b64encode((HEADER + row).encode("utf-8")).decode()
        result = offline_import.import_offline(
            OfflineImportPayload(filename="other.csv", content_base64=different)
        )
        assert result["ok"]
        assert len([row for row in store.rows("train_data") if row.get("样本编号") == "TR-B"]) == 1
        assert _sample("TR-B")["样本权重"] == 1.0


class TestAcceptanceAndConflict:
    def _pending_then_confirm(self):
        # 甲的同号文件行引用尚未确认的纠错，乙引用已核验的纠错。
        _seed_feedback([
            dict(
                _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
                status="待确认", pending=True, abnormal=True,
            ),
            _confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
        ])
        result = offline_import.import_offline(_payload())
        return result, None

    def test_acceptance_after_confirmation_without_resending(self, fresh_store):
        self._pending_then_confirm()
        # 甲仍待接续时，验收只接收乙；甲明确提示接续原导入。
        early = offline_import.accept_batch()
        assert early["summary"]["验收行数"] == 1
        pending_item = next(i for i in early["items"] if i["样本编号"] == "TR-A")
        assert "待接续原导入" in pending_item["message"]
        assert _sample("TR-A")["验收状态"] != "已验收"
        assert _sample("TR-B")["验收状态"] == "已验收"

        # 不再提交文件，确认与甲原文件完全吻合后重跑验收，甲进入验收。
        feedback = next(row for row in store.rows("feedback") if row["纠错编号"] == "FD-A")
        service_for("feedback").run_action(feedback["id"], "纠错确认")
        late = offline_import.accept_batch()
        assert late["summary"]["验收行数"] == 2
        assert _sample("TR-A")["验收状态"] == "已验收"

    def test_acceptance_blocked_by_pending_reference(self, fresh_store):
        _seed_feedback([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
        ])
        offline_import.import_offline(_payload())
        entry, message = service_for("train_data").run_action(_sample("TR-B")["id"], "样本确认")
        assert entry is None
        assert "待接续" in message
        assert _sample("TR-B")["验收状态"] != "已验收"

    def test_conflict_keeps_file_and_online_values(self, fresh_store):
        _seed_feedback([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
            dict(_confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
                 status="待确认", pending=True, abnormal=True),
        ])
        offline_import.import_offline(_payload())
        feedback = next(row for row in store.rows("feedback") if row["纠错编号"] == "FD-B")
        # 在线确认改为高风险。
        with store.edit("feedback"):
            feedback = next(row for row in store.rows("feedback") if row["纠错编号"] == "FD-B")
            feedback["正确结果"] = "高"
        service_for("feedback").run_action(feedback["id"], "纠错确认")
        sample = _sample("TR-B")
        assert sample["采用状态"] == offline_import.CONFLICT
        assert sample["标注结果"] == "中"           # 保留文件旧值
        assert sample["旧标注结果"] == "中"
        assert sample["在线标注结果"] == "高"        # 同时保留在线结果
        assert sample["验收状态"] != "已验收"
        accepted_b = offline_import.accept_batch()["summary"]["验收行数"]
        assert accepted_b == 1                       # 只有甲通过

    def test_conflict_when_online_points_to_other_version(self, fresh_store):
        _seed_feedback([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
            dict(_confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
                 status="待确认", pending=True, abnormal=True),
        ])
        offline_import.import_offline(_payload())
        with store.edit("feedback"):
            feedback = next(row for row in store.rows("feedback") if row["纠错编号"] == "FD-B")
            feedback["片段版本"] = "v2"
            feedback["条款原文"] = "乙方已按新版本另行约定"
        service_for("feedback").run_action(feedback["id"], "纠错确认")
        sample = _sample("TR-B")
        assert sample["采用状态"] == offline_import.CONFLICT
        assert "片段版本不一致" in "；".join(sample["冲突原因"])
        assert "不同原文" in "；".join(sample["冲突原因"])
        assert sample["验收状态"] != "已验收"

    def test_evidence_opens_both_sides_for_review(self, fresh_store):
        _seed_feedback([
            dict(_confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
                 status="待确认", pending=True, abnormal=True),
        ])
        offline_import.import_offline(_payload(ROW_B))
        feedback = next(row for row in store.rows("feedback") if row["纠错编号"] == "FD-B")
        evidence = offline_import.feedback_evidence(feedback)
        assert evidence["summary"]["引用行数"] == 1
        row = evidence["file_rows"][0]
        assert row["file_row"]["标注结果"] == "中"
        assert row["online_confirmation"]["正确结果"] == "中"
        assert row["online_confirmation"]["status"] == "待确认"
        assert not row["can_adopt"]

    def test_resend_after_acceptance_single_identity_and_weight(self, fresh_store):
        _seed_feedback([
            _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格"),
            dict(_confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
                 status="待确认", pending=True, abnormal=True),
        ])
        payload = _payload()
        offline_import.import_offline(payload)
        offline_import.accept_batch()
        offline_import.import_offline(payload)  # 相同字节重送
        offline_import.import_offline(payload)  # 甲尚未采用的旧状态再次重送
        rows_a = [row for row in store.rows("train_data") if row.get("样本编号") == "TR-A"]
        rows_b = [row for row in store.rows("train_data") if row.get("样本编号") == "TR-B"]
        assert len(rows_a) == 1 and len(rows_b) == 1
        assert rows_a[0]["采用状态"] == offline_import.ADOPTED
        assert rows_b[0]["样本权重"] == 1.0

    def test_batch_reconcile_without_resending(self, fresh_store):
        _seed_feedback([
            dict(_confirmed("FD-B", "中", "2", "C-B", "CL-B", "v1", "乙方义务应延期履行"),
                 status="待确认", pending=True, abnormal=True),
        ])
        offline_import.import_offline(_payload(ROW_B))
        batch = store.rows("import_batch")[0]
        with store.edit("feedback"):
            feedback = next(row for row in store.rows("feedback") if row["纠错编号"] == "FD-B")
            feedback["status"] = "已确认"
            feedback["pending"] = False
        batch, message = offline_import.reconcile_batch(batch["id"])
        assert "采用 1 行" in message
        assert _sample("TR-B")["采用状态"] == offline_import.ADOPTED
        assert batch["status"] == "已采用"


class TestReviewSource:
    def test_import_requires_approved_review_then_rows_follow_feedback(self, fresh_store):
        with store.edit("review"):
            store.rows("review").clear()
            store.rows("review").append({
                "id": 9, "复核编号": "REV-9", "原评估结果": "高", "复核意见": "离线标注待批",
                "最终结论": "中", "负责人": "", "附注": "",
                "status": "待确认", "pending": True, "abnormal": False,
            })
        payload = OfflineImportPayload(
            filename="r.csv",
            content_base64=base64.b64encode(
                (HEADER + "C-A,CL-A,v1,甲方可单方变更价格,中,FD-A,TR-A,1\n").encode()
            ).decode(),
            source_review="REV-9",
        )
        assert not offline_import.import_offline(payload)["ok"]
        service_for("review").run_action(9, "复核确认")
        # 复核确认后同一文件可导入；该行仍缺已确认纠错引用，保持待接续。
        result = offline_import.import_offline(payload)
        assert result["ok"]
        sample = _sample("TR-A")
        assert sample["采用状态"] == offline_import.PENDING
        assert sample["验收状态"] != "已验收"

    def test_pending_review_blocks_adoption_even_with_feedback(self, fresh_store):
        with store.edit("feedback"):
            store.rows("feedback").clear()
            store.rows("feedback").append(
                _confirmed("FD-A", "中", "1", "C-A", "CL-A", "v1", "甲方可单方变更价格")
            )
        with store.edit("review"):
            store.rows("review").clear()
            store.rows("review").append({
                "id": 3, "复核编号": "REV-X", "原评估结果": "高", "复核意见": "待批",
                "最终结论": "中", "负责人": "", "附注": "",
                "status": "待确认", "pending": True, "abnormal": False,
            })
        payload = OfflineImportPayload(
            filename="r.csv",
            content_base64=base64.b64encode(
                (
                    "合同编号,条款编号,片段版本,条款原文,标注结果,纠错引用,复核编号,样本编号\n"
                    "C-A,CL-A,v1,甲方可单方变更价格,中,FD-A,REV-X,TR-A\n"
                ).encode()
            ).decode(),
        )
        offline_import.import_offline(payload)
        sample = _sample("TR-A")
        # 批次来源复查通过，但样本行引用了未确认的复核资料：待接续。
        assert sample["复核编号"] == "REV-X"
        assert sample["采用状态"] == offline_import.PENDING
        service_for("review").run_action(3, "复核确认")
        assert _sample("TR-A")["采用状态"] == offline_import.ADOPTED
