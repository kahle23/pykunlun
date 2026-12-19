# task.plan — 断点可续的多步骤计划任务

> `pykunlun.task.plan` 把一项大任务拆成有序步骤，交给可随时更换的执行方认领执行：失败按预算自动重试，中断后凭库里的状态接着跑，全程留有事件流水。零第三方依赖，内置 SQLite 实现。

## 模块概述

先认识五个概念：

| 概念 | 对应类 | 一句话 |
|------|--------|--------|
| 任务 | `PlanTask` | 一次具体的计划任务，有目标、状态、重试预算、心跳与超时配置 |
| 步骤 | `TaskStep` | 计划里要做的事，按 `seq` 串行；可声明依赖，可单独设预算和超时 |
| 执行 | `TaskRun` | 实际的一次尝试；失败重试就是给同一步骤新增一条执行 |
| 事件 | `TaskEvent` | 流水账，每次状态流转自动记一条；状态对不上时以事件流水为准 |
| 产物 | `TaskArtifact` | 任务或步骤产出的文件、报告的登记，登记时不读文件内容 |

代码组织：

| 名称 | 干什么 |
|------|--------|
| `state` 子模块 | 状态机常量与裁决纯函数：合法状态集、流转表、失败去向、依赖就绪判定 |
| `model` 子模块 | 上面五个数据类，都有 `to_dict()` / `from_dict()`；字段表见 [state.md](./state.md#数据模型) |
| `PlanTaskService` | 抽象基类：全部业务操作的方法约定，要接自己的后端就继承它 |
| `PlanTaskManager` | 服务管理器：按实例名管理多个后端实例，方法逐一转发 |
| `SqlitePlanTaskService` | 内置实现：SQLite 单文件存储，只用标准库，随包开箱即用 |

全部名字从包顶层导入：`from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService`。

分工：

- 本包只放抽象和零依赖的内置实现。要 MySQL 等数据库后端，用上层包 baibao 提供的实现，注册进 `PlanTaskManager` 之后用法不变。
- pykunlun 自己没有命令行入口。上层包 baibao 在这套库 API 之上提供了命令行工具（`python -m baibao pt ...`），子命令用法见 baibao 的文档。
- 安装与全库通用约定见[总索引](../../README.md)。

两条贯穿全篇的约定：

- **计划与尝试分开。** 步骤是"计划里要做的事"，执行是"实际的一次尝试"。失败重试不修改原执行，而是给同一步骤新增一次执行，步骤的语义不被重试污染。
- **数据库是唯一真相源。** 状态只存在库里，执行方（AI 会话、脚本、定时任务）只是可随时替换的执行单元。会话中断后，新的执行方认领同一步骤就能接手，前序成果随认领结果一起返回。

## 快速上手

建任务 → 拆步骤 → 循环「认领、上报成功」，直到没有可认领的步骤，任务自动完成：

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))  # 实际给一个固定路径
mgr.setup()
tid = mgr.create_task(PlanTask(title="补全文档", goal="补全两个模块的 README"))
mgr.add_steps([TaskStep(task_id=tid, name="调研", instruction="分析文档缺口"),
               TaskStep(task_id=tid, name="写文档", instruction="补全 README")])
while (pkg := mgr.claim_next_step(tid, session_id="s1")) is not None:
    mgr.finish_run(pkg["run_id"], output="done", summary=f"{pkg['step']['name']}完成")
mgr.get_task(tid).status          # 'completed'
```

`claim_next_step` 返回"续跑上下文包"：当前步骤、本次执行的 `run_id`、前序步骤的成果摘要，拿到就能直接派活，不用再查库。下面的示例都经 `PlanTaskManager` 调用；它把方法逐一转发给注册的 service，末尾多一个 `name=` 参数选实例，省略用默认实例，见[服务实例管理](#服务实例管理)。

## 状态与流转

任务、步骤、执行各有各的状态集：任务 `pending / running / paused / completed / failed / cancelled`，步骤 `pending / running / succeeded / failed / skipped`，执行 `running / succeeded / failed / timeout / cancelled`。哪些流转合法、失败后按重试预算怎么裁决去向、步骤依赖怎么算就绪、三个不走流转表的管理动作，全表见 [state.md](./state.md)；五个数据类的字段表也在那一篇。取值和流转表都是导出的公开常量，判断"失败后能不能重试""依赖满足了没有"直接查常量，不必硬编码字符串。

## 建任务

`create_task(task)` 插入一条 `pending` 任务，回填并返回新 id。建好后可改业务字段：`update_task(id, fields)` 只接受白名单字段（`title`、`goal`、`params`、`max_retries`、`heartbeat_timeout_sec`、`timeout_sec`），白名单外的键被忽略，不做任何修改。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="旧库迁移", goal="把旧表迁到新库",
                               params={"batch": 100}, created_by="zhangsan"))
mgr.get_task(tid).status                  # 'pending'
mgr.get_task(tid).params                  # {'batch': 100}
mgr.get_task(99999) is None               # True —— id 不存在返回 None
mgr.update_task(tid, {"title": "历史库迁移"})      # True
mgr.update_task(tid, {"status": "completed"})     # False —— 状态不在白名单，改不动
mgr.get_task(tid).title                   # '历史库迁移'
```

