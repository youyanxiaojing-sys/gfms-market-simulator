"""内核错误类型。

不变量违反必须大声失败：抛出带上下文的异常并停止推进，不允许悄悄修正。
"""


class GFMSError(Exception):
    """GFMS 所有自定义异常的基类。"""


class InvariantViolation(GFMSError):
    """不变量被违反（I1–I12 与数值卫生）。"""

    def __init__(self, invariant: str, message: str, **context: object) -> None:
        self.invariant = invariant
        self.context = dict(context)
        detail = ", ".join(f"{k}={v!r}" for k, v in sorted(context.items()))
        super().__init__(f"[{invariant}] {message}" + (f" ({detail})" if detail else ""))


class RejectedCommand(GFMSError):
    """命令在业务层面被拒绝，不构成不变量违反。"""
