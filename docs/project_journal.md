# 项目研发日志：思路演进、创新点调研与踩坑复盘

> 启动日期：2026-11-26  
> 目的：完整沉淀本项目从立项调研、创新点设计到各阶段遇到的问题与解决过程（PDCA / PDSA 复盘），既作为工程规范留痕，也作为后续秋招面试讲述项目演进逻辑与 Bad Case 处理的一手素材。

---

## 一、 立项与前期技术决策思路

### 1. 岗位对齐与差异化定位
- **目标岗位**：纳芯微电子 2027 届校招【AI 应用工程师 (J11348)】。
- **核心洞察**：通过拆解 JD 发现，该岗位并非传统底层模型训练岗，而是偏重 **“业务调研拆解 → Workflow/Skill/知识库搭建 → 试点迭代与内部赋能培训”** 的 AI 工程落地角色。
- **个人差异化优势**：工程管理硕士（系统工程、风险管理与成本权衡）+ 淘钢 B 端供应链业务闭环经历 + 原创公众号长文《把 AI 用成搭档》（用乔哈里窗、WBS、PDCA、劳动分工与盲审机制构建人机协同方法论）。因此项目不能做成千篇一律的“ChatPDF 套壳”，必须体现**业务痛点洞察、工程边界意识、量化对比实验与规范文档沉淀**。

### 2. 开源参考与技术路线取舍（不从零造轮子）
调研 GitHub 同类芯片/技术手册项目后，采取“吸收长处、补齐短板”策略：
- **借鉴对象**：
  - `sami-ennedoui/stm32-datasheet-rag`：借鉴按页解析 + 页码元数据溯源思路；
  - `Shivam022811/Datasheet-Q-A-Assistant`：借鉴 `PyMuPDF + ChromaDB + Streamlit` 轻量易部署骨架；
  - `draperlaboratory/pdf2sqlite` & `akiselev/datasheet-cli`：借鉴表格结构化入 SQLite 与半导体核心字段（极限额定值、工作条件、封装）抽取思路。
- **自研组合**：手写轻量意图路由（`sql` / `rag` / `hybrid`）+ `Pydantic` 强类型校验 + SQLite 只读安全沙箱 + `ChromaDB` 向量检索，保证每一行核心逻辑可控、面试讲得透。

### 3. 大模型 API 选型逻辑
- **需求**：本项目同时需要 **对话/结构化抽取 LLM** 与 **文本向量化 Embedding**。
- **决策**：选用 **阿里云百炼（DashScope）华北2（北京）通用 API Key**（OpenAI 兼容协议 `https://dashscope.aliyuncs.com/compatible-mode/v1`），搭配 `qwen-plus` + `text-embedding-v4`（1024 维）。
- **原因**：① 避开 DeepSeek 官方不提供 Embedding 需多平台拼装的麻烦；② 避开专供 IDE 写代码的包月 Coding Plan（`sk-sp-`）；③ 单一通用 Key + 新人免费额度即可覆盖开发与评测全部消耗。

### 4. GitHub 上传边界与合规思考
- 不直接上传 9 份原厂二进制 PDF（合计约 16 MB），避免仓库臃肿并尊重原厂版权边界；
- 改为仓库内提供 `data/datasheets/DOWNLOAD_GUIDE.md`（官网获取指引）+ 轻量 `sample_chips.json`（Phase 3 供在线 Demo 初始化）+ 前端自助上传 PDF 演示完整闭环；`.gitignore` 强屏蔽 `.env`、`.venv/`、`*.db`、`chroma_db/` 与 `data/datasheets/*.pdf`。

---

## 二、 科研式创新点挖掘过程（现状调研 → 真痛点 → 改进设想）

参照学术论文写作范式，在写业务代码前，先用脚本对真实获取的 **9 份纳芯微芯片英文 Datasheet（17~35 页）** 进行结构解剖（重点查看 `NSI822x`、`NSI6602` 等）。

### 1. 从真实样本中定位的 3 个行业真痛点
1. **痛点一：“一书多芯 / 一芯多封装”参数分化（通用入库必错）**
   - 实测 `NSI822x_Datasheet.pdf`（34 页）同时包含 `NSI8220`、`NSI8221`、`NSI8222` 三个型号（引脚定义不同）；且同系列 `DSPR`（SOP8）与 `DSWVR`（SOW8）封装的 CMTI 与热阻参数不同。
   - 实测 `NSI6602_Datasheet.pdf`（34 页）涵盖 `LGA13 / SOP16 / SOW16 / SOW14` 四种封装，隔离耐压随封装从 2.5 kVrms 跨度至 5.7 kVrms。
   - *结论*：按“1 份 PDF = 1 条芯片记录”建库会在实际选型中直接报错。
2. **痛点二：“绝对极限值”与“推荐工作条件”混淆 + 测试条件依赖（致命幻觉）**
   - 实测 `NSI822x` 第 4 页为 `Absolute Maximum Ratings`（如供电 `-0.5V ~ 6.5V`，超限损坏），第 5 页才是 `Recommended Operating Conditions`（`2.5V ~ 5.5V`）；第 6 页静态电流表附带前提 `(VDD=5V, Ta=25℃)`。
   - *结论*：普通抽取或纯 RAG 极易把 `6.5V` 当作推荐供电上限或丢失温度/电压前提。
3. **痛点三：电气参数表跨页断裂 vs 第 2 页目录结构红利**
   - 多份手册第 4→5 页、第 5→6 页电气表格跨页断开，下一页丢失表头列名；
   - 同时发现 9 份手册均在开头（第 2~3 页）提供规范的 `INDEX` 目录，精准标明关键参数章节所在页码。

### 2. 拟定的 3 个轻量化创新方向与实验设计
- **创新方向 A：目录感知（TOC-Aware）定向解析 + 跨页表头缝合**（降低无效页 Token 消耗与耗时，修复跨页表头丢失）；
- **创新方向 B：「型号 × 封装变体」级 Schema + 极限/工作双区间隔离**（拆分子型号/封装变体，分离推荐工作范围与绝对极限值，保留测试前提）；
- **创新方向 C：条件感知与选型风险红旗提示（Constraint & Risk Guard）**（SQL 筛出候选型号后自动提示封装前提与边界约束）。
- **消融实验设计（待 Phase 3 实测）**：采用同一套 20~24 题真实选型评测集，对比 `V1（纯 RAG 基线）`、`V2（常规单记录混合检索）`、`V3（创新改进版）` 的选型准确率、致命幻觉率与单手册解析成本/耗时。

### 3. 独立性阶梯交叉调研（进行中）
- **日期**：2026-11-26
- **做法**：引入外部大模型（Gemini Deep Research）针对 2024–2026 年“半导体 Datasheet 解析、跨页表格轻量化抽取、多变体建模与消融评测指标”进行 1 次限时交叉盲审调研，避免陷入闭门造车。
- **待办**：待调研报告产出后归档至 `docs/research_survey.md`，筛选 2~3 个高性价比改进点合并定稿，随后正式启动 Phase 1。

---

## 三、 Phase 0 已遇问题与解决方案复盘（真实踩坑记录）