`heartbeat(id)` 手动刷新任务心跳。认领、上报、释放这些写操作都会顺带刷新（活动即心跳），只有执行长指令、期间没有任何写操作时才需要手动调。

## 拆步骤

`add_step(step)` 追加一个步骤，`add_steps(steps)` 批量追加（同一事务，全部校验通过才插入）。校验规则：`name`、`instruction` 非空；`step_type` 在合法值内；`depends_on` 只能引用同任务更早的 `seq`（防自依赖和环）；显式 `seq` 不得与已有步骤冲突。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G", max_retries=3))
a = mgr.add_step(TaskStep(task_id=tid, name="调研", instruction="分析结构"))
b = mgr.add_step(TaskStep(task_id=tid, name="实施", instruction="改代码", seq=2, max_retries=1))
mgr.get_step(a).seq               # 1 —— 缺省按 max(seq)+1 取号
mgr.get_step(a).max_retries       # 3 —— 未指定时继承任务级预算
mgr.get_step(b).max_retries       # 1 —— 显式指定优先
mgr.add_step(TaskStep(task_id=tid, name="坏类型", instruction="i", step_type="magic"))  # ValueError
```

批量声明依赖：

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
n = mgr.add_steps([TaskStep(task_id=tid, name="拉取", instruction="fa"),
                   TaskStep(task_id=tid, name="清洗", instruction="fb", depends_on=[1]),
                   TaskStep(task_id=tid, name="入库", instruction="fc", depends_on=[1, 2])])
n                                                     # 3
[(s["seq"], s["name"]) for s in mgr.list_steps(tid)]  # [(1, '拉取'), (2, '清洗'), (3, '入库')]
mgr.add_step(TaskStep(task_id=tid, name="回填", instruction="fd", depends_on=[2, 2]))  # ValueError —— 依赖含重复 seq
```

常见校验失败与报错原文：

| 调用 | 报错 |
|------|------|
| `name` 或 `instruction` 只有空白 | `步骤 name 不能为空` / `步骤 'x' 的 instruction 不能为空` |
| `step_type` 不在合法值内 | `非法的 step_type: 'magic'（合法值: ['agent', 'bash', 'condition', 'human_approval']）` |
| `depends_on` 引用了不早于自身的 seq | `步骤 'b' 的 depends_on 只能引用同任务更早的 seq （非法: [3]，自身 seq=3）` |
| 显式 `seq` 与已有步骤冲突 | `步骤 seq=1 与已有步骤冲突（当前最大 seq=1）` |
| 任务 id 不存在 | `任务不存在: id=999` |
| `add_steps` 传空列表，或步骤跨任务 | `steps 不能为空` / `批量导入的步骤须属于同一任务（发现 [1, 101]）` |

## 认领与执行

### 认领下一步骤

执行方取活的唯一入口：`claim_next_step` 原子认领下一个可执行的 pending 步骤，并创建一条 running 执行。多个执行方（多进程、多线程）同时认领，同一步骤只有一个拿得到，其余的拿到后面的步骤或空手而归。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `task_id` | int | 是 | - | 任务 id |
| `session_id` | str \| None | 否 | `None` | 执行会话标识，盖章在执行记录上 |
| `agent_name` | str \| None | 否 | `None` | 执行外壳标识，盖章在执行记录上 |
| `ignore_deps` | bool | 否 | `False` | 逃生开关：`True` 无视依赖声明，按 seq 最小认领 |

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
mgr.add_steps([TaskStep(task_id=tid, name="调研", instruction="fa"),
               TaskStep(task_id=tid, name="写文档", instruction="fb")])
