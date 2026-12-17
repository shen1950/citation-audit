# citation-audit（学术引文核验）

面向玻尔·科学空间（Bohrium / SciX）的本地 Skill：在投稿、审稿或使用 AI 辅助写作之后，机械核验参考文献是否真实存在、书目字段是否准确、是否已被撤稿或更新。

它补的是玻尔内置 `academic-writing`（写作）、`paper-review`（审稿）、`thesis-proposal`（开题）、`knowledge-base`（知识库）之间缺的一环——**参考文献真伪与字段核验**。AI 生成的引用经常"看起来很像真的"，本工具用 Crossref 与 OpenAlex 的权威元数据做交叉核对，给出可追溯的判定依据与修正建议。

仓库地址：<https://github.com/shen1950/citation-audit>

## 功能特点

- **多格式解析**：`.bib`、`.tex`（`\bibitem`）、Markdown / 纯文本编号文献（`[1]`、`1.` 开头段落），安装了 `python-docx` 时可选 `.docx`。
- **DOI 优先、题名兜底**：有 DOI 直接查 Crossref `/works/{doi}`；无 DOI 用题名 + 第一作者 + 年份 + 期刊检索前 3 个候选。
- **逐字段比对**：标题（归一化模糊匹配）、第一作者姓氏、年份（±1 年容差）、期刊/会议（含常见缩写识别）、卷、期、页码（支持缩写尾页）。
- **四档判定**：`VERIFIED` / `FIELD_MISMATCH` / `NOT_FOUND` / `RETRACTED_OR_UPDATED`。撤稿/更新检查覆盖 Crossref `type`、`updated-by`、`update-to`、`relation` 与 OpenAlex `is_retracted`。
- **三种输出**：Markdown 报告、CSV 明细（UTF-8 BOM，Excel 可直接打开）、JSON 汇总与逐条数据。
- **在线 / 离线缓存**：请求限速（默认 0.7 秒）、失败重试一次、礼貌池 `--mailto`；`--offline` 可只读缓存复核，缓存缺失标 `NO_CACHE` 而非 `NOT_FOUND`。
- **绝不改写原稿**：只读输入文件，只给"原值 → 查得值"与补正/删除/替换建议。
- **纯标准库**：核验脚本仅用 Python 标准库 `urllib` 等，无第三方依赖（`.docx` 可选依赖 `python-docx`）。

## 目录结构

```
citation-audit/
├── SKILL.md                 # 玻尔 Skill 入口（frontmatter 仅 name / description）
├── README.md
├── STATUS.md                # 开发与验证记录
├── LICENSE                  # MIT
├── references/
│   └── method.md            # 判定口径、字段容差、端点与局限
├── scripts/
│   ├── verify_refs.py       # 核验主脚本
│   └── README.md            # 脚本参数与退出码
├── tests/
│   ├── test_verify_refs.py  # 离线单测（假 Crossref/OpenAlex 夹具）
│   ├── test_online_smoke.py # 真实联网冒烟（需环境变量开启）
│   └── fixtures/            # 样本文献、伪造 API 响应、离线缓存
└── output/                  # 真实联网冒烟报告与安装/验证记录
```

## 安装

### 安装到玻尔客户端

玻尔通过扫描 `~/.bohrium/skills/` 发现本地 Skill（Windows 为 `C:\Users\LENOVO\.bohrium\skills\`），没有单独的注册 API；把整个目录拷进去即可：

```bash
git clone https://github.com/shen1950/citation-audit.git
cp -r citation-audit ~/.bohrium/skills/citation-audit
```

> 如果目标目录已存在，先阅读其 `SKILL.md` 再决定更新、合并或改名，不要静默覆盖。

安装后核对：

```bash
python "~/.bohrium/skills/citation-audit/scripts/verify_refs.py" --help
```

新安装的 Skill 通常在**下一轮对话**才会被发现和加载；当前对话不会立刻生效。

### 依赖

- Python 3.9+（仅 `scripts/verify_refs.py` 使用标准库）
- 可选：`python-docx`（仅解析 `.docx` 时需要；未安装时脚本会给出明确提示并建议另存为 `.md`）

## 使用

### 在玻尔对话中使用

直接用自然语言提出需求，例如：

- "帮我核对一下这篇论文的参考文献，查查有没有 AI 编造的引用。"
- "校验这个 `.bib` 文件里的 DOI 和年份、作者对不对。"
- "投稿前帮我检查参考文献列表，有没有撤稿或者期刊写错的。"

Skill 会固定核验范围、运行脚本，汇报汇总表与逐条问题，并给出补正 / 删除 / 替换建议，但**不会替你改写文稿**。

### 命令行

```bash
# 联网核验（默认），输出三种报告
python scripts/verify_refs.py --input refs.bib --mailto you@example.com \
  --out-md report.md --out-csv report.csv --out-json report.json