| 编号 | 日期 | 阶段 | 遇到的问题（现象） | 根因分析 | 解决方案 | 沉淀到规则/习惯 |
| :---: | :---: | :---: | :--- | :--- | :--- | :--- |
| **P0-1** | 2026-11-26 | 立项 | 建完 `网申` 后顺手直接建出了 `D:\progg\chip-datasheet-assistant` 骨架，用户提醒先对齐计划再动手 | 执行抢先于计划（跳过了 PDCA 的 P 阶段对齐） | 立即停手不再扩写业务代码，先补齐 `implementation_plan.md` 与分步决策点，对齐后再推进 | 写入 `project_rules.md`：每个 Phase 开工前先定尺子 |
| **P0-2** | 2026-11-26 | 数据获取 | 批量拉取 9 份纳芯微 PDF 时，4 份跳转链接返回 `curl exit 22` 失败 | 搜索结果返回的跳转链接部分未直接指向终态静态 PDF 地址 | 对外链执行 `-sI` 追踪并核查纳芯微官网产品页，定位到 `novosns.com` 4 条 `HTTP 200` 官网直链由用户下载核验，凑齐全部 9 份 `%PDF-` 有效文件 | 严格校验下载文件大小与 `%PDF-` 头，失败即删不留残片 |
| **P0-3** | 2026-11-26 | API 开通 | 用户进入阿里云全产品“免费试用”大厅（ECS/RDS 等），且对新人额度、Coding Plan、按量付费难以抉择 | 阿里云全产品入口与百炼控制台入口混杂；Coding Plan（`sk-sp-`）与通用 API Key 适用场景不同 | 引导直达 `bailian.console.aliyun.com` 创建华北2（北京）通用 API Key，开启“用完即停”保护 | 在 `README.md` 与 `.env.example` 明确标注地域绑定与通用 Key 要求 |
| **P0-4** | 2026-11-26 | 环境配置 | 用户表示已配置 Key 后运行 `check_api.py` 仍报缺少 Key | Windows 资源管理器重命名点文件导致生成 `.env.example.env`，且文件内仍是占位符未保存真实 Key | 恢复 `.env.example` 并预先生成 `.env`，引导用户直接打开 `.env` 替换并 `Ctrl+S` 保存，最终成功跑通 `qwen-plus` 与 `text-embedding-v4` | 事先为 Windows 用户建好标准 `.env` 模板，避免点文件重命名踩坑 |
| **P0-5** | 2026-11-26 | 依赖安装 | `.venv` 中 `pip install` 连续两次报 `ValueError: check_hostname requires server_hostname` | Python 3.10.0 虚拟环境内置旧版 `pip 21.2.3`，其自带 `urllib3` 对 Windows 系统代理 `https://127.0.0.1:7890` 存在 TLS-in-TLS 兼容问题 | 改用本机已安装的 `uv` 工具安装 `pip` 与 `requirements.txt`（并在当前命令修正 `HTTPS_PROXY=http://127.0.0.1:7890`），120 个依赖包一次性安装成功，单测与导入全部通过 | 在 `README.md` 推荐用 `uv` 管理 Python 3.10 依赖，并记录代理协议头注意事项 |

---

### [2026-11-26] Phase 0.5 - 吸收 Gemini Deep Research 调研，定稿 V3 架构与双 AI 班组分工
- **决策 / 遇到的问题**：在准备直接编写 PDF 解析代码前，主创提出按科研范式先做深度现状调研并固化为可复用文档，同时引入已订阅的 GPT 形成跨模型协同班组。
- **关键调研发现（来自 `docs/芯片Datasheet智能解析与选型调研.docx`）**：
  1. 行业共识正从纯文本 RAG 转向“结构导航 + 分层表解析 + 神经符号确定性校验”（对标英飞凌 `datasheetindex`、`kicad-happy`、`DEVICES`、`Zenode`）；
  2. 无本地 GPU 下存在“提取悖论”：`pymupdf4llm` / CPU 版 `Docling` 在复杂多级表格保真度与跨页拼接上性价比不如 **`PyMuPDF` 目录路由 + `qwen-vl-ocr` 局部裁表转 HTML `<table>` + Python 确定性跨页/脚注拼接**；
  3. 图形化特性曲线（如热降额、瞬态波形）精准直读仍是行业共性难点，MVP 需主动声明边界并在曲线类问题上指引原页码图号；
  4. 小样本评测应采用“原子声明拆解 + 3× Repeat + 防 Oracle Leak + 8 类 Bad Case（E1–E8）”框架。
- **采取方案**：
  - 将架构从初版双路升级为 V3（目录路由 + `qwen-vl-ocr` HTML 表格 + 四层多变体 SQLite + `Pint` 单位/修饰词剥离 + 五道防幻觉护栏）；
  - 确立“Antigravity 主程落盘 + GPT 独立命题/盲审/模拟面试”双 AI 排班机制；
  - 新建 `docs/ablation_experiment_plan.md` 并同步更新 `prd_and_design.md`、`implementation_plan.md`、`project_rules.md`，约定以后每次只推进 1 个短平快 Sprint。
- **验证结果**：文档体系全部完成盘点与对齐，待后续逐 Sprint 实测填入真实评测指标。

---

### [2026-11-26] Sprint 0.5 - V3 依赖补齐与百炼三项新接口冒烟验证
- **目标**：验证阿里云百炼 `qwen-plus (non-thinking + strict JSON)`、`qwen-vl-ocr` 裁表转 HTML 与 `qwen3-rerank` 是否均可通过现有 Key 直接跑通。
- **遇到的问题与解决**：
  - `uv pip install` 默认拉取到 `pymupdf4llm==2.0`，但导入报 `ModuleNotFoundError`——检查发现该 `2.0` 仅含空 `.dist-info` 元数据、无代码模块；将 `requirements.txt` 约束为 `pymupdf4llm>=0.0.17,<2.0`（匹配 `pymupdf 1.28.2` 的 `1.28.2` 版本）后解决。
- **实测结果（`scripts/check_v3_apis.py`）**：
  1. `qwen-plus` 非思考模式 + `strict: true` JSON Schema：`PASS`（2.00s，114 tokens）；
  2. `qwen-vl-ocr` 对 `NSI822x_Datasheet.pdf` 第 4 页真实表格裁剪图（`1407x962 px`）转 HTML `<table>`：`PASS`（5.85s，2062 tokens，输出 9 行 × 7 列完整 HTML 表格且关键数值 `6.5`、`125` 精确保留）；
  3. `qwen3-rerank` 兼容端点（`/compatible-api/v1/reranks`）：`PASS`（1.33s，186 tokens，Top-1 命中正确芯片片段 `score=0.9607`）。
- **PDSA 收获**：三项核心新接口全部零报错跑通，验证了 V3 架构在当前账号与网络下完全可行；下一步进入 Sprint 1.1（两份高难手册打样目录路由与跨页表格缝合）。

---

### [2026-11-26] Sprint 1.1 打样与 API 平台切换（百炼 → 硅基流动）
- **遇到的问题**：
  1. `NSI822x_Datasheet.pdf` 完整跑通 Sprint 1.1（34 页精准路由 16 个核心页、排除曲线页 `[15, 16]`，26 块裁图缝合为 17 张逻辑表、含 9 处跨页拼接与 152 行分组横栏继承），但跑至 `NSI6602_Datasheet.pdf` 第 11 张表（`p9_t2`）时，百炼返回 `400 overdue-payment`；
  2. 原因在于 `qwen-vl-ocr` 消耗数分钱超出 0 元余额触发阿里云全账号冻结（连同原本免费额度的 `qwen-plus` 一并停用）。
- **采取方案**：
  - 得益于项目采用 OpenAI 兼容协议 + `.env` / `src/config.py` 集中配置解耦，**零改动业务代码**即完成向**硅基流动（`https://api.siliconflow.cn/v1`）**的切换（`Qwen/Qwen2.5-72B-Instruct` + `Qwen/Qwen2.5-VL-72B-Instruct` + `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`）；
  - 已完成且保存在 `data/processed/ocr_cache/` 的 **36 张表 OCR 缓存（`NSI822x` 全部 26 张 + `NSI6602` 前 10 张）完整保留**，不重复浪费任何额度和时间。