pkg = mgr.claim_next_step(tid, session_id="s1", agent_name="bot")
pkg["task"]["status"]        # 'running' —— 首次认领把任务从 pending 带入 running
pkg["step"]["name"]          # '调研' —— 认领 seq 最小的可执行步骤
pkg["step"]["status"]        # 'running'
pkg["run_id"] >= 1           # True
pkg["context"]               # [] —— 还没有前序成果
mgr.finish_run(pkg["run_id"], output="省略", summary="调研完成：3 处缺口")
pkg2 = mgr.claim_next_step(tid, session_id="s2")
pkg2["context"]              # [{'seq': 1, 'name': '调研', 'result_summary': '调研完成：3 处缺口'}]
```

上下文包各键：

| 键 | 内容 |
|----|------|
| `task` | 任务全部字段（字典） |
| `step` | 当前步骤全部字段（字典） |
| `run_id` | 本次执行的 id，上报成功或失败都用它 |
| `context` | 前序已完成步骤的摘要列表，每项含 `seq`、`name`、`result_summary`，按 seq 升序；被跳过的步骤摘要为 `"[已跳过] 原因"`，跳过原因借此传给后续步骤 |

边界行为：

- 任务不存在抛 `ValueError`（`任务不存在: id=…`）。
- 任务不是 `pending`/`running`（已暂停或终态）返回 `None`；没有 pending 步骤返回 `None`。
- 任务内任一步骤声明了 `depends_on` 就启用依赖感知：按 seq 升序找第一个依赖全部就绪的步骤（怎么算就绪见 [state.md](./state.md#依赖就绪判定)），全都未就绪也返回 `None`；没有任何声明时保持原行为（认领 seq 最小的 pending）。
- 返回 `None` 只说明现在无事可做，用 `get_task` 看任务状态判断是做完了、被暂停还是失败了。

### 上报成功

`finish_run` 成功结束一次执行：执行置 `succeeded`，步骤置 `succeeded` 并写入结果摘要。当任务已没有 pending/running/failed 步骤时，任务自动置 `completed`（跳过的步骤视同完成，不挡任务完成）。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `run_id` | int | 是 | - | 认领返回的执行 id |
| `output` | str | 否 | `""` | 执行输出原文，落执行记录 |
| `summary` | str \| None | 否 | `None` | 一句话结果摘要，写进步骤 `result_summary`，是后续步骤的上下文来源；缺省截取 `output` 前 2000 字 |
| `token_usage` | int \| None | 否 | `None` | 本次执行 token 消耗，仅落执行记录 |

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
pkg = mgr.claim_next_step(tid)
ok = mgr.finish_run(pkg["run_id"], output="x" * 3000)
ok                                                   # True
len(mgr.get_step(sid).result_summary)                # 2000 —— summary 缺省截取 output 前 2000 字
mgr.finish_run(pkg["run_id"], output="again")        # False —— 执行已是终态，不重复流转
mgr.get_task(tid).status                             # 'completed' —— 最后一步完成，任务自动完成
```

执行不存在，或已不是 `running` 时返回 `False`。

### 上报失败

