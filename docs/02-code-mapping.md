# 02 — 概念 ↔ 程式碼 對照表

> ⚠️ **重要聲明**
> 這份表格是**本專案的其中一種實作方式**，不是 State Machine 的唯一標準寫法。
> 同一組概念可以用純函式、dict、if/elif、class-per-state、外部框架、甚至資料庫欄位來實作。
> 哪些是核心概念、哪些只是這裡的實作選擇，見 [01-concepts.md](01-concepts.md)。

---

## 主對照表

| 概念 | 本專案的實作 | 位置 | 型別 | 為什麼選這個 |
|---|---|---|---|---|
| **State** | `OrderState` | `state_machine.py:208` | `Enum` | 有限、可窮舉、打錯字會當場報錯 |
| **Event** | `Event` 基底 + 4 個子類別 | `state_machine.py:31`、`222`–`238` | `frozen dataclass` | 種類（class 名）與資料（欄位）綁在一起 |
| **Transition** | `Transition` + `ORDER_TRANSITIONS` | `state_machine.py:54`、`310` | `dataclass` / `list` → 索引成 `dict` | 規則是「資料」，可被查詢、列印、檢查 |
| **Guard** | `payment_covers_total`、`has_shipping_address` | `state_machine.py:266`、`271` | `(ctx, event) -> bool` 函式 | 只回答 yes/no，不改任何東西 |
| **Action** | `record_payment` 等 4 個 | `state_machine.py:279`–`296` | `(ctx, event) -> None` 函式 | 只做副作用，不決定要不要轉換 |
| **Context** | `OrderContext` | `state_machine.py:245` | `dataclass`（可變） | 放「無限但必須記住」的資料 |
| **State Machine** | `StateMachine` | `state_machine.py:97` | `class` | 把 state + context + handler 綁在一起 |
| **δ 函式（轉移函式）** | `StateMachine.handle_event` | `state_machine.py:146` | method | Event 進入 State Machine 的**唯一**入口 |
| **轉換結果** | `TransitionResult` | `state_machine.py:83` | `frozen dataclass` | 讓「失敗」也是可觀察的資料，而不是靜靜地什麼都沒發生 |
| **Event Source** | `fake_event_source` | `main.py:112` | 函式（往 queue 塞資料） | 模擬外部世界 |
| **Event Loop** | `while True:` 區塊 | `main.py:137` | 迴圈 | 常駐的是它，不是 State Machine |
| **Event Queue** | `queue.Queue` | `main.py:130` | 標準庫 | Source 與 Loop 之間的緩衝 |

---

## 逐項展開

### State → `OrderState`（Enum）

```python
class OrderState(Enum):          # state_machine.py:208
    PENDING = "pending"
    PAID = "paid"
    SHIPPING = "shipping"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
```

`COMPLETED` 和 `CANCELLED` 被登記在 `ORDER_TERMINAL_STATES`（`state_machine.py:323`），進去之後 `handle_event()` 會直接回傳 `TERMINAL`，不再處理任何 event。

**這是實作選擇**：也可以用字串或整數；Kubernetes CRD 就是用字串，因為要序列化成 YAML。

---

### Event → frozen dataclass

```python
@dataclass(frozen=True)          # state_machine.py:222
class OrderPaid(Event):
    amount: int
```

`Event` 基底（`state_machine.py:31`）只提供一個 `name` property，回傳 class 名稱。`frozen=True` 表示 event 一旦建立就不能改——這符合「event 是已發生的事實」。

**這是實作選擇**：改用 `{"type": "OrderPaid", "amount": 1200}` 也完全可行，跨行程傳輸時反而更常見。

---

### Transition → dataclass + 一張 list

```python
ORDER_TRANSITIONS = [            # state_machine.py:310
    Transition(OrderState.PENDING,  OrderPaid,     OrderState.PAID,
               guard=payment_covers_total, action=record_payment),
    Transition(OrderState.PENDING,  CancelOrder,   OrderState.CANCELLED,
               action=record_cancellation),
    Transition(OrderState.PAID,     StartShipping, OrderState.SHIPPING,
               guard=has_shipping_address, action=assign_tracking_number),
    Transition(OrderState.PAID,     CancelOrder,   OrderState.CANCELLED,
               action=record_cancellation),
    Transition(OrderState.SHIPPING, Delivered,     OrderState.COMPLETED,
               action=mark_delivered),
]
```

