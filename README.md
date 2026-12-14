# 芯片 Datasheet 智能解析与选型助手（Chip Datasheet Assistant）

> 🌐 **在线免密体验（Live Demo）**：https://chip-datasheet-assistant.streamlit.app/ （无需 API Key，可直接体验 77 颗料号多维筛选、跨型号参数对比矩阵与高风险选型问答示例）

面向半导体行业 FAE（现场应用工程师）与硬件研发选型场景的垂直领域 AI 工程项目：**“离线四层结构化入库（SQLite + ChromaDB）+ 在线神经符号混合检索（Text-to-SQL + 混合检索 + 五道防幻觉护栏）”**。

本项目基于 **纳芯微电子（NOVOSENSE）** 9 份官方公开数据手册（涵盖数字隔离器、隔离门极驱动器、隔离放大器、隔离 CAN 收发器与磁电流传感器，共 **77 颗可订购料号、1,557 条 SI 标准化规格参数、223 条原子引脚定义**）完成全流程构建，并通过 **20 题 / 80 条原子声明（Atomic Claims）跨模型家族盲审消融实验** 验证闭环效果。

---

## 一、核心工程痛点与 V3 架构方案

1. **传统纯 RAG 为什么在芯片选型中不可靠？**
   - 固定滑窗切块容易切断跨页电气特性表并丢失表底脚注，导致“子型号/封装参数串行（VarBleed=20.0%）”。
   - 语义相似度无法稳定过滤多数值边界条件（如“绝对最大额定值 `6.5V` 混为长期推荐上限 `5.5V`”），且模型容易对无法从矢量图中读取的“热降额曲线数值”产生幻觉编造。
2. **本系统 V3 神经符号混合架构**：
   - **离线 ETL 管线**：`PyMuPDF` 目录路由过滤纯波形/封装尺寸页 → **PDF 物理单元格边界直读**（`pdfplumber` 直接解析供电电流/开关特性/安规矩阵表，消除跨列错位）+ **四规则跨页表格语义拼接与跨行展开** → `Qwen3-VL-30B-A3B` 复杂表视觉 OCR 转 HTML → `Pint` 物理单位对齐与四层 SQLite（`documents → part_variants → spec_parameters → pin_definitions`）原子写入，同步构建固定切片（V1）与层次分块（V2）双路 ChromaDB 向量库。
   - **在线 V3 混合引擎**：结构化 `QueryPlan` 约束解析 → 只读 SQLite 沙箱查询（指定候选走逐文档确定性查表与轮询配额，动态筛选最多 2 次自纠错）+ 独立 `ABSOLUTE_MAX_RATING` 安全裕量卡片查询 + 全路径 `BGE-M3` Dense + `BM25` RRF 融合 & `bge-reranker-v2-m3` 语义补充 → **零额外 Token 后置 Verifier**（拦截占位符、越界页码、虚构订购料号、输出截断及静态电流冒充动态验收上限）。

![系统架构图](docs/architecture.png)

---

## 二、消融实验实测结果（V1 → V2 → V3.2 → V3.3 纯净自动版）

> 评测环境：离线双库真实运行 [`scripts/evaluate.py`](scripts/evaluate.py)，测试集 [`data/eval/golden_qa_all.json`](data/eval/golden_qa_all.json)（20 题 / 80 Claims），被测生成模型 `Qwen/Qwen3-30B-A3B-Instruct-2507`，盲审裁判 `deepseek-ai/DeepSeek-V3`。**V3.2 / V3.3 均采用纯净自动评测口径**（SQLite 零人工勘误 `apply_manual_errata=False`，且强制关闭全部规则捷径 `enable_rule_shortcuts=False`）。详细 Bad Case 剖析见 [`docs/evaluation_report.md`](docs/evaluation_report.md)。

| 核心指标 | V1（固定切片纯向量） | V2（层次分块+BM25+Rerank） | V3.2（纯净自动 12-06） | **V3.3（物理表直读+极简Prompt+频域守卫 12-14）** |
| :--- | :---: | :---: | :---: | :---: |
| **Atomic Faithfulness（80 Claims）** | `53.8%` | `71.2%` | `90.0%`（72/80） | **`91.2%`**（73/80，+37.5 pp vs V1） |
| **Exact 4/4 全对率（20 题）** | `30.0%`（6/20） | `50.0%`（10/20） | `80.0%`（16/20） | **`75.0%`**（15/20） |
| **Abs-Max 混淆率**（越低越好） | `0.0%` | `5.0%` | `0.0%` | **`0.0%`**（红线清零） |
| **子型号/封装串行率**（越低越好） | `20.0%` | `5.0%` | `0.0%` | **`0.0%`**（-20.0 pp vs V1） |
| **曲线/缺项拒答准确率** | `50.0%` | `50.0%` | `100.0%` | **`100.0%`** |
| **Gold Page Recall** | `67.9%` | `73.8%` | `90.5%` | **`91.5%`** |
| **Verifier 引用与料号核验通过率** | `85.0%` | `90.0%` | `100.0%`（20/20） | **`100.0%`**（20/20） |
| **E4 / E6 / E7 逻辑与读写错误** | `2 / 0 / 2` | `1 / 2 / 3` | `0 / 0 / 4` | **`0 / 0 / 0`**（全部清零） |
| **P50 端到端延时 / 平均输出 Tok** | `28.654s` / `1239.0` | `37.498s` / `1406.4` | `32.474s` / `1453.4` | **`19.507s` / `507.6`**（提速 40%，快于 V1） |

---

## 三、技术栈与仓库结构

