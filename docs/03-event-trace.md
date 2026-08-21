# 03 — 追蹤一次 Event 的完整生命週期

追蹤對象：**`OrderPaid(amount=1200)`**，發生在 `main.py:76`（場景 A 的 A-3 步驟）。
當下狀態：`state = PENDING`，`context.amount_due = 1200`、`amount_paid = 0`、`payment_confirmed = False`。

先看 `python main.py` 真正印出來的那幾行，全文後面每一段都在解釋它：

```
--- A-3 成功：金額足夠，Guard 通過 -> Action 執行 -> State 轉換 ---
  [1] 收到 Event OrderPaid(amount=1200)｜目前 State = PENDING
  [2] 查表 (PENDING, OrderPaid) -> 找到規則 -> PAID｜guard=payment_covers_total, action=record_payment
  [3] 執行 Guard payment_covers_total() -> True
  [4] 執行 Action record_payment()
  [5] State 轉換: PENDING -> PAID
  => outcome=TRANSITIONED, PENDING -> PAID
```

---

## 全景圖

```
main.py:76                     state_machine.py:146          state_machine.py:266 / 279
─────────────                  ────────────────────          ──────────────────────────
OrderPaid(amount=1200)
      │
      │ 步驟 0：Event 被「產生」
      ▼
machine.handle_event(event) ──► handle_event()
                                    │
                                    │ 步驟 1：讀 self.state
                                    │ 步驟 2：查 self._table
                                    │ 步驟 3：呼叫 guard ─────► payment_covers_total()
                                    │                              return True
                                    │ 步驟 4：呼叫 action ────► record_payment()
                                    │                              改 context
                                    │ 步驟 5：self.state = PAID
                                    ▼
                             TransitionResult(TRANSITIONED, ...)
                                    │
      ◄─────────────────────────────┘ 回傳給呼叫者
```

---

## 步驟 0 — Event 發生：誰產生它？

```python
# main.py:76
r = machine.handle_event(OrderPaid(amount=1200))
```

`OrderPaid(amount=1200)` 在這一行被**建立**出來。在場景 A 裡，「事件來源」就是這行手寫的程式碼。

在場景 B，同樣一種 event 是在 `main.py:119` 的 `fake_event_source()` 裡被建立、丟進 queue 的。在真實系統裡它可能來自金流商的 webhook、Kafka 訊息、或資料庫觸發。

**關鍵**：不管誰產生它，`OrderPaid` 只是一個 frozen dataclass 實例（`state_machine.py:222`），一筆資料而已。它沒有任何主動能力，不會自己跑去找 State Machine。

---

## 步驟 0.5 — 誰收到 Event？Event 怎麼進入 State Machine？

```python
machine.handle_event(event)
```

**就是這個函式呼叫。** Event 進入 State Machine 的方式，就是「有人拿著 event 去呼叫 `handle_event()`」——沒有魔法、沒有訂閱、沒有背景執行緒。

`handle_event()`（`state_machine.py:146`）是**唯一入口**。整個 `StateMachine` class 對外只有這一個會改變 state 的方法（`is_terminal()` 和 `allowed_events()` 都只讀不寫）。

> ⚠️ 常見誤解：以為 State Machine 會「監聽」event。不會。**它是被呼叫的一方**，一定有外面的人推它一下。

---

## 步驟 1 — State Machine 怎麼知道目前的 State？

```python
# state_machine.py:152
current = self.state
self._log(f"  [1] 收到 Event {event}｜目前 State = {current.name}")
```

`self.state` 就是那個「記著現在在哪」的變數，在 `__init__`（`state_machine.py:117`）被設成 `OrderState.PENDING`，之後只會被 `handle_event()` 的最後一步改動。

→ 印出 `[1] 收到 Event OrderPaid(amount=1200)｜目前 State = PENDING`

接著先檢查終止狀態（`state_machine.py:156`–`159`）。目前是 `PENDING`，不是終止狀態，往下走。
（A-7 那次就是在這裡被擋下來的，直接回傳 `TERMINAL`。）

---

## 步驟 2 — 怎麼找到對應的 Transition？

```python
# state_machine.py:162
transition = self._table.get((current, type(event)))
```

**這一行就是「δ(state, event)」的查表動作。** key 是一個 tuple：`(OrderState.PENDING, OrderPaid)`。

這張表在 `__init__`（`state_machine.py:124`–`129`）由 `ORDER_TRANSITIONS`（`state_machine.py:310`）建立起來，此刻的內容是：

| key `(state, event_type)` | value：target / guard / action |
|---|---|
| `(PENDING, OrderPaid)` | → `PAID`，guard=`payment_covers_total`，action=`record_payment` |
| `(PENDING, CancelOrder)` | → `CANCELLED`，action=`record_cancellation` |
| `(PAID, StartShipping)` | → `SHIPPING`，guard=`has_shipping_address`，action=`assign_tracking_number` |
| `(PAID, CancelOrder)` | → `CANCELLED`，action=`record_cancellation` |
| `(SHIPPING, Delivered)` | → `COMPLETED`，action=`mark_delivered` |

查到第一列 → 印出
`[2] 查表 (PENDING, OrderPaid) -> 找到規則 -> PAID｜guard=payment_covers_total, action=record_payment`

**如果查不到**（`state_machine.py:163`–`170`）就回傳 `NO_TRANSITION`，state 完全不動。A-1 那次餵 `Delivered` 給 `PENDING` 就是走這條路，還順便印出「此 State 可接受: ['CancelOrder', 'OrderPaid']」——那是 `allowed_events()`（`state_machine.py:136`）掃同一張表算出來的。