`fail_run(run_id, error)` 把执行置 `failed`，步骤去向按重试预算自动裁决（预算语义见 [state.md](./state.md#失败去向裁决)）。返回值说明去向：

| 返回值 | 含义 |
|--------|------|
| `'retried'` | 预算未耗尽：步骤回 `pending`（`retry_count` +1），任务不变，等下次认领 |
| `'step_failed'` | 预算耗尽：步骤置 `failed`，任务连带置 `failed` |
| `''` | 执行已是终态，这次上报没生效 |

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G", max_retries=1))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
pkg = mgr.claim_next_step(tid)
d1 = mgr.fail_run(pkg["run_id"], "第一轮失败")
d1                                            # 'retried' —— 预算内，步骤回队列
mgr.get_step(sid).status                      # 'pending'
mgr.get_step(sid).retry_count                 # 1
mgr.get_task(tid).status                      # 'running' —— 单次失败不动任务
pkg2 = mgr.claim_next_step(tid)
pkg2["run_id"] == pkg["run_id"]               # False —— 重试是同一步骤的新一次执行
d2 = mgr.fail_run(pkg2["run_id"], "第二轮失败")
d2                                            # 'step_failed' —— 预算耗尽，终败
mgr.get_step(sid).status                      # 'failed'
mgr.get_task(tid).status                      # 'failed' —— 任务连带失败
mgr.claim_next_step(tid) is None              # True —— failed 任务不再派发
```

### 释放执行

`release_run(run_id, reason="")` 是管理动作：把一个还停在 running 的执行置 `cancelled`，所属步骤还回队列，`retry_count` 不变（释放不算失败，不消耗预算），任务保持 `running`。执行方会话已结束、活还没干完时用它，而不是 `fail_run`。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G", max_retries=1))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
pkg = mgr.claim_next_step(tid)
outcome = mgr.release_run(pkg["run_id"], reason="会话中断")
outcome                                            # 'released'
mgr.get_run(pkg["run_id"]).status                  # 'cancelled'
mgr.get_step(sid).status                           # 'pending' —— 步骤还回队列
mgr.get_step(sid).retry_count                      # 0 —— 预算没动
p3 = mgr.claim_next_step(tid)
p3 is not None                                     # True —— 换个执行方能接着拿
```

执行不存在或已不是 `running` 时返回 `''`。

## 跳过与重试

### 跳过

`skip_step(id, reason="")` 跳过 pending 步骤（`pending → skipped`）。跳过视同有意完成：原因以 `"[已跳过] …"` 写进步骤摘要，随认领进入后续步骤的上下文，下游由此知道这一步为什么没有产出。执行中的步骤不能跳。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
mgr.add_steps([TaskStep(task_id=tid, name="one", instruction="i1"),
               TaskStep(task_id=tid, name="two", instruction="i2"),
               TaskStep(task_id=tid, name="three", instruction="i3")])
ids = [s["id"] for s in mgr.list_steps(tid)]
p = mgr.claim_next_step(tid)
mgr.finish_run(p["run_id"], output="ok", summary="一完成")
skipped = mgr.skip_step(ids[1], reason="产物已生成")
skipped                                         # True
mgr.get_step(ids[1]).result_summary             # '[已跳过] 产物已生成'
p2 = mgr.claim_next_step(tid)
p2["step"]["name"]                              # 'three'
p2["context"][1]["result_summary"]              # '[已跳过] 产物已生成' —— 原因传给了后续步骤
again = mgr.skip_step(ids[1])
again                                           # False —— 非 pending 不能跳
```

跳过影响任务完成判定：`running` 任务剩下的步骤全被跳过时，任务自动置 `completed`；从未认领过的任务跳完全部步骤仍保持 `pending`（`pending → completed` 不是合法流转）。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
mgr.add_steps([TaskStep(task_id=tid, name="one", instruction="i1"),
               TaskStep(task_id=tid, name="two", instruction="i2")])
ids = [s["id"] for s in mgr.list_steps(tid)]
mgr.skip_step(ids[1], reason="砍需求")
p = mgr.claim_next_step(tid)
mgr.finish_run(p["run_id"], output="ok", summary="一完成")
mgr.get_task(tid).status      # 'completed' —— 跳过的步骤视同完成，不挡任务完成
```

### 手动重试

`retry_step(id, force=False)` 把 `failed` 或 `skipped` 的步骤重置回 `pending`，预算 +1；任务若已因该步骤 `failed`，一并复活为 `running`。`skipped` 步骤复活时清空跳过标记和结束时间。它和 `release_run` 都是绕过自动流转表的管理动作，全表见 [state.md](./state.md#不走流转表的管理动作)。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G", max_retries=0))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
p = mgr.claim_next_step(tid)
d = mgr.fail_run(p["run_id"], "boom")
d                                     # 'step_failed' —— 零预算，直接终败
mgr.get_task(tid).status              # 'failed'
revived = mgr.retry_step(sid)
revived                               # True —— 手动给一次机会
mgr.get_step(sid).status              # 'pending'
mgr.get_step(sid).max_retries         # 1 —— 预算 +1
mgr.get_task(tid).status              # 'running' —— 任务一并复活
again = mgr.retry_step(sid)
again                                 # False —— 步骤已回 pending，不是 failed/skipped
```

`force=True` 额外放行 `succeeded` 步骤（并把已 `completed` 的任务拉回 `running`），用于修复被绕过状态机直接改库造成的假成功；正常流程不用。步骤不存在或状态不在允许范围时返回 `False`。

## 暂停、恢复与取消

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
p = mgr.claim_next_step(tid)
paused = mgr.pause(tid)
paused                               # True
mgr.get_task(tid).status             # 'paused'
mgr.claim_next_step(tid) is None     # True —— 暂停期间不派发新步骤
repause = mgr.pause(tid)
repause                              # False —— 已是 paused
resumed = mgr.resume(tid)
resumed                              # True
cancelled = mgr.cancel(tid, reason="需求变更")
cancelled                            # True
mgr.get_task(tid).status             # 'cancelled'
mgr.get_step(sid).status             # 'failed' —— 执行中的步骤连带置 failed
mgr.get_run(p["run_id"]).status      # 'cancelled' —— 执行中的 run 置 cancelled
recancel = mgr.cancel(tid)
recancel                             # False —— 终态不能再取消
```

- `pause` 只对 `running` 任务生效；执行中的步骤不强停，只是不再派发新步骤。
- `resume` 只对 `paused` 任务生效。
- `cancel` 对一切非终态任务生效（含还没认领过的 `pending` 任务），执行中的步骤与执行在同一事务内连带处理。
- 三者都返回"是否命中"。

## 僵尸检测与对账

库不会自己起线程清理，下面两件事由调用方定期触发（比如定时任务周期调用）。

### sweep — 超时检测与恢复

`sweep(heartbeat_timeout_sec=None)` 幂等，可重复执行。查三类超时，发现的都在同一事务内恢复：

| 类型 | 判定 | 动作 |
|------|------|------|
| 任务总超时 | 任务 `running`、`timeout_sec` 非空、首次认领时间距今超过它 | 执行置 `timeout`，running 步骤直接置 `failed`（整体时间预算已尽，不走重试预算），任务置 `failed` |
| 任务心跳超时 | 任务 `running`、心跳时间距今超过阈值（参数覆盖，或任务自身 `heartbeat_timeout_sec`） | 执行置 `timeout`，步骤按重试预算回 `pending` 或终败；任务保持 `running`——心跳断了不等于任务死了 |
| 单步超时 | 任务心跳正常，但步骤的执行开始时间超过步骤自身 `timeout_sec` | 同心跳超时，按重试预算处理 |

返回被恢复对象的摘要列表，每项含 `task_id`、`step_id`、`run_id`、`action`、`detail`；`action` 取值 `run_timeout` / `step_retry` / `step_failed` / `task_timeout` / `task_failed`。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G", max_retries=1, heartbeat_timeout_sec=0))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
p = mgr.claim_next_step(tid)
res = mgr.sweep()                       # 心跳阈值 0 立即判超时，仅演示用
sorted({r["action"] for r in res})      # ['run_timeout', 'step_retry']
mgr.get_run(p["run_id"]).status         # 'timeout'
mgr.get_run(p["run_id"]).error_msg      # 'heartbeat timeout'
mgr.get_step(sid).status                # 'pending' —— 预算内回队列
mgr.get_task(tid).status                # 'running'
p2 = mgr.claim_next_step(tid)
p2 is not None                          # True —— 清完僵尸即可续跑
```

### verify_task — 一致性对账

`verify_task(task_id, fix=False)` 以事件流水与执行记录为依据，核对步骤、任务状态有没有被绕过状态机直接改库改坏。规则一览：

| 规则 | 发现 | `fix=True` 时的动作 |
|------|------|---------------------|
| V1 | 步骤 `succeeded` 但没有对应的成功执行或完成事件（假成功） | 有存活执行则步骤回 `running`（接管），否则回 `pending` 并清空摘要 |
| V2 | 步骤 `running` 但没有任何 running 执行（僵尸步骤） | 步骤回 `pending` |
| V3 | 执行还在 running，但所属步骤已不在 running（孤儿执行） | 执行置 `cancelled` |
| V4 | 三个以上步骤的 `result_summary` 完全相同（伪造指纹） | 只报告，不修复 |
| V5 | 任务 `completed` 但还有 pending/running/failed 步骤 | 任务回 `running`，清空结束时间 |
| V6 | 步骤 `skipped` 但没有跳过事件 | 只告警 |

返回发现列表，每项含 `rule`、`level`、`kind`、`id`、`detail`、`fixed`；`fixed` 只在 `fix=True` 且该发现已修复时为 `True`。修复动作全部在同一事务内执行，并追加一条 warn 级汇总事件留痕。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
sid = mgr.add_step(TaskStep(task_id=tid, name="one", instruction="i"))
p = mgr.claim_next_step(tid)
mgr.finish_run(p["run_id"], output="ok", summary="完成")
mgr.verify_task(tid)      # [] —— 全程走状态机，对账无发现
```

## 查询状态与进度

| 方法 | 返回 | 说明 |
|------|------|------|
| `get_task(id)` | `PlanTask` 或 `None` | 单个任务 |
| `list_tasks(status=None, created_by=None, limit=50)` | 行字典列表 | 任务列表，按 id 倒序；每行附加 `total`（步骤总数）与 `done`（已完成数） |
| `get_step(id)` | `TaskStep` 或 `None` | 单个步骤 |
| `list_steps(task_id)` | 行字典列表 | 全部步骤，按 seq 升序 |
| `get_run(run_id)` | `TaskRun` 或 `None` | 单次执行 |
| `list_runs(step_id)` | 行字典列表 | 一个步骤的全部执行尝试，按 id 升序 |
| `list_task_runs(task_id)` | 行字典列表 | 一个任务的全部执行尝试，按 id 升序 |

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G", created_by="zhangsan"))
mgr.add_steps([TaskStep(task_id=tid, name="one", instruction="i1"),
               TaskStep(task_id=tid, name="two", instruction="i2")])
p = mgr.claim_next_step(tid)
mgr.finish_run(p["run_id"], output="ok", summary="一完成")
row = mgr.list_tasks(status="running")[0]
(row["total"], row["done"])                  # (2, 1)
len(mgr.list_tasks(created_by="zhangsan"))   # 1
[s["name"] for s in mgr.list_steps(tid)]     # ['one', 'two']
len(mgr.list_task_runs(tid))                 # 1
mgr.get_step(99999) is None                  # True
```

`get_task` / `get_step` / `get_run` 返回数据类实例，`list_*` 返回行字典。两类返回里时间字段都是 ISO 格式字符串，`depends_on` 都是 JSON 字符串（如 `'[1]'`）——要结构化就用 `parse_depends_on`（容错解析，见 [state.md](./state.md#依赖就绪判定)）和 `datetime.fromisoformat`。

## 产物与事件

产物是"这个任务产出了哪些文件"的登记表：

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
aid = mgr.add_artifact(tid, "report", "docs/report.md", note="最终报告")
aid                                             # 1 —— 返回新 id
mgr.add_artifact(tid, "log", "logs/run.log")
[a["path"] for a in mgr.list_artifacts(tid)]    # ['docs/report.md', 'logs/run.log']
mgr.add_artifact(tid, "movie", "x.mp4")         # ValueError —— art_type 不在合法值内
```

`add_artifact(task_id, art_type, path, step_id=None, note=None)`：`art_type` 取值 `file` / `report` / `diff` / `log` / `other`；`step_id` 不传是任务级产物；`path` 是相对仓库根或绝对路径，登记时不检查文件是否存在。

事件分两类：状态流转由实现自动记录（`event_type='state_change'`），调用方手动记检查点和备注用 `add_event`。查流水用 `list_events(task_id, limit=100)`，按 id 倒序（最新在前）。状态与预期对不上时，以事件流水为准：

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
mgr.add_event(tid, "checkpoint", "方案已确认", level="warn")
evs = mgr.list_events(tid)
evs[0]["event_type"]                    # 'checkpoint'
evs[0]["level"]                         # 'warn'
evs[-1]["message"]                      # '任务创建: T' —— 倒序，末条是最早的创建事件
mgr.add_event(tid, "bogus", "x")        # ValueError —— event_type 不在合法值内
```

`add_event(task_id, event_type, message, level="info", step_id=None, run_id=None)`：`event_type` 取值 `state_change` / `error` / `checkpoint` / `note` / `artifact`；`level` 取值 `info` / `warn` / `error`，传了别的值抛 `ValueError`（如 `非法的 level: 'fatal'（合法值: ['error', 'info', 'warn']）`）。

## 无人值守执行

`PlanTaskManager.run_task(task_id, ...)` 是管理器唯一自带本地行为的组合方法：循环"认领 → 执行 → 上报"，把 bash 类步骤真的跑起来。

- `bash` 步骤：`instruction` 当命令行以子进程执行，stdout/stderr 合流捕获；超时按步骤 `timeout_sec`，超时强杀整棵进程树（防浏览器之类的孙进程残留）。退出码 0 上报成功，非 0 或超时上报失败。
- 其余类型（`agent` / `human_approval` / `condition`）不执行：释放回队列（不消耗预算）并停止本轮，交给上层调用方处理。
- bash 步骤失败但预算未耗尽时，本轮不自动重跑（确定性失败会把预算烧光）；排查后再调一次 `run_task`，或用 `retry_step`。
- 认领返回 `None` 时正常结束。中断后重跑即从断点继续，已完成的步骤不会被再次认领。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `task_id` | int | 是 | - | 任务 id |
| `session_id` | str \| None | 否 | `None` | 执行会话标识 |
| `agent_name` | str \| None | 否 | `None` | 执行外壳标识 |
| `name` | str \| None | 否 | `None` | 服务实例名，省略用默认实例 |
| `output_head_chars` | int | 否 | `32000` | 步骤输出保留头部的字符数，超长中间省略 |
| `output_tail_chars` | int | 否 | `16000` | 步骤输出保留尾部的字符数 |

返回逐步骤结果行列表，每项含 `seq`、`name`、`step_id`、`run_id`、`step_type`、`status`、`exit_code`、`duration_sec`、`summary`；`status` 取值 `succeeded` / `failed` / `retried` / `released`，`exit_code` 仅 bash 步骤有（超时为 `None`）。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
mgr.add_steps([TaskStep(task_id=tid, name="脚本一", instruction="echo A", step_type="bash"),
               TaskStep(task_id=tid, name="脚本二", instruction="echo B", step_type="bash")])
rows = mgr.run_task(tid, session_id="cron")
[(r["seq"], r["status"]) for r in rows]     # [(1, 'succeeded'), (2, 'succeeded')]
mgr.get_task(tid).status                    # 'completed'
```

撞上非 bash 步骤就停：

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "plan.db")))
mgr.setup()
tid = mgr.create_task(PlanTask(title="T", goal="G"))
mgr.add_steps([TaskStep(task_id=tid, name="脚本一", instruction="echo A", step_type="bash"),
               TaskStep(task_id=tid, name="AI 步骤", instruction="需要判断", step_type="agent"),
               TaskStep(task_id=tid, name="脚本二", instruction="echo B", step_type="bash")])
