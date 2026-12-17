# 引文核验报告

- 输入文件：`tests/fixtures/smoke_online_extra.bib`
- 解析格式：`bib`
- 核验模式：`online`（缓存：`output/smoke_cache.json`）
- 生成时间：2026-12-18T01:02:05+08:00
- 工具版本：citation-audit 1.0.0

## 判定汇总

| 判定 | 含义 | 数量 |
|---|---|---:|
| VERIFIED | 字段与权威记录一致 | 0 |
| FIELD_MISMATCH | 已匹配到文献，但部分字段不一致 | 1 |
| NOT_FOUND | 未找到匹配记录（不等于伪造） | 0 |
| RETRACTED_OR_UPDATED | 存在撤稿、更正或更新标记 | 1 |
| **合计** |  | **2** |

## 逐条结果

| # | 标识 | 判定 | 原文标题 | 命中 DOI | 标题相似度 | 不一致字段 | 核验依据 |
|---:|---|---|---|---|---:|---|---|
| 1 | jumper2021_alphafold_wrongyear | FIELD_MISMATCH | Highly accurate protein structure prediction with AlphaFold | 10.1038/s41586-021-03819-2 | 1.00 | 年份 | Crossref DOI 命中 10.1038/s41586-021-03819-2；标题相似度 1.00（阈值 0.86）；不一致字段：年份；一致字段：标题、第一作者、期刊/会议、卷、期、页码 |
| 2 | wakefield1998retracted | RETRACTED_OR_UPDATED | Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and p… | 10.1016/s0140-6736(97)11096-0 | 1.00 | — | Crossref DOI 命中 10.1016/s0140-6736(97)11096-0；标题相似度 1.00（阈值 0.86）；一致字段：标题、第一作者、年份、期刊/会议、卷、期、页码；撤稿/更新信号：Crossref 标题带撤稿/关注声明前缀；Crossref updated-by: correction → 10.1016/s0140-6736(04)15715-2；Crossref updated-by: retraction → 10.1016/s0140-6736(10)60175-4 |

## 问题明细与修正建议

### 1. `jumper2021_alphafold_wrongyear` — FIELD_MISMATCH

- 原文题名：Highly accurate protein structure prediction with AlphaFold
- 原文 DOI：`10.1038/s41586-021-03819-2`
- 匹配文献：Highly accurate protein structure prediction with AlphaFold（DOI `10.1038/s41586-021-03819-2`）
- 核验依据：Crossref DOI 命中 10.1038/s41586-021-03819-2；标题相似度 1.00（阈值 0.86）；不一致字段：年份；一致字段：标题、第一作者、期刊/会议、卷、期、页码
- 字段差异：
  - 年份：原文 `2023` → Crossref `2021`
- 修正建议（仅供人工确认，本工具不会改写输入文件）：
  - 年份：原文「2023」，Crossref 为「2021」（容差 ±1 年）；请核对是否笔误或 online/print 年份差异。

### 2. `wakefield1998retracted` — RETRACTED_OR_UPDATED

- 原文题名：Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children
- 原文 DOI：`10.1016/s0140-6736(97)11096-0`
- 匹配文献：RETRACTED: Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children（DOI `10.1016/s0140-6736(97)11096-0`）
- 核验依据：Crossref DOI 命中 10.1016/s0140-6736(97)11096-0；标题相似度 1.00（阈值 0.86）；一致字段：标题、第一作者、年份、期刊/会议、卷、期、页码；撤稿/更新信号：Crossref 标题带撤稿/关注声明前缀；Crossref updated-by: correction → 10.1016/s0140-6736(04)15715-2；Crossref updated-by: retraction → 10.1016/s0140-6736(10)60175-4
- 修正建议（仅供人工确认，本工具不会改写输入文件）：
  - 检测到撤稿或更新记录（Crossref 标题带撤稿/关注声明前缀；Crossref updated-by: correction → 10.1016/s0140-6736(04)15715-2；Crossref updated-by: retraction → 10.1016/s0140-6736(10)60175-4）：请核实该文献是否仍适合引用，并考虑引用撤稿声明、更正版或替换为可靠文献。

## 判定口径

- **VERIFIED**：DOI 命中（或题名检索候选达到阈值），且所有可比对字段一致。
- **FIELD_MISMATCH**：已匹配到文献，但标题 / 第一作者 / 年份 / 期刊会议 / 卷期 / 页码中有字段不一致。
- **NOT_FOUND**：Crossref 无该 DOI 记录，或题名检索无足够相似候选。**未能核验不等于伪造。**
- **RETRACTED_OR_UPDATED**：Crossref 记录带撤稿 / 更正 / 关注声明 / 更新关系，或 OpenAlex `is_retracted=true`。
- 详细口径（归一化、阈值、容差、端点）见 skill 内 `references/method.md`。

---

> **免责声明**：本报告由 citation-audit 自动生成，只核验书目元数据，不验证文献是否支持正文论断。未能核验 ≠ 伪造；检索命中需人工确认；自动化核验不替代人工逐条确认。本工具不修改任何输入文稿。