- **模型服务（OpenAI 兼容，默认硅基流动 SiliconFlow）**：
  - 推理与抽取：`Qwen/Qwen3-30B-A3B-Instruct-2507`
  - 表格视觉 OCR：`Qwen/Qwen3-VL-30B-A3B-Instruct`
  - 向量与重排：`BAAI/bge-m3`（1024 维） + `BAAI/bge-reranker-v2-m3`
  - 跨家族盲审裁判：`deepseek-ai/DeepSeek-V3`
- **工程组件**：Python 3.10、`SQLite`、`ChromaDB`、`rank-bm25`、`PyMuPDF / pdfplumber / pymupdf4llm`、`Pint`、`Pydantic`、`FastAPI / Uvicorn`、`Streamlit`

```text
chip-datasheet-assistant/
├── web_app.py                          # 极简 FastAPI 对话后端（SSE 流式、行内页码联动 PDF 分栏、会话持久化、可查芯片目录）
├── static/                             # 零外部 CDN 极简前端（Perplexica + Kotaemon 三栏渐进式披露范式）
├── app.py                              # Streamlit 前后台分离工作台（支持多型号参数矩阵对比与云端零密钥演示）
├── requirements.txt                    # Python 依赖清单
├── .env.example                        # SiliconFlow API 与模型配置模板
├── docs/
│   ├── architecture.png                # 高清系统架构图（Edge Headless 生成）
│   ├── evaluation_report.md            # V1→V3.3 纯净消融评测与 E1-E8 Bad Case 复盘全报告
│   ├── prd_and_design.md               # V3 四层 Schema 与五道防幻觉护栏设计文档
│   ├── project_journal.md              # Phase 0 ~ Phase 3 工程研发与 PDSA 迭代日志
│   └── ...
├── data/
│   ├── datasheets/DOWNLOAD_GUIDE.md    # 9 份纳芯微官方公开手册获取指引（仓库不分发原版 PDF）
│   ├── eval/golden_qa_all.json         # 20 题 / 80 声明跨模型评测黄金集
│   └── processed/sample_chips.json     # 轻量演示数据包（77 料号、核心参数、5 道真题与消融汇总）
├── scripts/
│   ├── ingest_sql.py                   # 离线 ETL（物理表直读 + 4 规则表拼接 + VL OCR + 事务写入 SQLite）
│   ├── ingest_rag.py                   # V1/V2 双库向量化构建脚本
│   ├── evaluate.py                     # V1/V2/V3 并发消融评测与 Blind Judge 脚本
│   ├── export_sample_data.py           # 导出轻量级 sample_chips.json
│   └── build_architecture_diagram.py   # 一键重绘 docs/architecture.png
├── src/
│   ├── config.py                       # 环境变量与模型配置
│   ├── schemas.py                      # 四层 Pydantic Schema 校验模型
│   ├── pdf_parser.py                   # 目录路由、4 规则跨页表拼接与表底脚注回填
│   ├── current_tables.py               # 供电电流表 / 开关特性表 PDF 物理单元格直读
│   ├── regulatory_tables.py            # 安规认证矩阵掩码匹配直读
│   ├── psrr_tables.py                  # PSRR 原表逐行核对与对齐渲染
│   ├── table_ocr.py                    # Qwen3-VL 局部表格 OCR 与 HTML 解析
│   ├── extractor.py                    # 跨行展开、锁页分块与 LLM 规格/引脚抽取
│   ├── unit_normalizer.py              # 基于 Pint 的 SI 单位对齐器
│   ├── db.py                           # SQLite 原子写入、多变体优先合并与只读查询沙箱
│   ├── rag_store.py                    # V1/V2 分块、BM25+Vector RRF 融合与 BGE Rerank
│   ├── text2sql.py                     # QueryPlan 解析、Text-to-SQL 自纠错与安全裕量卡片
│   ├── verifier.py                     # 零额外 Token 后置引用/截断/动态频率验收/虚构 MPN 核验器
│   ├── fae.py                          # 多轮追问上下文承接与 FAE 评估简报导出
│   ├── access_control.py               # 角色鉴权、PUBLIC/INTERNAL 检索前 RBAC 隔离与限流
│   ├── query_logger.py                 # 问答链路可观测日志与 👍/👎 反馈回流
│   └── retriever.py                    # V3 神经符号引擎主链路与前端统一入口 query_assistant
└── tests/                              # 82 项全量离线单元测试与回归套件
```

---

## 四、Quick Start（本地全栈 & 云端免密演示）

### 方式 A：推荐启动极简 FastAPI 问答界面（Perplexica + Kotaemon 范式）

主界面 [`web_app.py`](web_app.py) + [`static/`](static/) 零外部 CDN 依赖，提供可折叠历史对话侧栏、顶部可查芯片目录抽屉、金字塔极简回答、行内 `[芯片 · P.页码]` 胶囊一键滑出右侧原版 PDF 对应页、按需安全红线告警、`👍/👎` 反馈与 FAE 评估简报导出：

```powershell
# 1. 创建环境并安装依赖（Python 3.10）
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 运行全部 82 项离线单元测试（无需 API Key）
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# 3. 启动极简 FastAPI 问答界面（默认 http://127.0.0.1:8000）
.\.venv\Scripts\python.exe -m uvicorn web_app:app --host 127.0.0.1 --port 8000
```

> 如需使用多型号参数对比矩阵、RBAC 管理员后台或部署至 **Streamlit Community Cloud**（零密钥自动降级读取 [`sample_chips.json`](data/processed/sample_chips.json)），也可运行 `.\.venv\Scripts\streamlit.exe run app.py`。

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