rows = mgr.run_task(tid)
[r["status"] for r in rows]             # ['succeeded', 'released']
mgr.list_steps(tid)[1]["status"]        # 'pending' —— 释放回队列，没消耗预算
mgr.get_task(tid).status                # 'running'
```

## 服务实例管理

`PlanTaskManager` 维护"实例名 → service"的注册表。多后端并存时（比如一个本地 SQLite、一个 MySQL）按名字取用；全部业务方法与 service 同名同参，末尾多一个 `name=` 参数选实例，省略用默认名 `"default"`。

| 方法 | 返回 | 说明 |
|------|------|------|
| `register(name, service)` | None | 注册实例；`name` 为空用默认名，同名覆盖 |
| `unregister(name=None)` | bool | 注销实例；不存在返回 `False` |
| `get_service(name=None)` | service 实例 | 取实例；没注册抛 `KeyError` |
| `get_registered_names()` | list[str] | 已注册实例名，排序返回 |
| `setup(name=None)` | None | 转发所选实例的 `setup()`，幂等建表 |

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTaskManager, SqlitePlanTaskService

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "a.db")))
mgr.register("archive", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "b.db")))
mgr.get_registered_names()                       # ['archive', 'default']
mgr.get_service("default") is mgr.get_service()  # True —— 省略名字取默认实例
removed = mgr.unregister("archive")
removed                                          # True
again = mgr.unregister("archive")
again                                            # False —— 已不存在
mgr.get_service("nope")                          # KeyError
```

