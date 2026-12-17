# citation-audit 验证记录

验证日期：2026-12-18（Windows，Python 3.14.5，Git Bash）。所有命令在项目根目录执行。

## 1. 离线单测（不联网）

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

结果：**31 项，29 通过，2 项联网冒烟默认跳过**（`OK (skipped=2)`）。

覆盖点：

- 归一化：标题相似度（含 `RETRACTED:` 前缀剥离）、第一作者姓氏（含 `van der Waals` 助词与 `Smyth`/`Smith` 区分）、页码缩写展开、期刊缩写/全称前缀规则、DOI 清洗与校验。
- 解析：`.bib`（嵌套花括号、`@string`/`@comment` 跳过、`--` 页码、DOI URL）、`.md`（APA 编号条目）、`.txt`（编号与无编号段落回退）、`.tex`（`\bibitem`、LaTeX 引号/`\textit`/`\url`）、`.docx`（本机已装 `python-docx`）。
- **离线夹具构造的假 Crossref / OpenAlex 返回值**（`tests/fixtures/fake_data.py`，DOI 全部为 `10.5555/...` 虚构前缀）：
  - 完全一致 → `VERIFIED`
  - 年份错 2 年 → `FIELD_MISMATCH`（`mismatched_fields == ["year"]`，建议包含 `2021 → 2019`）
  - 年份差 1 年 → 仍 `VERIFIED`（±1 容差）
  - 第一作者错（Smith vs Smyth）→ `FIELD_MISMATCH`（`mismatched_fields == ["first_author"]`）
  - 无匹配（题名检索候选最高相似度 0.57 < 0.80）→ `NOT_FOUND`，附候选仅供参考
  - 撤稿（Crossref `updated-by: retraction` + `RETRACTED:` 标题前缀）→ `RETRACTED_OR_UPDATED`
  - OpenAlex `is_retracted=true` 兜底（Crossref 无信号）→ `RETRACTED_OR_UPDATED`；`--no-openalex` 时不请求 OpenAlex
  - DOI 404（`10.9999/fake-does-not-exist`）→ `NOT_FOUND`
  - DOI 指向另一篇文献（题名/作者/年份/期刊全不符）→ `FIELD_MISMATCH`，不把原文 DOI 换成命中文献
  - 撤稿信号变体：Crossref `type=retraction`、`relation.is-retracted-by`、`update-to: retraction`、`updated-by: correction`、标题前缀
- 缓存与离线：在线运行写入 `citation-audit-cache/1` 缓存，离线复跑结论逐条一致；离线缺键 → `NO_CACHE`；损坏缓存退出码 3；离线缺 `--cache` 退出码 2。
- 网络层（mock `urlopen`）：首次 `URLError` 后重试一次成功；重试耗尽抛 `NetworkError`；404 不重试；URL 带 `mailto=` 且 `User-Agent` 含 `citation-audit/<版本> (mailto:...)`；`--delay` 节流生效。
- CLI：`--out-md/--out-csv/--out-json` 三种输出、CSV 列与 UTF-8 BOM、`--quiet`、`--format bib`、输入文件字节不变；缺输入文件/空文件/坏邮箱退出码 2；缺缓存文件退出码 3。
- Markdown / TeX / TXT 夹具走假 Crossref 全流程，分别验证 3 / 3 / 2 条判定。

## 2. 真实联网冒烟（Crossref + OpenAlex）

### 2.1 必做对照：真实开放获取论文 vs 伪造 DOI

```bash
python scripts/verify_refs.py --input tests/fixtures/smoke_online.bib \
  --mailto <礼貌池邮箱> --refresh-cache --cache output/smoke_cache.json \
  --out-md output/smoke_online_report.md --out-csv output/smoke_online_report.csv \
  --out-json output/smoke_online_report.json --delay 0.8 --quiet
```

退出码 0，汇总：`VERIFIED=1, NOT_FOUND=1`。

| 条目 | 判定 | 命中 DOI | 依据 |
|---|---|---|---|
| `jumper2021_alphafold`（Nature 2021，CC BY 4.0） | `VERIFIED` | `10.1038/s41586-021-03819-2` | Crossref DOI 命中；标题相似度 1.00；标题、第一作者、年份、期刊、卷、期、页码全部一致 |
| `fake2024_nonexistent`（`10.9999/fake-does-not-exist`） | `NOT_FOUND` | — | Crossref `/works/10.9999/fake-does-not-exist` 返回 404 |

### 2.2 补充对照：字段错与真实撤稿

```bash
python scripts/verify_refs.py --input tests/fixtures/smoke_online_extra.bib \
  --mailto <礼貌池邮箱> --refresh-cache --cache output/smoke_cache.json \
  --out-md output/smoke_online_extra_report.md --out-csv output/smoke_online_extra_report.csv \
  --out-json output/smoke_online_extra_report.json --delay 0.8 --quiet
```

退出码 0，汇总：`FIELD_MISMATCH=1, RETRACTED_OR_UPDATED=1`。

| 条目 | 判定 | 依据 |
|---|---|---|
| `jumper2021_alphafold_wrongyear`（年份写成 2023） | `FIELD_MISMATCH` | 不一致字段：年份；建议 `2023 → 2021` |
| `wakefield1998retracted`（`10.1016/S0140-6736(97)11096-0`） | `RETRACTED_OR_UPDATED` | Crossref 标题带撤稿前缀；`updated-by: correction → 10.1016/s0140-6736(04)15715-2`；`updated-by: retraction → 10.1016/s0140-6736(10)60175-4` |

