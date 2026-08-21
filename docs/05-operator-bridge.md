# 05 — 連回你的 Operator

> 讀這份文件前，請先確定 [01](01-concepts.md) ~ [04](04-runtime-model.md) 已經看懂，
> 而且 `python main.py` 的輸出你能逐行對上程式碼。
> 這裡做的事只有一件：**把前面那台訂單 State Machine，換一組資料，變成你的 Operator。**

目標流程：`TRAINING → AGGREGATING → EVALUATING → COMPLETED`，
其中 `TrainingResultReceived` + `training_quorum_reached` guard 觸發 `TRAINING → AGGREGATING`。

---

## 先破除一個常見誤解

> ❌ 「Kubernetes Controller = State Machine」

**不成立。** Controller 是一個**常駐程式**，裡面有 informer、work queue、reconcile 迴圈、rate limiter、leader election……
State Machine 只是它**其中一小塊**：`reconcile()` 裡面「根據目前 phase 和發生的事，決定下一個 phase」的那段邏輯。

用 [04](04-runtime-model.md) 的三個角色來對照，Operator 其實三個角色都有，只是全部裝在同一個 binary 裡：

| 04 的角色 | 訂單範例 | 你的 Operator |
|---|---|---|
| ① Event Source | `fake_event_source()` (`main.py:112`) | Worker 回報結果、CR 被建立/修改、Pod 狀態改變、resync timer |
| ② Event Loop / Runtime | `while True:` (`main.py:137`) | controller-runtime 的 informer + workqueue + reconcile 迴圈 |
| ③ State Machine | `handle_event()` (`state_machine.py:146`) | reconcile 裡「看 `status.phase` 決定下一個 phase」的那段 |

**混在一起的後果**，通常就是 reconcile 函式長到七百行，沒人看得出「合法的狀態轉換到底有哪些」。把 ③ 抽出來獨立成一張轉移表，就是這個範例想示範的價值。

---

## 概念對照

| 概念 | 訂單範例 | 你的 Operator | 註記 |
|---|---|---|---|
| **State** | `OrderState` Enum | `status.phase`：`TRAINING` / `AGGREGATING` / `EVALUATING` / `COMPLETED` | 存在 etcd 裡的字串，不是記憶體變數 |
| **Event** | `OrderPaid(amount=1200)` | `TrainingResultReceived(worker_id, round, metrics)` | ⚠️ K8s 沒有原生的「event 物件」，見下面「最大的差異」 |
| **Transition** | `ORDER_TRANSITIONS` list | `(TRAINING, TrainingResultReceived) → AGGREGATING` 等規則 | 建議也寫成一張表，別散在 if/else 裡 |
| **Guard** | `payment_covers_total` | `training_quorum_reached(ctx, event)` | 例如 `len(ctx.received_results) >= ctx.min_workers` |
| **Action** | `record_payment` | 建立 aggregation Job、更新 `status`、發 K8s Event、寫 metrics | ⚠️ 在 Operator 裡 action 通常會呼叫外部 API，可能失敗 |
| **Context** | `OrderContext` dataclass | CR 的 `spec` + `status`（`round`、`received_results`、`min_workers`…） | 存在 etcd，不是記憶體 |
| **State Machine** | `StateMachine` 物件 | reconcile 裡的那段轉移邏輯 | 每次 reconcile 現場組一台、用完就丟 |
| **Event Loop** | `while True` | controller-runtime 的 reconcile 迴圈 | **常駐的是它** |
| **Event Source** | `fake_event_source` | Worker 回報、informer watch、resync timer | 在 Operator 外面 |

---

## 這台 Operator State Machine 大概長這樣

**注意：以下是示意程式碼，不在本專案中執行**（本專案禁止引入 Kubernetes）。它刻意重用 `state_machine.py` 的 Part A 引擎，只換掉 Part B：

