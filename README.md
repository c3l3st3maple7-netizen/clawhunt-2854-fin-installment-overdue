# 分期回款状态机与每日逾期判定任务（S4-FIN-004）

会员空间平台的回款分期：`pending → partially_received → received` 的状态机、按站点配置的宽限期与
每日 01:00 的逾期判定任务、状态日志表与收款台账。所有状态变化写 `payment_item_status_logs`
（前后状态、触发来源、操作人或任务名、时间）；非法跳转在领域层抛 `DomainError`，接口统一返回
`409`，非法跳转永远到不了数据库。

后端 Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16；金额一律以「分」存整数；配置与密钥只
从环境变量读取；身份先用 S2-IAM 接口桩（见第六节），财务领域代码不依赖令牌形态。

## 一、快速运行

```bash
python -m pip install -r requirements.txt
export DATABASE_URL='postgresql+psycopg://postgres:***@127.0.0.1:55718/qa_2854'   # 只从环境变量读取

alembic upgrade head      # 建表 / 升级到最新 revision（alembic.ini + alembic/versions/）
alembic downgrade base    # 逆序执行每个 revision 的 downgrade()，清空业务表
alembic upgrade head      # 再从空库建回来

sh scripts/test.sh        # 真 PostgreSQL 16.4（TCP + SCRAM）→ ruff → mypy → pytest
sh scripts/demo.sh        # Alembic 迁移 + 端到端演示，原文输出见 docs/demo-output.txt
sh scripts/migrate.sh     # 只跑迁移（生产入口：python -m app.migrate 是 alembic upgrade head 的封装）
```

`scripts/test.sh` 用 `scripts/pg_start.sh` 拉起本地 PostgreSQL 16（端口 55718，SCRAM 认证），
跑完由 trap 调 `scripts/pg_stop.sh` 停掉；已有一个可用的 `DATABASE_URL` 时不会再起本地实例。
CI 使用 PostgreSQL 16 服务容器，命令见第八节。

## 二、状态转换表

| 当前状态 | 收款（部分） | 收款（结清） | `mark_overdue` | `waive` | `cancel` |
|---|---|---|---|---|---|
| `pending` | → `partially_received` | → `received` | → `overdue` | → `waived` | → `cancelled` |
| `partially_received` | 状态不变，记台账 | → `received` | → `overdue` | → `waived` | → `cancelled` |
| `overdue` | 状态不变，记逾期后仍为 `overdue` | → `received`，写 `overdue_days` | — | → `waived` | → `cancelled` |
| `received` / `waived` / `cancelled` | 全部拒绝 `409 illegal_transition` | | | | |

合法边共 13 条（`app/finance/state_machine.py` 的 `TRANSITIONS`），其余 17 个（状态, 动作）组合一律
`409`；`tests/test_matrix.py` 把 30 个组合逐个真调用一遍，`tests/test_transitions.py` 另外断言
合法边集合与上表完全相等。

三处容易做错、这里明确：

1. **逾期后收到部分款不清零逾期状态。** 钱记进收款台账（`fin_payment_receipt`），状态保持
   `overdue`。若退回 `partially_received`，下一次逾期判定会把同一笔再算一次「新增逾期」，逾期日志
   和金额都会重复计数。
2. **`overdue` 只在收到全额时转 `received`**，并写 `overdue_days = 结清日 − 到期日`（同一天结清为 0）。
3. **`partially_received` 收到第二笔部分款不写状态日志**：状态没有变化，日志只记真实变化（表上有
   `CHECK (from_status <> to_status)` 兜底），收款明细以台账为准。

错误码一览：

| 场景 | 状态码 | `code` |
|---|---|---|
| 非法跳转（含在 `received`/`waived`/`cancelled` 上做任何变更） | `409` | `illegal_transition` |
| 手工取消（非计划变更） | `409` | `cancel_requires_plan_change` |
| 非会所负责人发起减免 | `403` | `forbidden` |
| 减免缺审批单号（<3 字） | `422` | `approval_required` |
| 收款金额 ≤ 0 | `422` | `invalid_amount` |
| 收款超过未结余额 | `422` | `amount_exceeds_outstanding` |
| 令牌/身份头缺失或损坏 | `401` | `invalid_identity` |
| 角色未知 | `403` | `unknown_role` |
| 组织/站点越界 | `403` | `out_of_scope` |
| 对象不存在或已软删除 | `404` | `not_found` |

## 三、逾期判定与 01:00 调度

`due_date + grace_days`（`fin_site_config.grace_days`，默认 3）之后仍未结清 → `overdue`。日期按
**站点时区**（`fin_site_config.timezone`，默认 `Asia/Shanghai`）计算，不是服务器时区：

