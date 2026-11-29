"""标签凭证 × 送检受理 × 质检 × 仓储 核验闭环综合测试。

复现业务场景：同一灌装（filling 3）分作两个实际贴签小批 F3-A（旧包装）/F3-B
（新包装），各送一件 500g 实样，两版标签均已审；本班同一次首检只来得及签一次
报告，仓库陈列两小批，等结果决定先收哪批。覆盖：

1. 标签审核签发引用凭证，撤回/未确认标签不能送检、不能签新报告；
2. 送检固化实际小批、瓶身印签与凭证快照；
3. 同一次首检只签一次，未实测小批不能连带获准；
4. 收货失败时待检实物留在原受理队列，已放行只落到实测那批；
5. 换签第二小批后，原报告与上次入库凭据保持原样（历史报告回查对应原样）。
"""

import pytest

from app import store as store_module
from app.store import store
from app.services import service_for
from app.services.label_design import LabelDesignService
from app.services.sample_submission import SampleSubmissionService
from app.services.quality_lab import QualityLabService
from app.services.warehouse_honey import WarehouseHoneyService

FILL_ID = 3
FIRST_INSPECTION_NO = "FC-2026-003"
SAMPLE_OLD = 3   # F3-A 旧包装，先到，待检
SAMPLE_NEW = 4   # F3-B 新包装，刚交接，待检
LABEL_OLD = 3    # LCR-3-V10
LABEL_NEW = 4   # LCR-4-V20
LABEL_DRAFT = 5  # 待确认
LABEL_WITHDRAWN = 6  # 已撤回


@pytest.fixture(autouse=True)
def reset_store():
    """每个用例前重建内存仓库，并确认种子场景就位，跨用例的签发/入库/换签互不污染。"""
    fresh = store_module.Store()
    store_module.store._tables = fresh._tables

    old = store.find("sample_submission", SAMPLE_OLD)
    new = store.find("sample_submission", SAMPLE_NEW)
    assert old["status"] == "待检" and new["status"] == "待检"
    assert old["首检批次号"] == new["首检批次号"] == FIRST_INSPECTION_NO
    assert old["样品重量"] == new["样品重量"] == "500g"
    assert old["小批代号"] == "F3-A" and new["小批代号"] == "F3-B"
    yield


class TestLabelCredentialIssuance:
    """标签审核签发引用凭证。"""

    def test_confirmed_labels_carry_credential_and_snapshot(self):
        """两版标签均已审，各自持有稳定签发引用号与配料快照。"""
        for label_id, ref, version in [
            (LABEL_OLD, "LCR-3-V10", "V1.0"),
            (LABEL_NEW, "LCR-4-V20", "V2.0"),
        ]:
            label = store.find("label_design", label_id)
            assert label["status"] == "已确认"
            assert label["签发引用号"] == ref
            assert label["标签版本"] == version
            assert label["标签配料快照"] == "洋槐蜂蜜（100%）"

    def test_new_label_audit_mints_credential(self):
        """新建标签审核通过时当场签发凭证，凭证号由标签ID与版本稳定生成。"""
        svc = LabelDesignService()
        entry, missing = svc.create_entry({
            "产品名称": "测试蜜", "配料表": "洋槐蜂蜜（100%）", "营养成分": "糖82g",
            "关联灌装批次": FILL_ID, "小批代号": "F3-C", "生效版本": "V3.0",
        })
        assert entry is not None, missing
        confirmed, msg = svc.run_action(entry["id"], "审核标签")
        assert confirmed is not None, msg
        assert confirmed["签发引用号"] == f"LCR-{entry['id']}-V30"
        assert confirmed["标签配料快照"] == "洋槐蜂蜜（100%）"

    def test_confirmed_label_cannot_be_re_audited(self):
        """已审标签重复审核被拒绝，换签必须新建方案，保证凭证稳定。"""
        svc = LabelDesignService()
        label = store.find("label_design", LABEL_OLD)
        ok, msg = svc.validate_action(label, "审核标签")
        assert not ok
        assert "不能重复审核" in msg

    def test_withdrawn_and_unconfirmed_labels_reject_submission(self):
        """撤回和未确认的标签都不能用于送检。"""
        svc = SampleSubmissionService()
        for bad_label in (LABEL_DRAFT, LABEL_WITHDRAWN):
            entry, missing = svc.create_entry({
                "小批代号": f"F3-X{bad_label}", "首检批次号": "FC-BAD",
                "关联灌装批次": FILL_ID, "关联标签方案": bad_label,
            })
            assert entry is None
            assert missing[0]

    def test_sample_label_must_belong_to_same_filling(self):
        """送检标签与灌装不一致时拒绝受理。"""
        svc = SampleSubmissionService()
        # 标签1属于灌装1，不能挂到灌装3的样品上
        entry, missing = svc.create_entry({
            "小批代号": "F3-MISMATCH", "首检批次号": "FC-MISMATCH",
            "关联灌装批次": FILL_ID, "关联标签方案": 1,
        })
        assert entry is None
        assert "不属于灌装" in missing[0]


