# 项目工程规范与协作准则（Project Rules）

> 本文件用于固化本项目的开发边界、数据口径、GitHub 上传规范与 PDCA 迭代纪律，确保后续每一步开发、评测和对外展示都可追溯、不返工、不泄密。

---

## 一、 GitHub 上传边界与安全红线

### 1. 必须上传的内容（工程与文档交付物）
- **核心代码**：`app.py`、`src/`、`scripts/`、`tests/`
- **环境与依赖声明**：`requirements.txt`、`.env.example`、`.gitignore`
- **文档与复盘资产**：`README.md`、`docs/`（架构图、PRD、实施计划、20 题评测集与 Bad Case 复盘表）、`data/datasheets/DOWNLOAD_GUIDE.md`
- **轻量样例数据（Phase 3 启用）**：`data/processed/sample_chips.json`（仅几十 KB，供 Streamlit Cloud 在线演示自动初始化数据库使用）

### 2. 不上传原版芯片 PDF（合规与轻量原则）
- `.gitignore` 已配置忽略 `data/datasheets/*.pdf`：
  1. **尊重原厂版权与合规边界**：公开芯片手册的官方获取途径与下载指引统一记录在 `data/datasheets/DOWNLOAD_GUIDE.md`，不将原厂全套二进制 PDF 打包镜像至个人公开仓库；
  2. **保持仓库轻量化**：避免二进制大文件拖慢克隆与拉取；在线 Demo 通过轻量 `sample_chips.json` + 网页端用户自助上传 PDF 演示完整闭环。

### 3. 绝对禁止上传的内容（安全红线）
- **`.env`**：包含真实 `DASHSCOPE_API_KEY`，严禁进入任何 Git 提交或聊天记录；
- **`.venv/`**、**`__pycache__/`**：本地虚拟环境与编译缓存；
- **`data/processed/*.db`**、**`data/processed/chroma_db/`**：本地生成的数据库与向量库缓存；
- **个人敏感信息**：身份证号、手机号等个人隐私文件禁止出现在代码或文档中。

### 4. 每次 `git push` 前必检命令
```powershell
git status -u
git check-ignore -v .env .venv data/datasheets/NSI822x_Datasheet.pdf
```
必须确认 `.env`、`.venv` 与所有 `*.pdf` 均不在未跟踪/待提交列表中。

---

## 二、 数据解析与参数口径规范

1. **单位强制归一化**：入库 `chips` 表时统一以下标准单位（原始不同单位须在抽取时换算）：
   - 供电电压 `vdd_min_v` / `vdd_max_v`：**V**
   - 静态电流 `quiescent_current_ma`：**mA**（如 `uA` 需除以 `1000`）
   - 隔离耐压 `isolation_rating_kvrms`：**kVrms**（如 `5000 Vrms` 统一记为 `5.0`）
   - 工作温度 `temp_min_c` / `temp_max_c`：**℃**（整数）
2. **区分“绝对最大额定值”与“推荐工作条件”**：
   - 选型筛选字段（`vdd_min_v`、`vdd_max_v`、`temp_min_c`、`temp_max_c`）一律取 **Recommended Operating Conditions**，严禁误用 `Absolute Maximum Ratings` 极限耐受值。
3. **同手册多子型号拆分入库**：
   - 当一份 PDF 涵盖同系列多个型号（如 `NSI822x` 包含 `NSi8220` 与 `NSi8221`，或不同通道方向/隔离等级版本）时，必须按具体型号/关键变体拆分为独立记录入库，避免参数混淆。
4. **强制页码溯源与防幻觉底线**：
   - 结构化字段尽量记录 `FieldEvidence`（`source_file` + `page_number` + 原文片段）；
   - RAG 回答必须标明来源文件名与页码；手册未提及的参数一律留空（`None`/`NULL`）或明确回答“手册未明确提及”，**严禁脑补或编造数据**。
5. **评测指标真实性**：
   - `README.md` 与 `docs/evaluation_report.md` 中的任何准确率、耗时与对比数据，必须由 `scripts/evaluate.py` 真实跑通 20 题测试集后如实填入，未测前统一标注“待实测”。

---

## 三、 代码工程与安全规范

