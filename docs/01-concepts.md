# 01 — State Machine 在程式碼裡到底是什麼？

## 先給結論

**State Machine 在程式碼裡，本質上就是「一個變數 + 一張表 + 一個函式」。**

| 概念 | 在程式碼裡最小的樣子 |
|---|---|
| 目前的 State | 一個變數 `self.state` |
| 轉移規則 | 一張查表用的資料結構 `{(state, event): 下一個 state}` |
| 「執行」 | 一個函式 `handle_event(event)`：查表 → 檢查 → 改變數 |

其他所有東西（class、Enum、dataclass、decorator、框架）都是為了讓這三件事**好讀、好維護、不容易寫錯**，而不是 State Machine 本身的定義。

一台 State Machine 沒有 thread、沒有迴圈、不會自己動。它是**被動的**：有人呼叫 `handle_event()` 它才會動一次，然後又停下來。

在本專案裡，這三樣東西分別是：

- 變數：`state_machine.py:117` 的 `self.state`
- 表：`state_machine.py:310` 的 `ORDER_TRANSITIONS`（在 `__init__` 裡被索引成 dict `self._table`）
- 函式：`state_machine.py:146` 的 `handle_event()`

---

## 逐項回答

閱讀方式：每一題都分成 **【核心】**（換成任何語言、任何框架都成立）與 **【實作選擇】**（本專案這樣寫，但不是必須）。

---

### 1. State Machine 通常是不是一個 class？

**【核心】** 不是必須。State Machine 需要的是「一份會被更新的當前狀態」+「一組轉移規則」。

**【實作選擇】** 用 class 很常見，因為 class 剛好能把「可變狀態（state、context）」和「操作它的函式（handle_event）」綁在一起。本專案用 class：`state_machine.py:97` 的 `StateMachine`。

同樣合法的其他寫法：

```python
# 寫法 B：純函式 + 不可變資料，state 由呼叫者保管
def transition(state, context, event) -> tuple[State, Context]:
    ...

# 寫法 C：一個 dict 就是整台機器，state 存在別的地方（例如資料庫欄位）
TABLE = {("PENDING", "OrderPaid"): "PAID"}
next_state = TABLE[(row.state, event_name)]
```

寫法 C 在分散式系統中反而更常見：state 存在資料庫或 Kubernetes 的 `status.phase`，程式本身完全不保存 state。

---

### 2. State 是不是通常可以表示成 enum？

**【核心】** State 必須是**有限且可窮舉**的一組值。「有限」是 finite state machine 的 finite。

**【實作選擇】** Enum 只是表達「有限集合」最方便的工具，好處是打錯字會當場 `AttributeError`，而不是安靜地比對失敗。本專案：`state_machine.py:208` 的 `OrderState`。

也可以用字串 `"PENDING"`、整數常數、甚至 class（State Pattern，每個 state 一個物件）。Kubernetes 的 CRD 就是用字串 `status.phase: "Training"`，因為要能序列化成 YAML/JSON。

**判斷是不是 State 的關鍵不在型別，而在於：這個值會不會決定「同一個 event 進來時的行為不同」。** 會，就是 State；不會，那它只是 Context 裡的資料。

---

### 3. Event 通常如何表示？

**【核心】** Event 是「**已經發生的事實**」，是一筆**輸入資料**。它不是指令，不含「要怎麼做」，只描述「發生了什麼、附帶什麼資訊」。命名習慣用過去式（`OrderPaid` 而不是 `PayOrder`）。

**【實作選擇】** 本專案用 frozen dataclass，一種 event 一個型別：`state_machine.py:222` 起的 `OrderPaid` / `StartShipping` / `Delivered` / `CancelOrder`。

```python
@dataclass(frozen=True)
class OrderPaid(Event):
    amount: int          # <- event 攜帶的資料（payload）
```

好處是「事件種類」和「事件資料」一起被型別系統管住。等價的其他寫法：

```python
event = "OrderPaid"                                   # 只有種類，沒有資料
event = ("OrderPaid", {"amount": 1200})               # tuple
event = {"type": "OrderPaid", "amount": 1200}         # dict / JSON（跨行程時最常見）
```

注意 `StartShipping` 這個名字其實是祈使句，比較像指令；教學上保留它是因為現實專案裡兩種風格都會混著出現。

---

### 4. Transition 在程式碼裡通常長什麼樣子？

**【核心】** Transition 是一條規則：`(來源 state, event) → 目標 state`，可再附掛 guard 與 action。**一群 transition 合起來就是「轉移表」，那才是 State Machine 真正的規格。**

**【實作選擇】** 本專案把每一條 transition 做成一個 dataclass（`state_machine.py:54`），整張表是一個 list（`state_machine.py:310`），在 `StateMachine.__init__` 裡再索引成 dict `self._table`，key 是 `(source_state, event_type)`。

```python
Transition(OrderState.PENDING, OrderPaid, OrderState.PAID,
           guard=payment_covers_total, action=record_payment)
```

其他常見寫法：巢狀 dict `{state: {event: target}}`、`if/elif` 一路判斷、`match` 語法、或框架的 decorator（`@machine.on(PENDING, OrderPaid)`）。

**用「表」而不是 `if/elif` 的好處**：表是資料，可以被印出來、被畫成圖、被檢查有沒有漏掉某個 `(state, event)` 組合。`state_machine.py:136` 的 `allowed_events()` 就是直接讀這張表，才能告訴你「現在這個 state 到底接受哪些 event」。

---

### 5. Guard 是 function、condition，還是其他東西？