- **PDSA 收获**：① 工程配置解耦与本地缓存机制在真实故障面前保住了全部阶段成果；② 顺便在 `NSI822x` 预览中发现 `Figure` 封装图框会被 `find_tables()` 误识为小表，后续 Sprint 可加规则过滤，进一步省钱提纯。

---

### [2026-11-26] 双 AI 协同里程碑 - 收到 GPT 独立命题第 1 批黄金评测集（Q01–Q10）
- **协作动作**：用户将 `NSI822x`、`NSI6602`、`NSI66x1A_NSI6611`、`NSM2013` 4 份手册交由独立命题官（GPT）生成首轮测试题，输出为 `docs/纳芯微数据手册评测题.md`。
- **规范化处理**：
  1. 提取校验其中的 JSON 数组，落盘为机读标准文件 `data/eval/golden_qa_batch1.json`（10 题、40 条原子声明，覆盖 6 大题型，全部 `gold_sources.filename` 已核对与本地 PDF 一致），原文件归档为 `data/eval/raw_gpt_batch1.md`；
  2. 完善 `docs/ablation_experiment_plan.md` 与 `docs/project_rules.md`，补齐 GPT 产出物的**标准格式、文件命名、起始题号与存放路径**（`data/eval/` 与 `docs/reviews/`），避免后续批次再次落错目录或格式不统一。
- **质量评估**：首批 10 题质量极高，精准命中 SOW16 vs SOP16 引脚（NC/NRC）与耐压/热阻差异、同封装不同料号（NSI6611ASC vs NSI6651ALC）、Abs Max 边界陷阱、表底脚注 `[1]/[2]` 统计含义及图 7.4/7.5 热降额曲线拒答，具备极强评测区分度。

---

### [2026-11-26] Sprint 1.1 完成 - NSI822x 与 NSI6602 双样本目录路由、OCR 裁表与跨页缝合验收
- **改进动作**：
  - 在 `src/pdf_parser.py` 补充 `PIN_CONFIG` 页 `Figure 1.x` 封装图误框过滤；
  - 在 `src/table_ocr.py` 将 OCR 缓存命中改为按图片哈希（`*_{img_hash}.json`）匹配，确保增删过滤规则时旧缓存 100% 复用；
  - 在 `scripts/run_sprint1_1_pilot.py` 引入 3 并发调用。
- **双样本实测结果（硅基流动 `Qwen/Qwen3-VL-30B-A3B-Instruct`）**：
  1. **`NSI822x_Datasheet.pdf`**：锁定核心页 `16/34`（排除曲线页 `[15, 16]`），裁剪 `25` 张表（过滤 1 个 `Figure` 图框）→ 缝合为 `16` 张逻辑整表（共 `245` 行，跨页缝合 `9` 处，`152` 行继承分组横栏，命中缓存 `25/25` 耗时 `2.0s`）。
  2. **`NSI6602_Datasheet.pdf`**：锁定核心页 `13/34`（排除曲线页 `[10, 11, 12, 13]`），裁剪 `21` 张表（过滤 2 个 `Figure` 图框）→ 缝合为 `16` 张逻辑整表（共 `161` 行，跨页缝合 `5` 处：`p5-6`、`p8-9`、`p16-17`、`p17-18`、`p18-19`，命中缓存 `8/21`，新识别 13 张消耗 `prompt=12,949 / completion=8,709`）。
- **人工抽检发现的 3 个待优化细节（留作 Sprint 1.2 处理）**：
  1. 跨页续表在展平为预览网格时，部分多行合并单元格（如 `NSI822x L08` 的 `Supply current`、`NSI6602 L06` 末行）存在列对齐微偏，但 `ocr_cache/` 中的原始 HTML `<table>` 保留了完整结构；Sprint 1.2 结构化抽取时应直接把缝合后的原始 HTML `<table>` 喂给 `Qwen2.5-72B-Instruct`，而非只喂展平后的粗网格；
  2. `_is_sub_header_banner()` 偶尔将含单一长文本的局部合并行（如 `C=L=15pF`）误判为分组横栏，后续可加“全行 `colspan` 跨满列数”或关键模式白名单收紧判定；
  3. `NSI6602 L12_p19` 为 0 行（安全限值曲线图被 `find_tables` 误抓），可在 `table_ocr` 过滤空表。
- **下一步**：进入 Sprint 1.2（升级四层多变体 SQLite Schema + `Pint` 单位/修饰词归一化 + 9 份手册入库）。

---

### [2026-11-26] Sprint 1.2a 阶段存档（暂停点）
- **已完成资产**：
  1. **双批 GPT 独立黄金评测集全部校验落盘**：`data/eval/golden_qa_batch1.json`（Q01–Q10）与 `data/eval/golden_qa_batch2.json`（Q11–Q20），共 20 题 / 80 条原子声明，覆盖全部目标型号与题型；
  2. **Sprint 1.2a 四层多变体数据库与抽取代码编写并通过验收**（17 个 `.py` 文件 `py_compile OK`，`unittest` 8/8 PASS）：`src/schemas.py`、`src/unit_normalizer.py`、`src/db.py`、`src/extractor.py`、`scripts/ingest_sql.py` 及 3 个单测文件（`test_db_safety.py`、`test_table_stitching.py`、`test_unit_normalizer.py`）；
  3. **已有计算缓存安全保留在本地**：`data/processed/ocr_cache/`（47+ 张表，`NSI822x` 与 `NSI6602` 全部已缓存）及 `data/processed/extract_cache/`（`NSI822x` 前 7 份抽取缓存：`doc_variants`、`L01`–`L06`）。
- **试跑发现并已定位根因的 2 个待修点（下次恢复优先修复）**：
  1. **超长表 JSON 截断与超时防护**：`NSI822x L07/L08/L09`（各 40 行）与 `NSI6602 L06/L08`（29/33 行）单次输出超 `max_tokens=4096` 导致 JSON 截断（实测报错 `Unterminated string starting at: line 419 column 9 (char 11394)`），且 `OpenAI()` 未设 `timeout`、脚本缺少 `flush=True` 逐表实时进度；方案：加 `timeout=90.0`、在 `src/extractor.py` 对大 HTML 表按行分块抽取（保留表头与上下文）并跳过 0 行空表（如 `NSI6602 L12_p19`）、加逐表进度日志；
  2. **`NSI6602` 引脚表未命中裁图**：`detect_table_crops()` 在 `NSI6602` 第 3–4 页未产出 `PIN_CONFIG` 裁图，下次开工先排查其引脚表定位/过滤条件，确保 `NSI6602` 引脚定义（含 SOW16/SOP16 差异）完整入库。
- **下次恢复入口**：修复以上 2 处 → 重跑 `scripts/ingest_sql.py --files NSI822x_Datasheet.pdf NSI6602_Datasheet.pdf`（命中全部已有缓存，约 2~3 分钟入库）→ 抽检 `data/processed/chips.db` → 将 `src/db.py` + `src/schemas.py` 交 GPT 盲审（模板 B）后再跑 Sprint 1.2b 全量 9 份入库。

---