```python
# 只換 Part B，Part A（Event / Transition / StateMachine）一行都不用改

class TrainingPhase(Enum):
    TRAINING    = "Training"
    AGGREGATING = "Aggregating"
    EVALUATING  = "Evaluating"
    COMPLETED   = "Completed"

@dataclass(frozen=True)
class TrainingResultReceived(Event):
    worker_id: str
    round: int

@dataclass(frozen=True)
class AggregationFinished(Event):
    model_version: str

@dataclass(frozen=True)
class EvaluationFinished(Event):
    accuracy: float

@dataclass
class JobContext:                      # 對應 CR 的 spec + status
    min_workers: int                   # spec
    target_accuracy: float             # spec
    round: int = 0                     # status
    received_results: set = field(default_factory=set)   # status
    accuracy: float = 0.0              # status

def training_quorum_reached(ctx, event) -> bool:         # <- Guard
    return len(ctx.received_results) >= ctx.min_workers

def accuracy_good_enough(ctx, event) -> bool:            # <- Guard
    return event.accuracy >= ctx.target_accuracy

def record_result(ctx, event) -> None:                   # <- Action
    ctx.received_results.add(event.worker_id)

def start_aggregation(ctx, event) -> None:               # <- Action
    ...  # 建立 aggregation Job

def start_evaluation(ctx, event) -> None: ...            # <- Action
def publish_model(ctx, event) -> None: ...               # <- Action

TRANSITIONS = [
    Transition(TrainingPhase.TRAINING, TrainingResultReceived,
               TrainingPhase.AGGREGATING,
               guard=training_quorum_reached, action=start_aggregation),
    Transition(TrainingPhase.AGGREGATING, AggregationFinished,
               TrainingPhase.EVALUATING, action=start_evaluation),
    Transition(TrainingPhase.EVALUATING, EvaluationFinished,
               TrainingPhase.COMPLETED,
               guard=accuracy_good_enough, action=publish_model),
    # 準確度不夠 -> 回到 TRAINING 跑下一輪
    # ⚠️ 注意：這條和上一條的 key 都是 (EVALUATING, EvaluationFinished)，
    #    本專案的引擎用 dict 索引，同一個 key 只能有一條規則，
    #    要支援「同一 event 依 guard 分岔」必須改成 list + 依序試 guard。
]
```

### 這裡就浮現了一個真實的設計問題

訂單範例的 `_table` 是 `dict[(state, event_type)] → Transition`，**一組 key 只能有一條規則**（`state_machine.py:127`–`128` 會直接丟 `ValueError`）。

但 Operator 常需要「同一個 event，依 guard 走不同分支」：

```
(EVALUATING, EvaluationFinished) + accuracy >= target  -> COMPLETED
(EVALUATING, EvaluationFinished) + accuracy <  target  -> TRAINING（下一輪）
```

要支援這個，引擎要改成 `dict[(state, event_type)] → list[Transition]`，依序試每條的 guard，第一條通過的就採用。

**這正是「哪些是核心概念、哪些是實作選擇」的好例子**：「一組 key 一條規則」是本專案的實作選擇（為了教學簡單），不是 State Machine 的限制。

而 `record_result`（把 worker 結果記進 context）在 `TRAINING` 收到結果但 quorum 還沒滿時也必須執行——這是另一個本專案沒處理的情況：**「處理了 event、改了 context，但不轉換 state」**（UML 稱為 internal transition）。想加的話，可以讓 `Transition.target` 允許是 `None`，代表「執行 action 但 state 不變」。

---

## 最大的差異：Operator 通常沒有現成的 Event

這是從訂單範例跨到 Operator 時**最需要注意的一點**。

訂單範例裡，event 是被明確建立、明確送進來的：

```python
machine.handle_event(OrderPaid(amount=1200))     # event 直接以物件形式送達
```

Kubernetes controller 不是這樣運作的。它是 **level-triggered（水平觸發）**：

- informer 只告訴你「這個物件變了，去看看」，**不告訴你「發生了什麼事」**
- reconcile 收到的參數只有一個 `NamespacedName`
- 你必須自己**讀取當前完整狀態，和期望狀態比對，反推出「發生了什麼」**

所以 Operator 裡的 `TrainingResultReceived` 通常不是一個被送來的物件，而是你**推導**出來的：

