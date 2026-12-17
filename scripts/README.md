# scripts/

| 脚本 | 用途 | 谁在调 |
|---|---|---|
| `verify_refs.py` | 学术引文核验主脚本：解析 `.bib` / `.tex` / `.md` / `.txt` / 可选 `.docx`，对照 Crossref / OpenAlex 逐字段核验并输出 Markdown / CSV / JSON | 玻尔 Skill（`SKILL.md` 工作流）、`tests/`、用户命令行 |

## 运行

```bash
python verify_refs.py --input <文献文件> [--format auto] [--online|--offline] \
  [--cache cache.json] [--out-md report.md] [--out-csv report.csv] [--out-json report.json] \
  [--mailto you@example.com] [--delay 0.7] [--timeout 20] [--refresh-cache] [--no-openalex] [--quiet]
```

- 仅使用 Python 标准库；`.docx` 解析可选依赖 `python-docx`。
- 路径从显式入参解析，不依赖当前工作目录；不修改输入文件。
- 退出码：`0` 核验完成；`2` 参数/解析错误；`3` 网络或缓存错误。
- 判定口径见 `../references/method.md`，用法示例见 `../README.md`。
