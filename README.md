# 智慧蜂场采蜜管理平台

蜂农、采蜜队长和品控员共同管理蜂场选址、蜂群迁移与蜂蜜采收，确保每一批次蜂蜜从蜜源到灌装全程可追踪。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 蜂场选址 | `apiary_site` | 蜂场 | 地理位置、蜜源植被、通风朝向 |
| 蜂群管理 | `colony` | 蜂群 | 蜂种品系、群势框数、蜂王年龄 |
| 转场调度 | `migration` | 转场计划 | 出发蜂场、目标蜜源、转运日期 |
| 花期监测 | `floral_period` | 花期记录 | 蜜源植物、开花始日、盛花日期 |
| 病害防治 | `disease_ctrl` | 防治记录 | 病害类型、用药名称、施药剂量 |
| 蜂蜜采收 | `honey_extract` | 采收批次 | 采收日期、蜜脾数量、含水率 |
| 过滤工段 | `filter_station` | 过滤记录 | 滤网目数、过滤温度、过滤时长 |
| 浓缩工序 | `concentrate` | 浓缩记录 | 真空度设定、浓缩温度、蒸发水量 |
| 蜂蜜调配 | `blending_honey` | 调配批次 | 蜜源配比、调配日期、色泽评分 |
| 灌装产线 | `filling_line` | 灌装批次 | 瓶型规格、灌装量、封口方式 |
| 标签审核 | `label_design` | 标签方案 | 产品名称、配料表、小批代号、签发引用号、标签版本、标签配料快照 |
| 送检受理 | `sample_submission` | 送检样品 | 小批代号、首检批次号、样品重量、瓶身印签、签发引用号 |
| 质量检测 | `quality_lab` | 检测报告 | 送检小批、首检批次号、关联送检样品、签发引用号、实测数值 |
| 成品仓储 | `warehouse_honey` | 仓储记录 | 入库小批、关联送检样品、签发引用号、存放区域 |
| 溯源批次 | `trace_honey` | 溯源记录 | 溯源编号、关联蜂场、关联采收 |
| 有机认证 | `cert_organic` | 认证档案 | 认证标准、审核机构、取证日期 |
| 发运交付 | `shipment_honey` | 发运单 | 收货客户、物流方式、发运日期 |
| 客诉反馈 | `customer_fb` | 客诉记录 | 客诉内容、涉及批次、处理进展 |
| 设备维护 | `equip_maint` | 维护记录 | 设备名称、保养项目、保养周期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，负责各模块的业务逻辑。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 标签凭证与首检核验闭环

同一灌装可以分作多个实际贴签的小批，标签、送检、质检、仓储不再只按灌装编号笼统
关联，而是通过「签发引用凭证」绑定到具体小批和瓶身印签：

1. **标签审核（`label_design`）**：标签必须落到实际贴签的`小批代号`；审核通过即
   签发稳定的`签发引用号`（`LCR-标签ID-版本`），并固化`标签版本`与`标签配料快照`。
   已审标签不能重复审核，换签需新建方案；撤回或未确认标签拿不到凭证。
2. **送检受理（`sample_submission`）**：每个小批交接一件实样（如 500 克），登记时
   校验标签与灌装一致并复制凭证快照；同一`首检批次号`下的多件实样归并为同一次首检。
   待检样品支持`POST /api/sample_submission/{id}/relabel`换签，只改待检样品。
3. **质量检测（`quality_lab`）**：报告必须引用`关联送检样品`，带出实际送检小批、
   瓶身印签与凭证；签发前再次校验凭证仍有效（撤回/未确认标签拒签）。同一次首检只
   签发一次，签发后该样品置为`已采用`，未实测的小批仍留在`待检`队列。
4. **成品仓储（`warehouse_honey`）**：按`入库小批`凭报告里一致的凭证收货；未实测
   小批不能跟着另一小批入库，凭证不一致或无报告时收货失败，待检实物留在原受理队列。
5. **历史回查**：报告与入库记录各自保存凭证与配料快照，标签事后撤回或换签都不影响
   已签发报告和已入库凭据，历史报告始终对应原送检实物。