1. **模块职责边界**：
   - `src/config.py`：仅负责路径与环境变量读取；
   - `src/schemas.py`：Pydantic 强类型契约与校验规则；
   - `src/pdf_parser.py`：纯本地 PDF 解析（统一使用 `import pymupdf` 替代已弃用的 `fitz` 接口，配合 `pdfplumber` 抽取表格）；
   - `src/extractor.py`（Phase 1）：调用 LLM 做结构化抽取与单位校验；
   - `src/db.py`：SQLite 建表、写入与**只读安全沙箱**；
   - `src/rag_store.py` / `src/text2sql.py` / `src/retriever.py`（Phase 2）：向量检索、SQL 生成自纠错与意图路由；
   - `app.py`：Streamlit 展示层，不写重型解析或数据库直连逻辑。
2. **SQLite 只读沙箱红线**：
   - 一切动态生成的 SQL 必须经过 `validate_readonly_sql()` 与 SQLite `?mode=ro` 只读连接执行；
   - 仅放行单条 `SELECT` 或 `WITH ... SELECT`，严禁执行写操作、系统表修改或多语句拼接。
3. **每次改动后必跑校验**：
   ```powershell
   .\.venv\Scripts\python.exe -m py_compile app.py src\*.py tests\*.py scripts\*.py
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

---

## 四、 PDCA 迭代协作规矩

1. **P（定尺子）**：每个 Phase 开工前先对齐交付物与验收标准，不盲目写代码；
2. **D（先单点后批量）**：如 Phase 1 先用 `NSI822x_Datasheet.pdf` 单份调优并人工核验字段准确，再批量跑全部 9 份；
3. **C（双版本对照与独立检查）**：保留 **V1（纯 RAG 基线）**、**V2（常规混合检索）** 与 **V3（神经符号创新版）**，用同一套 20~30 题黄金评测集做正交消融对比；
4. **A（复盘固化）**：遇到解析或检索 Bad Case，必须按 **E1–E8** 归因编码和“**现象 → 根因 → 修复措施 → 验证结果**”记录进 `docs/evaluation_report.md`，并把有效规则沉淀回 Prompt 或代码校验层；
5. **研发日志留痕**：关键技术选型、创新点演化、踩坑现象与解法均持续追加记录至 `docs/project_journal.md`，作为工程复盘与面试叙事依据。

---

## 五、 双 AI 班组协作与 V3 技术红线

### 1. 角色排班分工（唯一代码入口原则）
- **主程与本地执行（Antigravity）**：负责读写 `D:\progg` 全部文件、管理 `.venv` 与 Git、编写 `src/` / `app.py` / `scripts/`、执行百炼 API 与单测评测脚本。**禁止两个 AI 同时直接改写同一份源码**，避免版本冲突。
- **独立外脑（GPT 订阅版）**：严格承担“独立性阶梯”中的外部角色：
  1. **独立命题官**：直接读取原始 PDF 独立出 20~30 道黄金评测题与原子声明 JSON（不看推理代码，杜绝 Oracle Leak）；**所有评测集统一存入 `data/eval/`**（纯 JSON 为 `golden_qa_batchN.json`，若整段保存 Markdown 则为 `raw_gpt_batchN.md` 后提取校验为 JSON）；
  2. **最高级盲审官**：对四层 Schema、抽取 Prompt、后置核验器与最终简历进行跨模型挑刺，**盲审意见统一归档至 `docs/reviews/`**；
  3. **模拟面试官**：Phase 3 上线后基于 JD + 简历 + 项目仓库进行多轮模拟深挖追问。
- **主程批判性把关权（防盲从原则）**：外脑（GPT）仅能看到局部交付物与黑盒截面，可能出现误判或过度工程。主程（Antigravity）不得迎合夸赞或照单全收外部意见，必须结合全链路源码与真实手册数据逐条核查，主动向主人给出明确【采纳 / 驳回 / 延后】建议并说明原因。

### 2. V3 核心工程红线
- **非思考模式解耦**：使用 `qwen-plus` 的 `strict: true` JSON Schema 必须锁定非思考模式；Tool-Use 工具路由轮次不强加受限解码，防止静默跳过校验。
- **`qwen3-rerank` 长度守卫**：切块与重排送入的单篇文本必须硬性控制在 `< 4,000` Token 内（单次文档数 `<= 500`）。
- **Abs Max 禁入筛选池**：`ABSOLUTE_MAX_RATING` 禁止参与任何选型达标过滤 SQL，仅在确定候选型号后独立渲染安全裕量卡片。
- **短平快小步节奏**：每次只执行 1 个明确的 Sprint 小步，完成后立即运行校验并向项目主人汇报停顿验收，禁止一口气长时间黑盒推进。
