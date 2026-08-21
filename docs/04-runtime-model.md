# 04 — 常駐程式 / Event Loop / Event Source 的區別

這份文件回答一個常見的困惑：

> 「State Machine 是不是要一直跑著？它跟 event loop 是不是同一件事？」

**先給答案：不是，而且兩者是可以完全拆開的。**
本專案用同一台 `StateMachine`、同一份 `handle_event()`，跑了兩種完全不同的執行方式來證明這件事。

---

## Case A — State Machine 當成普通物件使用

程式碼在 `main.py:55` 的 `scenario_a()`：

```python
machine = build_order_machine("O-1001", amount_due=1200, shipping_address=None)

machine.handle_event(Delivered(signed_by="王小明"))       # main.py:63
machine.handle_event(OrderPaid(amount=500))               # main.py:69
machine.handle_event(OrderPaid(amount=1200))              # main.py:76
machine.handle_event(StartShipping(carrier="FakeExpress"))# main.py:81
...
```

**這裡沒有任何迴圈、沒有 thread、沒有 queue、沒有 `while True`。** 程式從上往下跑完就結束了。

而 State Machine 一樣完整走完 `PENDING → PAID → SHIPPING → COMPLETED`，一樣有 guard 擋下不合法的轉換，一樣把資料累積在 context 裡。

### 那 Case A 的 machine 到底是什麼？

**它就是一個「保存 State + Context，並提供一個 event handler 的物件」。** 拆開來看，`StateMachine` 只有三樣東西：

```python
self.state     # 一個 Enum 值        <- 記憶（現在在哪）
self.context   # 一個 dataclass      <- 記憶（累積的資料）
self._table    # 一個 dict           <- 規則（唯讀，建構後不變）

def handle_event(self, event):  ...  # 唯一的行為
```

它跟你平常寫的任何 class 沒有本質差別。**「Machine」這個字容易讓人誤以為它是一台會自己轉的機器，其實它比較接近「一本規則書 + 一張便條紙」。**

一個明確的證據：`state_machine.py` 裡沒有任何一行迴圈、執行緒或非同步程式碼（只有註解在說明「這裡沒有它們」）。

```bash
$ grep -c "^\s*while \|threading\|asyncio" state_machine.py
0
```

---

## Case B — State Machine 搭配常駐 event loop

程式碼在 `main.py:125` 的 `scenario_b()`：

```python
event_queue = queue.Queue()          # main.py:130
fake_event_source(event_queue)       # main.py:133  <- 有人把 event 放進來

while True:                          # main.py:137
    event = event_queue.get()        # main.py:138  <- 等待 / 取得
    if event is None:                # main.py:139  <- sentinel，示範用的收工訊號
        break
    result = machine.handle_event(event)   # main.py:143 <- 交給 State Machine
```

### 逐項拆解

**`while True` 是什麼？**
就是一個永遠不會自己停的迴圈。它讓這個**行程**留在記憶體裡不結束，反覆做「取一個 event → 處理 → 再取下一個」。真實的常駐服務就是這樣「常駐」的。

（本專案為了能跑完並印出結果，用 `None` sentinel 讓迴圈可以離開——真實服務通常是收到 SIGTERM 才停。）

**Event Queue 是什麼？**
一個先進先出的緩衝區（本專案用標準庫的 `queue.Queue`）。它的存在是為了把「產生 event 的人」和「處理 event 的人」解耦：兩邊不必同時在場、不必互相認識、速度也不必一致。

**誰產生 Event？**
`fake_event_source()`（`main.py:112`）。它模擬外部世界，把 4 個 event 加 1 個 sentinel 放進 queue。真實系統這裡會是 HTTP handler、Kafka consumer、timer、使用者輸入……

**誰負責等待 Event？**
`event_queue.get()`（`main.py:138`）。**注意這件事不是 State Machine 做的。** State Machine 完全不知道有 queue 存在。

**State Machine 本身是否仍只是 `handle_event()`？**
**是，一模一樣。** Case A 和 Case B 用的是同一個 `build_order_machine()`（`state_machine.py:326`）、同一個 `handle_event()`（`state_machine.py:146`）。`state_machine.py` 裡沒有一行程式碼因為「這次改用 loop 驅動」而需要修改。

**真正「常駐」的是誰？**
是 `main.py:137` 那個 `while` 迴圈，不是 State Machine。
證據就在實際輸出的最後：

```
>>> 收到 sentinel，離開 event loop
...
loop 結束後 State Machine 還在，state 停在 COMPLETED ✅
```

Loop 結束了，`machine` 物件還在，`machine.state` 還是 `COMPLETED`，context 資料一樣都在。**loop 的生命週期和 State Machine 的生命週期是兩回事。**

---

## 三個角色的分工