**【核心】** Guard 是一個**布林條件**：「這條 transition 現在可不可以走？」它只回答 yes/no，**不應該改變任何東西**。Guard 不成立 → 不轉換、action 不執行、state 原地不動。

**【實作選擇】** 本專案寫成普通函式 `(context, event) -> bool`：`state_machine.py:266` 的 `payment_covers_total`、`state_machine.py:271` 的 `has_shipping_address`。也可以寫成 lambda、字串表達式、或直接內嵌在 if 裡。

Guard 為什麼一定要獨立出來？因為它讓「**規則**」和「**流程**」分開：轉移表說「PAID 收到 StartShipping 會去 SHIPPING」，guard 說「但要有收件地址」。實際輸出中這兩者是分兩行印出來的（`[2]` 找到規則、`[3]` 執行 Guard）。

---

### 6. Action 通常如何表示？

**【核心】** Action 是 transition 發生時要執行的**副作用**：更新 context、寫 log、發通知、呼叫外部 API。它**不決定**要不要轉換（那是 guard 的事）。

**【實作選擇】** 本專案寫成 `(context, event) -> None` 的函式：`state_machine.py:279` 起的 `record_payment` / `assign_tracking_number` / `mark_delivered` / `record_cancellation`。

理論上 action 可以掛在三個位置，本專案只實作最簡單的一種：

| 掛法 | 意思 | 本專案 |
|---|---|---|
| transition action | 這條轉換發生時做 | ✅ 有 |
| entry action | 進入某 state 就做（不管從哪來） | ❌ 沒有 |
| exit action | 離開某 state 就做 | ❌ 沒有 |

UML statechart 三種都有；本專案刻意只留一種，避免一開始就太複雜。

---

### 7. Context 是什麼？

**【核心】** Context 是「**State 以外、需要跨 transition 被記住的資料**」。

為什麼需要它？因為 State 必須是有限的。「付了多少錢」不可能編進 state ——否則會出現 `PAID_500`、`PAID_1200`、`PAID_1201`……狀態無限爆炸。所以：

- **有限、決定行為分支的** → 放 State
- **無限、只是資料的** → 放 Context

**【實作選擇】** 本專案用一個 dataclass：`state_machine.py:245` 的 `OrderContext`，由 `StateMachine` 持有（`self.context`），並傳給每個 guard 和 action。

實際跑起來看得最清楚的一段是 A-4 / A-5：同一個 `StartShipping` event、同一個 `PAID` state，只因為 context 裡 `shipping_address` 從 `None` 變成有值，結果就從 `GUARD_REJECTED` 變成 `TRANSITIONED`。**這就是 context 存在的理由。**

（嚴格理論上，加了 context 的 state machine 已經不是純粹的 finite state machine，而比較接近 extended state machine；但實務上幾乎所有實作都需要 context。）

---

### 8. State Machine 本身和「事件來源」是不是兩個不同的東西？

**【核心】** **是，而且這是最重要的分界線之一。**

- State Machine：拿到 event 才動，決定「下一個 state 是什麼」
- Event Source：產生 event 的外部世界（HTTP request、queue、timer、使用者輸入、其他服務）

State Machine 完全不需要知道 event 從哪來。本專案裡同一台 machine，場景 A 由手寫的函式呼叫餵 event（`main.py:55`），場景 B 由 `queue.Queue` 餵（`main.py:112` 的 `fake_event_source`），`handle_event()` 的程式碼一個字都不用改。

詳見 [04-runtime-model.md](04-runtime-model.md)。

---

### 9. State Machine 是否一定需要一直常駐執行？

**【核心】** **不需要。** State Machine 沒有「執行中」這個概念，它只有「目前處在哪個 state」。

常駐與否取決於**誰在餵 event**，不取決於 State Machine：

- 場景 A（`main.py:55`）：程式跑完就結束，沒有任何迴圈，State Machine 一樣完整走完 `PENDING → PAID → SHIPPING → COMPLETED`。
- 場景 B（`main.py:137`）：外面有 `while True`，但常駐的是那個迴圈。
- 真實系統常見做法：state 存在資料庫，每次 HTTP request 進來才「把 state 讀出來 → 建一台 machine → 呼叫一次 `handle_event()` → 把新 state 寫回去 → 程式結束」。這樣 State Machine 每次只活幾毫秒。

---

### 10. State Machine 和 event loop 是不是同一件事？

**【核心】** **不是。** 兩者常常一起出現，但職責完全不同：

| | State Machine | Event Loop |
|---|---|---|
| 職責 | `current state + event → next state` | 等待 event → 取得 event → 交給某人處理 |
| 有沒有迴圈 | 沒有 | 有（`while True`） |
| 有沒有 state | 有（這是它的重點） | 通常沒有（它不在乎內容） |
| 知不知道對方 | 不知道 loop 存在 | 只知道「有個東西有 `handle_event`」 |
| 本專案位置 | `state_machine.py:146` | `main.py:137` |

一個 event loop 可以驅動 100 台 state machine，也可以完全不搭配任何 state machine（例如 GUI 主迴圈）。一台 state machine 也可以完全不搭配 event loop（場景 A）。

---

## 一句話總結

> State Machine 是**規則**（一張表）+ **記憶**（state 與 context）+ **一個入口函式**。
> 它不是流程、不是迴圈、不是常駐服務；讓它「一直跑」的東西永遠在它外面。

下一步：[02-code-mapping.md](02-code-mapping.md) 把上面每個概念指到本專案的具體程式碼位置。
