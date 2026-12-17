# 核验口径与方法（method）

本文说明 `scripts/verify_refs.py` 的判定口径、字段容差、外部数据源与礼貌使用约定。结论是**元数据层面的自动核验**，不替代人工逐条确认。

## 1. 四档判定

| 判定 | 含义 | 触发条件 |
|---|---|---|
| `VERIFIED` | 已匹配到文献，且所有**可比对字段**一致，无撤稿/更新信号 | DOI 命中或检索候选达到阈值，且字段比对无不一致 |
| `FIELD_MISMATCH` | 已匹配到文献，但至少一个可比对字段不一致 | 任何字段 mismatch；`basis` 与 `fields` 列出差异 |
| `NOT_FOUND` | 没有找到可匹配的文献记录 | DOI 查询返回 404，或检索候选最高标题相似度低于候选阈值，或缺少可用检索字段 |
| `RETRACTED_OR_UPDATED` | 文献存在撤稿、关注声明、更正或更新关系 | Crossref 关系/类型/标题前缀，或 OpenAlex `is_retracted=true` |

优先级：`RETRACTED_OR_UPDATED` > `FIELD_MISMATCH` > `VERIFIED`。匹配不到任何记录时才是 `NOT_FOUND`。

离线模式独有：`NO_CACHE`——缓存中缺少该条目的查询键，**未核验**，不属于四档判定，不得解释为 `NOT_FOUND`。

## 2. 匹配流程

1. **有 DOI**：直接请求 Crossref `GET /works/{doi}`。
   - 200 → 用该记录逐字段比对；即使题名完全不同也判 `FIELD_MISMATCH`（DOI 指向了另一篇文献），不能自动替换原文 DOI。
   - 404 → `NOT_FOUND`，依据写"Crossref 未收录该 DOI"。
2. **无 DOI**：用 `题名 + 第一作者姓氏 + 年份 + 期刊/会议` 拼 `query.bibliographic`，请求 Crossref `GET /works?query.bibliographic=...&rows=3`。
   - 对返回候选按标题相似度排序；最高分 ≥ **0.80** 时选为匹配文献并进入字段比对。
   - 最高分 < 0.80（或 0 个候选）→ `NOT_FOUND`，报告附候选列表供人工参考，但不自动新增文献。
   - 未解析出题名且无 DOI → 无法可靠检索，直接 `NOT_FOUND` 并在依据中说明。
3. **撤稿/更新检查**：在得到匹配文献后执行，见第 4 节。

## 3. 字段比对口径

比对前先做归一化。缺字段处理：**原文未提供/未解析出的字段跳过（skipped），不参与判定**，报告会列出"未比对字段"；原文提供了但权威记录缺少的字段按不一致记录，需人工核对。

| 字段 | 提取与归一化 | 一致条件 | 容差/说明 |
|---|---|---|---|
| 标题 | 去 LaTeX/HTML 标签与实体、去首尾空白、去掉 `RETRACTED:`/`WITHDRAWN:`/`Expression of concern:` 等前缀、去重音、转小写、`&`→`and`、非字母数字转空格 | 相似度 ≥ **0.86** | 相似度 = `max(字符序列相似度 SequenceMatcher, 词集合 F1)`，对词序、副标题、标点差异较宽容 |
| 第一作者姓氏 | BibTeX 取 `Last, First` 的 `Last` 或 `First Last` 的最后词（机构作者 `{...}` 保留全名）；文本列表用启发式（`Surname, Initials` / `Initials Surname` / `Surname Initials`） | 归一化后相等；或尾词相同且多出的前缀全部是姓氏助词（van / von / de / der / del / di / da / le / la / bin / al 等） | 只比对**第一作者**，不比对全部作者顺序；`Smith` vs `Smyth` 判不一致 |
| 年份 | 取 4 位年份；文本优先取 `(YYYY)`，否则取最后一个 19xx/20xx | `abs(原文 − Crossref) ≤ 1` | ±1 年容差，覆盖 online/print 年份、跨年卷期差异；差 2 年及以上判不一致 |
| 期刊/会议 | 去重音、小写、`&`→`and`、去标点、去开头 `the` | ① 归一化后相等；② 去停用词后词数相同且逐词前缀匹配（缩写 vs 全称，如 `IEEE Trans. Pattern Anal. Mach. Intell.`）；③ 序列相似度 ≥ 0.93 | `Nature` 与 `Nature Communications`、`Pattern Recognition` 与 `Pattern Recognition Letters` 判不一致；刊名改名、会议全称差异仍需人工判断 |
| 卷 `volume` | 去标点/空格、小写 | 归一化后精确相等 | 仅当原文提供时比对 |
| 期 `issue` | 同上；BibTeX 读取 `number`/`issue` | 归一化后精确相等 | 仅当原文提供时比对；Crossref 缺该字段时记为不一致 |
| 页码 `pages` | 统一短横线、去空格、`pp.` 前缀、折叠 `--` | 归一化后相等；支持缩写尾页展开（`123-30` ↔ `123-130`） | 仅当原文提供时比对；Crossref `page` 缺失时可回退 `article-number` |

其他说明：

- BibTeX `journal` / `journaltitle` / `booktitle` / `eventtitle` / `series` 依次作为期刊/会议字段来源；`year` 缺失时取 `date` 的年份。
- 文本列表解析是启发式：识别带引号题名（IEEE 风格）与 `作者 (年份). 题名. 期刊, 卷(期), 页码.`（APA 风格），其余按句子切分。复杂格式可能只解析出部分字段，报告会在"未比对字段"里体现；必要时让用户提供 BibTeX 或补全 DOI，而不是猜测。
- `VERIFIED` 表示"已比对字段均一致"；若原文只有 DOI 而其他字段都没解析出来，也会通过但依据里会显示"未比对字段"，应提示用户信息不足。

