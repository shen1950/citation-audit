# STATUS — citation-audit（学术引文核验 Skill）

## 目标

为玻尔·科学空间（Bohrium / SciX）开发可安装的本地 Skill `citation-audit`：解析参考文献列表（`.bib` / `.tex` / `.md` / `.txt`，可选 `.docx`），对照 Crossref / OpenAlex 逐字段核验标题、第一作者、年份、期刊/会议、卷期、页码及撤稿/更新状态，输出四档判定与修正建议，不修改原稿；建成公开 GitHub 仓库并安装到本机玻尔客户端，作为「Skill 及插件生态共建」的作品。

## 当前状态

**已完成并推送。** 公开仓库：<https://github.com/shen1950/citation-audit>（`main` 分支）。本机已安装到 `C:\Users\LENOVO\.bohrium\skills\citation-audit`，安装副本读回核对通过。

## 已完成内容

- `SKILL.md`：frontmatter 仅 `name` / `description`；含触发场景、非触发边界、工作流（固定范围 → 运行脚本 → 读取结果 → 汇报 → 补正/删除/替换建议）与"未能核验 ≠ 伪造、检索命中需人工确认、不自动改写"口径。
- `scripts/verify_refs.py`（v1.0.0，纯标准库 + 可选 `python-docx`）：
  - 解析 `.bib`、`.tex` `\bibitem`、Markdown/纯文本编号或段落文献、`.docx`（可选）。
  - 有 DOI 查 Crossref `/works/{doi}`；无 DOI 查 `/works?query.bibliographic=...&rows=3` 取前 3 候选（标题相似度 ≥ 0.80 选中）。
  - 字段比对：标题归一化相似度 ≥ 0.86；第一作者姓氏（含姓氏助词）；年份 ±1；期刊/会议精确/缩写前缀/模糊；卷、期、页码（缩写尾页展开）。
  - 四档判定 `VERIFIED` / `FIELD_MISMATCH` / `NOT_FOUND` / `RETRACTED_OR_UPDATED`；离线缺缓存另报 `NO_CACHE`（不误判为 `NOT_FOUND`）。
  - 撤稿/更新：Crossref `type` / `updated-by` / `update-to` / `relation` / 标题前缀 + OpenAlex `is_retracted` 二次核查（`--no-openalex` 可关）。
  - 限速默认 0.7s、失败重试一次、礼貌池 `--mailto`、原子写回 JSON 缓存；`--offline` 只读缓存。
  - 输出 Markdown 报告 + CSV（UTF-8 BOM）+ JSON（`summary` + 逐条 `basis` / `fields` / `mismatch_details` / `retraction` / `suggestions`）；只读输入。
  - 退出码：0 核验完成；2 参数/解析错误；3 网络或缓存错误。
- `references/method.md`：四档定义与优先级、字段口径与阈值、Crossref/OpenAlex 端点、礼貌池/限速/重试、缓存结构、已知局限。
- `tests/`：29 项离线单测（假 Crossref/OpenAlex 夹具覆盖完全一致、年份错、作者错、无匹配、撤稿、OpenAlex 兜底、DOI 404、DOI 错配、四种输入格式解析、缓存/离线、网络重试、CLI 错误码等）+ 2 项联网冒烟（`CITATION_AUDIT_ONLINE=1` 开启）。
- `README.md`（中文）：用途、安装、用法、参数、输出示例、判定口径、测试、边界、免责声明；`LICENSE`（MIT）；`output/` 存真实联网报告与 `verification.md`。
- `.wsproject` 登记 `SKILL.md` 为玻尔扫描入口（keep_in_root），`_scratch/` 由 `.gitignore` 排除。

## 验证结果

- 离线单测：`python -m unittest discover -s tests -p "test_*.py" -v` → **31 项，29 通过，2 项联网默认跳过**（`OK (skipped=2)`）。
- 真实联网冒烟（2026-12-18）：
  - `tests/fixtures/smoke_online.bib`（AlphaFold Nature 2021，CC BY 4.0，`10.1038/s41586-021-03819-2`；伪造 DOI `10.9999/fake-does-not-exist`）→ `VERIFIED=1, NOT_FOUND=1`，退出码 0；报告 `output/smoke_online_report.*`。
  - `tests/fixtures/smoke_online_extra.bib`（AlphaFold 年份写错 2023 → `FIELD_MISMATCH`；Wakefield 1998 Lancet 撤稿论文 `10.1016/S0140-6736(97)11096-0` → `RETRACTED_OR_UPDATED`）→ 报告 `output/smoke_online_extra_report.*`。
  - 同一 `output/smoke_cache.json` 离线复跑 `smoke_online.bib` → 结论一致（`VERIFIED` / `NOT_FOUND`）。
  - `CITATION_AUDIT_ONLINE=1 python -m unittest discover -s tests -p "test_online_smoke.py" -v` → 2 项通过（约 11.9s）。