class TestFirstInspectionSingleSignOff:
    """同一次首检只签一次，报告对应实际送检小批与瓶上印签。"""

    def test_report_carries_sample_batch_and_credential_snapshot(self):
        """登记报告即带入送检小批、瓶身印签、标签版本与凭证。"""
        qc = QualityLabService()
        entry, missing = qc.create_entry({
            "检测项目": "水分、HMF", "标准限值": "水分≤20%", "实测数值": "水分17%",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        assert entry is not None, missing
        assert entry["送检小批"] == "F3-A"
        assert entry["首检批次号"] == FIRST_INSPECTION_NO
        assert entry["瓶身印签"] == "PD2026-HY01-003-A"
        assert entry["签发引用号"] == "LCR-3-V10"
        assert entry["标签版本"] == "V1.0"
        assert entry["标签配料快照"] == "洋槐蜂蜜（100%）"

    def test_sign_report_adopts_only_the_tested_sample(self):
        """签发报告后只有实测旧包装样品被采用，新包装样品仍在待检队列。"""
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "全部达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        signed, msg = qc.run_action(report["id"], "签发报告")
        assert signed is not None, msg
        assert signed["status"] == "已确认"

        adopted = store.find("sample_submission", SAMPLE_OLD)
        waiting = store.find("sample_submission", SAMPLE_NEW)
        assert adopted["status"] == "已采用"
        assert waiting["status"] == "待检", "未实测的小批必须留在原受理队列"

    def test_second_signoff_same_first_inspection_rejected(self):
        """同一次首检的第二份报告（针对另一小批）不能再签发。"""
        qc = QualityLabService()
        first, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        signed, _ = qc.run_action(first["id"], "签发报告")
        assert signed is not None

        second, missing = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_NEW,
        })
        assert second is not None, missing  # 可以登记，但签发被首检唯一性拦截
        result, msg = qc.run_action(second["id"], "签发报告")
        assert result is None
        assert "同一次首检只能签发一次" in msg
        # 被拦截的新包装样品依旧待检
        assert store.find("sample_submission", SAMPLE_NEW)["status"] == "待检"

    def test_cannot_sign_report_with_unconfirmed_or_withdrawn_label(self):
        """凭证校验：标签撤回后不能再据此签发新报告。"""
        qc = QualityLabService()
        label_svc = LabelDesignService()
        # 新建一个标签并审出凭证，再撤回
        label, _ = label_svc.create_entry({
            "产品名称": "临时蜜", "配料表": "洋槐蜂蜜（100%）", "营养成分": "糖82g",
            "关联灌装批次": FILL_ID, "小批代号": "F3-W", "生效版本": "V1.1",
        })
        label_svc.run_action(label["id"], "审核标签")
        sample_svc = SampleSubmissionService()
        sample, _ = sample_svc.create_entry({
            "小批代号": "F3-W", "首检批次号": "FC-WITHDRAW",
            "关联灌装批次": FILL_ID, "关联标签方案": label["id"],
        })
        sample_svc.run_action(sample["id"], "受理送检")
        assert store.find("sample_submission", sample["id"])["status"] == "待检"
        # 受理后撤回标签：报告签发时凭证校验必须拦下
        label_svc.run_action(label["id"], "撤回记录")
        report, _ = qc.create_entry({
            "检测项目": "水分", "标准限值": "20%", "实测数值": "17%",
            "关联灌装批次": FILL_ID, "关联送检样品": sample["id"],
        })
        result, msg = qc.run_action(report["id"], "签发报告")
        assert result is None
        assert "撤回或未确认" in msg

    def test_credential_mismatch_blocks_signoff(self):
        """报告凭证与瓶上印签凭证不一致时拒签。"""
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        report["签发引用号"] = "LCR-FAKE-999"  # 篡改凭证
        result, msg = qc.run_action(report["id"], "签发报告")
        assert result is None
        assert "凭证" in msg


