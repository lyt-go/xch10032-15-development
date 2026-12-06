"""资料整编分件刊印签发：按卷单分件签发档案并同步本卷待补页。

整编员在本工作台对卷单下的站表逐件办理签发交付、退修、补件重报和
补页登记；签发即生成刊印交付回执，等待中的公报核销请求随之兑现。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services import issuance_flow
from app.services.base import BaseModuleService
from app.store import store


class ArchiveIssuanceService(BaseModuleService):
    MODULE = "archive_issuance"
    ENTITY = "刊印件"
    OPERATION_TERM = "签发交付"
    ACTION_HOLD = None
    LIST_FIELDS = ["卷单号", "测站名称", "表件名称", "件别", "提交批次", "所在流域",
                   "签发人", "签发日期", "退修原因", "交付回执", "备注说明"]
    REQUIRED_FIELDS = ["卷单号", "测站名称", "表件名称"]
    STATUS_ORDER = ["待签发", "已签发", "已刊印", "退修", "已采用"]
    ACTION_RULES = {"刊印完成": "已刊印"}
    NEGATIVE_ACTIONS = ["退修"]
    CUSTOM_ACTIONS = ("签发交付", "退修", "补件重报", "登记补页")

    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        # 签发/退修要同步公报核销进度，刊印件与公报放在同一事务里。
        with store.edit_many([self.MODULE, "water_resource"]):
            return self._run_action(entry_id, action, remark)

    def _run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        piece = store.find(self.MODULE, entry_id)
        if piece is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "签发交付":
            return self._deliver(piece)
        if action == "退修":
            return self._return_for_revision(piece, remark)
        if action == "补件重报":
            return self._resubmit(piece)
        if action == "登记补页":
            return self._register_supplement(piece, remark)
        if action == "刊印完成" and piece.get("status") != "已签发":
            return None, f"仅已签发件可刊印完成，当前状态为{piece.get('status')}"
        return super()._run_action(entry_id, action, remark)

    def _deliver(self, piece: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        status = piece.get("status")
        if status == "退修":
            return None, "退修件需先补件重报，再办理签发交付"
        if status != "待签发":
            return None, f"仅待签发件可办理签发交付，当前状态为{status}"
        piece["status"] = "已签发"
        piece["pending"] = True
        piece["abnormal"] = False
        piece["签发日期"] = date.today().isoformat()
        if not str(piece.get("签发人") or "").strip():
            piece["签发人"] = "整编员"
        piece["交付回执"] = f"RK-{piece.get('卷单号', '')}-{int(piece.get('id')):04d}"
        adopted_by = issuance_flow.fulfill_requests(piece, store.rows("water_resource"))
        receipt = piece["交付回执"]
        if adopted_by:
            names = "、".join(
                f"{b.get('公报年份')}年{b.get('公报范围')}公报" for b in adopted_by
            )
            return piece, f"刊印件已签发交付，回执{receipt}已被{names}核销采用"
        return piece, f"刊印件已签发交付，交付回执{receipt}"

    def _return_for_revision(self, piece: dict[str, Any], remark: str | None) -> tuple[dict[str, Any] | None, str]:
        reason = str(remark or "").strip()
        if not reason:
            return None, "退修需填写退修原因"
        if piece.get("status") == "已采用":
            return None, "已采用件不可退修"
        piece["status"] = "退修"
        piece["pending"] = True
        piece["abnormal"] = True
        piece["退修原因"] = reason
        piece["交付回执"] = ""  # 退修后原回执作废
        issuance_flow.mark_returned(piece, store.rows("water_resource"), reason)
        return piece, f"刊印件已退修：{reason}（原审查记录可按卷单号{piece.get('卷单号')}查询）"

    def _resubmit(self, piece: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if piece.get("status") != "退修":
            return None, f"仅退修件可补件重报，当前状态为{piece.get('status')}"
        piece["status"] = "待签发"
        piece["pending"] = True
        piece["abnormal"] = False
        piece["交付回执"] = ""
        piece["签发日期"] = ""
        return piece, "退修件已补件重报，待重新签发；退修原因保留备查"

    def _register_supplement(self, piece: dict[str, Any], remark: str | None) -> tuple[dict[str, Any] | None, str]:
        rows = store.rows(self.MODULE)
        siblings = [
            row for row in rows
            if row.get("卷单号") == piece.get("卷单号")
            and row.get("测站名称") == piece.get("测站名称")
            and row.get("提交批次") == piece.get("提交批次")
        ]
        page_no = sum(1 for row in siblings if row.get("件别") == "补页") + 1
        new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        supplement = {
            "id": new_id,
            "卷单号": piece.get("卷单号"),
            "测站名称": piece.get("测站名称"),
            "表件名称": f"{piece.get('表件名称')}·补页{page_no}",
            "件别": "补页",
            "提交批次": piece.get("提交批次"),
            "所在流域": piece.get("所在流域"),
            "签发人": "",
            "签发日期": "",
            "退修原因": "",
            "交付回执": "",
            "备注说明": str(remark or "").strip()
            or f"外业窗口补报第{page_no}页，影响{piece.get('测站名称')}，待签发",
            "status": "待签发",
            "pending": True,
            "abnormal": False,
        }
        rows.append(supplement)
        waiting = issuance_flow.pending_pages(rows, str(piece.get("卷单号") or ""))
        return supplement, f"已登记补页并同步本卷待补页（{piece.get('卷单号')}现有待补页{len(waiting)}件）"

    def domain_snapshot(self) -> dict[str, Any]:
        snap = super().domain_snapshot()
        snap["待补页"] = len(issuance_flow.pending_pages(store.rows(self.MODULE)))
        return snap