# 无 DOI 的文献会自动走 Crossref 题名检索
python scripts/verify_refs.py --input refs.md --out-md report.md

# 保存缓存；之后可离线复核
python scripts/verify_refs.py --input refs.bib --cache cache.json
python scripts/verify_refs.py --input refs.bib --offline --cache cache.json

# 强制忽略旧缓存重新联网；关闭 OpenAlex 二次核查；调大请求间隔
python scripts/verify_refs.py --input refs.bib --refresh-cache --no-openalex --delay 1.0

# 解析 .tex（\bibitem）
python scripts/verify_refs.py --input refs.tex --format tex
```

### 参数

| 参数 | 说明 |
|---|---|
| `--input PATH` | 必填。参考文献文件（`.bib` / `.tex` / `.md` / `.txt`，可选 `.docx`） |
| `--format auto\|bib\|md\|txt\|tex\|docx` | 输入格式，默认 `auto`（按扩展名与内容判断） |
| `--online` / `--offline` | 互斥。默认联网；离线只读缓存，必须配 `--cache` |
| `--cache JSON` | 缓存文件。在线模式读入并写回；离线模式只读 |
| `--refresh-cache` | 在线模式忽略已有缓存 |
| `--no-openalex` | 不做 OpenAlex `is_retracted` 二次核查 |
| `--out-md PATH` | Markdown 报告路径 |
| `--out-csv PATH` | CSV 明细路径（UTF-8 BOM） |
| `--out-json PATH` | JSON 汇总与明细路径 |
| `--mailto EMAIL` | 联系邮箱，用于 Crossref / OpenAlex 礼貌池（也可用环境变量 `CITATION_AUDIT_MAILTO`） |
| `--delay SEC` | 相邻在线请求最小间隔，默认 `0.7` |
| `--timeout SEC` | 单次 HTTP 超时，默认 `20` |
| `--quiet` | 标准输出不打印 Markdown 报告 |

未指定任何 `--out-*` 时，Markdown 报告直接打印到标准输出。

### 退出码

| 退出码 | 含义 |
|---:|---|
| `0` | 核验完成（无论结论是 VERIFIED 还是 NOT_FOUND 等） |
| `2` | 参数错误、输入不可读、未解析出文献、`--mailto` 格式无效等 |
| `3` | 网络请求失败（重试后仍失败）或缓存文件读取/解析失败 |

网络失败不会写成 `NOT_FOUND`；脚本会明确报错并提示改用 `--offline --cache`。

## 输出

- **Markdown**：判定汇总表、逐条结果表（含"核验依据"）、问题明细与修正建议、判定口径、免责声明。
- **CSV**：每条一行，包含原值、命中值、标题相似度、不一致字段、依据、建议，便于筛选与复核。
- **JSON**：`summary`（总数 + 四档计数，离线可能出现 `NO_CACHE`）与 `results`（每条含 `status`、`matched_doi`、`title_similarity`、`fields`、`mismatched_fields`、`mismatch_details`、`retraction`、`basis`、`suggestions` 等）。

### 输出示例（真实联网结果）

`tests/fixtures/smoke_online.bib` 含一条真实开放获取论文（AlphaFold, Nature 2021, CC BY 4.0）与一条伪造 DOI（`10.9999/fake-does-not-exist`）。2026-12-18 实测（完整报告见 `output/smoke_online_report.md`）：

| # | 标识 | 判定 | 命中 DOI | 核验依据（节选） |
|---:|---|---|---|---|
| 1 | `jumper2021_alphafold` | `VERIFIED` | `10.1038/s41586-021-03819-2` | Crossref DOI 命中；标题相似度 1.00（阈值 0.86）；一致字段：标题、第一作者、年份、期刊/会议、卷、期、页码 |
| 2 | `fake2024_nonexistent` | `NOT_FOUND` | — | Crossref `/works/10.9999/fake-does-not-exist` 返回 404，DOI 未注册或不可解析 |

另一组真实对照（`tests/fixtures/smoke_online_extra.bib`，见 `output/smoke_online_extra_report.md`）验证了另外两档：

- 把 AlphaFold 的年份写成 2023 → `FIELD_MISMATCH`（不一致字段：年份；建议 `2023 → 2021`）；
- Wakefield 等 1998 年《The Lancet》论文（`10.1016/S0140-6736(97)11096-0`）→ `RETRACTED_OR_UPDATED`（Crossref `updated-by: retraction`，并带 `RETRACTED:` 标题前缀）。

判定汇总示例：

```json
{
  "total": 8,
  "VERIFIED": 2,
  "FIELD_MISMATCH": 2,
  "NOT_FOUND": 2,
  "RETRACTED_OR_UPDATED": 2
}
```

（以上为离线夹具 `tests/fixtures/sample.bib` 覆盖五类用例的计数。）

## 判定口径摘要

| 判定 | 含义 |
|---|---|
| `VERIFIED` | 已匹配到文献，所有可比对字段一致，无撤稿/更新信号 |
| `FIELD_MISMATCH` | 已匹配到文献，但标题 / 第一作者 / 年份 / 期刊会议 / 卷 / 期 / 页码有字段不一致（报告列出原值与查得值） |
| `NOT_FOUND` | DOI 未注册，或题名检索无足够相似候选（**未能核验 ≠ 伪造**） |
| `RETRACTED_OR_UPDATED` | Crossref 撤稿/更正/关注声明/更新关系，或 OpenAlex `is_retracted=true` |

关键阈值：标题相似度 ≥ 0.86 视为一致；检索候选标题相似度 ≥ 0.80 才会被选中；年份容差 ±1 年；期刊支持缩写/全称前缀匹配。完整口径、端点、限速与已知局限见 [`references/method.md`](references/method.md)。

## 测试

```bash
# 离线单测（29 项，不需要网络）：解析、归一化、虚构 Crossref/OpenAlex 流、缓存/离线、CLI 错误码
python -m unittest discover -s tests -p "test_*.py" -v