### [2026-11-26] Sprint 1.2a 终验收完成 — 两份高难手册四层 SQLite 入库与 4 项工程排障复盘
- **阶段目标**：打通 `目录路由 → VL OCR 裁表缝合 → LLM 结构化抽取 → Pint SI 归一化 → 四层 SQLite` 全链路，完成 `NSI822x` 与 `NSI6602` 两份高复杂度样板手册入库与精度硬指标抽检。
- **依次定位并解决的 5 个真实工程问题（高价值面试复盘素材）**：
  1. **跨节表标题归类漂移**：`NSI6602` 第 5 页同时存在 `Table 1.1 Pin Configuration`（上方）与 `2. Absolute Maximum Ratings`（下方），原正则仅认编号章节、未认 `Table X.Y` 标题，导致引脚表漏归为极限值；在 `src/pdf_parser.py` 补充按位置排序的 `Table \d+` 标题识别规则后精准分桶。
  2. **超长表 4096 截断与高延迟超时**：`NSI822x` `L07/L08/L09`（40 行）与 `NSI6602` `Table 1.1`（4 封装 × 16 引脚）触发 JSON 截断，且原 `Qwen/Qwen2.5-72B-Instruct` 在硅基流动生成速率偏慢（实测 10 行耗 64.87s）。经 3 模型同题测速后切换为 **`Qwen/Qwen3-30B-A3B-Instruct-2507`**（实测 `37.8 tok/s`），并设计 **`split_html_fragments_into_chunks()` 按行分块（保留多行表头与分组横栏）+ 紧凑单行短键 JSON 协议（单条参数耗 Token 降低 ~65%）+ 150s 超时与截断硬拦截**，彻底消灭截断与超时。
  3. **枚举占位符字面照抄 Bug**：Prompt 示例写出 `"sl":"FAMILY|SUB_MODEL|PACKAGE|MPN"` 导致模型原样复制，409 条记录全被兜底回 `FAMILY / ALL`；改为合法单值真示例 + 明确枚举禁令并新增 `expand_scope_values()` 确定性拆分合写封装（如 `SOW16/14 → SOW16 + SOW14`）。
  4. **多列 HTML 与 `/` 空白列数错位**：`NSI6602` 引脚表 `<td>/</td><td>/</td><td>12</td><td>/</td>` 被模型数错 1 列（`Pin 12 NRC` 错归 `SOW16`）、`NSI822x` 双行子型号表头 `NSI8220W/8221W/8222W + PIN NO.` 被覆盖；在 `src/extractor.py` 新增 **`render_aligned_table_text()` 确定性二维网格展开与「列名=值」对齐视图**，彻底根除跨列/错列问题。
  5. **单位边界兜底**：在 `src/unit_normalizer.py` 补充 `VPEAK -> V (peak)` 与 OCR 欧姆误字 `kQ -> kohm` 的兼容性。
- **终验收实测结果（`unittest` 11/11 PASS；`chips.db` 只读抽检 7 项硬指标全部通过）**：
  - **四层库总计**：`documents=2`、`part_variants=35`（`NSI822x=23` + `NSI6602=12`）、`spec_parameters=444`（`NSI822x=231 [FAMILY=52, PACKAGE=21, SUB_MODEL=158]` + `NSI6602=213 [FAMILY=50, PACKAGE=109, SUB_MODEL=54]`）、`pin_definitions=76`（`NSI822x=24` + `NSI6602=52`）；
  - **核心精度核验全过**：
    1. `NSI822x VDD` 推荐工作范围（`2.5~5.5 V`）与绝对极限（`-0.5~6.5 V`）物理隔离，`resolve_variant_specs(exclude_abs_max=True)` 0 泄露；
    2. `NSI6602` 热阻 `RJA` 按封装精准分离：`LGA13=209.5`、`SOP16=150.5`、`SOW14=97.0`、`SOW16=97.0`（`degC/W`）；
    3. `NSI6602` 隔离耐压 `VISO` 按封装精准分离：`LGA13=2500`、`SOP16=3000`、`SOW14=5700`、`SOW16=5700`（`si_unit='V'`, `value_qualifier='rms'`）；
    4. `NSI6602` 子型号供电 `VDDA/VDDB` 按子型号精准分离：`NSI6602A=7~25V`、`NSI6602B=9.4~25V`、`NSI6602C=14.2~25V`；
    5. `NSI6602` 引脚 `Pin 12` 精准对齐：`SOP16 Pin 12=NRC`、`SOP16 Pin 7,13=NC`、`SOW16 Pin 7,12,13=NC`、`SOW14 Pin 12=GNDA`、`LGA13 Pin 12=OUTA`；`NSI8220W/8221W/8222W` 各自 8 个引脚 100% 匹配通道反转差异；
    6. `VPEAK`/`V,PEAK` 与 `kΩ`/`kQ` 全部正确转为 `V (peak)` 与 `ohm`。
- **下一步**：① 先由 GPT 使用盲审模板 B 独立审查 `src/db.py` + `src/schemas.py`（结果保存至 `docs/reviews/review_sprint1_2_schema.md`）；② 合入有效建议后启动 Sprint 1.2b（全量 9 份手册入库 `chips.db`）。

---

### [2026-11-27] GPT 盲审批判性核查与四项核心加固（零成本复验通过）
- **决策 / 核查结果**：对 `docs/reviews/review_sprint1_2_schema.md` 的 14 条建议结合全链路源码与纳芯微真实数据做独立核查后，确立**“采纳 4 项真问题 + 明确驳回误伤/过度设计项”**策略（并固化为全局行为规则 `~/.gemini/config/AGENTS.md` 与 `docs/project_rules.md` 第五节条款）：
  - **驳回（不改）**：① 驳回 P0-5（未解脚注踢出选型）——`NSI6602` 热阻表第 6 页带 `(1)/(2)/(3)`、脚注正文在第 7 页，照做会误踢真实热阻；② 驳回 P0-4（模型层重跑 Pint）与 P1-1 写入口标题重校验——上游 `unit_normalizer.py` 与 `extractor.py` 已有单一入口校验，重复校验反而误伤 `*VDD`/`mm`/`pC`；③ 驳回 P1-5 后半段（按变体表强卡 `scope_value`）——会误杀 `NSI8220-DSPR` 等带后缀实测分组；④ 驳回 P2-3 数据库版本号迁移（单人短周期过度工程）。
  - **采纳落盘（4 项轻量加固）**：
    1. **单事务原子替换（P0-2 + P1-2 + P2-1）**：`db.py` 新增 `replace_document_bundle()` 在单连接单事务内级联重写入库，拦截 `doc_sha256` 变更静默覆盖与跨文档 MPN 冲突；
    2. **合并键防双电源域覆盖（P0-3）**：`resolve_variant_specs()` 合并键纳入 `param_symbol`（防止 `VDD1`/`VDD2` 互相覆盖），`SpecParameter` 强校验 `FAMILY -> ALL` 并按 `sort_keys=True` 规范化 `test_conditions`；
    3. **子型号与封装同级冲突保留（P0-1）**：将 `SUB_MODEL` 与 `PACKAGE` 设为同优先级（`FAMILY < SUB_MODEL = PACKAGE < MPN`），同级异值均保留并标记 `conflict=True`，仅明确 `MPN` 行消解冲突；
    4. **原子物理引脚拆单脚 + 精确筛选与查询上限（P1-3 + P1-1 + P2-2）**：`extractor.py` 新增 `expand_pin_numbers()` 将 `"7,12,13"` 拆分为 `"7"`/`"12"`/`"13"`；`resolve_variant_specs()` 支持 `categories` 精确筛选，`execute_readonly_query()` 默认 `max_rows=500`。