class TestWarehouseSubBatchAdmission:
    """仓库按实测小批试办入库，失败留原队列。"""

    def _sign_old_package(self):
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        signed, msg = qc.run_action(report["id"], "签发报告")
        assert signed is not None, msg
        return signed

    def test_tested_subbatch_can_be_stored_with_matching_credential(self):
        """实测合格的旧包装小批凭一致凭证成功入库。"""
        self._sign_old_package()
        wh = WarehouseHoneyService()
        record, missing = wh.create_entry({
            "入库温度": "22°C", "入库湿度": "55%RH", "存放区域": "A-03",
            "关联灌装批次": FILL_ID, "入库小批": "F3-A", "关联送检样品": SAMPLE_OLD,
        })
        assert record is not None, missing
        assert record["签发引用号"] == "LCR-3-V10"
        confirmed, msg = wh.run_action(record["id"], "登记入库")
        assert confirmed is not None, msg
        assert confirmed["status"] == "已确认"

    def test_untested_subbatch_cannot_ride_along(self):
        """未实测的新包装小批不能跟着旧包装获准收货，失败后仍在待检队列。"""
        self._sign_old_package()
        wh = WarehouseHoneyService()
        record, missing = wh.create_entry({
            "入库温度": "22°C", "入库湿度": "55%RH", "存放区域": "B-01",
            "关联灌装批次": FILL_ID, "入库小批": "F3-B", "关联送检样品": SAMPLE_NEW,
        })
        assert record is not None, missing
        result, msg = wh.run_action(record["id"], "登记入库")
        assert result is None
        assert "不能跟着另一小批获准收货" in msg
        # 待检实物留在原受理队列，状态未被改动
        assert store.find("sample_submission", SAMPLE_NEW)["status"] == "待检"

    def test_credential_mismatch_fails_and_keeps_queue_intact(self):
        """入库凭证与报告凭证不一致时收货失败，实物留在原受理队列。"""
        self._sign_old_package()
        wh = WarehouseHoneyService()
        record, _ = wh.create_entry({
            "入库温度": "22°C", "入库湿度": "55%RH", "存放区域": "A-03",
            "关联灌装批次": FILL_ID, "入库小批": "F3-A", "关联送检样品": SAMPLE_OLD,
        })
        record["签发引用号"] = "LCR-4-V20"  # 故意拿新包装凭证收旧包装
        result, msg = wh.run_action(record["id"], "登记入库")
        assert result is None
        assert "不一致" in msg
        assert store.find("sample_submission", SAMPLE_OLD)["status"] == "已采用"

    def test_duplicate_sample_submission_rejected(self):
        """同一灌装同一小批重复登记送检被拦截。"""
        svc = SampleSubmissionService()
        entry, missing = svc.create_entry({
            "小批代号": "F3-A", "首检批次号": FIRST_INSPECTION_NO,
            "关联灌装批次": FILL_ID, "关联标签方案": LABEL_OLD,
        })
        assert entry is None
        assert "重复登记" in missing[0]


