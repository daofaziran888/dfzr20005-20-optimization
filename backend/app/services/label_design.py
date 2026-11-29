"""标签审核领域服务。

标签不再只按灌装编号笼统关联：每个标签方案必须落到该灌装下一个实际贴签的小批
（小批代号），审核通过时当场签发一张「签发引用凭证」，固化标签版本与配料表内容。
后续送检、质检、仓储都引用这张凭证，换签或撤回标签不会改动历史报告里的取证快照。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class LabelDesignService(BaseModuleService):
    MODULE = "label_design"
    ENTITY = "标签方案"
    OPERATION_TERM = "审核标签"
    LIST_FIELDS = [
        "产品名称", "配料表", "营养成分", "追溯条码", "小批代号", "关联灌装批次",
        "签发引用号", "标签版本", "标签配料快照",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["产品名称", "配料表", "营养成分", "关联灌装批次", "小批代号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"审核标签": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    @staticmethod
    def mint_credential(entry: dict[str, Any]) -> str:
        """生成稳定的签发引用号：LCR-标签ID-版本号（去点），审核一次即固定。"""
        version = str(entry.get("生效版本") or "V0").replace(".", "").replace(" ", "")
        return f"LCR-{entry['id']}-{version}"

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        fill_id = values.get("关联灌装批次")
        if fill_id is not None:
            try:
                fid = int(fill_id)
            except (ValueError, TypeError):
                return False, f"关联灌装批次 ID 无效：{fill_id}"
            if not store.exists("filling_line", fid):
                return False, f"关联灌装批次 {fid} 不存在或已被撤回"
        return True, ""

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action == "审核标签":
            if entry.get("status") == "已确认":
                return False, "标签方案已审核并已签发引用凭证，不能重复审核；换签请新建标签方案"
            fill_id = entry.get("关联灌装批次")
            if fill_id is not None:
                try:
                    fid = int(fill_id)
                except (ValueError, TypeError):
                    return False, f"关联灌装批次 ID 无效：{fill_id}"
                if not store.exists_confirmed("filling_line", fid):
                    return False, f"关联灌装批次 {fid} 未确认，请先确认灌装批次后再审核标签"
            if not str(entry.get("小批代号") or "").strip():
                return False, "标签必须标明实际贴签的小批代号后才能审核签发"
        return True, ""

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action)
        if action == "审核标签" and entry is not None and entry.get("status") == "已确认":
            # 审核通过即签发引用凭证，并把版本、配料表内容固化为取证快照
            entry["签发引用号"] = self.mint_credential(entry)
            entry["标签版本"] = entry.get("生效版本")
            entry["标签配料快照"] = entry.get("配料表")
        return entry, message
