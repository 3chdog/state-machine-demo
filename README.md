# state_machine_demo — 看得見的最小 State Machine

給「已經懂 State / Event / Transition / Guard / Action / Context 的定義，但不知道它們在程式碼裡長什麼樣子」的人。

只用 Python 標準庫，沒有任何外部套件、沒有框架、沒有 Kubernetes / Kafka / asyncio。

---

## 30 秒版結論

**State Machine 在程式碼裡，本質上就是「一個變數 + 一張表 + 一個函式」。**

| 概念 | 最小的樣子 | 本專案位置 |
|---|---|---|
| 目前的 State | 一個變數 | `state_machine.py:117` `self.state` |
| 轉移規則 | 一張查表用的資料 | `state_machine.py:310` `ORDER_TRANSITIONS` |
| 「執行」 | 一個函式 | `state_machine.py:146` `handle_event()` |

**它不會自己動。** 沒有迴圈、沒有 thread、不常駐。一定要有人呼叫 `handle_event()` 它才動一次，然後又停下來。

---

## 怎麼跑

```bash
cd state_machine_demo
python main.py          # 或 python3 main.py
```

不需要 `pip install` 任何東西（Python 3.8+ 即可，本專案在 3.10 驗證過）。

執行會跑兩個場景，最後所有 `assert` 通過會印出 `所有 assert 通過 ✅`。

**節錄自實際輸出**——一次成功的 transition 長這樣：

```
  [1] 收到 Event OrderPaid(amount=1200)｜目前 State = PENDING
  [2] 查表 (PENDING, OrderPaid) -> 找到規則 -> PAID｜guard=payment_covers_total, action=record_payment
  [3] 執行 Guard payment_covers_total() -> True
  [4] 執行 Action record_payment()
  [5] State 轉換: PENDING -> PAID
```

一次被 guard 擋下的 transition 長這樣（**state 沒變、action 沒執行**）：

```
  [1] 收到 Event OrderPaid(amount=500)｜目前 State = PENDING
  [2] 查表 (PENDING, OrderPaid) -> 找到規則 -> PAID｜guard=payment_covers_total, action=record_payment
  [3] 執行 Guard payment_covers_total() -> False
  [x] Guard 不成立，State 保持 PENDING（Action 不會執行）
  => outcome=GUARD_REJECTED, state 仍然是 PENDING, detail=guard payment_covers_total 不成立
```

---

## 範例流程：訂單處理

```
                    OrderPaid                StartShipping            Delivered
                 [金額 >= 應付]            [有收件地址]
   ┌─────────┐  ──────────────►  ┌──────┐  ──────────────►  ┌──────────┐  ────────►  ┌───────────┐
   │ PENDING │                   │ PAID │                   │ SHIPPING │             │ COMPLETED │
   └────┬────┘                   └───┬──┘                   └──────────┘             └───────────┘
        │                            │                                                （終止狀態）
        │  CancelOrder               │  CancelOrder
        └──────────────┬─────────────┘
                       ▼
                 ┌───────────┐
                 │ CANCELLED │（終止狀態）
                 └───────────┘
```

- **4+1 個 State**：`PENDING` / `PAID` / `SHIPPING` / `COMPLETED` / `CANCELLED`
- **4 個 Event**：`OrderPaid` / `StartShipping` / `Delivered` / `CancelOrder`
- **2 個 Guard**：`payment_covers_total`（金額夠不夠）、`has_shipping_address`（有沒有地址）
- **4 個 Action**：記錄付款、產生追蹤碼、記錄簽收、記錄取消
- **1 個 Context**：`OrderContext`，保存跨 transition 的資料

`main.py` 涵蓋的路徑：

| 路徑 | 在哪 | 結果 |
|---|---|---|
| 完整成功 `PENDING → PAID → SHIPPING → COMPLETED` | 場景 A、場景 B | `TRANSITIONED` ×3 |
| Guard 不成立（付款金額不足） | A-2、場景 B 第 1 個 event | `GUARD_REJECTED`，state 不變 |
| Guard 不成立（Context 缺收件地址） | A-4 | `GUARD_REJECTED`，補上資料後 A-5 就成功 |
| 該 state 沒有對應規則 | A-1 | `NO_TRANSITION` |
| 已在終止狀態 | A-7 | `TERMINAL` |

---

## 專案結構

