"""py_trees glue for async leaves (review finding 12).

- An `AsyncAction` starts its coroutine as a task on its first tick and returns RUNNING
  until the task ends. `terminate` (preempted, or the tree is stopped) cancels the task and
  stops the arm.
- Composites holding actions use memory=True, so a running action isn't re-initialised by
  a re-tick from the top.
- `Cursor` is the loop py_trees lacks: it runs its child once per item, taking the next
  item from a function each time, so the list can change while it runs (review finding 4).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Optional

import py_trees
from py_trees.common import Status

from .model import ERROR, Outcome


class AsyncAction(py_trees.behaviour.Behaviour):
    timeout_s = 60.0

    def __init__(self, ctx, name: str = ""):
        super().__init__(name or type(self).__name__)
        self.ctx = ctx
        self.task: Optional[asyncio.Task] = None
        self.t0 = 0.0

    async def run(self) -> Outcome:
        raise NotImplementedError

    def initialise(self) -> None:
        self.t0 = time.monotonic()
        self.task = asyncio.get_running_loop().create_task(
            asyncio.wait_for(self.run(), self.timeout_s))

    def update(self) -> Status:
        if not self.task.done():
            return Status.RUNNING
        try:
            out = self.task.result()
        except asyncio.TimeoutError:
            out = Outcome(False, ERROR, {"error": f"timeout {self.timeout_s}s"})
        except Exception as e:  # noqa: BLE001 - becomes a reason code, the tree routes it
            out = Outcome(False, ERROR, {"error": f"{type(e).__name__}: {e}"[:300]})
        self.ctx.event(self.name, out, time.monotonic() - self.t0)
        if not out.ok and self.ctx.current is not None and out.reason:
            self.ctx.current.reason = out.reason
        return Status.SUCCESS if out.ok else Status.FAILURE

    def terminate(self, new_status: Status) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            asyncio.get_running_loop().create_task(self.ctx.mover.stop())
        self.task = None


class Check(py_trees.behaviour.Behaviour):
    """An instantaneous condition on the context."""

    def __init__(self, ctx, name: str, pred: Callable[[Any], bool], reason: str = ""):
        super().__init__(name)
        self.ctx, self.pred, self.reason = ctx, pred, reason

    def update(self) -> Status:
        ok = bool(self.pred(self.ctx))
        if not ok and self.reason and self.ctx.current is not None:
            self.ctx.current.reason = self.reason
        return Status.SUCCESS if ok else Status.FAILURE


class Do(py_trees.behaviour.Behaviour):
    """An instantaneous side effect on the context; always succeeds."""

    def __init__(self, ctx, name: str, fn: Callable[[Any], None]):
        super().__init__(name)
        self.ctx, self.fn = ctx, fn

    def update(self) -> Status:
        self.fn(self.ctx)
        return Status.SUCCESS


class Cursor(py_trees.decorators.Decorator):
    """Run `child` once per item. `next_item(ctx)` returns the next item or None; `bind`
    puts it where the child reads it. Child failures are recorded by the child and don't
    stop the loop: one unreadable package must not end the sweep."""

    def __init__(self, ctx, name: str, child, next_item: Callable, bind: Callable):
        super().__init__(name=name, child=child)
        self.ctx, self.next_item, self.bind = ctx, next_item, bind
        self.item = None

    def initialise(self) -> None:
        self._advance()

    def _advance(self) -> None:
        self.item = self.next_item(self.ctx)
        self.bind(self.ctx, self.item)

    def update(self) -> Status:
        if self.item is None:
            return Status.SUCCESS
        if self.decorated.status in (Status.SUCCESS, Status.FAILURE):
            self.decorated.stop(Status.INVALID)
            self._advance()
            return Status.SUCCESS if self.item is None else Status.RUNNING
        return Status.RUNNING

    def tick(self):
        # As Decorator.tick, except the child is only ticked while there is an item.
        if self.status != Status.RUNNING:
            self.initialise()
        if self.item is not None:
            yield from self.decorated.tick()
        new_status = self.update()
        if new_status != Status.RUNNING:
            self.stop(new_status)
        self.status = new_status
        yield self
