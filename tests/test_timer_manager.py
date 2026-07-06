from __future__ import annotations

# Python imports
from datetime import datetime, timedelta

# Internal imports
import petrus.timers as timers_module
from petrus.dsl import Net
from petrus.engine import PetriNetRuntime
from petrus.timers import TimerManager


class _FakeTask:
    def __init__(self):
        self.cancel_called = False

    def cancel(self):
        self.cancel_called = True


class TestTimerManager:
    @staticmethod
    def _build_runtime_for_disable_reenable() -> tuple[PetriNetRuntime, Net]:
        net = Net("timer_manager")
        p, t = net.p, net.t
        p.start(initial=1) > t.wait > p.done
        p.start > t.fast > p.fast_done

        rt = PetriNetRuntime.from_schema(net.build())
        rt.flat.transitions[abs(net.t.wait)].delay = timedelta(seconds=30)
        return rt, net

    def test_sync_cancels_timer_when_transition_becomes_disabled(self, monkeypatch) -> None:
        rt, net = self._build_runtime_for_disable_reenable()
        tm = TimerManager(now=lambda: datetime(2026, 1, 1, 12, 0, 0))

        created_tasks: list[_FakeTask] = []

        def fake_create_task(coro):
            task = _FakeTask()
            created_tasks.append(task)
            coro.close()
            return task

        monkeypatch.setattr(timers_module.asyncio, "create_task", fake_create_task)

        tm.sync(rt)
        wait = abs(net.t.wait)
        fast = abs(net.t.fast)

        assert wait in tm.tasks
        assert len(created_tasks) == 1

        rt.fire(fast)
        tm.sync(rt)

        assert wait not in tm.tasks
        assert created_tasks[0].cancel_called is True

    def test_static_delay_restarts_from_full_duration_after_reenable(self, monkeypatch) -> None:
        rt, net = self._build_runtime_for_disable_reenable()
        tm = TimerManager(now=lambda: datetime(2026, 1, 1, 12, 0, 0))

        observed_delays: list[timedelta] = []

        def fake_create_task(coro):
            observed_delays.append(coro.cr_frame.f_locals["delay"])
            coro.close()
            return _FakeTask()

        monkeypatch.setattr(timers_module.asyncio, "create_task", fake_create_task)

        wait = abs(net.t.wait)
        fast = abs(net.t.fast)

        tm.sync(rt)
        rt.fire(fast)
        tm.sync(rt)

        rt.seed(abs(net.p.start))
        tm.sync(rt)

        assert wait in tm.tasks
        assert observed_delays == [timedelta(seconds=30), timedelta(seconds=30)]

    def test_deadline_reenable_uses_remaining_time_and_then_zero_after_deadline(self, monkeypatch) -> None:
        net = Net("deadline_timer")
        p, t = net.p, net.t
        p.start(initial=1) > t.step > p.done
        p.start > t.fast > p.fast_done

        rt = PetriNetRuntime.from_schema(net.build())

        now = {"value": datetime(2026, 1, 1, 12, 0, 0)}
        tm = TimerManager(now=lambda: now["value"])
        deadline = now["value"] + timedelta(seconds=120)
        rt.set_deadline(abs(net.t.step), deadline)

        observed_delays: list[timedelta] = []

        def fake_create_task(coro):
            observed_delays.append(coro.cr_frame.f_locals["delay"])
            coro.close()
            return _FakeTask()

        monkeypatch.setattr(timers_module.asyncio, "create_task", fake_create_task)

        step = abs(net.t.step)
        fast = abs(net.t.fast)

        tm.sync(rt)
        rt.fire(fast)
        tm.sync(rt)

        rt.seed(abs(net.p.start))
        now["value"] = datetime(2026, 1, 1, 12, 1, 0)
        tm.sync(rt)

        rt.fire(fast)
        tm.sync(rt)

        rt.seed(abs(net.p.start))
        now["value"] = datetime(2026, 1, 1, 12, 3, 0)
        tm.sync(rt)

        assert step in tm.tasks
        assert observed_delays == [timedelta(seconds=120), timedelta(seconds=60), timedelta(0)]

    def test_pop_one_matured_discards_transition_if_no_longer_enabled(self) -> None:
        rt, net = self._build_runtime_for_disable_reenable()
        tm = TimerManager()

        wait = abs(net.t.wait)
        fast = abs(net.t.fast)

        tm.matured.add(wait)
        tm.tasks[wait] = _FakeTask()

        rt.fire(fast)
        matured = tm.pop_one_matured(rt)

        assert matured is None
        assert wait not in tm.matured
        assert wait not in tm.tasks

    def test_sync_keeps_single_timer_per_transition_path(self, monkeypatch) -> None:
        rt, net = self._build_runtime_for_disable_reenable()
        tm = TimerManager(now=lambda: datetime(2026, 1, 1, 12, 0, 0))

        create_calls = 0

        def fake_create_task(coro):
            nonlocal create_calls
            create_calls += 1
            coro.close()
            return _FakeTask()

        monkeypatch.setattr(timers_module.asyncio, "create_task", fake_create_task)

        wait = abs(net.t.wait)

        tm.sync(rt)
        tm.sync(rt)

        assert create_calls == 1
        assert list(tm.tasks) == [wait]

    def test_sync_reschedules_when_runtime_delay_changes_while_enabled(self, monkeypatch) -> None:
        rt, net = self._build_runtime_for_disable_reenable()
        tm = TimerManager(now=lambda: datetime(2026, 1, 1, 12, 0, 0))

        created_tasks: list[_FakeTask] = []
        observed_delays: list[timedelta] = []

        def fake_create_task(coro):
            observed_delays.append(coro.cr_frame.f_locals["delay"])
            task = _FakeTask()
            created_tasks.append(task)
            coro.close()
            return task

        monkeypatch.setattr(timers_module.asyncio, "create_task", fake_create_task)

        wait = abs(net.t.wait)

        tm.sync(rt)
        rt.set_delay(wait, timedelta(seconds=10))
        tm.sync(rt)

        assert observed_delays == [timedelta(seconds=30), timedelta(seconds=10)]
        assert created_tasks[0].cancel_called is True
        assert tm.scheduled[wait] == timedelta(seconds=10)