```
state_machine_demo/
├── main.py              # 直接執行；場景 A（純物件）+ 場景 B（event loop）
├── state_machine.py     # Part A 通用引擎 + Part B 訂單設定
├── README.md            # 你正在讀的檔案
└── docs/
    ├── 01-concepts.md        # State Machine 在程式碼裡到底是什麼（10 個問題）
    ├── 02-code-mapping.md    # 概念 ↔ 程式碼 對照表
    ├── 03-event-trace.md     # 逐行追蹤一次 Event 的完整生命週期
    ├── 04-runtime-model.md   # 常駐 / Event Loop / Event Source 的區別
    └── 05-operator-bridge.md # 連回 Kubernetes-style Operator
```

`state_machine.py` 被一條註解切成兩半，這個切分本身就是重點：

| Part A（第 22–200 行） | Part B（第 205 行之後） |
|---|---|
| `Event` / `Transition` / `TransitionResult` / `StateMachine` | `OrderState` / `OrderContext` / guards / actions / `ORDER_TRANSITIONS` |
| 完全不知道「訂單」是什麼 | 這就是訂單流程本身 |
| 換題目不用改 | 換題目整個換掉 |

---

## 建議閱讀順序

1. **先跑 `python main.py`**，把輸出看過一遍
2. [`docs/01-concepts.md`](docs/01-concepts.md) — 回答 10 個根本問題（State Machine 是 class 嗎？State 一定要 Enum 嗎？要常駐嗎？）
3. [`docs/02-code-mapping.md`](docs/02-code-mapping.md) — 每個概念對到哪一行程式碼
4. [`docs/03-event-trace.md`](docs/03-event-trace.md) — 把 `OrderPaid` 從進入到 state 改變逐步追一遍
5. [`docs/04-runtime-model.md`](docs/04-runtime-model.md) — 釐清「State Machine vs Event Loop vs Event Source」
6. [`docs/05-operator-bridge.md`](docs/05-operator-bridge.md) — 最後才連回 Operator

**別跳過 2~4 直接看 5。** 05 的內容是建立在前面的簡單模型上的。

---

## 核心結論摘要（`docs/01-concepts.md` 的濃縮版）

完整說明與「哪些是核心概念、哪些只是實作選擇」的區分，見 [`docs/01-concepts.md`](docs/01-concepts.md)。

| # | 問題 | 答案 |
|---|---|---|
| 1 | State Machine 一定是 class 嗎？ | **不是。** 需要的只是「一份會被更新的 state」+「一組規則」。class 只是把兩者綁在一起最方便的容器 |
| 2 | State 一定要 Enum 嗎？ | **不用。** 核心要求是「有限、可窮舉」。Enum 只是打錯字會當場報錯，比字串安全 |
| 3 | Event 是什麼？ | **一筆描述「已發生的事實」的資料**。可以是 dataclass、字串、tuple、dict、JSON |
| 4 | Transition 在 code 裡是什麼？ | **一條 `(state, event) → next state` 的規則**；一群規則合起來是「轉移表」，那才是真正的規格 |
| 5 | Guard 是什麼？ | **一個布林條件**（本專案寫成函式）。只回答 yes/no，不改任何東西。失敗 → 不轉換、action 不執行 |
| 6 | Action 是什麼？ | **transition 發生時的副作用**。不決定要不要轉換，那是 guard 的事 |
| 7 | 為什麼需要 Context？ | 因為 **State 必須有限**。「付了多少錢」塞進 state 會導致狀態爆炸，所以放 context |
| 8 | State Machine 和事件來源是同一件事嗎？ | **不是。** State Machine 完全不需要知道 event 從哪來——所以場景 A / B 能共用同一份程式碼 |
| 9 | State Machine 一定要常駐嗎？ | **不用。** 它沒有「執行中」，只有「目前在哪個 state」。state 甚至可以存在資料庫，每次現場重建一台 |
| 10 | State Machine 和 event loop 是同一件事嗎？ | **不是。** Loop 決定「什麼時候處理」，State Machine 決定「處理成什麼結果」。常駐的永遠是 loop |

---

## ⚠️ 使用這個範例時請記得

**這裡的每一種寫法都是「其中一種實作方式」，不是 State Machine 的標準定義。**

用 dict 當轉移表、用 Enum 當 state、用 dataclass 當 event、把 machine 寫成 class——這些全都可以換掉，而它仍然是同一台 State Machine。**不變的只有三件事**：

1. 有一個地方記著「現在是哪個 state」
2. 有一組規則說「在某 state 收到某 event 會去哪」
3. 有一個入口把 event 變成下一個 state

各文件裡都用 **【核心】** 和 **【實作選擇】** 標註了這個分界。
