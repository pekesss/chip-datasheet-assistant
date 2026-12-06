# 芯片 Datasheet 智能解析与选型助手（Chip Datasheet Assistant）

面向半导体行业 FAE（现场应用工程师）与硬件研发选型场景的垂直领域 AI 工程项目：**“离线四层结构化入库（SQLite + ChromaDB）+ 在线神经符号混合检索（Text-to-SQL + 混合检索 + 五道防幻觉护栏）”**。

本项目基于 **纳芯微电子（NOVOSENSE）** 9 份官方公开数据手册（涵盖数字隔离器、隔离门极驱动器、隔离放大器、隔离 CAN 收发器与磁电流传感器，共 **77 颗可订购料号、1,557 条 SI 标准化规格参数、223 条原子引脚定义**）完成全流程构建，并通过 **20 题 / 80 条原子声明（Atomic Claims）跨模型家族盲审消融实验** 验证闭环效果。

---

## 一、核心工程痛点与 V3 架构方案

1. **传统纯 RAG 为什么在芯片选型中不可靠？**
   - 固定滑窗切块容易切断跨页电气特性表并丢失表底脚注，导致“子型号/封装参数串行（VarBleed=20.0%）”。
   - 语义相似度无法稳定过滤多数值边界条件（如“绝对最大额定值 `6.5V` 混为长期推荐上限 `5.5V`”），且模型容易对无法从矢量图中读取的“热降额曲线数值”产生幻觉编造。
2. **本系统 V3 神经符号混合架构**：
   - **离线 ETL 管线**：`PyMuPDF` 目录路由过滤纯波形/封装尺寸页 → **四规则跨页表格语义拼接** → `Qwen3-VL-30B-A3B` 复杂表视觉 OCR 转 HTML → `Pint` 物理单位对齐与四层 SQLite（`documents → part_variants → spec_parameters → pin_definitions`）原子写入，同步构建固定切片（V1）与层次分块（V2）双路 ChromaDB 向量库。
   - **在线 V3 混合引擎**：结构化 `QueryPlan` 约束解析 → 只读 SQLite 沙箱动态查询（报错/零结果最多 2 次自纠错）+ 独立 `ABSOLUTE_MAX_RATING` 安全裕量卡片查询 + 全路径 `BGE-M3` Dense + `BM25` RRF 融合 & `bge-reranker-v2-m3` 语义补充 → **零额外 Token 后置 Verifier**（拦截占位符、越界页码与虚构订购料号）。

![系统架构图](docs/architecture.png)

---

## 二、消融实验实测结果（V1 → V2 → V3.0 → V3.1）

> 评测环境：离线双库真实运行 [`scripts/evaluate.py`](scripts/evaluate.py)，测试集 [`data/eval/golden_qa_all.json`](data/eval/golden_qa_all.json)（20 题 / 80 Claims），被测生成模型 `Qwen/Qwen3-30B-A3B-Instruct-2507`，盲审裁判 `deepseek-ai/DeepSeek-V3`。详细 Bad Case 分析见 [`docs/evaluation_report.md`](docs/evaluation_report.md)。

| 核心指标 | V1（固定切片纯向量） | V2（层次分块+BM25+Rerank） | V3.0（首版引擎） | **V3.1（PDCA 修复后）** |
| :--- | :---: | :---: | :---: | :---: |
| **Atomic Faithfulness（80 Claims）** | `53.8%` | `71.2%` | `72.5%` | **`85.0%`**（+31.2 pp vs V1） |
| **Exact 4/4 全对率（20 题）** | `30.0%`（6/20） | `50.0%`（10/20） | `60.0%`（12/20） | **`70.0%`**（14/20） |
| **Abs-Max 混淆率**（越低越好） | `0.0%` | `5.0%` | `5.0%` | **`0.0%`**（红线清零） |
| **子型号/封装串行率**（越低越好） | `20.0%` | `5.0%` | `0.0%` | `5.0%`（-15.0 pp vs V1） |
| **Gold Page Recall** | `67.9%` | `73.8%` | `80.2%` | **`89.5%`** |
| **Verifier 引用与料号核验通过率** | `85.0%` | `90.0%` | `95.0%` | **`100.0%`**（20/20） |
| **E1–E8 错误标签总数** | `24` | `18` | `14` | **`10`**（-58.3% vs V1） |
| **P50 端到端延时 / 平均 Prompt Tok** | `28.654s` / `5322.4` | `37.498s` / `3343.2` | `39.570s` / `9254.3` | `50.402s` / `12597.5` |

---

## 三、技术栈与仓库结构

- **模型服务（OpenAI 兼容，默认硅基流动 SiliconFlow）**：
  - 推理与抽取：`Qwen/Qwen3-30B-A3B-Instruct-2507`
  - 表格视觉 OCR：`Qwen/Qwen3-VL-30B-A3B-Instruct`
  - 向量与重排：`BAAI/bge-m3`（1024 维） + `BAAI/bge-reranker-v2-m3`
  - 跨家族盲审裁判：`deepseek-ai/DeepSeek-V3`
- **工程组件**：Python 3.10、`SQLite`、`ChromaDB`、`rank-bm25`、`PyMuPDF / pdfplumber / pymupdf4llm`、`Pint`、`Pydantic`、`Streamlit`

