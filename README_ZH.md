# envguard

**让 `.env` 文件保持同步，让密钥远离 git。**

[![CI](https://github.com/Mahoro-Kano/envguard/actions/workflows/ci.yml/badge.svg)](https://github.com/Mahoro-Kano/envguard/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://pre-commit.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md) | 简体中文

每个团队都会遇到同样的 `.env` 问题：同事新增了 `REDIS_URL` 却忘了更新 `.env.example`；
`PORT=abc` 导致应用启动失败；`.env.staging` 和 `.env.production` 逐渐不一致；
还有人不小心把真实的 API Key 写进配置文件或提交到仓库。
**envguard** 用四个小命令解决这些问题 —— 可以作为命令行工具、pre-commit 钩子或 CI 步骤使用。

| 命令 | 作用 |
| --- | --- |
| `envguard check` | 对比 `.env` 与 `.env.example`：缺失 / 空值 / 重复 / 未记录的键，以及类型不匹配 |
| `envguard diff` | 对比两个 env 文件（如 staging 与 production），**默认遮蔽值** |
| `envguard sync` | 根据 `.env` 生成或更新 `.env.example`，用安全占位符替换真实密钥 |
| `envguard scan` | 查找泄露的密钥：AWS、GitHub、OpenAI、Anthropic、Stripe、Slack、私钥、数据库密码、高熵令牌 |

- **零依赖** —— 纯 Python 标准库实现，支持 Python 3.9+。
- **可安全分享** —— 除非显式开启，diff 和扫描结果不会输出完整的密钥值。
- **适合 CI** —— 支持 `--json` 输出和明确的退出码。
- **支持 pre-commit** —— 内置 `envguard-check` 和 `envguard-scan` 钩子。

## 安装

```bash
pip install envguard          # 发布到 PyPI 后可用
# 或直接从 GitHub 安装
pip install git+https://github.com/Mahoro-Kano/envguard.git
# 或使用 pipx / uv 隔离安装
pipx install git+https://github.com/Mahoro-Kano/envguard.git
```

也可以不安装直接运行：

```bash
git clone https://github.com/Mahoro-Kano/envguard.git
cd envguard
PYTHONPATH=src python -m envguard --help
```

## 快速开始

仓库的 [`examples/`](examples/) 目录中提供了示例文件，可以立即试用所有功能：

```bash
cd examples
envguard check --env .env.sample --example .env.example
envguard diff .env.staging.sample .env.production.sample
envguard sync --env .env.production.sample --output .env.example.generated --dry-run
envguard scan .
```

## 使用方法

### `envguard check`

将真实的 `.env` 与 `.env.example` 进行对比。

```console
$ envguard check --env .env.sample --example .env.example
envguard check  .env.sample vs .env.example
  error DB_POOL_SIZE: expected an integer (@type=int), got 'five'  (.env.sample:7)
  error STRIPE_SECRET_KEY is required but empty  (.env.sample:9)
  error PORT is defined 2 times (lines 4, 13)  (.env.sample:13)
  warn  LEGACY_FEATURE_FLAG is not documented in .env.example  (.env.sample:12)
FAILED 3 error(s), 1 warning(s)
$ echo $?
1
```

可检测的问题：

| 代码 | 级别 | 含义 |
| --- | --- | --- |
| `missing-key` | 错误 | `.env.example` 中记录的键在 `.env` 中缺失 |
| `empty-value` | 错误 | 必填键存在但值为空（可用 `--allow-empty` 关闭） |
| `duplicate-key` | 错误 | `.env` 中同一个键被定义了多次 |
| `type-mismatch` | 错误 | 值不符合 `@type` 注解 |
| `invalid-choice` / `pattern-mismatch` | 错误 | 值不符合 `@choices` / `@pattern` |
| `extra-key` | 警告（`--strict` 时为错误） | `.env` 中的键未在 `.env.example` 中记录 |
| `parse-issue` | 错误 | `.env` 中存在格式错误的行 |

选项：`--env PATH`、`--example PATH`、`--strict`、`--allow-empty`、`--json`、`-q/--quiet`。

#### 在 `.env.example` 中使用 schema 注解

注解可以写在键上方紧邻的注释行中，也可以写在行尾注释中：

```dotenv
# @type=int @required
PORT=8000
# @type=url
DATABASE_URL=postgres://user:password@localhost:5432/app
# @type=bool @optional
DEBUG=false
ADMIN_EMAIL=  # @type=email @optional
# @choices=development|staging|production
APP_ENV=development
```

支持的 `@type`：`str`、`int`、`float`、`bool`、`port`、`url`、`email`、`json`、`list`、`path`。
键**默认是必填的**，可选项请用 `@optional` 标记。

### `envguard diff`

```console
$ envguard diff .env.staging.sample .env.production.sample
envguard diff  .env.staging.sample -> .env.production.sample  (values masked)
  ~ APP_ENV                       *** -> pr****on
  ~ PORT                          *** -> ***
  ~ DATABASE_URL                  post****/app -> post****/app
  ~ STRIPE_SECRET_KEY             sk_t****UMMY -> sk_l****UMMY
  ~ LOG_LEVEL                     *** -> ***
  + REDIS_URL                     redi****79/0
1 added, 0 removed, 5 changed, 1 unchanged
```

- `+` 新增（只在右侧文件中），`-` 删除（只在左侧文件中），`~` 值发生变化。
- 值默认被遮蔽（如 `sk_t****UMMY`，较短的值显示为 `***`），因此输出可以安全地粘贴到 Slack、Issue 或 PR 中。
- `--show-values` 显示原始值，`--show-unchanged` 同时列出相同的键，`--exit-code` 在文件有差异时以 1 退出，`--json` 输出机器可读结果。

### `envguard sync`

```console
$ envguard sync --env .env.production.sample --output .env.example.generated --dry-run
--- /dev/null
+++ .env.example.generated
@@ -0,0 +1,7 @@
+APP_ENV=production
+DEBUG=false
+PORT=8080
+DATABASE_URL=postgres://prod_user:password@db.prod.internal:5432/app
+STRIPE_SECRET_KEY=
+REDIS_URL=redis://user:password@localhost:6379/0
+LOG_LEVEL=warning
  added:   APP_ENV, DEBUG, PORT, DATABASE_URL, STRIPE_SECRET_KEY, REDIS_URL, LOG_LEVEL
would create .env.example.generated  (dry run, nothing written)
```

- 保留注释、注解、空行和分区结构。
- 当 `.env.example` 已存在时，保留已有的占位符，并把新键连同其在 `.env` 中前面的注释一起追加进去。
  已有的、看起来像真实密钥的值会被替换为安全占位符。
- 智能占位符：保留端口和布尔值，保留数字，URL 中的密码替换为 `password`，公网 URL 变为
  `https://example.com`，邮箱变为 `user@example.com`，密钥类变量（名称包含 `SECRET`、`TOKEN`、
  `PASSWORD`、`API_KEY` 等）置为空。
- `--dry-run` / `-n` 只显示差异而不写入，`-o/--output` 指定目标文件，`--prune` 删除 `.env` 中已不存在的键。

> 提交前请务必检查生成的 `.env.example` —— 占位符规则很有帮助，但无法了解每个值的真实意图。

### `envguard scan`

```console
$ envguard scan .
envguard scan  .
  HIGH   .env.production.sample:4:14  Database connection string with embedded password  [post...****]
         rule: database-url-password
  HIGH   .env.staging.sample:4:14  Database connection string with embedded password  [post...****]
         rule: database-url-password
FAILED 2 potential secret(s) found in 4 file(s)
If a finding is a false positive, add '# envguard:ignore' on the same or previous line.
$ echo $?
1
```

`envguard scan [PATHS...]` 扫描文件或目录。`envguard scan --staged` 扫描 git 中**已暂存**的文件内容
（即真正会被提交的内容）。

内置规则包括：

- AWS Access Key ID 和 Secret Access Key
- GitHub 个人访问令牌（经典和细粒度）、GitLab PAT
- OpenAI 和 Anthropic API Key
- Stripe 密钥 / 受限密钥
- Slack 令牌和 Webhook URL
- Google API Key、npm、PyPI、SendGrid 和 Twilio 令牌
- 私钥块（`-----BEGIN … PRIVATE KEY-----`）
- 包含密码的数据库 / 消息队列连接串（Postgres、MySQL、MongoDB、Redis、AMQP 等）
- 赋给疑似密钥名称（`api_key`、`token`、`password` 等）的高熵值

行为说明：

- 跳过 `.git`、`node_modules`、`__pycache__`、`.venv`、构建产物和二进制文件。
- 遵循 `.gitignore`（可用 `--no-gitignore` 关闭）；`--exclude GLOB` 可排除更多路径。
- 误报可在同一行或上一行添加 `# envguard:ignore` 来忽略。
- `--no-entropy` 关闭熵检测，`--entropy-threshold N` 调整阈值。
- 发现问题时退出码为 `1`，否则为 `0`；`--json` 适用于 CI。

## pre-commit

在 `.pre-commit-config.yaml` 中添加：

```yaml
repos:
  - repo: https://github.com/Mahoro-Kano/envguard
    rev: v0.1.0
    hooks:
      - id: envguard-scan        # 阻止包含密钥的提交
      - id: envguard-check       # 确保 .env 与 .env.example 一致
        # .env 通常被 git 忽略，因此可手动运行或总是运行此钩子：
        always_run: true
        stages: [manual, pre-commit]
```

然后执行 `pre-commit install`。

## GitHub Actions

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: pip install git+https://github.com/Mahoro-Kano/envguard.git
- run: envguard scan .
- run: cp .env.example .env && envguard check   # 示例：校验文档化的配置 schema
```

## 退出码

| 代码 | 含义 |
| --- | --- |
| 0 | 成功 / 没有问题 |
| 1 | 发现问题（`check` 错误、`scan` 发现、`diff --exit-code` 存在差异） |
| 2 | 用法错误或文件不存在 |

彩色输出仅在终端（TTY）中启用，设置了 `NO_COLOR`、`TERM=dumb` 或传入 `--no-color` 时会关闭。

## 开发

```bash
pip install -e ".[dev]"
python -m unittest discover -s tests -v
python -m pytest -q
```

参见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE) © 2026 envguard contributors
