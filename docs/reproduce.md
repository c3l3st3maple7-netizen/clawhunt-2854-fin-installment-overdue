# 复现说明（reproduce）

本单的验证分三层：不需要网络的本地门禁、需要一台 PostgreSQL 16 的完整门禁，以及 CI 上的一次性复现。
三层跑的是同一套用例，任何一层失败都说明交付物有问题。

## 第一层：离线门禁（不联网）

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # 只有这一步需要网络；之后全部离线
python -m ruff check --force-exclude .
python -m mypy app tests
```

期望输出：

```
All checks passed!
Success: no issues found in 20 source files
```

依赖全部锁定版本（`fastapi==0.165.0`、`sqlalchemy==2.1.9`、`alembic==1.20.1`、
`psycopg[binary]==3.3.9`、`pytest==9.2.0`、`freezegun==1.5.5`、`ruff==0.17.6`、`mypy==2.4.1`），
所以门禁结果不随环境漂移。`app/` 不 import 任何会外发数据的 SDK，`tests/test_security.py` 会扫描源码来守住这一条。

## 第二层：完整门禁（真 PostgreSQL 16，TCP + SCRAM）

```bash
sh scripts/test.sh
```

脚本依次执行：`scripts/pg_start.sh`（本地 PostgreSQL 16.4，端口 55718，SCRAM 认证，fsync=off 只用于
一次性 QA 库）→ ruff → mypy → `pytest` → trap 里 `scripts/pg_stop.sh`。已有的 `DATABASE_URL`
可用时不会再起本地实例，直接连它。

期望输出（原文见 `docs/test-results.txt`，这一份是在全新 venv 里跑出来的）：

```
================= 140 passed, 3 warnings in 3.71s ==================
```

其中包含：

- `tests/test_schema.py` 会新建临时库，跑 Alembic `upgrade head → downgrade 到 0003 → downgrade base →
  upgrade head` 往返（每个 revision 的 `downgrade()` 都被执行），再与 ORM 元数据逐表比对
  列/可空性/CHECK 约束名，最后删掉临时库 —— 迁移与代码不会漂移。
- `tests/test_concurrency.py` 用两个独立连接的实例同刻运行逾期任务，断言 2 笔只计一次、日志各 1 行。

数据库要求：PostgreSQL 16.x，`CREATE DATABASE` 权限（迁移一致性测试要建临时库），时区库可用
（`zoneinfo` + 系统 tzdata）。

## 第三层：CI（可点开的证据）

`.github/workflows/ci.yml` 在 push 到 `main` 时运行：GitHub Actions 起 `postgres:16` 服务容器，
Python 3.11 与 3.12 各跑一遍「版本 → pip install → ruff → mypy → Alembic
`upgrade head → downgrade base → upgrade head`（原始输出写入 `deliver/alembic.log`）→ pytest → 端到端 demo」，
日志作为 `ci-logs-python3.1x` 附件保存 90 天。

手动复现同一件事：

```bash
docker run -d --name pg16 -e POSTGRES_USER=poc -e POSTGRES_PASSWORD=poc_local_pw \
  -e POSTGRES_DB=qa_2854 -p 5432:5432 postgres:16
export DATABASE_URL='postgresql+psycopg://poc:poc_local_pw@127.0.0.1:5432/qa_2854'
export SKIP_PG_START=1
alembic upgrade head
alembic current
alembic downgrade base
alembic current
alembic upgrade head
python -m pytest -v
# pytest 在会话结束时用 ORM 元数据删表，alembic_version 仍在；先清空 schema 再让 Alembic 从空库建表
psql -h 127.0.0.1 -U poc -d qa_2854 -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
sh scripts/demo.sh
```

## 端到端演示（人工看一眼就能核对 AC）

```bash
sh scripts/demo.sh        # 起库 → 迁移 → 演示；原文见 docs/demo-output.txt
```

它用虚构数据建一个站点、一个计划、三期回款，然后打印：第 3 天不逾期、第 4 天逾期、重复运行 0 新增、
逾期后部分收款保持 overdue、超额收款 422、会所负责人减免通过而普通成员 403、手工取消 409、计划变更取消
通过、结清时写入 `overdue_days`，最后列出 `payment_item_status_logs` 的审计行并核对收款台账。
演示结束后删掉自己造的虚构行，不留数据。