取没注册的名字报错原文：`未注册的计划任务服务实例: 'nope'；已注册的实例: ['default']；请先通过 register() 注册`。

## SQLite 实现

`SqlitePlanTaskService(db_path, table_prefix="")` 是随包可用的内置实现：单文件持久化、多个进程可指向同一个文件、重启不丢。

- `db_path` 传数据库文件路径字符串；文件不存在会自动创建。
- **不支持 `":memory:"`**：实现按"每次操作独立连接"工作，内存库的数据不跨连接留存，构造时直接抛 `ValueError`。测试请用临时文件。
- 表在第一次 `setup()` 时建，幂等，可重复执行；已建过表的库重复 `setup()` 不动数据。调用 `create_task` 等写操作前先 `setup()`。
- `table_prefix` 用于同一库文件里隔离多套任务表，默认不隔离。

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import SqlitePlanTaskService

db = Path(tempfile.mkdtemp()) / "plan.db"
svc = SqlitePlanTaskService(str(db))
svc.db_path == str(db)              # True
svc.setup()                         # 首次使用前建表
svc.setup()                         # 幂等，可重复执行
SqlitePlanTaskService(":memory:")   # ValueError
```

## 扩展机制

要接自己的后端（MySQL、HTTP 等），继承 `PlanTaskService` 实现全部抽象方法，声明类属性 `service_type`（如 `"mysql"`），然后注册进 `PlanTaskManager`。上层包 baibao 已提供 MySQL 实现，可直接用。

要实现的方法按组：

| 组 | 方法 |
|----|------|
| 初始化 | `setup` |
| 任务 | `create_task`、`get_task`、`list_tasks`、`update_task`、`heartbeat`、`pause`、`resume`、`cancel` |
| 步骤 | `add_step`、`add_steps`、`get_step`、`list_steps`、`skip_step`、`retry_step` |
| 执行 | `claim_next_step`、`finish_run`、`fail_run`、`get_run`、`list_runs`、`list_task_runs`、`release_run` |
| 恢复 | `sweep`、`verify_task` |
| 产物与事件 | `add_artifact`、`list_artifacts`、`add_event`、`list_events` |

实现要遵守的约定，调用方的上层逻辑靠它们成立：

1. **认领原子**：`claim_next_step` 用事务加条件更新保证同一 pending 步骤同一时刻只被一个执行方拿到；认领成功后创建 running 执行、首次认领把任务带入 `running`、返回上下文包。
2. **自动留痕与心跳**：每次状态流转自动追加一条 `state_change` 事件；写操作顺带刷新任务心跳。两条都在实现内部完成，不经调用方之手。
3. **复合操作单事务**：`claim_next_step`、`finish_run`、`fail_run`、`cancel`、`sweep`、对账修复、`add_steps` 各自在一个事务里完成，要么全做要么不做。
4. **返回值语义一致**：`fail_run` 返回 `'retried'` / `'step_failed'` / `''`；`release_run` 返回 `'released'` / `''`；布尔方法返回"是否命中"；查询方法查不到返回 `None`。状态流转合法性用 `assert_task_transition` / `assert_step_transition` 校验，失败去向用 `step_disposition_on_fail` 裁决，规则只有 `state` 一份（取值与流转表见 [state.md](./state.md)）。
5. 数据类与常量从本包 `model`、`state` 导入，不要自己复制一份。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `claim_next_step` 返回 `None`，但任务明明没做完 | 任务已 `paused` 或终态、没有 pending 步骤、或依赖未就绪 | `get_task` 看状态：`paused` 就 `resume`，`failed` 就 `retry_step`，`completed` 就收尾 |
| `finish_run` 返回 `False`、`fail_run` 返回 `''` | 这次执行已终态，重复上报没生效 | `get_run` 查执行状态再决定下一步 |
| `update_task` 传了字段却返回 `False` | 字段全在白名单外，或 id 不存在 | 白名单只有 `title`、`goal`、`params`、`max_retries`、`heartbeat_timeout_sec`、`timeout_sec` |
| `skip_step` / `retry_step` 返回 `False` | 步骤不在允许的状态 | `skip` 只认 `pending`；`retry` 只认 `failed`/`skipped`（`force` 加 `succeeded`） |
| `get_step(...).depends_on` 是字符串不是列表 | 读侧按存储原样回传 | 用 `parse_depends_on` 解析，对字符串、列表、空值都容错 |
| 时间字段是字符串不是 `datetime` | 读侧按存储原样回传（ISO 格式） | 需要 `datetime` 对象时自己 `datetime.fromisoformat` |
| 步骤状态明显不对（批量假成功等） | 有人绕过状态机直接改库 | `verify_task` 对账；确认后 `verify_task(task_id, fix=True)` 修复 |
| 步骤长时间停在 running 没人管 | 执行方会话中断，没人上报 | 定期调 `sweep` 清僵尸；库不会自己后台清理 |
| 升级后打开旧库文件，任务表是空的 | 更早版本建的表不做数据迁移 | 旧数据留在原库文件里；新任务从头开始记 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | 零第三方依赖，SQLite 实现用标准库 `sqlite3` |
| 平台 | Windows / Linux | `run_task` 的 bash 步骤走系统 shell，超时强杀整棵进程树，两个平台行为一致；macOS 走同一套 POSIX 代码路径，未在本仓验证 |

## 完整示例

发布一个版本：三步走（跑回归、补文档、打标签），后两步依赖前面完成；中途失败一次，换了个会话接手重试，最后跑完：

```python
import tempfile
from pathlib import Path

