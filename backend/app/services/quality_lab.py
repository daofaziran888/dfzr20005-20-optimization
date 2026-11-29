"""质量检测领域服务。

报告不再只按灌装编号挑选「任意一张已确认标签」，而是必须引用一次实际办理的送检样品：
样品批次（小批）、瓶身印签的标签版本与签发引用凭证在送检时已固化，签发报告前再次
校验凭证仍然有效，并把凭证快照复制进报告，保证历史报告回查始终对应原送检实物。

约束：
- 撤回或未确认的标签不能签发新报告（凭证校验）；
- 同一次首检（同一首检批次号）只允许签发一次报告；
- 报告只放行被实测采用的那一件样品所属小批，另一小批不会连带获准。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class QualityLabService(BaseModuleService):
    MODULE = "quality_lab"
    ENTITY = "检测报告"
    OPERATION_TERM = "签发报告"
    LIST_FIELDS = [
        "检测项目", "标准限值", "实测数值", "判定结论",
        "关联灌装批次", "送检小批", "关联送检样品", "首检批次号",
        "关联标签方案", "签发引用号", "标签版本", "标签配料快照", "瓶身印签",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["检测项目", "标准限值", "实测数值", "关联灌装批次", "关联送检样品"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签发报告": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _find_sample(self, sample_id: int) -> dict[str, Any] | None:
        return store.find("sample_submission", sample_id)

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        fill_id = values.get("关联灌装批次")
        try:
            fid = int(fill_id)
        except (ValueError, TypeError):
            return False, f"关联灌装批次 ID 无效：{fill_id}"
        if not store.exists("filling_line", fid):
            return False, f"关联灌装批次 {fid} 不存在或已被撤回"

        # 必须引用一次真实送检，而不是只凭灌装编号找标签
        sample_id = values.get("关联送检样品")
        try:
            sid = int(sample_id)
        except (ValueError, TypeError):
            return False, f"关联送检样品 ID 无效：{sample_id}"
        sample = self._find_sample(sid)
        if sample is None:
            return False, f"送检样品 {sid} 不存在，请先完成送检受理"
        if sample.get("status") == "已撤回":
            return False, f"送检样品 {sid} 已撤回，不能对其登记检测"
        if int(sample.get("关联灌装批次", -1)) != fid:
            return False, f"送检样品 {sid} 不属于灌装批次 {fid}，报告引用的实物与灌装不一致"
        if not sample.get("签发引用号"):
            return False, f"送检样品 {sid} 缺少标签签发引用凭证，不能登记检测"
        return True, ""

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = dict(values)
        sample_id = values.get("关联送检样品")
        sample = self._find_sample(int(sample_id)) if sample_id not in (None, "") else None
        if sample is not None:
            # 登记时把送检实物与标签凭证快照带入报告，保证字段对应同一次实际办理
            values.setdefault("关联灌装批次", sample.get("关联灌装批次"))
            values["送检小批"] = sample.get("小批代号")
            values["首检批次号"] = sample.get("首检批次号")
            values["瓶身印签"] = sample.get("瓶身印签")
            values["关联标签方案"] = sample.get("关联标签方案")
            values["签发引用号"] = sample.get("签发引用号")
            values["标签版本"] = sample.get("标签版本")
            values["标签配料快照"] = sample.get("标签配料快照")
        return super().create_entry(values)

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action != "签发报告":
            return True, ""

        fill_id = entry.get("关联灌装批次")
        try:
            fid = int(fill_id)
        except (ValueError, TypeError):
            return False, f"关联灌装批次 ID 无效：{fill_id}"
        if not store.exists_confirmed("filling_line", fid):
            return False, f"关联灌装批次 {fid} 未确认，请先确认灌装批次后再签发报告"

        # 1) 必须挂在一次实际送检上
        sample = self._find_sample(int(entry.get("关联送检样品", 0)))
        if sample is None:
            return False, "报告缺少送检样品引用，不能签发"
        if sample.get("status") == "已采用":
            return False, f"送检样品 {sample['id']} 已被另一份报告采用，不能重复检测"
        if sample.get("status") != "待检":
            return False, f"送检样品 {sample['id']} 当前为{sample.get('status')}，只有待检样品可以出报告"

        # 2) 校验签发引用凭证：标签仍存在且已确认；撤回/未确认标签一律拒签
        label_id = int(entry.get("关联标签方案", sample.get("关联标签方案", 0)))
        label = store.find("label_design", label_id)
        if label is None or label.get("status") != "已确认":
            return False, f"标签方案 {label_id} 已撤回或未确认，不能据此签发新报告"
        if not label.get("签发引用号") or label.get("签发引用号") != entry.get("签发引用号"):
            return False, "标签签发引用凭证与送检实物不一致，请重新核对瓶上印签"
        if str(label.get("标签配料快照") or label.get("配料表")) != str(entry.get("标签配料快照")):
            return False, "标签配料表与送检取证快照不一致，不能签发报告"

        # 3) 同一次首检只签一次：同一首检批次号下不允许第二份已确认报告
        first_no = entry.get("首检批次号")
        for report in store.rows(self.MODULE):
            if (
                report.get("status") == "已确认"
                and report.get("首检批次号") == first_no
                and int(report.get("id", -1)) != int(entry.get("id", -1))
            ):
                return False, f"首检批次 {first_no} 已签发过报告，同一次首检只能签发一次"
        return True, ""

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action)
        if action == "签发报告" and entry is not None and entry.get("status") == "已确认":
            # 报告签发即把对应送检样品标记为已采用：放行只落到实测那一件实物
            sample = self._find_sample(int(entry["关联送检样品"]))
            if sample is not None:
                sample["status"] = "已采用"
                sample["pending"] = False
        return entry, message