- **零成本验证结果**：17 个 `.py` `py_compile OK`；`unittest` **14/14 PASS**（含回滚、哈希保护、跨文档冲突、`VDD1/VDD2`、冲突保留与消解、拆脚等对抗测试）；`ingest_sql.py` **100% 命中本地缓存（0 Token 消耗，`NSI822x` `2.6s`、`NSI6602` `1.9s`）**重建 `chips.db`，实测 `SELECT ... WHERE pin_number='12'` 精准返回 `LGA13=OUTA`、`SOP16=NRC`、`SOW14=GNDA`、`SOW16=NC`。
- **下一步**：启动 Sprint 1.2b，全量入库剩余 7 份纳芯微 PDF。

---

### [2026-11-27] Sprint 1.2b 完成 — 全部 9 份纳芯微 Datasheet 四层入库与全库终验
- **起飞前体检与路由修复**：全库 9 份 PDF 起飞体检发现 `NSM2013` 目录第 4 节 `Isolation Characteristics` 与 5.1~5.13 节各量程子型号 `Characteristics` 被归为 `OTHER`（仅路由 2 页）、`NSI66x1A_NSI6611` 的 `6.3 Typical Characteristics` 未排除。在 `src/pdf_parser.py` 补充 `isolation characteristics`、`regulatory information`、`(common|[\w-]+) characteristics` 与 `Typical Characteristics / Wave` 曲线/波形识别后，`NSM2013` 路由精准恢复至 `16` 个核心页 / `19` 张表，`unittest` 全绿（**15/15 PASS**）。
- **全量 9 份四层入库实测统计（`chips.db`）**：
  | 文档 (`doc_id`) | 品类 | 版本 | 变体 (`part_variants`) | 参数 (`spec_parameters`) | 引脚 (`pin_definitions`) | 本轮耗时 |
  | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
  | `NSI1042-Q1_Datasheet` | Isolated CAN Transceiver | 1.1 | 2 | 140 | 16 | 200.7s |
  | `NSI1300_Datasheet` | Isolated Amplifier | 1.6 | 2 | 127 | 8 | 221.2s |
  | `NSI1311_Datasheet` | Isolated Amplifier | 1.8 | 1 | 84 | 8 | 207.6s |
  | `NSI6601_Datasheet` | Isolated Gate Driver | 1.3 | 4 | 118 | 8 | 194.0s |
  | `NSI6602_Datasheet` | Isolated Gate Driver | 1.8 | 12 | 210 | 59 | 3.4s (缓存) |
  | `NSI66x1A_NSI6611_Datasheet` | Isolated Gate Driver | 1.1 | 3 | 117 | 44 | 272.6s |
  | `NSI822x_Datasheet` | Dual-Channel Digital Isolators | 2.0 | 23 | 251 | 24 | 35.7s (增量2表) |
  | `NSI824x_Datasheet` | Digital Isolator | 1.7 | 18 | 295 | 46 | 651.4s |
  | `NSM2013_Datasheet` | Current Sensor | 1.1 | 12 | 215 | 10 | 476.3s |
  | **合计（9 份全满）** | — | — | **77** | **1,557** | **223** | **0 漏页/0 报错** |
- **全库只读终验结论**：
  - Zero-count 异常文档 `[]`（9 份全部变体/参数/引脚非空）；
  - 全库 77 个料号调用 `resolve_variant_specs(exclude_abs_max=True)`，**绝对极限值泄露数为 `0`**；
  - `NSM2013` 成功拆出 12 个量程子型号及各子型号独立的 `I_pr`、`sens`、`vqvo`、`e_sens` 参数；
  - *抽检附注（诚实留痕）*：`NSI66x1A_NSI6611` 已完整抽全 3 个子型号（`NSI6611ASC/NSI6651ALC/NSI6651ASC`）的 44 条引脚及 Pin 1/4/6 差异，不过模型将子型号名填入 `package_code`（`sub_model='ALL'`），后续 Phase 2 查询或 Sprint 2.2 联调时注意统一按 `(sub_model, package_code)` 兼容过滤或轻量清洗即可。
- **下一步**：Phase 1 结构化建库收官，下一步启动 **Sprint 2.1（构建 V1 纯 RAG 与 V2 混合检索+重排知识库 `src/rag_store.py` 与 `scripts/ingest_rag.py`）**。

---

### [2026-11-27] Sprint 2.1 完成 — V1（纯 RAG）与 V2（Markdown + BM25/Dense RRF + Rerank）基线入库与冒烟对比
- **模块交付**：新建 `src/rag_store.py`、`scripts/ingest_rag.py` 与 `tests/test_rag_store.py`，与 `chips.db` 完全解耦，确保消融基线公平独立。
- **全量 9 份 ChromaDB 入库实测（`BAAI/bge-m3` 1024 维 + `< 4,000` Token 硬守卫）**：
  - **`datasheets_v1`（固定滑窗 2200 字符 / 20% 重叠）**：共 `184` 块，单块最大 `687` Token；
  - **`datasheets_v2`（`pymupdf4llm` 按页按节 Markdown + 锚点）**：共 `662` 块，单块最大 `1,092` Token（全部远低于 `4,000` Rerank 上限，0 超限报错）；
  - 全库双索引 `Embedding` 总消耗 `275,485` tokens（9 份全部跑完约 `76s`）；离线单测 **19/19 PASS**。
- **V1 vs V2 三题实测冒烟对比（揭示真实增益与残余瓶颈）**：
  1. **Q1（`NSi6602 SOP16` 耐压与热阻）**：V1 漏掉 P6 热阻且页码为模糊区间（`P17-18`/`P30-34`），Prompt 消耗 `6,033` tokens；**V2（`rerank=True`）精准命中 `NSI6602_Datasheet.pdf:P6` 与 `P1`**，准确答出 `3000 Vrms` 与 `150.5 °C/W`，Prompt Token 降至 `3,437`（节省 ~43%）。
  2. **Q2（`NSi8220` 推荐工作电压 vs `6.0V`）**：暴露了**纯文本混合检索的真实天花板（E3/E4）**——V2 检索结果中 `NSI822x` 第 6–11 页重复电气表片段抢占了 Top-6 名额，反而把第 4 页《Recommended Operating Conditions》与《Absolute Maximum Ratings》挤出窗口；这也从实测角度印证了 Sprint 2.2 引入 **V3 神经符号 SQL 隔离查询** 的必要性。
  3. **Q3（`NSM2013 50A` 料号与灵敏度）**：V2 精准召回 `P13`（`NSM2013-50B5F-DSWR`）与 `P14`（`NSM2013-50B5F-DSWR6`），但出现模型照抄提示词中 `[文件名, P.13]` 占位字样的轻微瑕疵，将在 Sprint 2.2 后置引用核验器中统一规范校验。
- **下一步**：启动 **Sprint 2.2**，编写 `src/text2sql.py`、`src/verifier.py` 并升级 `src/retriever.py`，落地 V3 神经符号引擎与五道防幻觉护栏。

---

### [2026-11-27] Sprint 2.2 完成 — V3 神经符号引擎与五道防幻觉护栏端到端打通
- **核心模块交付**：
  1. `src/text2sql.py`：结构化意图与约束 JSON 抽取（`QueryPlan`）→ `Pint` SI 单位换算 → 定向参数化 SQL / 跨库多约束动态 Text-to-SQL（带最多 2 次报错/零结果自纠错）+ 独立 `fetch_safety_margin_card()`（物理隔离 `ABSOLUTE_MAX_RATING`）；
  2. `src/verifier.py`：零额外 Token 后置引用核验器（拦截 `[文件名, P.X]` 字面占位符、越界/未召回页码、捏造完整 MPN）；
  3. `src/retriever.py`：升级 `answer_v3()` 与前端统一入口 `query_assistant()`，串联“SQL 事实 + 安全裕量卡片 + V2 混合检索补充 + 曲线强拒答 + 后置核验自修正”。
