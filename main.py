"""
main.py — 直接執行：python main.py

會跑兩個場景：

    場景 A：把 State Machine 當成一個普通物件，手動呼叫 handle_event()
            （含 2 種失敗路徑 + 一條走到底的成功路徑）

    場景 B：同一台 State Machine，改由一個常駐 event loop 餵 event
            （用來對照：真正「一直在跑」的是 loop，不是 State Machine）

最後用 assert 驗證結果，全部通過會印出 ✅。
"""

import queue

from state_machine import (
    CancelOrder,
    Delivered,
    GUARD_REJECTED,
    NO_TRANSITION,
    OrderPaid,
    OrderState,
    StartShipping,
    TERMINAL,
    build_order_machine,
)


def title(text: str) -> None:
    print("\n" + "=" * 68)
    print(text)
    print("=" * 68)


def step(text: str) -> None:
    print(f"\n--- {text} ---")


def show_context(machine) -> None:
    ctx = machine.context
    print(f"\n[Context] order_id={ctx.order_id} state={machine.state.name} "
          f"amount_due={ctx.amount_due} amount_paid={ctx.amount_paid} "
          f"payment_confirmed={ctx.payment_confirmed}")
    print(f"[Context] shipping_address={ctx.shipping_address} "
          f"tracking_number={ctx.tracking_number} signed_by={ctx.signed_by}")
    print(f"[Context] history={ctx.history}")


# =====================================================================
# 場景 A：State Machine 只是一個「有 state + context + handler 的物件」
# =====================================================================


def scenario_a():
    title("場景 A：直接呼叫 handle_event()（沒有任何迴圈、沒有常駐）")

    # 故意不給收件地址，等一下讓 guard 失敗
    machine = build_order_machine("O-1001", amount_due=1200, shipping_address=None)
    print(f"初始 State = {machine.state.name}，可接受的 Event = {machine.allowed_events()}")

    step("A-1 失敗路徑①：目前 State 沒有對應的 Transition")
    r = machine.handle_event(Delivered(signed_by="王小明"))
    print(f"  => outcome={r.outcome}, state 仍然是 {machine.state.name}, detail={r.detail}")
    assert r.outcome == NO_TRANSITION
    assert machine.state is OrderState.PENDING

    step("A-2 失敗路徑②：有 Transition，但 Guard 不成立（付款金額不足）")
    r = machine.handle_event(OrderPaid(amount=500))
    print(f"  => outcome={r.outcome}, state 仍然是 {machine.state.name}, detail={r.detail}")
    assert r.outcome == GUARD_REJECTED
    assert machine.state is OrderState.PENDING
    assert machine.context.payment_confirmed is False  # Action 沒被執行

    step("A-3 成功：金額足夠，Guard 通過 -> Action 執行 -> State 轉換")
    r = machine.handle_event(OrderPaid(amount=1200))
    print(f"  => outcome={r.outcome}, {r.from_state.name} -> {r.to_state.name}")
    assert r.accepted and machine.state is OrderState.PAID

    step("A-4 失敗路徑③：Guard 讀的是 Context，而 Context 現在還缺收件地址")
    r = machine.handle_event(StartShipping(carrier="FakeExpress"))
    print(f"  => outcome={r.outcome}, state 仍然是 {machine.state.name}, detail={r.detail}")
    assert r.outcome == GUARD_REJECTED and machine.state is OrderState.PAID

    step("A-5 修好 Context（補上收件地址）後，同一個 Event 就會成功")
    machine.context.shipping_address = "新竹市大學路 1001 號"
    print(f"  (外部補上 shipping_address = {machine.context.shipping_address})")
    r = machine.handle_event(StartShipping(carrier="FakeExpress"))
    print(f"  => outcome={r.outcome}, {r.from_state.name} -> {r.to_state.name}")
    assert r.accepted and machine.state is OrderState.SHIPPING

    step("A-6 送達，進入終止狀態")
    r = machine.handle_event(Delivered(signed_by="王小明"))
    print(f"  => outcome={r.outcome}, {r.from_state.name} -> {r.to_state.name}")
    assert r.accepted and machine.state is OrderState.COMPLETED

    step("A-7 終止狀態之後，任何 Event 都不再改變 State")
    r = machine.handle_event(CancelOrder(reason="反悔了"))
    print(f"  => outcome={r.outcome}, state 仍然是 {machine.state.name}")
    assert r.outcome == TERMINAL and machine.state is OrderState.COMPLETED

    show_context(machine)
    print("\n完整成功路徑：PENDING -> PAID -> SHIPPING -> COMPLETED ✅")
    return machine


# =====================================================================
# 場景 B：外面包一層常駐 event loop
# =====================================================================


def fake_event_source(q: "queue.Queue") -> None:
    """Event Source / Producer：模擬「外部世界」把事件丟進 queue。

    真實世界這裡會是 HTTP handler、message queue consumer、timer、
    使用者輸入…… 但對 State Machine 來說完全沒差別。
    """
    q.put(OrderPaid(amount=300))          # 金額不足 -> guard 會擋下來
    q.put(OrderPaid(amount=800))          # 補足 -> 成功
    q.put(StartShipping(carrier="SlowPost"))
    q.put(Delivered(signed_by="李小華"))
    q.put(None)                           # sentinel：告訴 loop 可以收工了


def scenario_b():
    title("場景 B：同一台 State Machine，外面包一層 while True 的 event loop")

    machine = build_order_machine("O-2002", amount_due=800,
                                  shipping_address="台北市信義路 5 段 7 號")
    event_queue: "queue.Queue" = queue.Queue()

    print("Event Source 先把 4 個 Event + 1 個 sentinel 放進 queue")
    fake_event_source(event_queue)

    print("\n>>> 進入 event loop（真正『常駐』的是這個 while，不是 State Machine）")
    processed = 0
    while True:
        event = event_queue.get()      # 這裡負責「等待 / 取得」Event
        if event is None:              # 收工訊號
            print(">>> 收到 sentinel，離開 event loop")
            break
        print(f"\n[loop] 取出第 {processed + 1} 個 Event，交給 machine.handle_event()")
        result = machine.handle_event(event)   # State Machine 依然只有這一個入口
        processed += 1
        print(f"  => outcome={result.outcome}, 目前 State = {machine.state.name}")

    show_context(machine)
    assert processed == 4
    assert machine.state is OrderState.COMPLETED
    print("\nloop 結束後 State Machine 還在，state 停在 COMPLETED ✅")
    return machine


def main():
    machine_a = scenario_a()
    machine_b = scenario_b()

    title("驗收")
    print(f"場景 A 最終 State = {machine_a.state.name}（預期 COMPLETED）")
    print(f"場景 B 最終 State = {machine_b.state.name}（預期 COMPLETED）")
    print(f"場景 A history = {machine_a.context.history}")
    assert machine_a.state is OrderState.COMPLETED
    assert machine_b.state is OrderState.COMPLETED
    assert machine_a.context.amount_paid == 1200
    assert machine_b.context.tracking_number == "SL-O-2002-001"
    print("\n所有 assert 通過 ✅")


if __name__ == "__main__":
    main()