class TestRelabelAndHistoricalTraceability:
    """换签第二小批后复查：原报告与上次入库凭据保持原样。"""

    def test_relabel_updates_waiting_sample_only(self):
        """换签只改待检样品凭证，已采用样品与历史报告不动。"""
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        qc.run_action(report["id"], "签发报告")
        wh = WarehouseHoneyService()
        record, _ = wh.create_entry({
            "入库温度": "22°C", "入库湿度": "55%RH", "存放区域": "A-03",
            "关联灌装批次": FILL_ID, "入库小批": "F3-A", "关联送检样品": SAMPLE_OLD,
        })
        wh.run_action(record["id"], "登记入库")

        # 对待检的新包装样品换签（新标签方案）
        new_label, _ = LabelDesignService().create_entry({
            "产品名称": "太行山洋槐蜂蜜（焕新装）", "配料表": "洋槐蜂蜜（100%）",
            "营养成分": "糖82g", "关联灌装批次": FILL_ID, "小批代号": "F3-B",
            "生效版本": "V3.0",
        })
        LabelDesignService().run_action(new_label["id"], "审核标签")
        sample_svc = SampleSubmissionService()
        updated, msg = sample_svc.relabel(SAMPLE_NEW, new_label["id"])
        assert updated is not None, msg
        assert updated["签发引用号"] == f"LCR-{new_label['id']}-V30"
        assert updated["标签版本"] == "V3.0"
        assert updated["status"] == "待检"

        # 历史报告与历史入库凭据仍对应原送检旧包装，不被换签影响
        historical_report = store.find("quality_lab", report["id"])
        historical_warehouse = store.find("warehouse_honey", record["id"])
        assert historical_report["签发引用号"] == "LCR-3-V10"
        assert historical_report["送检小批"] == "F3-A"
        assert historical_warehouse["签发引用号"] == "LCR-3-V10"
        assert historical_warehouse["入库小批"] == "F3-A"

    def test_relabel_rejected_for_adopted_sample(self):
        """已采用样品不允许换签，保护已放行批次凭据。"""
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        qc.run_action(report["id"], "签发报告")
        result, msg = SampleSubmissionService().relabel(SAMPLE_OLD, LABEL_NEW)
        assert result is None
        assert "只有待检样品允许换签" in msg

    def test_historical_report_snapshot_survives_label_withdrawal(self):
        """标签事后撤回，已签发报告里的凭证与配料快照仍可回查原样。"""
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        qc.run_action(report["id"], "签发报告")
        LabelDesignService().run_action(LABEL_OLD, "撤回记录")

        stored = store.find("quality_lab", report["id"])
        assert stored["签发引用号"] == "LCR-3-V10"
        assert stored["标签版本"] == "V1.0"
        assert stored["标签配料快照"] == "洋槐蜂蜜（100%）"
        assert stored["送检小批"] == "F3-A"


class TestSampleQuerySurface:
    """可核对：按首检批次号/小批代号查询送检与采用情况。"""

    def test_filter_by_first_inspection_no(self):
        svc = SampleSubmissionService()
        items, total = svc.list_entries(filters={"首检批次号": FIRST_INSPECTION_NO})
        assert total == 2
        assert {item["小批代号"] for item in items} == {"F3-A", "F3-B"}

    def test_adopted_sample_is_traceable_to_report(self):
        """查哪个小批实样被采用：报告签发后可由样品反查到实测小批。"""
        qc = QualityLabService()
        report, _ = qc.create_entry({
            "检测项目": "全项", "标准限值": "企标", "实测数值": "达标",
            "关联灌装批次": FILL_ID, "关联送检样品": SAMPLE_OLD,
        })
        qc.run_action(report["id"], "签发报告")
        adopted = store.find("sample_submission", SAMPLE_OLD)
        assert adopted["status"] == "已采用"
        reports = [
            row for row in store.rows("quality_lab")
            if row.get("关联送检样品") == SAMPLE_OLD and row.get("status") == "已确认"
        ]
        assert len(reports) == 1
        assert reports[0]["送检小批"] == "F3-A"