from pykunlun.task.plan import PlanTask, PlanTaskManager, SqlitePlanTaskService, TaskStep

mgr = PlanTaskManager()
mgr.register("default", SqlitePlanTaskService(str(Path(tempfile.mkdtemp()) / "release.db")))
mgr.setup()

# 1) 建任务、拆步骤：后两步显式依赖前面的 seq
tid = mgr.create_task(PlanTask(title="发布 1.2.0", goal="跑回归、补文档、打标签",
                               params={"version": "1.2.0"}, created_by="releaser", max_retries=1))
mgr.add_steps([TaskStep(task_id=tid, name="跑回归", instruction="执行全量回归"),
               TaskStep(task_id=tid, name="补文档", instruction="补齐变更记录", depends_on=[1]),
               TaskStep(task_id=tid, name="打标签", instruction="按版本号打标签", depends_on=[1, 2])])

# 2) 执行：认领 → 干活 → 上报成功
pkg = mgr.claim_next_step(tid, session_id="ci-1")
pkg["step"]["name"]                                   # '跑回归'
mgr.finish_run(pkg["run_id"], output="ok", summary="回归全绿")

# 3) 失败与重试：换个会话接手同一个步骤
pkg = mgr.claim_next_step(tid, session_id="ci-1")
pkg["step"]["name"]                                   # '补文档' —— 依赖 1 已就绪
d = mgr.fail_run(pkg["run_id"], "变更记录缺 3 条")
d                                                     # 'retried' —— 回队列等重试
pkg = mgr.claim_next_step(tid, session_id="ci-2")     # 新会话凭库里的状态接着拿
pkg["step"]["name"]                                   # '补文档'
pkg["step"]["retry_count"]                            # 1
pkg["context"]                                        # [{'seq': 1, 'name': '跑回归', 'result_summary': '回归全绿'}]
mgr.finish_run(pkg["run_id"], output="ok", summary="文档补齐")

