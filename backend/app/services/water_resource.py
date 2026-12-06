"""水资源公报领域服务：开始编制时以刊印交付回执逐件核销进卷资料。"""
from __future__ import annotations

from typing import Any

from app.services import issuance_flow
from app.services.base import BaseModuleService
from app.store import store


class WaterResourceService(BaseModuleService):
    MODULE = "water_resource"
    ENTITY = "公报档案"
    OPERATION_TERM = "开始编制"
    ACTION_HOLD = None
    LIST_FIELDS = ["公报年份", "公报范围", "水资源量", "用水量", "水质状况", "编制人", "编制日期", "备注说明"]
    REQUIRED_FIELDS = ["公报年份", "公报范围", "水资源量"]
    STATUS_ORDER = ["编制中", "已编制", "已审核", "已发布", "已存档"]
    ACTION_RULES = {"开始编制": "已编制", "完成编制": "已审核", "审核发布": "已发布", "存档备案": "已存档"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action == "开始编制":
            # 核销要同时落刊印件状态，公报与整编签发放在同一事务里。
            with store.edit_many([self.MODULE, "archive_issuance"]):
                return self._run_action(entry_id, action, remark)
        return super().run_action(entry_id, action, remark)

    def _run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        entry, message = super()._run_action(entry_id, action, remark)
        if entry is not None and action == "开始编制":
            adopted, todos, requests = issuance_flow.sweep_bulletin(
                entry, store.rows("archive_issuance"))
            message += (
                f"；核销进卷资料：新采用{len(adopted)}件、"
                f"补件待办{len(todos)}件、待回执{len(requests)}件"
            )
        return entry, message
