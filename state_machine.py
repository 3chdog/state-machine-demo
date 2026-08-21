"""
state_machine.py — 一個「看得見」的最小 State Machine 實作。

檔案分成兩半：

    [Part A] 通用引擎 (generic engine)
        Event / Transition / TransitionResult / StateMachine
        這一半不知道任何「訂單」的事，只知道 δ(state, event) -> next_state。

    [Part B] 訂單範例的設定 (domain configuration)
        OrderState / OrderContext / guards / actions / ORDER_TRANSITIONS
        這一半才是「訂單流程」，它只是餵給引擎的資料。

提醒：這裡的寫法是「其中一種實作方式」，不是 State Machine 的標準定義。
哪些是核心概念、哪些只是本專案的實作選擇，見 docs/01-concepts.md。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple, Type


# =====================================================================
# Part A — 通用引擎
# =====================================================================


@dataclass(frozen=True)
class Event:
    """所有 Event 的基底類別。

    Event 的本質只是「一筆描述『發生了什麼事』的資料」。
    這裡用 dataclass，是因為它同時能表達：
        - 事件的種類 (class 名稱, 例如 OrderPaid)
        - 事件攜帶的資料 (欄位, 例如 amount=1200)

    用 str ("OrderPaid")、用 Enum、用 dict 也都可以，見 docs/01-concepts.md。
    """

    @property
    def name(self) -> str:
        return type(self).__name__


# Guard  : (context, event) -> bool     只做判斷，不該改東西
# Action : (context, event) -> None     只做副作用，不決定要不要轉換
Guard = Callable[[object, Event], bool]
Action = Callable[[object, Event], None]


@dataclass(frozen=True)
class Transition:
    """一條轉換規則 = 轉移表 (transition table) 裡的一列。

        (source, event_type) --[guard]--> target, 並在轉換時執行 action
    """

    source: Enum
    event_type: Type[Event]
    target: Enum
    guard: Optional[Guard] = None
    action: Optional[Action] = None

    @property
    def guard_name(self) -> str:
        return self.guard.__name__ if self.guard else "-"

    @property
    def action_name(self) -> str:
        return self.action.__name__ if self.action else "-"


# handle_event() 的四種結果
TRANSITIONED = "TRANSITIONED"      # 成功轉換
GUARD_REJECTED = "GUARD_REJECTED"  # 有規則，但 guard 不成立
NO_TRANSITION = "NO_TRANSITION"    # 目前 state 根本沒有處理這個 event 的規則
TERMINAL = "TERMINAL"              # 已在終止狀態，不再接受任何 event


@dataclass(frozen=True)
class TransitionResult:
    """handle_event() 的回傳值：讓「失敗」也是可觀察、可測試的資料。"""

    outcome: str
    event_name: str
    from_state: Enum
    to_state: Enum
    detail: str = ""

    @property
    def accepted(self) -> bool:
        return self.outcome == TRANSITIONED


class StateMachine:
    """State Machine 本體。

    它只有三件事：
        1. 記住「目前的 state」            -> self.state
        2. 記住「跨 transition 的資料」    -> self.context
        3. 提供一個入口，把 event 換成下一個 state -> handle_event()

    注意它沒有 while 迴圈、沒有 thread、沒有 queue。
    它不會自己執行，一定要有人來呼叫 handle_event()。
    """

    def __init__(
        self,
        initial_state: Enum,
        transitions: List[Transition],
        context: object,
        terminal_states: Tuple[Enum, ...] = (),
        logger: Callable[[str], None] = print,
    ) -> None:
        self.state = initial_state
        self.context = context
        self.terminal_states = set(terminal_states)
        self._log = logger

        # 把 list 形式的轉移表，索引成 dict 以便 O(1) 查找。
        # key = (目前 state, event 的型別)
        self._table: Dict[Tuple[Enum, Type[Event]], Transition] = {}
        for t in transitions:
            key = (t.source, t.event_type)
            if key in self._table:
                raise ValueError(f"重複的轉移規則: {t.source.name} + {t.event_type.__name__}")
            self._table[key] = t

    # -- 查詢用的小工具 ------------------------------------------------

    def is_terminal(self) -> bool:
        return self.state in self.terminal_states

    def allowed_events(self) -> List[str]:
        """目前 state 底下，『有規則可以處理』的 event 名稱。"""
        return sorted(
            event_type.__name__
            for (source, event_type) in self._table
            if source == self.state
        )

    # -- 核心：Event 進入 State Machine 的唯一入口 ----------------------

    def handle_event(self, event: Event) -> TransitionResult:
        """δ(current_state, event) -> next_state

        整個 State Machine 的「執行」就只有這一個函式。
        每一步都印出來，方便對照 docs/03-event-trace.md。
        """
        current = self.state
        self._log(f"  [1] 收到 Event {event}｜目前 State = {current.name}")

        # 步驟 0：終止狀態不再接受任何 event
        if self.is_terminal():
            self._log(f"  [x] {current.name} 是終止狀態，忽略此 Event")
            return TransitionResult(TERMINAL, event.name, current, current,
                                    f"{current.name} 是終止狀態")

        # 步驟 1：用 (目前 state, event 型別) 查轉移表
        transition = self._table.get((current, type(event)))
        if transition is None:
            self._log(
                f"  [2] 查表 ({current.name}, {event.name}) -> 查無規則"
                f"｜此 State 可接受: {self.allowed_events()}"
            )
            self._log(f"  [x] 沒有對應的 Transition，State 保持 {current.name}")
            return TransitionResult(NO_TRANSITION, event.name, current, current,
                                    f"{current.name} 沒有處理 {event.name} 的規則")

        self._log(
            f"  [2] 查表 ({current.name}, {event.name}) -> 找到規則 "
            f"-> {transition.target.name}"
            f"｜guard={transition.guard_name}, action={transition.action_name}"
        )

        # 步驟 2：執行 guard（沒有 guard 就視為通過）
        if transition.guard is not None:
            passed = transition.guard(self.context, event)
            self._log(f"  [3] 執行 Guard {transition.guard_name}() -> {passed}")
            if not passed:
                self._log(f"  [x] Guard 不成立，State 保持 {current.name}（Action 不會執行）")
                return TransitionResult(GUARD_REJECTED, event.name, current, current,
                                        f"guard {transition.guard_name} 不成立")
        else:
            self._log("  [3] 沒有 Guard，直接通過")

        # 步驟 3：執行 action（副作用：改 context、印 log、送通知……）
        if transition.action is not None:
            self._log(f"  [4] 執行 Action {transition.action_name}()")
            transition.action(self.context, event)
        else:
            self._log("  [4] 沒有 Action")

        # 步驟 4：真正的 state transition —— 就是這一行指派
        self.state = transition.target
        self._log(f"  [5] State 轉換: {current.name} -> {self.state.name}")

        return TransitionResult(TRANSITIONED, event.name, current, self.state)


# =====================================================================
# Part B — 訂單範例（餵給引擎的「資料」）
# =====================================================================


class OrderState(Enum):
    """State：用 Enum 是為了「有限、可窮舉、打錯字會當場爆炸」。"""

    PENDING = "pending"
    PAID = "paid"
    SHIPPING = "shipping"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# ---- Event：每一種事件一個 dataclass，欄位就是它攜帶的資料 ----------


@dataclass(frozen=True)
class OrderPaid(Event):
    amount: int


@dataclass(frozen=True)
class StartShipping(Event):
    carrier: str


@dataclass(frozen=True)
class Delivered(Event):
    signed_by: str


@dataclass(frozen=True)
class CancelOrder(Event):
    reason: str


# ---- Context：跨 transition 存活的資料 -----------------------------


@dataclass
class OrderContext:
    """Context = State 以外、需要被記住的所有東西。

    為什麼需要它？因為 State 只有 5 個值，塞不下「付了多少錢」。
    如果把金額也編進 state，就會出現 PAID_1200 / PAID_500 ... 狀態爆炸。
    """

    order_id: str
    amount_due: int
    amount_paid: int = 0
    payment_confirmed: bool = False
    shipping_address: Optional[str] = None
    tracking_number: Optional[str] = None
    signed_by: Optional[str] = None
    cancel_reason: Optional[str] = None
    history: List[str] = field(default_factory=list)


# ---- Guard：只回答 True / False，不改任何東西 -----------------------


def payment_covers_total(ctx: OrderContext, event: OrderPaid) -> bool:
    """付款金額必須 >= 應付金額。"""
    return event.amount >= ctx.amount_due


def has_shipping_address(ctx: OrderContext, event: StartShipping) -> bool:
    """一定要先有收件地址才能出貨（資料放在 Context，不在 State 裡）。"""
    return bool(ctx.shipping_address)


# ---- Action：只做副作用，不決定能不能轉換 ---------------------------


def record_payment(ctx: OrderContext, event: OrderPaid) -> None:
    ctx.amount_paid = event.amount
    ctx.payment_confirmed = True
    ctx.history.append(f"收款 {event.amount} 元")


def assign_tracking_number(ctx: OrderContext, event: StartShipping) -> None:
    ctx.tracking_number = f"{event.carrier[:2].upper()}-{ctx.order_id}-001"
    ctx.history.append(f"由 {event.carrier} 出貨，追蹤碼 {ctx.tracking_number}")


def mark_delivered(ctx: OrderContext, event: Delivered) -> None:
    ctx.signed_by = event.signed_by
    ctx.history.append(f"已送達，簽收人 {event.signed_by}")


def record_cancellation(ctx: OrderContext, event: CancelOrder) -> None:
    ctx.cancel_reason = event.reason
    ctx.history.append(f"訂單取消，原因：{event.reason}")


# ---- 轉移表：整台 State Machine 的規則，全部在這裡 ------------------
#
#   source      + event         --[guard]-->            target
#   ------------------------------------------------------------------
#   PENDING     + OrderPaid     --[金額足夠]-->          PAID
#   PENDING     + CancelOrder   -->                     CANCELLED
#   PAID        + StartShipping --[有收件地址]-->        SHIPPING
#   PAID        + CancelOrder   -->                     CANCELLED
#   SHIPPING    + Delivered     -->                     COMPLETED

ORDER_TRANSITIONS: List[Transition] = [
    Transition(OrderState.PENDING, OrderPaid, OrderState.PAID,
               guard=payment_covers_total, action=record_payment),
    Transition(OrderState.PENDING, CancelOrder, OrderState.CANCELLED,
               action=record_cancellation),
    Transition(OrderState.PAID, StartShipping, OrderState.SHIPPING,
               guard=has_shipping_address, action=assign_tracking_number),
    Transition(OrderState.PAID, CancelOrder, OrderState.CANCELLED,
               action=record_cancellation),
    Transition(OrderState.SHIPPING, Delivered, OrderState.COMPLETED,
               action=mark_delivered),
]

ORDER_TERMINAL_STATES = (OrderState.COMPLETED, OrderState.CANCELLED)


def build_order_machine(
    order_id: str,
    amount_due: int,
    shipping_address: Optional[str] = None,
    logger: Callable[[str], None] = print,
) -> StateMachine:
    """組裝一台訂單 State Machine：初始 state + 轉移表 + context。"""
    context = OrderContext(
        order_id=order_id,
        amount_due=amount_due,
        shipping_address=shipping_address,
    )
    return StateMachine(
        initial_state=OrderState.PENDING,
        transitions=ORDER_TRANSITIONS,
        context=context,
        terminal_states=ORDER_TERMINAL_STATES,
        logger=logger,
    )