# 4) 收尾：依赖 1、2 都已就绪的标签步骤；最后一步完成，任务自动完成
pkg = mgr.claim_next_step(tid, session_id="ci-2")
pkg["step"]["name"]                                   # '打标签'
mgr.finish_run(pkg["run_id"], output="ok", summary="已打标签")
mgr.get_task(tid).status                              # 'completed'

# 5) 留痕可查
evs = mgr.list_events(tid)
evs[0]["event_type"]                                  # 'state_change' —— 最新一条是任务完成的流转
mgr.add_artifact(tid, "report", "docs/release-1.2.0.md", note="发布说明")
mgr.list_artifacts(tid)[0]["path"]                    # 'docs/release-1.2.0.md'
mgr.verify_task(tid)                                  # [] —— 全程走状态机，对账无发现
```

## 待确认事项

- [待确认：多进程并发认领同一个 SQLite 文件时的写锁竞争——认领带乐观锁重试（连续三次抢占失败放弃本次），但本仓的并发验证都在单进程内。]
- [待确认：macOS 上的实际表现——仓库测试只在 Windows 上跑过，POSIX 侧的进程组强杀路径没有实测。]
- [待确认：依赖感知认领（`depends_on`）、`verify_task` 对账、`retry_step(force=True)` 修复在本仓都没有单元测试，行为按实现逐条核对。]