## 4. 撤稿与更新信号

依次检查：

1. **Crossref `type`**：`retraction`、`withdrawal`、`expression_of_concern`、`correction`、`erratum` 等。
2. **Crossref `updated-by`**：其他作品对本作品的更新，如 `retraction`、`correction`、`expression_of_concern`。
3. **Crossref `update-to`**：本作品声明更新了其他作品，且更新类型属于上述集合。
4. **Crossref `relation`**：键名含 `retract` / `withdraw` / `concern` / `correct` / `erratum`（如 `is-retracted-by`）。
5. **标题前缀**：题名以 `RETRACTED:`、`WITHDRAWN:`、`Expression of concern:` 开头。
6. **OpenAlex 二次核查**：Crossref 无信号且文献有 DOI 时，请求 OpenAlex `GET /works/doi:{doi}`，若 `is_retracted == true` 则标记。

补充：

- 更正（correction / erratum）也归入 `RETRACTED_OR_UPDATED`（状态名含 UPDATED），报告会写明具体类型（撤稿/更正/关注声明）与通知 DOI，由用户判断影响。
- OpenAlex 是补充核查：请求失败只记入 `basis` 备注，不影响 Crossref 主判定；`--no-openalex` 可关闭。离线模式若缓存无 OpenAlex 记录，仅以 Crossref 信号为准。
- 不代表覆盖全部撤稿渠道（如期刊自撤、机构通报、PubPeer 质疑等）。

## 5. 外部端点、礼貌池与限速

| 用途 | 方法与端点 | 说明 |
|---|---|---|
| DOI 查询 | `GET https://api.crossref.org/works/{doi}` | DOI 作为路径片段做 URL 编码；404 视为未注册 |
| 题名检索 | `GET https://api.crossref.org/works?query.bibliographic=...&rows=3` | 仅取前 3 条候选 |
| 撤稿二次核查 | `GET https://api.openalex.org/works/doi:{doi}` | 只读取 `is_retracted` |

- **礼貌池（polite pool）**：提供 `--mailto <邮箱>`（或环境变量 `CITATION_AUDIT_MAILTO`）时，请求会在查询参数附 `mailto=`，`User-Agent` 写为 `citation-audit/<版本> (mailto:<邮箱>)`。未提供也能用，但礼貌池有助于获得更稳定的服务。
- **限速**：相邻请求默认间隔 **0.7 秒**（`--delay` 可调）；单次超时默认 20 秒（`--timeout`）。
- **重试**：网络错误、超时、HTTP 429/500/502/503/504 重试一次；HTTP 404 不重试，直接作为 `NOT_FOUND` 依据。
- **失败处理**：主数据请求重试后仍失败 → 脚本以退出码 3 明确报错，提示稍后重试或改用 `--offline --cache`；不会把网络失败写成 `NOT_FOUND`。
- 不要把本工具用于批量抓取或高频轮询；文献很多时请分批并在批次间留出间隔。

## 6. 缓存

- 格式：JSON，`schema = "citation-audit-cache/1"`，`entries` 为键值表。
- 键：
  - `crossref:doi:<小写 DOI>` → `{status: 200, work: {...}}` 或 `{status: 404}`
  - `crossref:search:<小写检索式>` → `{status: 200, works: [归一化后的候选...]}`
  - `openalex:doi:<小写 DOI>` → `{status: 200, is_retracted: bool}`
- 在线模式：默认先读缓存（命中会在 `basis` 标"命中缓存/缓存记录"）；未命中再请求并写回；`--refresh-cache` 跳过读取强制刷新。写回为临时文件 + `os.replace` 原子替换。
- 离线模式：只读缓存，不发起网络请求，必须指定 `--cache`；缺少条目 → `NO_CACHE`，不计入四档。
- 缓存是可删除的派生数据；怀疑过期时加 `--refresh-cache` 或删除缓存重跑。

## 7. 已知局限

- **覆盖范围**：Crossref/OpenAlex 对预印本、部分书籍、标准、专利、非英文文献、网页覆盖不完整，`NOT_FOUND` 不能推出"伪造"。
- **语义不核验**：不判断文献是否支持正文论断、不检查引用位置是否恰当、不查掠夺性期刊、不检查数据/图片真实性。
- **作者与机构**：只比对第一作者姓氏；机构作者、同名姓氏、作者变更可能误判，需要人工确认。
- **期刊缩写**：前缀规则对常见缩写有效，但刊名改名、系列名、会议全称差异可能判为不一致，报告只给建议。
- **文本解析**：`.md`/`.txt`/`.tex`/`.docx` 的字段提取依赖格式规整；解析缺失会标为未比对，不会编造字段。需要更高准确度时优先使用 `.bib`。
- **撤稿标记**：依赖 Crossref 关系字段与 OpenAlex `is_retracted`，可能滞后或缺失；重要文献建议再查出版社页面或 Retraction Watch。
- **不改原文**：脚本只读输入、写报告；`suggestions` 是供人工确认的修改方向，不是自动补丁。

## 8. 输出字段

- Markdown：判定汇总表、逐条结果表、问题明细与修正建议、判定口径与免责声明。
- CSV（UTF-8 with BOM，便于 Excel）：每条一行，含原值、命中值、相似度、不一致字段、依据、建议。
- JSON：`summary`（`total` + 四档计数，离线可能出现 `NO_CACHE`）与 `results`（`status`、`matched_doi`、`title_similarity`、`fields`、`mismatched_fields`、`mismatch_details`、`retraction`、`basis`、`suggestions`、`reference`、`matched_work` 等）。