```text
chip-datasheet-assistant/
├── app.py                              # Streamlit 4 标签页前端（支持本地全栈与云端零密钥演示双模式）
├── requirements.txt                    # Python 依赖清单
├── .env.example                        # SiliconFlow API 与模型配置模板
├── docs/
│   ├── architecture.png                # 高清系统架构图（Edge Headless 生成）
│   ├── evaluation_report.md            # V1→V3.1 消融评测与 E1-E8 Bad Case 复盘全报告
│   ├── prd_and_design.md               # V3 四层 Schema 与五道防幻觉护栏设计文档
│   ├── project_journal.md              # Phase 0 ~ Phase 3 工程研发与 PDSA 迭代日志
│   └── ...
├── data/
│   ├── datasheets/DOWNLOAD_GUIDE.md    # 9 份纳芯微官方公开手册获取指引（仓库不分发原版 PDF）
│   ├── eval/golden_qa_all.json         # 20 题 / 80 声明跨模型评测黄金集
│   └── processed/sample_chips.json     # 轻量演示数据包（77 料号、核心参数、5 道真题与消融汇总）
├── scripts/
│   ├── ingest_sql.py                   # 离线 ETL（4 规则表拼接 + VL OCR + 事务写入 SQLite）
│   ├── ingest_rag.py                   # V1/V2 双库向量化构建脚本
│   ├── evaluate.py                     # V1/V2/V3 并发消融评测与 Blind Judge 脚本
│   ├── export_sample_data.py           # 导出轻量级 sample_chips.json
│   └── build_architecture_diagram.py   # 一键重绘 docs/architecture.png
├── src/
│   ├── config.py                       # 环境变量与模型配置
│   ├── schemas.py                      # 四层 Pydantic Schema 校验模型
│   ├── pdf_parser.py                   # 目录路由、4 规则跨页表拼接与表底脚注回填
│   ├── table_ocr.py                    # Qwen3-VL 局部表格 OCR 与 HTML 解析
│   ├── unit_normalizer.py              # 基于 Pint 的 SI 单位对齐器
│   ├── db.py                           # SQLite 原子写入、多变体优先合并与只读查询沙箱
│   ├── rag_store.py                    # V1/V2 分块、BM25+Vector RRF 融合与 BGE Rerank
│   ├── text2sql.py                     # QueryPlan 解析、Text-to-SQL 自纠错与安全裕量卡片
│   ├── verifier.py                     # 零额外 Token 后置引用/越界/虚构 MPN 核验器
│   ├── access_control.py               # 角色鉴权、PUBLIC/INTERNAL 检索前 RBAC 隔离与限流
│   ├── query_logger.py                 # 问答链路可观测日志与 👍/👎 反馈回流
│   └── retriever.py                    # V3 神经符号引擎主链路与前端统一入口 query_assistant
└── tests/                              # 离线单元测试与回归套件
```

---

## 四、Quick Start（本地全栈 & 云端免密演示）

### 方式 A：前后台分离产品形态与权限体验

前端 [`app.py`](app.py) 采用**前台工作台 + 独立后台控制面板**双视图设计（企业架构蓝图见 [`docs/product_architecture_v4.md`](docs/product_architecture_v4.md)）：
- **前台工作台（外部硬件工程师免密进入）**：精简为 `💬 芯片问答与选型` 与 `📊 多型号参数对比矩阵` 2 个标签页，内置原版 PDF 高清页图一键核验、👍/👎 反馈回流与会话限流，密钥由服务端统一托管；
- **后台控制面板（侧边栏登录管理员账号进入，默认演示口令 `admin123`）**：支持问答审计与 Bad Case 筛选导出、将任意手册设为 `INTERNAL` 实现检索前 RBAC 拦截演示、V1/V2/V3 引擎对比实验室与消融看板；
- **零密钥自动降级**：若未检测到本地 `chips.db` 或 `SILICONFLOW_API_KEY`，自动加载 [`data/processed/sample_chips.json`](data/processed/sample_chips.json) 运行云端免密演示。

```powershell
# 1. 创建环境并安装依赖（Python 3.10）
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 运行全部离线单元测试（无需 API Key）
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 3. 启动 Streamlit 前端
.\.venv\Scripts\streamlit.exe run app.py
```

- **Streamlit Community Cloud 部署要点**：将代码推送至 GitHub 公开仓库后，在 [share.streamlit.io](https://share.streamlit.io/) 选择主文件 `app.py` 即可零配置上线；如需开启云端实时问答，可在 App `Settings -> Secrets` 中添加 `SILICONFLOW_API_KEY = "你的密钥"`。

### 方式 B：完整本地双库 + 实时问答复现

```powershell
# 1. 配置硅基流动 API Key
copy .env.example .env

# 2. 按 data/datasheets/DOWNLOAD_GUIDE.md 放入 9 份公开 PDF，执行双库构建
.\.venv\Scripts\python.exe scripts\ingest_sql.py --all
.\.venv\Scripts\python.exe scripts\ingest_rag.py

# 3. 跑通 20 题消融评测（可选）
.\.venv\Scripts\python.exe scripts\evaluate.py --versions V1 V2 V3 --repeats 1 --workers 3
```

---

## 五、版权与安全边界声明

- `.gitignore` 已严格屏蔽 `.env`、`.venv/`、`*.db`、`chroma_db/` 及 `data/datasheets/*.pdf`，仓库**绝不提交任何 API 密钥或原厂受版权保护的完整 PDF 文件**，仅分发轻量结构化元数据与脱敏评测结果。