---

## 步驟 3 — Guard 在哪裡執行？

```python
# state_machine.py:179
if transition.guard is not None:
    passed = transition.guard(self.context, event)      # :180
    self._log(f"  [3] 執行 Guard {transition.guard_name}() -> {passed}")
    if not passed:
        ...
        return TransitionResult(GUARD_REJECTED, ...)    # :184
```

`transition.guard` 此刻是 `payment_covers_total`（`state_machine.py:266`）：

```python
def payment_covers_total(ctx, event) -> bool:
    return event.amount >= ctx.amount_due     # 1200 >= 1200 -> True
```

→ 印出 `[3] 執行 Guard payment_covers_total() -> True`

**Guard 的三個重點，都可以在程式碼裡直接看到：**

1. **它在 action 之前**（第 179 行 vs 第 190 行）——所以 guard 擋下來時，副作用不會發生。
2. **它同時看得到 context 和 event**——這次是拿 event 的 `amount` 比對 context 的 `amount_due`。
3. **失敗就直接 return，state 沒被碰到**（第 184 行 return，第 197 行的指派根本沒執行）。

對照 A-2 的實際輸出，`OrderPaid(amount=500)` 走到這裡：

```
  [3] 執行 Guard payment_covers_total() -> False
  [x] Guard 不成立，State 保持 PENDING（Action 不會執行）
  => outcome=GUARD_REJECTED, state 仍然是 PENDING, detail=guard payment_covers_total 不成立
```

`main.py:73` 的 `assert machine.context.payment_confirmed is False` 就是在證明「action 真的沒被執行」。

---

## 步驟 4 — Guard 成功 → Action 執行

```python
# state_machine.py:190
if transition.action is not None:
    self._log(f"  [4] 執行 Action {transition.action_name}()")
    transition.action(self.context, event)     # :192
```

`transition.action` 是 `record_payment`（`state_machine.py:279`）：

```python
def record_payment(ctx, event) -> None:
    ctx.amount_paid = event.amount          # 0    -> 1200
    ctx.payment_confirmed = True            # False -> True
    ctx.history.append(f"收款 {event.amount} 元")
```

→ 印出 `[4] 執行 Action record_payment()`

**注意此刻 `self.state` 還是 `PENDING`。** Context 已經被改了，但 state 還沒。Action 執行的時間點是「轉換途中」。

---

## 步驟 5 — State 更新

```python
# state_machine.py:197
self.state = transition.target
```

**整個 State Machine 裡，「state transition」實際發生的就是這一行指派。** 前面所有查表、guard、action 都只是為了決定「這一行該不該執行、要指派成什麼」。

→ 印出 `[5] State 轉換: PENDING -> PAID`

---

## 步驟 6 — 回傳結果，然後停下來

```python
# state_machine.py:200
return TransitionResult(TRANSITIONED, event.name, current, self.state)
```

呼叫端拿到結果（`main.py:76`–`78`）：

```python
r = machine.handle_event(OrderPaid(amount=1200))
print(f"  => outcome={r.outcome}, {r.from_state.name} -> {r.to_state.name}")
assert r.accepted and machine.state is OrderState.PAID
```

→ 印出 `=> outcome=TRANSITIONED, PENDING -> PAID`

**新的 State 是 `PAID`。然後 State Machine 就完全停下來了**——沒有背景執行緒、沒有排程、沒有「接下來自動做什麼」。它會安靜地待在 `PAID`，直到下一次有人呼叫 `handle_event()`。

這次 event 之後 context 的實際狀態（節錄自實際輸出）：

```
amount_paid=1200  payment_confirmed=True  history=['收款 1200 元']
```

---

## 濃縮成一張表

| # | 在做什麼 | 程式碼位置 | 對應輸出 |
|---|---|---|---|
| 0 | Event 被建立 | `main.py:76` / `main.py:119` | — |
| 0.5 | Event 進入 State Machine | `machine.handle_event(event)` | — |
| 1 | 讀取目前 state | `state_machine.py:152` | `[1]` |
| 1.5 | 終止狀態檢查 | `state_machine.py:156` | （A-7 的 `[x]`） |
| 2 | 查轉移表 | `state_machine.py:162` | `[2]` |
| 3 | 執行 guard | `state_machine.py:180` | `[3]` |
| 4 | 執行 action | `state_machine.py:192` | `[4]` |
| 5 | **改變 state** | `state_machine.py:197` | `[5]` |
| 6 | 回傳結果 | `state_machine.py:200` | `=> outcome=...` |

**四種可能的結局**（`state_machine.py:76`–`79`）：

| outcome | 什麼情況 | state 會變嗎 | 範例 |
|---|---|---|---|
| `TRANSITIONED` | 查到規則 + guard 通過 | ✅ 會 | A-3 |
| `GUARD_REJECTED` | 查到規則，但 guard 是 False | ❌ 不會 | A-2、A-4 |
| `NO_TRANSITION` | 這個 state 沒有處理這個 event 的規則 | ❌ 不會 | A-1 |
| `TERMINAL` | 已經在終止狀態 | ❌ 不會 | A-7 |

`GUARD_REJECTED` 和 `NO_TRANSITION` 是**兩種不同的失敗**，值得分開：前者是「規則存在但時機不對，之後可能會成功」（A-4 補上地址後 A-5 就成功了），後者是「這個 state 根本不認識這個 event」。

下一步：[04-runtime-model.md](04-runtime-model.md) 說明「誰來呼叫 `handle_event()`」這件事的各種可能。