這張 list 在 `StateMachine.__init__`（`state_machine.py:124`–`129`）被轉成 dict：

```python
self._table[(t.source, t.event_type)] = t
```

**key 是 `(目前 state, event 的型別)`** ——這一行就是「δ(state, event)」在程式碼裡的具體形狀。同一組 key 重複定義會在建構時就丟 `ValueError`，避免規則互相覆蓋。

---

### Guard → 純判斷函式

```python
def payment_covers_total(ctx, event) -> bool:    # state_machine.py:266
    return event.amount >= ctx.amount_due

def has_shipping_address(ctx, event) -> bool:    # state_machine.py:271
    return bool(ctx.shipping_address)
```

注意兩個 guard 的資料來源不同：前者看 **event**（這次付了多少），後者看 **context**（先前累積的資料）。兩者都可以，這正是 guard 簽章要同時吃 `(ctx, event)` 的原因。

---

### Action → 副作用函式

```python
def record_payment(ctx, event) -> None:          # state_machine.py:279
    ctx.amount_paid = event.amount
    ctx.payment_confirmed = True
    ctx.history.append(f"收款 {event.amount} 元")
```

Action **只在 guard 通過後才執行**（`state_machine.py:190`–`192`）。實際輸出中的 A-2：guard 回傳 False，`record_payment` 完全沒被呼叫，所以 `payment_confirmed` 仍然是 `False`——`main.py:73` 用 assert 驗證了這件事。

---

### Context → 一個可變的 dataclass

```python
@dataclass                       # state_machine.py:245
class OrderContext:
    order_id: str
    amount_due: int
    amount_paid: int = 0
    payment_confirmed: bool = False
    shipping_address: Optional[str] = None
    tracking_number: Optional[str] = None
    signed_by: Optional[str] = None
    cancel_reason: Optional[str] = None
    history: List[str] = field(default_factory=list)
```

和 `OrderState` 對照著看：state 只有 5 個可能值，context 的組合則是天文數字。這就是為什麼兩者必須分開。

---

### State Machine → class，但沒有迴圈

```python
class StateMachine:              # state_machine.py:97
    def __init__(self, initial_state, transitions, context,
                 terminal_states=(), logger=print): ...
    def is_terminal(self) -> bool: ...          # :133
    def allowed_events(self) -> List[str]: ...  # :136
    def handle_event(self, event) -> TransitionResult: ...   # :146
```

**整個 class 裡沒有 `while`、沒有 `thread`、沒有 `sleep`。** 它不會自己動——這是 [04-runtime-model.md](04-runtime-model.md) 的重點。

---

## 「引擎」與「設定」的分界

`state_machine.py` 被一條註解分成兩半，這個切分本身也是實作選擇，但很值得學：

| | Part A：通用引擎（第 22–200 行） | Part B：訂單設定（第 205 行之後） |
|---|---|---|
| 內容 | `Event` / `Transition` / `TransitionResult` / `StateMachine` | `OrderState` / `OrderContext` / guards / actions / `ORDER_TRANSITIONS` |
| 知不知道「訂單」 | 完全不知道 | 這就是訂單本身 |
| 換一個題目要不要改 | 不用改 | 整個換掉 |

要換成「文章審核流程」或「訓練任務流程」，只需要重寫 Part B，Part A 一行都不用動。[05-operator-bridge.md](05-operator-bridge.md) 就是照這個做法把 Part B 換成 Operator 的狀態流程。

---

## 再次強調

上面每一格都可以換成別的寫法，而它仍然是同一台 State Machine。**不變的只有三件事**：

1. 有一個地方記著「現在是哪個 state」
2. 有一組規則說「在某 state 收到某 event 會去哪」
3. 有一個入口把 event 變成下一個 state

下一步：[03-event-trace.md](03-event-trace.md) 逐行追蹤一個 event 從進入到 state 改變的完整過程。
