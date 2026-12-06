# 芯片 Datasheet 智能解析与选型助手 — 分步实施计划（短平快 Sprint 清单）

> 执行原则：**小步快跑、每步可验收、先冒烟后批量、每次只推进 1 个明确 Sprint 并汇报结果**。  
> 模型与平台：硅基流动（SiliconFlow OpenAI 兼容接口：`Qwen/Qwen3-30B-A3B-Instruct-2507`、`Qwen/Qwen3-VL-30B-A3B-Instruct`、`BAAI/bge-m3`、`BAAI/bge-reranker-v2-m3`，Sprint 1.1 由阿里云百炼零改业务代码切换而来）+ 本地 Python 3.10（`.venv`）。  
> 实验协议详见：[ablation_experiment_plan.md](file:///D:/progg/chip-datasheet-assistant/docs/ablation_experiment_plan.md)。

---

## 阶段总览（已完成 Phase 0）

- [x] **Phase 0（已完成）**：建立项目骨架、9 份纳芯微公开 PDF 本地就位、阿里云百炼 `qwen-plus` + `text-embedding-v4` 连通测试通过、`.gitignore` 安全边界验证通过、实验与规范文档定稿。

---

## 后续分步 Sprint 计划（每次只做 1 个 Sprint）

### Sprint 0.5：补充轻量依赖 + 百炼新接口 10 秒冒烟探路
- **输入**：`requirements.txt`、`.env`、`NSI822x_Datasheet.pdf`
- **动作**：
  1. 追加 `pint`、`beautifulsoup4`、`lxml`、`pymupdf4llm`、`rank-bm25` 至 `requirements.txt` 并用 `uv` 装入 `.venv`；
  2. 编写 `scripts/check_v3_apis.py` 实测三项百炼新能力：① `qwen-plus` 非思考模式 + `strict: true` JSON Schema；② `qwen-vl-ocr` 裁剪 `NSI822x` 第 4 页表格转 HTML `<table>`；③ `qwen3-rerank` 接口连通性。
- **验收尺子（DoD）**：5 个库全部可导入；3 个新接口实测返回值格式正确（若某个接口受限立即汇报调整，不盲写后续代码）。
- **协同动作**：同步发出给 GPT 的《独立命题官 Prompt》，开始产出首批纳芯微黄金测试题。

---

### Sprint 1.1：两份高难样本打样（目录路由 + `qwen-vl-ocr` 裁表 + 跨页缝合）
- **输入**：`NSI822x_Datasheet.pdf`（一书多芯跨页）、`NSI6602_Datasheet.pdf`（四封装耐压/引脚分化）
- **动作**：
  1. 完善 `src/pdf_parser.py`（改用 `import pymupdf`）：实现目录路由锁页、去页眉页脚栏序文本生成、`find_tables()` 裁图保存；
  2. 新建 `src/table_ocr.py`：调用 `qwen-vl-ocr` 转 HTML `<table>`，并实现 **4 条跨页与脚注拼接规则**（续表判定拼接、分组横栏状态机、表底脚注绑定、前导工况句继承）。
- **验收尺子（DoD）**：成功输出 `NSI822x` 与 `NSI6602` 缝合后的干净 HTML 逻辑表，人工肉眼核对无跨页丢列名、无脚注失联。

---

### Sprint 1.2：四层多变体 SQLite 升级 + 9 份手册全量结构化入库
- **输入**：`src/schemas.py`、`src/db.py`、全部 9 份 PDF
- **动作**：
  1. 升级 `src/schemas.py` 与 `src/db.py` 为四层 Schema（`documents`、`part_variants`、`spec_parameters`、`pin_definitions`），保留并扩展只读 SQL 安全拦截单测；
  2. 新建 `src/unit_normalizer.py`（基于 `Pint` 的 SI 单位归一化 + `rms/peak/dc/pp` 修饰词剥离）；
  3. 新建 `src/extractor.py` + `scripts/ingest_sql.py`，以 `qwen-plus` 非思考模式 + `strict: true` 将全部 9 份 PDF 抽取入库 `data/processed/chips.db`。
- **验收尺子（DoD）**：9 份手册变体与参数全部入库；单元测试全绿；抽检 `NSI8220/8221` 与 `NSI6602` 四种封装参数与原 PDF 一致。

---

### Sprint 2.1：构建消融对照组 V1（纯 RAG）与 V2（常规混合检索 + 重排）
- **输入**：9 份 PDF、`src/rag_store.py`（新建）
- **动作**：
  1. 实现 **V1**：`PyMuPDF` 固定切块 + `text-embedding-v4` 入 ChromaDB 纯向量问答；
  2. 实现 **V2**：`pymupdf4llm` 按章节切分（`< 4,000` Token 硬守卫）+ `BM25` & 向量 RRF 融合 + `qwen3-rerank` 重排 + 工程化 Prompt。
- **验收尺子（DoD）**：命令行分别用 V1 与 V2 跑通 3~5 条样例提问，确认两套基线可独立调用、均不依赖 V3 SQL 库。

---

### Sprint 2.2：构建 V3 神经符号引擎与五道防幻觉护栏
- **输入**：`chips.db`、V2 混合检索能力
- **动作**：
  1. 新建 `src/text2sql.py`：约束 JSON 抽取 + `Pint` 换算 + 确定性 SQL 生成与只读沙箱执行（报错自动重试最多 2 次）+ 独立 `ABSOLUTE_MAX_RATING` 安全裕量卡片查询；
  2. 新建 `src/verifier.py`：后置引用核验器（校验 MPN、关键数值与 `[P.X]` 页码防越界）；
  3. 升级 `src/retriever.py` 串联 V3 全链路（含图形曲线问题的主动拒答与页码/图号指引）。
- **验收尺子（DoD）**：用陷进题（如 6.0V 供电、SOP16 5kVrms 选型、曲线题）命令行实测全部触发预期护栏；将 Schema 与关键代码交由 GPT 盲审挑刺并修复。

---

### Sprint 3.1：跑通 20~30 题消融实验 + Bad Case 复盘定稿
- **输入**：GPT 独立命题并经人工核验的黄金评测集 JSON、`scripts/evaluate.py`（新建）
- **动作**：
  1. 编写 `scripts/evaluate.py`，物理隔离标准答案防止 Oracle Leak；
  2. 先跑 1 轮冒烟修完明显 Bug，再跑满 **V1 / V2 / V3 × 3 轮**，自动统计四维指标与建库/单次查询成本；
  3. 按 **E1–E8** 归因框架把真实实测数据与复盘表写入 `docs/evaluation_report.md` 和 `README.md`。
- **验收尺子（DoD）**：形成完整真实的 V1 → V2 → V3 消融对比表与 E1–E8 消减分析，零虚构数据。

---

### Sprint 3.2：Streamlit 前端打磨、公网部署与《AI 应用工程师》简历定制
- **输入**：完整 V3 引擎、轻量 `data/processed/sample_chips.json`（从 `chips.db` 导出）
- **动作**：
  1. 完善 `app.py`（多型号参数对比矩阵 + CSV 导出 + 折叠 SQL 与页码原句高亮 + 安全裕量告警卡片 + 上传新 PDF 演示）；
  2. 绘制系统架构图 `docs/architecture.png`、录制 15 秒演示 GIF，提交代码至 GitHub 并部署至 **Streamlit Community Cloud** 获取公网 Demo URL；
  3. *（可选加分）* 用 Dify 复刻简版选型 Workflow 导出 DSL 存入 `docs/`；
  4. 基于真实项目数据、GitHub 地址与在线 URL，在 `网申/01-简历成品/` 生成专属《闫世瑶_AI应用工程师_个人简历》并交给 GPT 做模拟面试演练。

---

### Sprint 3.3：交互体验与业务闭环增强（对标软件杯工业知识检索与 FAE 交付实践）
- **输入**：已完成 Apple HIG 视觉改造与前后台分离的 `app.py`、`src/retriever.py`、`src/text2sql.py`
- **动作（采纳项）**：
  1. **多轮追问与指代消解**：在 `st.session_state` 保留最近 2–3 轮会话上下文，在进入 `QueryPlan` 前执行轻量指代改写（例如把“它换成 SOW16 封装呢？”还原为完整芯片型号与参数上下文），并新增离线单测覆盖多轮改写链路；
  2. **阶段进度反馈与流式输出（Streaming）**：在 `answer_v3()` 与前端查询入口引入分阶段状态回调（`意图与约束抽取 → 只读 SQL 查表 → 混合检索补充 → 合成与 Verifier 核验`），并在最终答案合成阶段启用流式打字机输出，降低长查询等待焦虑；
  3. **一键导出 FAE 选型评估简报**：在前台回答卡片下方增加“导出 FAE 评估简报（Markdown）”按钮，自动汇总工程问题、核心结论、安全裕量警告与 `[文件名, P.X]` 页码溯源，形成可直接粘贴至邮件/飞书文档的标准交付物。
- **明确不采纳与暂缓项（防过度工程）**：
  - *不采纳*：不硬上 Neo4j / GraphRAG（芯片数值条件比对由 4 层 SQLite + `Pint` 精确承载）、不把单人 Python 原型硬拆成 Vue + SpringBoot 微服务；
  - *暂缓*：网页端上传 PDF 自动触发异步全量 VL OCR 入库队列（Celery/Redis），留待企业多人并发版演进。
- **验收尺子（DoD）**：连续两轮指代追问准确命中同一芯片不同封装；流式输出过程无阻塞卡顿；导出简报包含完整安全警示与真实页码；全量 `unittest` 与 `AppTest` 零异常通过。
