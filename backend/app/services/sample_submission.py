"""送检受理领域服务。

一次灌装可以分作两个实际贴签的小批，每个小批各自交接一件实样（如 500 克）到质检
受理队列。送检登记时即把瓶身印签、首检批次号和瓶上标签的「签发引用凭证」一并固化，
作为后续质量检测必须核对的实物依据：

- 同一首检批次号下的多件实样归并为同一次首检，全流程只允许签发一次报告；
- 样品只有「待检」状态可被报告采用，报告签发后联动置为「已采用」；
- 换签（更换瓶上印签的标签凭证）只允许发生在待检样品上，已采用样品和历史报告不动。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class SampleSubmissionService(BaseModuleService):
    MODULE = "sample_submission"
    ENTITY = "送检样品"
    OPERATION_TERM = "受理送检"
    LIST_FIELDS = [
        "样品编号", "小批代号", "首检批次号", "样品重量", "瓶身印签",
        "关联灌装批次", "关联标签方案", "签发引用号", "标签版本", "标签配料快照",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["小批代号", "首检批次号", "关联灌装批次", "关联标签方案"]
    STATUS_ORDER = ["草稿", "待检", "已采用", "已撤回"]
    # 换签需要指定新标签方案，走专用 relabel() 与 /relabel 接口，不放进通用动作表。
    ACTION_RULES = {"受理送检": "待检", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _label_snapshot(self, label_id: int) -> dict[str, Any] | None:
        label = store.find("label_design", label_id)
        if label is None or label.get("status") != "已确认":
            return None
        return {
            "关联标签方案": label_id,
            "签发引用号": label.get("签发引用号"),
            "标签版本": label.get("标签版本") or label.get("生效版本"),
            "标签配料快照": label.get("标签配料快照") or label.get("配料表"),
        }

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        # 灌装必须存在且未撤回
        fill_id = values.get("关联灌装批次")
        try:
            fid = int(fill_id)
        except (ValueError, TypeError):
            return False, f"关联灌装批次 ID 无效：{fill_id}"
        if not store.exists("filling_line", fid):
            return False, f"关联灌装批次 {fid} 不存在或已被撤回"

        # 标签必须存在、属于同一灌装、且已审核签发凭证（撤回/未确认标签不能送检）
        label_id = values.get("关联标签方案")
        try:
            lid = int(label_id)
        except (ValueError, TypeError):
            return False, f"关联标签方案 ID 无效：{label_id}"
        label = store.find("label_design", lid)
        if label is None:
            return False, f"标签方案 {lid} 不存在"
        if label.get("status") != "已确认":
            return False, f"标签方案 {lid} 状态为{label.get('status')}，撤回或未确认的标签不能送检"
        if int(label.get("关联灌装批次", -1)) != fid:
            return False, f"标签方案 {lid} 不属于灌装批次 {fid}，送检标签与灌装不一致"
        if not label.get("签发引用号"):
            return False, f"标签方案 {lid} 尚未签发引用凭证，请先完成标签审核"

        # 同一灌装同一小批只允许一件在办（非撤回）实样，避免重复受理
        sub_code = str(values.get("小批代号") or "").strip()
        for row in store.rows(self.MODULE):
            if (
                row.get("status") != "已撤回"
                and int(row.get("关联灌装批次", -1)) == fid
                and str(row.get("小批代号")) == sub_code
            ):
                return False, f"灌装 {fid} 小批 {sub_code} 已有在办送检样品，不能重复登记"
        return True, ""

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = dict(values)
        snapshot = self._label_snapshot(int(values["关联标签方案"]))
        if snapshot:
            values.update(snapshot)
        entry, missing = super().create_entry(values)
        if entry is not None and not entry.get("样品编号"):
            entry["样品编号"] = f"SAMP-2026-{entry['id']:03d}"
        return entry, missing

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action == "受理送检":
            if entry.get("status") in ("待检", "已采用"):
                return False, "样品已在质检受理队列，不能重复受理"
            if not entry.get("签发引用号"):
                return False, "送检样品缺少标签签发引用凭证，不能受理"
        if action == "换签标签":
            if entry.get("status") != "待检":
                return False, "只有待检样品允许换签；已采用样品的检测与入库凭据不可改动"
        return True, ""

    def relabel(self, entry_id: int, new_label_id: int) -> tuple[dict[str, Any] | None, str]:
        """待检样品更换瓶上印签所贴标签：重新核对并固化新凭证，历史报告不受影响。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        ok, msg = self.validate_action(entry, "换签标签")
        if not ok:
            return None, msg

        label = store.find("label_design", int(new_label_id))
        if label is None:
            return None, f"标签方案 {new_label_id} 不存在"
        if label.get("status") != "已确认":
            return None, f"标签方案 {new_label_id} 为{label.get('status')}，撤回或未确认的标签不能换签"
        if int(label.get("关联灌装批次", -1)) != int(entry["关联灌装批次"]):
            return None, f"新标签 {new_label_id} 不属于灌装 {entry['关联灌装批次']}，不能换签"

        old_ref = entry.get("签发引用号")
        entry["关联标签方案"] = label["id"]
        entry["签发引用号"] = label.get("签发引用号")
        entry["标签版本"] = label.get("标签版本") or label.get("生效版本")
        entry["标签配料快照"] = label.get("标签配料快照") or label.get("配料表")
        entry["备注说明"] = (
            f"{entry.get('备注说明') or ''}｜换签：{old_ref} → {entry['签发引用号']}"
        ).strip("｜")
        return entry, f"送检样品已换签为标签方案 {label['id']}（凭证 {entry['签发引用号']}）"