# 真实联网冒烟（默认跳过；会访问 Crossref/OpenAlex）
CITATION_AUDIT_ONLINE=1 python -m unittest tests.test_online_smoke -v
# Windows PowerShell:
# $env:CITATION_AUDIT_ONLINE="1"; python -m unittest tests.test_online_smoke -v
```

离线夹具构造的假 Crossref 返回值覆盖：完全一致、年份错、作者错、无匹配（检索候选全不相似）、撤稿（Crossref `updated-by` 与 OpenAlex `is_retracted` 两条路径）、DOI 404、DOI 指向另一篇文献。

## 设计边界与已知限制

- **不适用**：文献综述/论文写作、查新检索、文献推荐、单纯改参考文献格式或排版、判断文献是否支持正文论断。
- **不自动改写**：脚本只读输入、写报告；Skill 也不替用户改稿、不篡改引文。修正建议须人工确认。
- **覆盖有限**：Crossref / OpenAlex 对预印本、书籍、标准、非英文文献、网页覆盖不完整；`NOT_FOUND` 只是线索。
- **只比第一作者**：不校验全部作者顺序与机构。
- **文本解析是启发式**：`.md` / `.txt` / `.tex` / `.docx` 复杂格式可能只解析出部分字段，报告会标"未比对字段"；需要更可靠结果请提供 `.bib` 或补 DOI。
- **撤稿检查可能滞后**：依赖 Crossref 关系字段与 OpenAlex `is_retracted`，不覆盖所有撤稿渠道。
- **礼貌使用**：请提供 `--mailto`，保持默认限速，不要用于批量抓取。

## 免责声明

本工具输出为**自动化书目元数据核验**，不替代人工逐条确认，也不构成对文献真实性、学术价值或论断支持关系的最终裁定。**未能核验 ≠ 伪造；检索命中需人工确认。** 引用决策与文稿修改请以出版社页面、原文和作者确认为准，本工具不修改任何输入文稿。

## License

[MIT](LICENSE) © 2026 任璐（shen1950）