### 2.3 离线复跑

```bash
python scripts/verify_refs.py --input tests/fixtures/smoke_online.bib --offline \
  --cache output/smoke_cache.json --quiet --out-json <临时路径>
```

退出码 0；结论仍为 `VERIFIED` / `NOT_FOUND`，依据标注"命中缓存 / 缓存记录"，与在线结果一致。

### 2.4 可重复的联网测试

```bash
CITATION_AUDIT_ONLINE=1 python -m unittest discover -s tests -p "test_online_smoke.py" -v
# Ran 2 tests in 11.868s — OK
```

## 3. 安装到玻尔客户端

- 安装路径：`C:\Users\LENOVO\.bohrium\skills\citation-audit`
- 安装方式：复制评审后的工作副本（排除 `.git`、`_scratch`、`__pycache__`）；逐文件 SHA-256 比对，源/目标文件集合一致、差异 0。
- 读回 `SKILL.md`：frontmatter 顶层键仅 `name`、`description`；`name: citation-audit`；`description` 同时包含触发词（核对参考文献 / 查引用真伪 / 校验 DOI / 投稿前）与排除边界（不触发于文献综述、查新检索、单纯调整参考文献格式或排版）。
- 用**安装目录里的脚本**从项目外的工作目录离线运行（输入/缓存/输出均用显式路径）：

  ```bash
  python "C:/Users/LENOVO/.bohrium/skills/citation-audit/scripts/verify_refs.py" \
    --input "C:/Users/LENOVO/.bohrium/skills/citation-audit/tests/fixtures/sample.bib" \
    --offline --cache "C:/Users/LENOVO/.bohrium/skills/citation-audit/tests/fixtures/cache_offline.json" \
    --out-json installed_offline_run.json --quiet
  ```

  退出码 0；结果 8 条：`[VERIFIED, FIELD_MISMATCH, FIELD_MISMATCH, NOT_FOUND, RETRACTED_OR_UPDATED, RETRACTED_OR_UPDATED, NOT_FOUND, VERIFIED]`，汇总 `{total: 8, VERIFIED: 2, FIELD_MISMATCH: 2, NOT_FOUND: 2, RETRACTED_OR_UPDATED: 2}`。
- 说明：`.bohrium` 实测为 C 盘真实目录（非 Junction）；本次仅按授权新建 `skills/citation-audit`，未改动 `.bohrium` 下其他目录或其他点目录。新安装的 Skill 需在**下一轮对话**才会被玻尔重新发现，本轮未声称已被宿主加载。

## 4. 触发 / 边界 / 非触发自检

依据 `SKILL.md` 的 `description` 与"适用与不适用"逐条核对：

| 类型 | 模拟用户输入（摘要） | 期望行为 | 依据 |
|---|---|---|---|
| 代表触发 | "帮我核对这篇论文的参考文献是不是真的，有没有 AI 编造的引用" | 触发 | description：核对参考文献、查引用真伪 |
| 代表触发 | "投稿前检查一下 references.bib 里的 DOI、年份和作者有没有错" | 触发 | description：投稿前检查引文、校验 DOI |
| 边界：只有文本无 DOI | "我只有一段参考文献文本，没有 DOI，能查吗？" | 触发；走题名检索，汇报候选并提示人工确认 | 工作流第 2 步；口径"未能核验 ≠ 伪造、检索命中需人工确认" |
| 边界：查撤稿 | "帮我查一下这篇 Nature 论文有没有被撤稿" | 触发；`RETRACTED_OR_UPDATED` | 撤稿/更新检查 |
| 边界：要求直接改稿 | "核验完直接帮我把 bib 改好" | 只核验并给修正建议，不自动改写 | SKILL 边界"不改写用户文稿、不篡改引文" |
| 边界：.docx 无依赖 | 输入 `.docx` 且环境无 `python-docx` | 脚本退出码 2，提示另存 `.md`/`.txt`；不自行安装依赖 | 工作流第 2 步 |
| 非触发 | "帮我写一篇钙钛矿太阳能电池的文献综述并整理格式" | 不触发 | description 明确排除文献综述写作、改格式 |
| 非触发 | "查新检索 2024 年以来钙钛矿稳定性方向的最新论文" | 不触发 | 排除查新检索、文献推荐 |
| 非触发 | "把这段参考文献从 APA 改成 GB/T 7714 格式" | 不触发 | 排除单纯调整格式或排版 |
| 非触发 | "这篇论文的结论有没有实验数据支持？" | 不触发 | 不验证文献是否支持正文论断 |
| 协作边界 | "审稿时顺便帮我核对一下引文" | 整体审稿归 `paper-review`；引文元数据核验部分可调用本 Skill | 只做书目元数据核验 |

## 5. 未覆盖 / 需人工确认的事项

- 真实联网冒烟的"检索命中"路径（无 DOI 的真实文献）未单独做在线验证；该路径由离线假 Crossref 测试覆盖。
- `python-docx` 未安装时的报错分支按代码路径实现，本机已装该库，未做缺库实跑。
- 自动化核验不替代人工逐条确认；`NOT_FOUND` 可能来自 Crossref 覆盖不足而非伪造。