```
 ┌─────────────────────────────────────────────────────────────────┐
 │  ① Event Source / Producer          外部世界，事情真正發生的地方  │
 │     HTTP request / message queue / timer / 使用者輸入 /          │
 │     資料庫變更 / 其他服務的回報                                    │
 │     本專案：fake_event_source()  (main.py:112)                   │
 └───────────────────────────┬─────────────────────────────────────┘
                             │ 產生 Event 物件，放進某個地方
                             ▼
                    ┌──────────────────┐
                    │   Event Queue    │   （可選）緩衝，解耦兩端
                    │  queue.Queue     │   本專案：main.py:130
                    └────────┬─────────┘
                             │ 取出
                             ▼
 ┌─────────────────────────────────────────────────────────────────┐
 │  ② Event Loop / Runtime             「一直活著」的就是這一層      │
 │     while True:                                                  │
 │         event = queue.get()      <- 等待、取得                    │
 │         machine.handle_event(e)  <- 分派                          │
 │     本專案：main.py:137-143                                       │
 └───────────────────────────┬─────────────────────────────────────┘
                             │ 呼叫 handle_event(event)
                             ▼
 ┌─────────────────────────────────────────────────────────────────┐
 │  ③ State Machine                    被動、無迴圈、隨叫隨到        │
 │     current state + event -> [guard] -> [action] -> next state   │
 │     本專案：StateMachine.handle_event()  (state_machine.py:146)   │
 └─────────────────────────────────────────────────────────────────┘
```

| 角色 | 職責 | 有沒有迴圈 | 有沒有 state | 知不知道其他人 |
|---|---|---|---|---|
| ① Event Source | 產生 event | 可能有 | 通常有自己的 | 只知道「要把 event 丟去哪」 |
| ② Event Loop | 等待 → 取得 → 分派 | **有** | 通常沒有 | 知道 queue 和 handler |
| ③ State Machine | 決定 next state | **沒有** | **有，這是重點** | 什麼都不知道 |

**依賴方向是單向的：Loop 認識 State Machine，State Machine 不認識 Loop。**
這也是為什麼場景 A 和場景 B 能共用完全相同的 State Machine 程式碼。

---

## 這只是其中一種架構

「Source → Queue → Loop → State Machine」不是唯一解法，只是最容易畫圖說明的一種。其他常見做法：

| 架構 | 誰呼叫 `handle_event()` | State 存在哪 | 常駐嗎 |
|---|---|---|---|
| **本專案 Case A** | 手寫的程式碼 | 記憶體中的物件 | 否 |
| **本專案 Case B** | while 迴圈 | 記憶體中的物件 | 是（loop 常駐） |
| **HTTP 服務** | request handler | 資料庫 | 是（web server 常駐，但每個 machine 只活幾毫秒） |
| **批次工作** | for 迴圈掃資料表 | 資料庫 | 否（跑完就結束） |
| **Kubernetes controller** | reconcile 函式 | `status` 欄位（etcd） | 是（controller 常駐） |
| **前端 UI** | onClick / dispatch | 記憶體或 store | 是（瀏覽器的 event loop 常駐） |

State Machine 那一格在每種架構裡幾乎都可以長得一樣。變的是「誰餵它、state 存在哪」。

---

## 順便釐清：幾個常被混為一談的東西

它們常常一起出現，但各自是獨立的概念：

| 名稱 | 一句話定義 | 有沒有 state | 和 State Machine 的關係 |
|---|---|---|---|
| **State Machine** | `(state, event) → next state` 的規則 + 當前 state | 有 | — |
| **Event Loop** | 反覆「等待 → 取得 → 分派」的迴圈 | 通常沒有 | 可以是餵 event 的人；也可以完全沒有 state machine（例如 GUI 主迴圈） |
| **Message Queue** | 存放 message 的緩衝區，解耦生產者與消費者 | 有（存的訊息） | 只是 event 的運輸管道；State Machine 不知道它存在 |
| **Observer Pattern** | 一個物件狀態改變時，通知一群訂閱者 | 訂閱關係 | 是「怎麼把 event 送出去」的設計；可能被拿來當 event source |
| **Actor Model** | 有郵箱、只透過訊息溝通的並行單元 | 有 | 每個 actor **內部**常常是一台 state machine，但 actor 還多了並行與位址 |

四種可以同時出現在一個系統裡，也可以只出現其中一種。混淆的來源通常是「它們都跟 event 有關」——但 event 只是共用的資料形式，不是同一個機制。

---

## 回答最開始的困惑

> **State Machine 是不是要常駐執行？**
> 不用。它甚至沒有「執行中」這個狀態，只有「目前在哪個 state」。

> **State Machine 和 event loop 是不是同一件事？**
> 不是。Loop 負責「什麼時候處理」，State Machine 負責「處理成什麼結果」。
> 拿掉 loop，State Machine 照樣完整運作（場景 A 就是證明）。

下一步：[05-operator-bridge.md](05-operator-bridge.md) 把這三個角色套回 Kubernetes-style Operator。