- **单测与 4 道陷阱题端到端实测**：
  - `py_compile` 23 个文件全部通过；离线与库内单元测试 **22/22 PASS**（7.83s）。
  - **T1（`NSi8220` 6.0V 极限值陷阱）**：18.16s，`verifier passed=True`，明确给出推荐 `2.5~5.5V` vs 极限 `-0.5~6.5V`（安全卡片 8 条），准确拒判长期 6.0V 运行；
  - **T2（`NSi6602` SOP16 vs SOW16 耐压/热阻/Pin 12）**：72.68s，`verifier passed=True`，准确给出 `3000 vs 5700 Vrms`、`150.5 vs 97.0 °C/W`、`Pin 12: SOP16=NRC vs SOW16=NC`；
  - **T3（跨全库多约束筛选）**：72.49s，`sql_retries=0`，`verifier passed=True`，动态 SQL 跨 `NSI6601`/`NSI6602`/`NSI66x1A_NSI6611` 精准筛出全部 11 颗 `5.7kVrms / -40~125℃` 隔离门极驱动器料号并排除 `LGA13/SOP16/NSI1300`；
  - **T4（热降额曲线图拒答 — PDSA 快速修洞）**：首轮实测虽然 `intent=curve_or_graph`，但因把 `P.19` 的 `TA=25℃` 限值表（`830 mW`）一并喂给了综合 LLM，导致模型错误把 `830 mW` 答作 `105℃` 数值，且 `resolve_target_docs` 前缀匹配从 `NSI6602` 漏串了 `NSI6601`。立即修补两处（`asks_curve_reading=True` 时剥离数值表并启用专用强拒答 Prompt；仅在精确/家族名未命中时触发前 6 位兜底）后复测：**耗时降至 9.41s，严格拒答 `105℃` 曲线坐标读数，精准指引 `[NSI6602_Datasheet.pdf, P.19]`（Figure 7.3），`sources` 零串库，`verifier passed=True`**。
- **下一步**：进入 Phase 3 — **Sprint 3.1**（合并校准 `data/eval/golden_qa_batch1.json` + `batch2.json` 为 20 题 `golden_qa_all.json`，编写评测脚本完成 V1 / V2 / V3 消融实验与 E1–E8 归因报告）。

---

