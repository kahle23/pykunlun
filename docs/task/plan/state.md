# state — 状态取值、流转表与数据模型

> 查表用的参考：任务、步骤、执行各有哪些状态取值、允许怎么流转，失败后按什么规则裁决去向，步骤依赖怎么算就绪，五个数据类各有哪些字段。

各操作在什么状态下才能做、做了之后状态怎么变，见 [README](./README.md) 的对应操作小节。

## 状态与流转

状态取值、流转表都是导出的公开常量。调用方判断"失败后还能不能重试""依赖满足了没有"，直接查它们，不必硬编码字符串。

### 任务状态

`TASK_STATUSES` 六个取值：

| 状态 | 含义 |
|------|------|
| `pending` | 已创建，还没认领过 |
| `running` | 至少认领过一次，未到终态 |
| `paused` | 暂停派发新步骤；执行中的步骤不强停 |
| `completed` | 全部步骤完成（终态） |
| `failed` | 有步骤预算耗尽终败，或任务总超时（终态） |
| `cancelled` | 被取消（终态） |

`TASK_TRANSITIONS`，键为当前状态，值为允许流入的目标状态集：

| 当前状态 | 允许流入 |
|----------|----------|
| `pending` | `running`、`cancelled` |
| `running` | `paused`、`completed`、`failed`、`cancelled` |
| `paused` | `running`、`cancelled` |
| `completed` | 无，终态 |
| `failed` | 无，终态 |
| `cancelled` | 无，终态 |

### 步骤状态

`STEP_STATUSES` 五个取值：

| 状态 | 含义 |
|------|------|
| `pending` | 排队中，可被认领或跳过 |
| `running` | 已被认领，有执行在进行 |
| `succeeded` | 完成（终态） |
| `failed` | 重试预算耗尽终败（终态） |
| `skipped` | 有意跳过，视同完成（终态） |

`STEP_TRANSITIONS`：

| 当前状态 | 允许流入 |
|----------|----------|
| `pending` | `running`、`skipped` |
| `running` | `succeeded`、`failed`、`pending`（失败但预算未耗尽，自动回队列） |
| `succeeded` | 无，终态 |
| `failed` | 无，终态 |
| `skipped` | 无，终态 |

### 执行状态

`RUN_STATUSES` 五个取值：

| 状态 | 含义 |
|------|------|
| `running` | 进行中 |
| `succeeded` | 成功上报 |
| `failed` | 失败上报 |
| `timeout` | 被 sweep 判定超时 |
| `cancelled` | 被释放（`release_run`）或随任务取消 |

### 不走流转表的管理动作

三个管理动作直接改状态，在实现内部显式处理，不经过上面的流转表：

| 动作 | 状态变化 | 说明 |
|------|----------|------|
| `retry_step(id)` | 步骤 `failed → pending`；任务 `failed → running` | 手动给一次机会，步骤预算 +1 |
| `retry_step(id, force=True)` | 步骤 `succeeded → pending`；任务 `completed → running` | 修复被直接改库造成的假成功，正常流程不用 |
| `release_run(run_id)` | 执行 `running → cancelled`；步骤 `running → pending` | 把步骤还回队列，不消耗预算 |

### 失败去向裁决

`step_disposition_on_fail(retry_count, max_retries)` 返回失败后步骤的去向，是流转表之外唯一的自动裁决。预算语义：`max_retries` 是最大重试次数，含首次共 `max_retries + 1` 次机会；`retry_count` 是已重试次数。

```python
from pykunlun.task.plan import step_disposition_on_fail

step_disposition_on_fail(0, 1)   # 'pending' —— 首次失败，预算还剩一次
step_disposition_on_fail(1, 1)   # 'failed' —— 重试后仍失败，预算耗尽
step_disposition_on_fail(0, 0)   # 'failed' —— 零预算，第一次失败就终败
```

### 依赖就绪判定