- 安装核对：安装到 `C:\Users\LENOVO\.bohrium\skills\citation-audit`，逐文件 SHA-256 与工作副本一致；读回 `SKILL.md` 确认 frontmatter 仅 `name`/`description`；用安装目录脚本从项目外工作目录离线运行 8 条样本，退出码 0，汇总 `{VERIFIED:2, FIELD_MISMATCH:2, NOT_FOUND:2, RETRACTED_OR_UPDATED:2}`。
- 触发 / 边界 / 非触发自检表见 `output/verification.md` 第 4 节（代表触发 2 条、边界 4 条、非触发 4 条、协作边界 1 条）。
- 详细证据见 `output/verification.md`。

## 仓库与 commit

- 远程：`https://github.com/shen1950/citation-audit`（public，`origin`，`main` 跟踪 `origin/main`）
- 初始实现提交：`bec94c0` — `feat: citation-audit skill for verifying reference metadata`
- 验证记录提交：`output/verification.md` 已包含在初始提交；`STATUS.md` 在后续 `docs:` 提交中，完整历史用 `git log --oneline` 查看。
- 推送方式：本机 `git credential fill` 对 `github.com` 返回账号 `shen1950` 带 `repo` 权限的凭证，仓库通过 GitHub API 创建后 `git push -u origin main` 成功。若在其他机器推送，可执行：

  ```bash
  git remote add origin https://github.com/shen1950/citation-audit.git   # 若尚无 origin
  git push -u origin main
  ```

## 本机安装位置

- `C:\Users\LENOVO\.bohrium\skills\citation-audit`（安装副本；工作副本为本目录 `projects/01-agent-tooling/citation-audit/`，保留可继续开发）
- 更新安装副本：改完工作副本并验证后，把变更文件同步到安装目录，再逐文件比对哈希；新安装的 Skill 下一轮对话才会被玻尔重新发现。
- 备注：`.bohrium` 实测是 C 盘真实目录（非 Junction）；本次只按授权新建 `skills/citation-audit`，没有改动 `.bohrium` 下其他目录或其他点目录。

## 已知坑 / 限制

- `.docx` 解析依赖 `python-docx`（本机已装）；缺库时脚本退出码 2 并提示另存 `.md`/`.txt`，该缺库分支未做无库实跑。
- 离线模式隐藏的 `NO_CACHE` 不计入四档；别把它解释为 `NOT_FOUND`。
- OpenAlex 是补充核查，请求失败只记备注，不影响 Crossref 主判定；`--no-openalex` 可减少外部请求。
- 文本列表解析（`.md`/`.txt`/`.tex`）是启发式，复杂格式可能只解析出部分字段，报告用"未比对字段"明示；需要更高准确度用 `.bib` 或补 DOI。
- 真实联网冒烟未单独验证"无 DOI 真实文献检索命中"路径（离线假 Crossref 测试已覆盖该分支）。
- `.wsproject` 必须保留 `SKILL.md` 在 `keep_in_root`，否则 wsweep 会把玻尔 skill 入口当根目录散落文件。
- 本次使用工作区 `wsweep` 收尾；`_scratch/2026-12-18/build_fixture_cache.py` 是生成离线缓存夹具的一次性脚本，保留在 `_scratch/`（不入库，wsweep 列为待判定），任务结束可删；产出的离线缓存夹具已固化在 `tests/fixtures/cache_offline.json`。

## 下一步

1. 在玻尔客户端新开一轮对话，实测 `citation-audit` 被宿主发现并触发（本轮安装后尚未有新一轮对话加载它）；可粘贴 README 中的示例句子作为验证。
2. 将仓库与验证记录整理进玻尔「Skill 及插件生态共建」申请材料。
3. 视反馈扩展：全部作者顺序比对、更多文献格式（EndNote/RIS）、与玻尔文档 Bib 资源（`bohrium/resources/references.bib`）联动的工作流示例。
4. 定期关注 Crossref/OpenAlex 字段变化（如 `update-to`/`updated-by` 形态）并补回归夹具。