### [2026-11-27] Sprint 3.1 完成 — 20 题 80 声明跨模型盲审消融实验与 PDCA 闭环（V3.1 达到 85.0% 忠实度）
- **评测集与盲审基建交付**：
  1. 合并并经 `pymupdf` 原文页码校准生成 [`data/eval/golden_qa_all.json`](file:///D:/progg/chip-datasheet-assistant/data/eval/golden_qa_all.json)（**20 题 / 80 条原子声明**，覆盖 6 类高风险硬件工程场景）；
  2. 完成 [`scripts/evaluate.py`](file:///D:/progg/chip-datasheet-assistant/scripts/evaluate.py)（4 维指标聚合、E1–E8 自动归因、断点续传缓存、跨家族盲审裁判 `deepseek-ai/DeepSeek-V3` 对比被测模型 `Qwen/Qwen3-30B-A3B-Instruct-2507`）与离线单测 [`tests/test_evaluate_metrics.py`](file:///D:/progg/chip-datasheet-assistant/tests/test_evaluate_metrics.py)；
  3. 修复评测并发压测暴露的 ChromaDB 与 BM25 单例初始化线程竞态（`src/rag_store.py` 与 `src/retriever.py` 加锁保护）。
- **首轮实测（V3.0）与 PDCA 根因定位**：
  - V1 / V2 / V3.0 完整 60 次评测跑通，虽然 V3.0 `Exact 4/4` 从 V2 的 `50.0%` 升至 `60.0%`、`VarBleed=0.0%`，但“单器件精细参数查询”由 V2 的 `75.0%` 倒退至 `37.5%`。
  - 逐例核查发现 3 个严格通用的工程漏洞（无任何测试集特化硬编码）：① `Q11` 因出现“示波器”触发 LLM 误设 `asks_curve_reading=True` 导致 SQL 表被剥离；② `Q12` 因 LLM 置 `need_rag_context=False` 跳过混合检索而丢失引脚模式段落；③ `_score_spec_relevance` 忽视 `test_conditions`/`scope_value`/`footnote_text` 且多文档查询未按 `doc_id` 分配配额，同时 Verifier 对 `NSI6602-SOW16` 封装简写误报虚构型号。
- **V3.1 通用修复与复测验证（全部 24 项单测 PASS + 20 题复测收官）**：
  1. [`src/text2sql.py`](file:///D:/progg/chip-datasheet-assistant/src/text2sql.py)：新增 `_EXPLICIT_CURVE_CUE_RE` 二次约束防误触发曲线拒答；增强条件与范围相关性打分并在多 doc 时按 `doc_id` 均衡配额（`max(28, 96 // len(target_docs))`）。
  2. [`src/retriever.py`](file:///D:/progg/chip-datasheet-assistant/src/retriever.py)：将 V2 混合检索改为全路径互补调用（单 doc `top_n=5`，2~4 doc 逐 doc `top_n=3` 合并去重），SQL 切片提升至 `80`。
  3. [`src/verifier.py`](file:///D:/progg/chip-datasheet-assistant/src/verifier.py)：豁免 `-(?:SOP|SOW|SSOP|LGA|QFN|DFN)\d+$` 封装简写，消除假阳性误报，并在 [`tests/test_v3_engine.py`](file:///D:/progg/chip-datasheet-assistant/tests/test_v3_engine.py) 固化回归测试（`24 tests in 8.522s -> OK`）。
  4. **最终实测对照（V1 → V2 → V3.0 → V3.1，详表见 [`docs/evaluation_report.md`](file:///D:/progg/chip-datasheet-assistant/docs/evaluation_report.md)）**：
     - `AtomicFaith`: `53.8%` → `71.2%` → `72.5%` → **`85.0%`**（+31.2 pp vs V1）
     - `Exact 4/4`: `30.0%` → `50.0%` → `60.0%` → **`70.0%`**（14/20 题全对）
     - `AbsMaxConf`: `0.0%` → `5.0%` → `5.0%` → **`0.0%`**（工程红线清零）
     - `GoldPageRec`: `67.9%` → `73.8%` → `80.2%` → **`89.5%`**
     - `VerPass`: `85.0%` → `90.0%` → `95.0%` → **`100.0%` (20/20)**
     - `P50 延时`: `28.654s` → `37.498s` → `39.570s` → `50.402s`（全路径双路互补检索的吞吐代价）
     - `E1–E8 错误总数`: `24`（V1）→ `18`（V2）→ `14`（V3.0）→ **`10`**（V3.1）
- **PDSA 收获**：评测闭环必须坚持“先查通用工程根因、绝不贴题目打补丁（Zero Oracle Leak）”；同时验证了“结构化只读 SQL 负责精准条件与极值隔离 + 无过滤 V2 混合检索负责模式/脚注语义兜底 + 后置零 Token Verifier”是提升复杂芯片问答忠实度最有效架构。
- **下一步**：决定是否先做 `3× Repeat` 统计稳定性校准（`--repeats 3`）或直接进入 **Sprint 3.2**（Streamlit 前端重构、轻量在线演示数据导出、GitHub 开源整理、云端部署与求职简历精修）。

---

### [2026-11-27] Sprint 3.2 完成 — 前端产品化、系统架构图、开源打包与《AI 应用工程师》专属简历交付
- **轻量演示包与双模式前端升级**：
  1. 新建 [`scripts/export_sample_data.py`](file:///D:/progg/chip-datasheet-assistant/scripts/export_sample_data.py)，从真实 `chips.db` 与 `latest_summary.json`/`v3_0_baseline_summary.json` 导出 [`data/processed/sample_chips.json`](file:///D:/progg/chip-datasheet-assistant/data/processed/sample_chips.json)（751.0 KB，含 9 份文档元数据、77 颗料号、核心 SI 参数、V1→V3.1 消融汇总与 5 道高风险真题完整对照）；
  2. 扩展 [`src/retriever.py`](file:///D:/progg/chip-datasheet-assistant/src/retriever.py) `query_assistant` 支持 `version`（V1/V2/V3）与外部密钥透传，并重写 [`app.py`](file:///D:/progg/chip-datasheet-assistant/app.py) 为 4 标签页交互界面（真题对比 + 实时问答 + 安全裕量告警卡片、77 料号筛选对比矩阵 + UTF-8-SIG CSV 导出、消融实验看板、新 PDF TOC 路由预览），实现“本地全栈 / 云端零密钥”无感切换。
- **架构图与开源文档同步**：
  1. 新建 [`scripts/build_architecture_diagram.py`](file:///D:/progg/chip-datasheet-assistant/scripts/build_architecture_diagram.py)，通过 Edge Headless 2× 缩放生成高清系统架构图 [`docs/architecture.png`](file:///D:/progg/chip-datasheet-assistant/docs/architecture.png)；
  2. 重写 [`README.md`](file:///D:/progg/chip-datasheet-assistant/README.md)，修正早期百炼占位符描述为实际硅基流动模型栈（`Qwen3-30B-A3B` / `Qwen3-VL-30B` / `bge-m3` / `bge-reranker-v2-m3` / `DeepSeek-V3`），嵌入架构图与 V1→V3.1 实测表格及云端部署说明。
- **专项简历交付与全量检查**：
  1. 对照纳芯微《【2027届校招】AI应用工程师(J11348)》JD，在 `C:\Users\yanshiyaoo\Desktop\网申\01-简历成品\` 生成单页 A4 专属简历 `闫世瑶_AI应用工程师_个人简历.html/.pdf`；
  2. 完成全量 `py_compile`、`unittest`、`AppTest` 渲染自检与 `.gitignore` 隐私/版权安全审计，仓库处于可随时一键推送 GitHub 与部署 Streamlit Community Cloud 的就绪状态。

---

### [2026-11-27] 产品化重构 — 对标行业标杆完成前后台分离、RBAC 权限隔离与 PDF 原页预览
- **产品反思与外部对标**：对标 TI / ADI / DigiKey / 立创的工程师选型交互习惯，以及 Dify / RAGFlow / FastGPT 的企业级前后台解耦、RBAC 密级隔离与原文可视化核验范式，沉淀 [`docs/product_architecture_v4.md`](file:///D:/progg/chip-datasheet-assistant/docs/product_architecture_v4.md)。
- **架构落地交付**：
  1. [`src/access_control.py`](file:///D:/progg/chip-datasheet-assistant/src/access_control.py) & [`src/retriever.py`](file:///D:/progg/chip-datasheet-assistant/src/retriever.py)：实现三类角色（`guest` / `internal_fae` / `admin`）、文档密级策略（`PUBLIC` / `INTERNAL`）的检索前物理拦截（覆盖 SQL 行、RAG 分块与对比矩阵）以及 60 秒滑动窗口限流；
  2. [`app.py`](file:///D:/progg/chip-datasheet-assistant/app.py)：彻底隐藏前台开发者噪音（仅保留选型问答与对比矩阵，新增引用页码高清 PDF 原页渲染预览与 👍/👎 反馈），并将审计日志、密级策略管理、引擎对比实验室与安全配置收拢至口令鉴权后的 4 标签页管理员后台。

---

## 四、 后续阶段迭代记录模板（Phase 1 ~ Phase 3 持续追加）

> 后续每完成一个核心里程碑、每解决一个典型 Bug 或 Bad Case，均按以下格式追加记录：

```markdown
### [YYYY-MM-DD] Phase X - 主题简述
- **决策 / 遇到的问题**：
- **根因分析**：
- **采取方案**：
- **验证结果（含真实数字/测试结论）**：
- **PDSA 收获（固化为哪条规则或 Prompt 改进）**：
```

### 2026-12-03 · Q20 量产验收限值核验

复现原首答在末表将典型曲线提升为工作电流保证值。V3 对验收限值请求延迟展示草稿，复核同器件、同参数、适用工况的原文保证依据；自动修订后使用相同核验流程。已离线验证原始误答的拦截，在线复测受向量服务连接失败阻塞。逐题结果见 evaluation_report.md 的 Q20 回放记录。

---

### [2026-12-06] 全链路独立审计与工程纠偏（Git 基线 + 截断/筛选根治 + 评测污染隔离 + BM25 降级）
- **审计发现**：对 11-29 ~ 12-03 改动、前台 20 题人工复核基线与 `query_logs.jsonl` 做全链路核查后，定位出 6 项真实工程问题：① `reviewed_specs.py` 与 `operating_check.py` 存在针对评测题型的硬编码勘误/窄正则捷径，破坏消融实验纯净性；② `target_docs` 非空且 `intent == "screening"` 时跳过确定性 SQL 改走动态 SQL 连续 3 次返回 0 行，叠加 450 行合并上限截断；③ `_call_synthesis()` 写死 `max_tokens=1600` 且未检测 `finish_reason == "length"`，导致 Q06/15/16/17 末尾腰斩仍被标 `passed=True`；④ 单子型号查询未降权被覆盖的 `FAMILY=ALL` 行（Q19）；⑤ `retrieve_v2()` 在 Embedding 网络异常时直接崩溃而非降级本地 BM25，`evaluate.py`/`ingest_sql.py` 未接入 `create_openai_client()` 代理绕过；⑥ 仓库尚无 Git 提交且实验文档仍残留旧百炼口径。
- **采取方案**：
  1. **建本地 Git 基线**：完成密钥与大文件审计后生成首个基线提交 `f4916a7`，并将核心 Bug 修复提交为 `febe118`；
  2. **根治截断与指定候选筛选退化**：`max_tokens` 提至 `3200`、新增 `finish_reason == "length"` 与 `_looks_truncated()` 硬拦截、显式指定候选时强制走按 `doc_id` 逐库拉取与轮询均衡配额、`SUB_MODEL/PACKAGE` 专属行压过被覆盖 `FAMILY=ALL`、收紧综合 Prompt 禁止未经请求的延伸建议；
  3. **剥离评测污染与增加网络弹性**：`replace_document_bundle()` 默认 `apply_manual_errata=False`、`answer_v3()` 新增 `enable_rule_shortcuts=True`（`evaluate.py` 强制传 `False` 并支持 `--db` 隔离评测库）、`retrieve_v2()` 在 Embedding 异常时自动降级本地 BM25（记录 `dense_fallback`）、`evaluate.py` 与 `ingest_sql.py` 统一改用 `create_openai_client()`，并同步更新 `ablation_experiment_plan.md` 与 `implementation_plan.md`。
- **验证结果**：本地编译检查通过，全量离线单元测试 **57/57 PASS**（零跳过、零失败）；纯净自动在线复测（`chips_auto_eval.db`，`apply_manual_errata=False`，`enable_rule_shortcuts=False`）实测：`AtomicFaith=90.0% (72/80)`、`Exact 4/4=80.0% (16/20)`、`AbsMaxConf=0.0%`、`VarBleed=0.0%`、`AbstAcc=100.0%`、`GoldPageRec=90.5%`、`VerPass=100.0%`、`P50=32.474s`、`E1–E8 总错误=6`（详表与残余 4 题剖析见 `docs/evaluation_report.md`）。

### 2026-12-09 · NSI824x 两侧电流预算网页验收

从 NSI824x 原厂 PDF（EN 1.7）重建独立 SQLite 库，入库 18 个料号、268 条规格和 67 条引脚记录。关闭人工勘误，复用已有的 29 个 OCR 缓存。用桌面 Edge 在同一会话连续提问，逐侧核对网页和下载简报中的典型值、最大值、工况与行页码。原表第 7 页给出双侧 3.3 V ±10% 和典型条件 25 °C，以下有数值的记录均位于第 8 页。

| 顺序 | 料号与工况 | IDD1 典型 / 最大（mA） | IDD2 典型 / 最大（mA） | 简报 |
|---|---|---|---|---|
| 1 | NSI8241N0-DSPNR，100 Mbps，15 pF | 6.55 / 9.825 | 10.85 / 20.31 | 浏览器下载后逐行核对 |
| 2 | 仅降至 10 Mbps | 3.47 / 5.205 | 3.56 / 5.34 | 下载接口正文与网页一致 |
| 3 | 仅改为 17 pF | 待核对 | 待核对 | 网页无导出入口，下载接口返回 404 |
| 4 | 恢复 15 pF | 3.47 / 5.205 | 3.56 / 5.34 | 保留 10 Mbps，下载接口正文与网页一致 |
| 5 | NSI8242N0-DSPNR，1 Mbps，15 pF | 2.97 / 4.455 | 2.97 / 4.455 | 下载接口正文与网页一致 |

实际点击引用后，PDF 侧栏定位到第 8 页电流表。重启验收服务后，原会话恢复并完成第 4 轮；第 5 轮结束后刷新页面，历史回答与导出链接保留。现有 73 项单元测试通过。本次结论覆盖表中两个料号与所列工况。12 月 8 日实测中首轮错误的 100 Mbps 预算与对应简报应作废。

### 2026-12-09 · 核验文案、追问简报与首页目录

双侧电流预算在网页与简报共用本轮工况、原表符号和 Typ/Max 两列。能从 PDF 物理表格复核的行显示“已匹配原表行列”，引用分别定位条件表头和数值行。只有页码依据的回答显示“已定位原页”，缺少核验记录的历史回答禁用简报导出。首页按可见手册生成示例。

使用独立验收库和在线问答接口连续测试了 100 Mbps、降到 10 Mbps、改为 17 pF、恢复 15 pF 和切换到 NSI8242 五轮，四份可导出的简报均包含当轮回答。恢复负载后，17 pF 仅出现在变更记录中。另在数据库副本删除 IDD2 最大值，确认保留其典型值并拦截导出；省略负载后仅补答 15 pF 能恢复预算。桌面浏览器实测单册首页、实际提交、两行表格、双页引用入口及展开的原表行摘录。自动回归包含缺核验字段的旧会话、原表和库中最大值不一致、空库及无可见手册的情况。逐列匹配的实际验证范围为 NSI824x 的上述供电电流场景。

### 2026-12-10 · 分侧供电与证据等级验收

复现了两种错误预算：仅填 VDD1 时系统自行补齐 VDD2，只改 VDD2 时又覆盖了 VDD1。现分别保存两侧电压。缺一侧时询问具体电源域，两侧电压不同则提示等电压表的适用限制。其后的速率和负载追问沿用各自已明确的数值。

独立 SQLite 副本上，在线网页问答接口连续 8 轮通过。缺 VDD2、两侧异压以及恢复电压后负载仍为 17 pF 的轮次均禁止导出，简报接口返回 404。恢复双侧 3.3 V、10 Mbps、15 pF 后，NSI8241N0-DSPNR 重新匹配原表行列并能导出。跨手册验证 NSI8220N0-DSPR 时，第 8 页给出 IDD1 典型/最大 1.87/2.52 mA、IDD2 典型/最大 8.76/11.83 mA；网页标注“已定位原页”，导出的简报与当轮回答一致。回归测试 78 项全部通过。

### 2026-12-11 · 工程师任务用时验收方案（待真人试用）

分别用系统和原厂 PDF 完成下列录入任务。从看到题目开始计时，到提交最后一个值并注明依据页结束。记录总时间、首次提交是否全对、误填的电源域或列、翻页次数。两组先后顺序交叉安排，用不同料号或对等工况，避免第二次直接凭记忆填表。自动回归和模拟点击单独记录。

| 任务 | 验收时检查 |
|---|---|
| 分别录入两个电源域的交流 PSRR，再将其中一侧改为直流 | 域、符号、Typ、测试条件、实际数据页、折算端 |
| 修改双侧电流预算的速率，再改到手册没有的负载 | 未修改的供电与负载是否保留，缺依据时是否停止录数 |
| 将一个器件的电源边界作为另一器件的故障输入 | 故障点、推荐限值、绝对限值及能否保证正常工作 |


---

### [2026-12-14] V3.3 纯净消融复测与物理表直读全库验证
- **改动**：① `src/current_tables.py` 支持 `NSI8221-DSPR / NSI8222-DSPR` 斜杠合写子型号横栏，`NSI822x` 5V/3.3V/2.5V 共 180 条供电电流表全部转为 PDF 物理单元格直读（0 Token，0.5~0.8s）；② `src/extractor.py` 与 `scripts/ingest_sql.py` 对普通 VL-OCR 左移列改为提示警告而非中断全库入库，顺利完成全部 9 份手册零人工勘误重建 `chips_auto_eval.db`；③ `src/verifier.py` 新增通用动态频率/速率量产验收守卫，并把 `psrr_evidence()` 与 `same_voltage_bus_limits()` 严格收进 `enable_rule_shortcuts` 隔离开关。
- **纯净自动消融实测结果（`chips_auto_eval.db`, `apply_manual_errata=False`, `enable_rule_shortcuts=False`）**：
  - `AtomicFaith = 91.2% (73/80)`（历史新高，较 V3.2 `+1.2 pp`）、`Exact 4/4 = 75.0% (15/20)`、`AbsMaxConf = 0.0%`、`VarBleed = 0.0%`、`AbstAcc = 100.0%`、`GoldPageRec = 91.5%`、`VerPass = 100.0% (20/20)`；
  - `P50 延时 = 19.507s`（较 V3.2 `32.474s` 下降 **40.0%**，快于 V1 `28.654s` 与 V2 `37.498s`），平均输出 Token 由 `1453.4` 降至 `507.6`（**-65.1%**）；
  - `Q01`（`0/4 → 4/4`）与 `Q19`（`3/4 → 4/4`）在零人工勘误、零捷径下均实现满分，`E7`（模型读错/算错）清零；残余短板集中在 `Q05`（`NSI6602` P.6 OCR 左移）、`Q14`（极简模式漏列 `SOP8` 旧值）、`Q16`、`Q17`（3/4）与 `Q20`（严格拒给保证上限）。