步骤可声明 `depends_on`（依赖同任务里更早 `seq` 的步骤）。依赖步骤的状态在 `DEP_SATISFIED_STATUSES`（`succeeded`、`skipped`）里才算就绪——跳过是有意决策，不挡住下游。

```python
from pykunlun.task.plan import deps_satisfied, parse_depends_on

parse_depends_on('[2,1,2]')                            # [1, 2] —— 升序去重
deps_satisfied([1], {1: "succeeded", 2: "pending"})    # True
deps_satisfied([1], {1: "running"})                    # False
deps_satisfied([9], {1: "succeeded"})                  # False —— 引用了不存在的 seq，不放行
```

`parse_depends_on` 是读侧容错解析：JSON 字符串、列表、空值都能接，非法元素丢弃。

### 流转校验

`assert_task_transition(old, new)`、`assert_step_transition(old, new)` 校验一对流转，非法抛 `ValueError`。自己实现后端时用它们做校验，规则与内置实现一致：

```python
from pykunlun.task.plan import assert_step_transition, assert_task_transition

assert_task_transition("running", "paused")      # 合法流转，无返回值
assert_step_transition("pending", "running")     # 合法流转，无返回值
assert_task_transition("pending", "completed")   # ValueError
```

## 数据模型

`PlanTask` 构造参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `title` | str | 是 | - | 任务标题 |
| `goal` | str | 是 | - | 任务目标，总指令原文 |
| `source_id` | int \| None | 否 | `None` | 来源标识，上层自定义（如模板 id） |
| `parent_task_id` | int \| None | 否 | `None` | 父任务 id；`None` 是顶层任务 |
| `params` | dict \| None | 否 | `None` | 任务参数（JSON 对象） |
| `max_retries` | int | 否 | `1` | 步骤默认重试预算，步骤未指定时继承 |
| `heartbeat_timeout_sec` | int | 否 | `1800` | 心跳超时阈值秒，超过判僵尸 |
| `timeout_sec` | int \| None | 否 | `None` | 任务总超时秒；`None` 不限 |
| `created_by` | str \| None | 否 | `None` | 创建者标签，不鉴权 |

`TaskStep` 构造参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `task_id` | int | 是 | - | 所属任务 id |
| `name` | str | 是 | - | 步骤名，非空 |
| `instruction` | str | 是 | - | 该步骤的完整指令（prompt 或命令） |
| `seq` | int \| None | 否 | `None` | 执行顺序，从 1 起，同任务内唯一；缺省按 `max(seq)+1` 取号 |
| `step_type` | str | 否 | `"agent"` | `agent` / `bash` / `human_approval` / `condition` |
| `max_retries` | int \| None | 否 | `None` | 最大重试次数；`None` 落库时继承任务级 |
| `timeout_sec` | int \| None | 否 | `None` | 单步超时秒，sweep 步骤级检测的依据；`None` 不限 |
| `depends_on` | list[int] \| None | 否 | `None` | 依赖的同任务更早步骤 seq 列表；`None` 或空即无依赖 |
| `retry_count` | int | 否 | `0` | 已重试次数，一般不用传 |

其余字段（`status`、`result_summary`、`started_at`、`finished_at`、`id`、时间戳）由存储管理，构造时不传；新建时 `id` 与时间戳留空，由存储回填。`TaskRun` 只在认领时由实现创建，`TaskArtifact`、`TaskEvent` 经 `add_artifact`、`add_event` 登记，不用直接构造。

```python
from pykunlun.task.plan import PlanTask, TaskStep

task = PlanTask(title="T", goal="G", params={"a": 1}, max_retries=3)
task.status                     # 'pending' —— 新任务固定从 pending 开始
d = task.to_dict()              # 全字段字典
restored = PlanTask.from_dict({**d, "unknown": "x"})   # 未知键忽略，便于从行字典还原
restored.max_retries            # 3
step = TaskStep(task_id=1, name="n", instruction="i")
step.step_type                  # 'agent'
step.max_retries                # None —— 未指定，落库时继承任务级预算
```
