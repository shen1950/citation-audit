# 引文核验报告

- 输入文件：`tests/fixtures/smoke_online.bib`
- 解析格式：`bib`
- 核验模式：`online`（缓存：`output/smoke_cache.json`）
- 生成时间：2026-12-18T01:01:59+08:00
- 工具版本：citation-audit 1.0.0

## 判定汇总

| 判定 | 含义 | 数量 |
|---|---|---:|
| VERIFIED | 字段与权威记录一致 | 1 |
| FIELD_MISMATCH | 已匹配到文献，但部分字段不一致 | 0 |
| NOT_FOUND | 未找到匹配记录（不等于伪造） | 1 |
| RETRACTED_OR_UPDATED | 存在撤稿、更正或更新标记 | 0 |
| **合计** |  | **2** |

## 逐条结果

| # | 标识 | 判定 | 原文标题 | 命中 DOI | 标题相似度 | 不一致字段 | 核验依据 |
|---:|---|---|---|---|---:|---|---|
| 1 | jumper2021_alphafold | VERIFIED | Highly accurate protein structure prediction with AlphaFold | 10.1038/s41586-021-03819-2 | 1.00 | — | Crossref DOI 命中 10.1038/s41586-021-03819-2；标题相似度 1.00（阈值 0.86）；一致字段：标题、第一作者、年份、期刊/会议、卷、期、页码 |
| 2 | fake2024_nonexistent | NOT_FOUND | A fabricated reference that does not exist | — | — | — | Crossref /works/10.9999/fake-does-not-exist 返回 404，DOI 未注册或不可解析 |

## 问题明细与修正建议

### 2. `fake2024_nonexistent` — NOT_FOUND

- 原文题名：A fabricated reference that does not exist
- 原文 DOI：`10.9999/fake-does-not-exist`
- 核验依据：Crossref /works/10.9999/fake-does-not-exist 返回 404，DOI 未注册或不可解析
- 修正建议（仅供人工确认，本工具不会改写输入文件）：
  - Crossref 未收录该 DOI：请核对 DOI 是否抄写有误；若条目来自 AI 生成或二手转载，请回溯原文核实该文献是否存在。

## 判定口径

- **VERIFIED**：DOI 命中（或题名检索候选达到阈值），且所有可比对字段一致。
- **FIELD_MISMATCH**：已匹配到文献，但标题 / 第一作者 / 年份 / 期刊会议 / 卷期 / 页码中有字段不一致。
- **NOT_FOUND**：Crossref 无该 DOI 记录，或题名检索无足够相似候选。**未能核验不等于伪造。**
- **RETRACTED_OR_UPDATED**：Crossref 记录带撤稿 / 更正 / 关注声明 / 更新关系，或 OpenAlex `is_retracted=true`。
- 详细口径（归一化、阈值、容差、端点）见 skill 内 `references/method.md`。

---

> **免责声明**：本报告由 citation-audit 自动生成，只核验书目元数据，不验证文献是否支持正文论断。未能核验 ≠ 伪造；检索命中需人工确认；自动化核验不替代人工逐条确认。本工具不修改任何输入文稿。