```python
def reconcile(name):
    cr = api.get(name)                        # 讀當前狀態（level-triggered）
    results = api.list_results(cr)            # 讀 worker 回報

    # ↓ 這一段就是「把狀態差異翻譯成 event」
    events = []
    for r in results:
        if r.worker_id not in cr.status.received_results:
            events.append(TrainingResultReceived(r.worker_id, r.round))

    machine = build_machine(cr.status.phase, ctx_from(cr))   # 從 etcd 重建 machine
    for e in events:
        machine.handle_event(e)                              # 同一個 handle_event()

    api.update_status(name, machine.state, machine.context)  # 寫回 etcd
```

| | 訂單範例 | Kubernetes Operator |
|---|---|---|
| 觸發方式 | edge-triggered（事件送達） | **level-triggered（狀態比對）** |
| Event 從哪來 | 別人建好送進來 | **自己從狀態差異推導出來** |
| State 存在哪 | 記憶體 `self.state` | etcd 的 `status.phase` |
| Machine 生命週期 | 整個程式期間都活著 | **每次 reconcile 現場重建，用完就丟** |
| 同一 event 重複發生 | 不太會 | **一定會**（resync、重試），所以要冪等 |

**「每次 reconcile 現場重建一台 machine」**這件事其實在 [01-concepts.md 第 9 題](01-concepts.md) 已經提過了：State Machine 不需要常駐，state 可以存在外部。Operator 只是這個模式最典型的例子。

---

## 相似 vs 不同：一張總結表

| 面向 | 相似（可以直接照搬思維） | 不同（需要額外處理） |
|---|---|---|
| State | ✅ 有限、可窮舉的 phase | 存在 etcd，可能被別人（甚至人手動）改掉 |
| Event | ✅ 「發生了什麼」的描述 | ⚠️ 要自己從狀態差異推導出來 |
| Transition | ✅ 一張規則表 | 常需要同一 key 多條規則（依 guard 分岔） |
| Guard | ✅ 純判斷、不改東西 | 判斷依據來自 API 讀取的資料，可能是舊的 |
| Action | ✅ 轉換時的副作用 | ⚠️ **會呼叫外部 API，可能失敗、可能重複執行** → 必須冪等 |
| Context | ✅ state 以外的資料 | 存在 `spec`/`status`，有版本衝突（optimistic concurrency）問題 |
| 執行模型 | ✅ machine 本身仍是被動的 | 外層是 controller-runtime，不是自己寫的 while |
| 失敗處理 | 回傳 `GUARD_REJECTED` 就結束 | 要決定 requeue、backoff、還是寫進 status conditions |

**最重要的一點**：`GUARD_REJECTED` 在訂單範例裡只是「這次不轉換」，但在 Operator 裡它通常意味著「**還沒到時候，稍後再試**」——也就是 `return ctrl.Result{RequeueAfter: ...}`。
你的 `training_quorum_reached` 正是這種 guard：現在還沒收滿，但再等一下就會滿。這種「暫時性 guard 失敗」要 requeue，而不是報錯。

---

## 建議的下一步

1. **把 phase 轉換規則抽成一張表**，即使先只是一個 dict 常數，放在 reconcile 外面。
   光是這一步，就能一眼看出「合法的 phase 轉換有哪些」。
2. **把「推導 event」和「處理 event」分開寫**：一個函式負責 `狀態 → events`，另一個負責 `(phase, event) → next phase`。後者可以完全不碰 Kubernetes API，因此可以用純 Python 單元測試。
3. **確認每個 action 都是冪等的**——因為 resync 和重試會讓同一個 event 被處理很多次。
4. **guard 失敗要分兩種**：「暫時不成立、稍後 requeue」vs「永遠不會成立、應該進入失敗狀態」。訂單範例的 `GUARD_REJECTED` 只有一種，Operator 需要區分。

---

## 一句話收尾

> Operator 不是 State Machine，但 Operator **裡面**有一台 State Machine。
> 把那台抽出來、獨立成一張看得懂的表、能用純 Python 測試——
> 這就是本專案 `state_machine.py` 的 Part A / Part B 分界想示範的事。