| 到期日 | 宽限 | 判定日（站点本地） | 结果 |
|---|---|---|---|
| 2026-03-10 | 3 | 2026-03-13（第 3 天） | 不逾期 |
| 2026-03-10 | 3 | 2026-03-14（第 4 天） | 逾期，`overdue_days = 4` |

- 一次运行输出**本次新增逾期笔数与金额（分）**，金额取「未结余额」`amount - received - waived`。
- **幂等可重跑**：第二次运行 `newly_overdue_count = 0`、`newly_overdue_amount_cents = 0`，已逾期
  笔数计入 `idempotent_skipped`，状态日志不新增行。
- **并发安全**：扫描用 `SELECT … FOR UPDATE SKIP LOCKED`，两个实例同时到点也不会重复计数。
- 时区名写错或缺失时回退到默认时区并继续跑，不让整夜任务因一条配置崩掉。
- 进入 `overdue` 一律走 `mark_overdue()`（同一个受控边），任务不直接改 `status`，所以
  `received`/`waived`/`cancelled` 不可能被拉回 `overdue`。

调度用 `app/finance/scheduler.py`：各站点时区不同，不能用一个全局 cron 表达「每个站点 01:00」，
所以循环每分钟醒一次，对「本地时间已过 01:00 且今天还没判过」的站点逐个运行：

```bash
python -m app.finance.scheduler --dry-run   # 打印各站点下一次 01:00（UTC 表示）
python -m app.finance.scheduler --once      # 跑一轮即退出（cron/K8s Job 用）
python -m app.finance.scheduler             # 常驻循环（容器/systemd 入口）
```

`--now` 可注入时间用于演练。任务本身幂等，进程重启或重复实例不会多记一笔。

## 四、数据表与迁移

| 表 | 说明 |
|---|---|
| `fin_site_config` | 站点时区、宽限天数（`grace_days` 0~60 有 CHECK） |
| `fin_payment_plan` | 回款计划（合同、总额） |
| `fin_payment_item` | 分期（到期日、金额、已收、已减免、状态、`overdue_days`、结清日、审批单号） |
| `fin_payment_receipt` | 收款台账，一笔一行，可重新推导 `received_cents` |
| `payment_item_status_logs` | 状态日志（订单点名的表名）：`from_status`、`to_status`、`trigger_source`、`operator_id`、`task_name`、`detail`、`created_at` |

业务表统一含 `id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、
`deleted_at`（软删除）；状态日志是只追加的审计表，用 `operator_id` / `task_name` 代替 `created_by`。

金额与状态由数据库自己也把关：`amount_cents > 0`、`received_cents + waived_cents <= amount_cents`、
`status IN (…6 个值…)`、`from_status <> to_status` 等 CHECK 约束，绕过代码写脏数据会直接报错。

迁移用 **Alembic**（`alembic==1.20.1` 已锁定在 `requirements.txt`）：`alembic.ini`、`alembic/env.py`
（从 `DATABASE_URL` 读取连接串，`target_metadata = Base.metadata`）与 `alembic/versions/` 下五个有序
revision，**每个 revision 都同时实现了 `upgrade()` 与 `downgrade()`**：

| revision | 表 | downgrade |
|---|---|---|
| `0001_site_config` | `fin_site_config` | 逆序删索引与表 |
| `0002_payment_plan` | `fin_payment_plan` | 同上 |
| `0003_payment_item` | `fin_payment_item` | 同上 |
| `0004_payment_item_status_logs` | `payment_item_status_logs` | 同上 |
| `0005_payment_receipt` | `fin_payment_receipt` | 同上 |

PostgreSQL 16.4 实库上 `upgrade head → downgrade base → upgrade head` 的原始输出：

```
$ psql -c "select version();"
PostgreSQL 16.4 on x86_64-pc-linux-gnu, compiled by gcc (Ubuntu 7.5.0-3ubuntu1~18.04) 7.5.0, 64-bit

$ alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_site_config, fin_site_config: per-site grace window and timezone
INFO  [alembic.runtime.migration] Running upgrade 0001_site_config -> 0002_payment_plan, fin_payment_plan: one instalment plan per contract
INFO  [alembic.runtime.migration] Running upgrade 0002_payment_plan -> 0003_payment_item, fin_payment_item: one instalment row moved by the state machine
INFO  [alembic.runtime.migration] Running upgrade 0003_payment_item -> 0004_payment_item_status_logs, payment_item_status_logs: append-only audit trail of every real status change
INFO  [alembic.runtime.migration] Running upgrade 0004_payment_item_status_logs -> 0005_payment_receipt, fin_payment_receipt: one row per receipt, so received_cents can be re-derived
$ alembic current
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
0005_payment_receipt (head)
$ alembic downgrade base
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running downgrade 0005_payment_receipt -> 0004_payment_item_status_logs, fin_payment_receipt: one row per receipt, so received_cents can be re-derived
INFO  [alembic.runtime.migration] Running downgrade 0004_payment_item_status_logs -> 0003_payment_item, payment_item_status_logs: append-only audit trail of every real status change
INFO  [alembic.runtime.migration] Running downgrade 0003_payment_item -> 0002_payment_plan, fin_payment_item: one instalment row moved by the state machine
INFO  [alembic.runtime.migration] Running downgrade 0002_payment_plan -> 0001_site_config, fin_payment_plan: one instalment plan per contract
INFO  [alembic.runtime.migration] Running downgrade 0001_site_config -> , fin_site_config: per-site grace window and timezone
$ alembic current
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
$ alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_site_config, fin_site_config: per-site grace window and timezone
INFO  [alembic.runtime.migration] Running upgrade 0001_site_config -> 0002_payment_plan, fin_payment_plan: one instalment plan per contract
INFO  [alembic.runtime.migration] Running upgrade 0002_payment_plan -> 0003_payment_item, fin_payment_item: one instalment row moved by the state machine
INFO  [alembic.runtime.migration] Running upgrade 0003_payment_item -> 0004_payment_item_status_logs, payment_item_status_logs: append-only audit trail of every real status change
INFO  [alembic.runtime.migration] Running upgrade 0004_payment_item_status_logs -> 0005_payment_receipt, fin_payment_receipt: one row per receipt, so received_cents can be re-derived
$ alembic current
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
0005_payment_receipt (head)
```

（完整原始日志含每次 `current` 与 `Context impl PostgresqlImpl` 行见 `docs/test-results.txt`。）

`scripts/migrate.sh` 生产入口调用 `python -m app.migrate`（Alembic 的薄封装，默认 `upgrade head`）；
`tests/test_schema.py` 在一个临时库上真跑 `upgrade head → downgrade 到 0003 → downgrade base →
upgrade head` 往返，再与 ORM 元数据逐表比对列、可空性和 CHECK 约束名，迁移与代码不会悄悄漂移。

## 五、接口

| 方法 | 路径 | 角色 | 说明 |
|---|---|---|---|
| POST | `/api/finance/payment-items/{item_id}/receipts` | 任何本组织本站点成员 | 登记收款（`amount_cents`、可选 `settle_date`）；默认结清日取站点本地日历日 |
| POST | `/api/finance/payment-items/{item_id}/waive` | 仅 `site_manager` | 减免（`approval_no` 必填 ≥3 字） |
| POST | `/api/finance/payment-items/{item_id}/cancel` | — | 手工取消一律 `409`；计划变更见下 |
| POST | `/api/finance/plans/{plan_id}/plan-change-cancel` | `site_manager` / `finance_admin` | 计划变更触发的取消，只取消未结清分期，可重复调用 |
| POST | `/api/finance/overdue-runs` | `site_manager` / `finance_admin` | 运行逾期判定，`now_utc` 可注入，返回新增笔数与金额（分） |
| GET | `/api/finance/payment-items/{item_id}` | 本组织本站点 | 状态、已收、已减免、未结、`overdue_days`、结清日 |
| GET | `/api/finance/payment-items/{item_id}/receipts` | 同上 | 收款台账 |
| GET | `/api/finance/payment-items/{item_id}/status-logs` | 同上 | 状态日志（含 `trigger_source`、`task_name`） |
| GET | `/healthz` | — | 存活探针 |

身份头：`X-User-Id`、`X-Role`、`X-Org-Id`、`X-Site-Id`（`role ∈ member | site_manager |
finance_admin`），只在本组织本站点内可见；越界 `403 out_of_scope`。

## 六、对接点

**S2-IAM（身份、角色与数据范围）** —— `app/main.py`：

```python
def identity(x_user_id: str, x_role: str, x_org_id: str, x_site_id: str) -> Identity
# Identity(user_id: UUID, role: str, org_id: UUID, site_id: UUID)
```

接入真实 IAM 时只替换这一个函数（从令牌解出 user_id/role/org_id/site_id，并校验签名与有效期），
财务领域代码与校验顺序都不动。

**计划变更** —— `app/finance/plan_change.py::cancel_open_items(session, plan_id, org_id, site_id,
operator_id, reason)`：本单只提供被调用的领域函数与一个演示入口，真实的计划变更工单（改合同、缩范围）
由别的模块发；`cancelled` 除此之外没有第二条路。

**未涉及**：短信/邮件通知、发票对接、对账文件导出不在本单范围；需要时按上面同样的接口桩方式接入。

## 七、验收标准对照

| AC | 原文 | 实现 | 测试 |
|---|---|---|---|
| 1 | 状态转换表的全部合法与非法跳转都有单元测试，非法跳转返回 409 | `TRANSITIONS` 13 条合法边 + 5 个领域函数；非法一律 `DomainError(409)` | `tests/test_transitions.py`（合法边集合、终态、规则细节）、`tests/test_matrix.py`（6×5=30 组合真调用 + 终态 HTTP 409）、`tests/test_api.py` |
| 2 | 到期日后第 3 天不判逾期、第 4 天判逾期（freezegun 测试） | `is_overdue()` 用 `today > due_date + grace_days`，按站点时区取「今天」 | `tests/test_overdue_job.py`（`freeze_time` 冻结真实时钟 + 边界日 + 时区/宽限差异） |
| 3 | 任务连续运行两次，逾期笔数与日志条数不变 | 已逾期行计入 `idempotent_skipped`，不写日志；`FOR UPDATE SKIP LOCKED` | `tests/test_overdue_job.py::test_running_the_job_twice_changes_neither_count_nor_log_rows`、`tests/test_concurrency.py` |
| 4 | 非会所负责人发起减免返回 403 | `waive()` 先判角色，`site_manager` 之外（含 `finance_admin`）一律 403 | `tests/test_api.py::test_waive_by_member_answers_403`、`::test_waive_by_finance_admin_answers_403`、`tests/test_transitions.py` |

## 八、测试与 CI

```bash
python -m pytest -v                       # 全部用例（真 PostgreSQL 16.4）
python -m pytest -q -k "overdue"          # AC2/AC3
python -m pytest tests/test_schema.py     # 迁移与 ORM 一致性
```

| 文件 | 覆盖 |
|---|---|
| `tests/test_transitions.py` | 转换表、每条规则、越界金额、审批单号、终态 |
| `tests/test_matrix.py` | 30 个（状态, 动作）组合 + 终态 HTTP 409 |
| `tests/test_overdue_job.py` | AC2 边界、站点时区、宽限、幂等、软删除 |
| `tests/test_concurrency.py` | 行锁跳过、两实例同刻、事后重跑 |
| `tests/test_api.py` | AC1/AC4 的 HTTP 断言、越权、错误码、台账、日志 |
| `tests/test_schema.py` | Alembic 链与 upgrade/downgrade/upgrade 往返、迁移 = ORM、状态日志列、CHECK 约束 |
| `tests/test_scheduler.py` | 各站点 01:00、跨 DST、当天不重复 |
| `tests/test_security.py` | 无外发、无凭据、无个人联系方式、虚构数据 |

**CI**：`.github/workflows/ci.yml` 在 GitHub Actions 上起 `postgres:16` 服务容器，Python
3.11 与 3.12 各跑一遍 `ruff` → `mypy` → Alembic `upgrade head → downgrade base → upgrade head`
（原始日志写入 `deliver/alembic.log`）→ `pytest`（含迁移往返与 ORM 一致性）→ 演示，服务容器版本与线上一致。
原始输出（`docs/test-results.txt`、`docs/demo-output.txt`）已在仓库中。

## 九、Data handling and safety

- 全部为虚构数据：固定的假 org/site UUID、假合同与金额，不出现任何真实个人信息、企业信息或客户名称。
- 配置与密钥只从环境变量读取（`DATABASE_URL`）；仓库中唯一的密码是本地一次性 QA 库的
  `poc_local_pw`，不指向任何真实系统。
- 不引入向境外发送数据的第三方 SDK：`app/` 不 import httpx/requests/urllib/socket 等，
  `tests/test_security.py` 会扫描源码，出现即失败。
- 租户隔离：每个请求都按 `org_id` + `site_id` 校验，越界 `403`；软删除对象 `404`。
- 审计：每次真实状态变化都留一行日志（来源 + 操作人/任务名 + 时间），收款另有台账可核对。
- 金额只以整数「分」流转，接口层用 `gt=0`、`le=10**12` 与领域校验双重拦截。

## 十、假设与限制

- IAM 用接口桩（第四节已声明对接点）；本单不含令牌签发、登录与角色管理。
- 计划变更来自别的工单，本单提供领域函数与演示入口，不实现合同变更流程。
- 调度器是单进程循环（容器/systemd 常驻），未打包成 K8s CronJob；即使多跑，任务幂等 + SKIP LOCKED
  也不会重复计数。
- `overdue_days` 在「转为逾期」时定格，结清时按「结清日 − 到期日」重写；不按天累加。
- 时区依赖 `zoneinfo` 与系统 tzdata（镜像需带 tzdata，Python 官方镜像已含）。
- 迁移使用 Alembic（五个 revision，全部 `upgrade()`/`downgrade()` 可逆）；不保留旧的纯 SQL 文件 runner。
