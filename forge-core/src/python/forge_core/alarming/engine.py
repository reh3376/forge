"""AlarmEngine — runtime alarm management coordinator.

Provides the async API contract that ``AlarmModule`` (forge.alarm SDK) binds to.
Manages alarm configurations, live alarm instances, the event journal, and
flood suppression.

Thread safety: all mutation is serialized through ``asyncio.Lock``. An operation that
changes an alarm takes its turn (``_turn``), which first ends every shelve whose time is up.
The engine is designed for single-process operation inside the Forge OT Module.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from forge_core.alarming.models import (
    AlarmAction,
    AlarmConfig,
    AlarmEvent,
    AlarmInstance,
    AlarmPriority,
    AlarmState,
    AlarmType,
    Shelve,
    ThresholdConfig,
)
from forge_core.alarming.state_machine import (
    AlarmStateMachine,
    InvalidTransitionError,
    TransitionResult,
)

logger = logging.getLogger("forge.alarm.engine")


# ---------------------------------------------------------------------------
# Callback type for alarm state change notifications
# ---------------------------------------------------------------------------

AlarmCallback = Callable[[AlarmEvent], Awaitable[None]]


# ---------------------------------------------------------------------------
# Engine configuration
# ---------------------------------------------------------------------------

DEFAULT_MAX_ACTIVE_PER_AREA = 200
DEFAULT_JOURNAL_MAX = 100_000
#: The longest a shelve may last unless the site says otherwise: one shift of eight hours.
DEFAULT_MAX_SHELVE_MINUTES = 480
#: While an alarm is shelved the engine looks at its clocks at least this often, so that a
#: correction of the wall clock is seen without waiting for another operation.
SHELVE_RECHECK_SECONDS = 30.0
#: Who acted when the engine ended a shelve by itself: the module's service identity.
SERVICE = "forge-ot"
#: The cause the engine records when it ends a shelve.
SHELVE_ENDED = "the shelve's time ended"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ShelveRefusedError(ValueError):
    """A shelve was asked for with a duration the engine does not take. The message is the cause."""


# ---------------------------------------------------------------------------
# AlarmEngine
# ---------------------------------------------------------------------------


#: Suppressed, shelved or out of service: the alarm is put away and keeps the state it returns to.
_PUT_AWAY = (AlarmState.SUPPRESSED, AlarmState.SHELVED, AlarmState.OUT_OF_SERVICE)


class AlarmEngine:
    """Runtime alarm engine with ISA-18.2 state machine.

    This is the object that ``AlarmModule.bind(engine)`` receives.
    All public methods are ``async`` so they can be called from
    scripting handlers and the REST API.

    Args:
        max_active_per_area: Flood suppression threshold per area.
        journal_max: Maximum journal entries before oldest are evicted.
        max_shelve_minutes: The longest a shelve may last. Site data.
        clock: The steady clock a shelve's duration is measured on, in seconds.
        wall_clock: The clock a shelve's end is shown on, in UTC.
    """

    def __init__(
        self,
        *,
        max_active_per_area: int = DEFAULT_MAX_ACTIVE_PER_AREA,
        journal_max: int = DEFAULT_JOURNAL_MAX,
        max_shelve_minutes: int = DEFAULT_MAX_SHELVE_MINUTES,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if type(max_shelve_minutes) is not int or max_shelve_minutes < 1:
            raise ValueError(
                "max_shelve_minutes is a whole number of minutes, 1 or more; "
                f"got {max_shelve_minutes!r}"
            )
        self._sm = AlarmStateMachine()
        self._lock = asyncio.Lock()

        # Shelves (FB-330). The engine's record of every shelve, by alarm_id: an alarm is in
        # it exactly while it is SHELVED. ``_next_end`` is the earliest end on each clock,
        # None when nothing is shelved, so that the check costs nothing when nothing is due.
        self._max_shelve_minutes = max_shelve_minutes
        self._clock = clock
        self._wall_clock = wall_clock
        self._shelves: dict[str, Shelve] = {}
        self._next_end: tuple[float, datetime] | None = None
        self._wakeup: asyncio.TimerHandle | None = None
        self._wakeup_due = 0.0
        self._wakeup_tasks: set[asyncio.Task[None]] = set()
        self._wakeup_failures = 0
        self._last_wakeup_failure: str | None = None

        # Alarm configurations by tag_path
        self._configs: dict[str, AlarmConfig] = {}

        # Live alarm instances by alarm_id
        self._instances: dict[str, AlarmInstance] = {}

        # Index: tag_path+alarm_type → alarm_id (for dedup on threshold alarms)
        self._tag_alarm_index: dict[str, str] = {}

        # Event journal (bounded deque)
        self._journal: deque[AlarmEvent] = deque(maxlen=journal_max)

        # Flood suppression
        self._max_active_per_area = max_active_per_area

        # Listeners for state change events
        self._listeners: list[AlarmCallback] = []

        # Stats
        self._total_triggered = 0
        self._total_acknowledged = 0
        self._total_cleared = 0

    # ------------------------------------------------------------------
    # Configuration management
    # ------------------------------------------------------------------

    async def register_config(self, config: AlarmConfig) -> None:
        """Register or update alarm configuration for a tag."""
        async with self._lock:
            self._configs[config.tag_path] = config
            logger.debug(
                "Registered alarm config for %s (%d thresholds)",
                config.tag_path,
                len(config.thresholds),
            )

    async def unregister_config(self, tag_path: str) -> bool:
        """Remove alarm configuration for a tag. Returns True if found."""
        async with self._lock:
            return self._configs.pop(tag_path, None) is not None

    async def get_config(self, tag_path: str) -> AlarmConfig | None:
        """Get alarm configuration for a tag."""
        return self._configs.get(tag_path)

    async def get_all_configs(self) -> list[AlarmConfig]:
        """Get all registered alarm configurations."""
        return list(self._configs.values())

    # ------------------------------------------------------------------
    # Listener management
    # ------------------------------------------------------------------

    def add_listener(self, callback: AlarmCallback) -> None:
        """Register a callback for alarm state changes."""
        self._listeners.append(callback)

    def remove_listener(self, callback: AlarmCallback) -> None:
        """Remove a previously registered callback."""
        with contextlib.suppress(ValueError):
            self._listeners.remove(callback)

    # ------------------------------------------------------------------
    # SDK API (called by AlarmModule)
    # ------------------------------------------------------------------

    async def get_active_alarms(
        self,
        *,
        area: str | None = None,
        priority: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Get active alarm instances as dicts (for SDK consumption)."""
        active_states = {
            AlarmState.ACTIVE_UNACK,
            AlarmState.ACTIVE_ACK,
            AlarmState.CLEAR_UNACK,
            AlarmState.SUPPRESSED,
            AlarmState.SHELVED,
        }
        results = []
        for inst in self._instances.values():
            if inst.state not in active_states:
                continue
            if area and inst.area != area:
                continue
            if priority and inst.priority.value != priority:
                continue
            entry = inst.to_dict()
            shelve = self._shelves.get(inst.alarm_id)
            entry["shelved_until"] = shelve.until.isoformat() if shelve else None
            entry["shelve_reason"] = shelve.reason if shelve else ""
            results.append(entry)

        # Sort by priority rank (most severe first), then by timestamp
        results.sort(
            key=lambda d: (
                AlarmPriority(d["priority"]).rank,
                d["timestamp"],
            )
        )
        return results[:limit]

    async def get_alarm(self, alarm_id: str) -> dict[str, Any] | None:
        """One alarm the engine holds, as a dict, or None when it holds none by that id (it
        never existed, or it returned to NORMAL and was removed). A read: it changes nothing."""
        inst = self._instances.get(alarm_id)
        if inst is None:
            return None
        entry = inst.to_dict()
        shelve = self._shelves.get(inst.alarm_id)
        entry["shelved_until"] = shelve.until.isoformat() if shelve else None
        entry["shelve_reason"] = shelve.reason if shelve else ""
        return entry

    async def acknowledge_alarm(self, alarm_id: str, *, operator: str = "") -> bool:
        """Acknowledge an alarm. Returns True on success."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.ACKNOWLEDGE)
            except InvalidTransitionError:
                logger.warning(
                    "Cannot acknowledge alarm %s in state %s", alarm_id, inst.state.value
                )
                return False

            inst.ack_operator = operator
            inst.ack_time = datetime.now(UTC)
            self._total_acknowledged += 1

            event = self._make_event(inst, result, operator=operator)
            self._record_event(event)

            # If transition leads to NORMAL, clean up
            if inst.state == AlarmState.NORMAL:
                self._remove_instance(inst)

            await self._notify(event)
            return True

    async def trigger_alarm(
        self,
        *,
        name: str,
        tag_path: str = "",
        priority: str = "MEDIUM",
        value: Any = None,
        setpoint: Any = None,
        description: str = "",
        area: str = "",
        equipment_id: str = "",
        alarm_type: AlarmType = AlarmType.CUSTOM,
    ) -> str:
        """Trigger a custom alarm. Returns the alarm_id."""
        async with self._turn():
            alarm_id, _ = await self._trigger_internal(
                name=name,
                tag_path=tag_path,
                priority=AlarmPriority(priority),
                value=value,
                setpoint=setpoint,
                description=description,
                area=area,
                equipment_id=equipment_id,
                alarm_type=alarm_type,
            )
            return alarm_id

    async def clear_alarm(self, alarm_id: str) -> bool:
        """Clear an alarm (process condition returned to normal)."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.CLEAR)
            except InvalidTransitionError:
                return False

            self._total_cleared += 1
            event = self._make_event(inst, result)
            self._record_event(event)

            if inst.state == AlarmState.NORMAL:
                self._remove_instance(inst)

            await self._notify(event)
            return True

    async def shelve_alarm(
        self,
        alarm_id: str,
        *,
        duration_minutes: int = 60,
        reason: str = "",
    ) -> bool:
        """Shelve an alarm for a limited time. The engine ends the shelve itself.

        Returns False when there is no such alarm or it cannot be shelved in its state.
        Raises ``ShelveRefusedError``, with the cause, for a duration that is not a whole number
        of minutes from 1 to the site's limit: a shelve always has an end (FB-330).
        """
        return await self._shelve(alarm_id, self._shelve_seconds(duration_minutes), reason)

    def _shelve_seconds(self, duration_minutes: object) -> float:
        """The duration asked, checked once; what is checked here is what is acted on."""
        if type(duration_minutes) is not int:  # a bool is not a number of minutes
            raise ShelveRefusedError(
                f"a shelve lasts a whole number of minutes; got {duration_minutes!r}"
            )
        if not 1 <= duration_minutes <= self._max_shelve_minutes:
            raise ShelveRefusedError(
                f"a shelve lasts from 1 to {self._max_shelve_minutes} minutes here; "
                f"{duration_minutes} was asked"
            )
        return duration_minutes * 60.0

    async def _shelve(self, alarm_id: str, seconds: float, reason: str) -> bool:
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.SHELVE)
            except InvalidTransitionError:
                return False

            shelve = Shelve(
                reason=reason,
                until=self._wall_clock() + timedelta(seconds=seconds),
                ends_at=self._clock() + seconds,
            )
            self._shelves[alarm_id] = shelve
            self._find_next_end()
            event = self._make_event(
                inst,
                result,
                detail=f"shelved for {seconds / 60:g}m, until {shelve.until.isoformat()}: {reason}",
            )
            self._record_event(event)
            await self._notify(event)
            return True

    async def unshelve_alarm(self, alarm_id: str) -> bool:
        """Unshelve a previously shelved alarm."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.UNSHELVE)
            except InvalidTransitionError:
                return False

            event = self._make_event(inst, result)
            self._record_event(event)

            if inst.state == AlarmState.NORMAL:
                self._remove_instance(inst)

            await self._notify(event)
            return True

    async def suppress_alarm(self, alarm_id: str, *, reason: str = "") -> bool:
        """Suppress an alarm (flood control or programmatic)."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.SUPPRESS)
            except InvalidTransitionError:
                return False

            inst.suppress_reason = reason
            event = self._make_event(inst, result, detail=f"suppressed: {reason}")
            self._record_event(event)
            await self._notify(event)
            return True

    async def disable_alarm(self, alarm_id: str) -> bool:
        """Take alarm out of service."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.DISABLE)
            except InvalidTransitionError:
                return False

            event = self._make_event(inst, result, detail="out of service")
            self._record_event(event)
            await self._notify(event)
            return True

    async def enable_alarm(self, alarm_id: str) -> bool:
        """Return alarm to service."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.ENABLE)
            except InvalidTransitionError:
                return False

            event = self._make_event(inst, result, detail="returned to service")
            self._record_event(event)

            if inst.state == AlarmState.NORMAL:
                self._remove_instance(inst)

            await self._notify(event)
            return True

    async def reset_alarm(self, alarm_id: str, *, operator: str = "") -> bool:
        """Force-reset an alarm to NORMAL (admin override)."""
        async with self._turn():
            inst = self._instances.get(alarm_id)
            if inst is None:
                return False

            try:
                result = self._move(inst, AlarmAction.RESET)
            except InvalidTransitionError:
                return False

            event = self._make_event(inst, result, operator=operator, detail="admin reset")
            self._record_event(event)
            self._remove_instance(inst)
            await self._notify(event)
            return True

    async def get_alarm_history(
        self,
        *,
        start: str | None = None,
        end: str | None = None,
        area: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Query the event journal."""
        results: list[dict[str, Any]] = []

        for ev in reversed(self._journal):
            if area and ev.area != area:
                continue
            if start and ev.timestamp.isoformat() < start:
                continue
            if end and ev.timestamp.isoformat() > end:
                continue
            results.append(ev.to_dict())
            if len(results) >= limit:
                break

        return results

    # ------------------------------------------------------------------
    # Tag value processing (called by alarm detector)
    # ------------------------------------------------------------------

    async def process_tag_value(
        self, tag_path: str, value: Any, quality: str = "GOOD"
    ) -> list[AlarmEvent]:
        """Evaluate a tag value against its alarm configuration.

        Called by the AlarmDetector when a new tag value arrives.
        Returns a list of alarm events generated.
        """
        config = self._configs.get(tag_path)
        if config is None or not config.enabled:
            return []

        events: list[AlarmEvent] = []

        async with self._turn():
            for threshold in config.thresholds:
                evt = await self._evaluate_threshold(config, threshold, value, quality)
                if evt is not None:
                    events.append(evt)

        return events

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def get_stats(self) -> dict[str, Any]:
        """Engine statistics."""
        area_counts: dict[str, int] = defaultdict(int)
        for inst in self._instances.values():
            if inst.state != AlarmState.NORMAL:
                area_counts[inst.area or "(none)"] += 1

        return {
            "active_alarms": len(self._instances),
            "total_triggered": self._total_triggered,
            "total_acknowledged": self._total_acknowledged,
            "total_cleared": self._total_cleared,
            "journal_size": len(self._journal),
            "configs_registered": len(self._configs),
            "active_per_area": dict(area_counts),
            "shelved_alarms": len(self._shelves),
            "next_shelve_end": self._next_end[1].isoformat() if self._next_end else None,
            "max_shelve_minutes": self._max_shelve_minutes,
            "shelve_wakeup_pending": self._wakeup is not None,
            "shelve_wakeup_failures": self._wakeup_failures,
            "last_shelve_wakeup_failure": self._last_wakeup_failure,
        }

    # ------------------------------------------------------------------
    # The end of a shelve (FB-330)
    # ------------------------------------------------------------------

    async def end_due_shelves(self) -> list[AlarmEvent]:
        """End every shelve whose time is up, and return the events that made.

        The engine's own wake-up calls this. Anyone may: it ends only what is due, and a
        second call changes nothing.
        """
        async with self._turn() as ended:
            return ended

    def close(self) -> None:
        """Drop the pending wake-up. For whoever made the engine, when it is done with it."""
        self._drop_wakeup()
        for task in self._wakeup_tasks:
            task.cancel()

    @contextlib.asynccontextmanager
    async def _turn(self) -> AsyncIterator[list[AlarmEvent]]:
        """One operation at a time, on the alarms as they stand now.

        Every operation that changes an alarm takes its turn here. Under the lock, every
        shelve whose time is up is ended before the operation looks at anything, so no
        operation acts on an alarm that is shelved past its end: a value that arrives just
        after the end meets an alarm in service. On the way out the wake-up is set for the
        next end. Yields the events the ended shelves made.
        """
        async with self._lock:
            try:
                yield await self._end_due_shelves()
            finally:
                self._set_wakeup()

    def _move(self, inst: AlarmInstance, action: AlarmAction) -> TransitionResult:
        """Ask the state machine, and keep the record of shelves in step with its answer.

        The one place the machine is asked. An alarm that is no longer SHELVED, however it
        left, has no shelve.
        """
        result = self._sm.transition(inst, action)
        if (
            inst.state is not AlarmState.SHELVED
            and self._shelves.pop(inst.alarm_id, None) is not None
        ):
            self._find_next_end()
        return result

    def _find_next_end(self) -> None:
        shelves = self._shelves.values()
        self._next_end = (
            (min(s.ends_at for s in shelves), min(s.until for s in shelves)) if shelves else None
        )

    @staticmethod
    def _time_is_up(ends_at: float, until: datetime, clock: float, wall: datetime) -> bool:
        """Whichever clock says so first: never past the time shown, never past the duration."""
        return clock >= ends_at or wall >= until

    async def _end_due_shelves(self) -> list[AlarmEvent]:
        """End each shelve whose time is up, through the state machine. Must hold self._lock.

        It reads what is shelved and compares it with the clocks, so it is safe to run at
        any time and any number of times: a wake-up names no alarm, and one that was set for
        an earlier shelve ends nothing that is not due.
        """
        if self._next_end is None:
            return []
        clock, wall = self._clock(), self._wall_clock()
        if not self._time_is_up(*self._next_end, clock, wall):
            return []
        ended: list[AlarmEvent] = []
        for alarm_id, shelve in list(self._shelves.items()):
            if not self._time_is_up(shelve.ends_at, shelve.until, clock, wall):
                continue
            inst = self._instances[alarm_id]
            result = self._move(inst, AlarmAction.UNSHELVE)
            event = self._make_event(inst, result, operator=SERVICE, detail=SHELVE_ENDED)
            self._record_event(event)
            if inst.state == AlarmState.NORMAL:
                self._remove_instance(inst)
            await self._notify(event)
            ended.append(event)
        return ended

    def _set_wakeup(self, *, not_before: float = 0.0) -> None:
        """Keep one wake-up set for the earliest end, and none when nothing is shelved.

        The engine sets it itself, on the loop the operation ran on, so nothing has to be
        started for a shelve to end. It is never further away than the recheck interval.
        """
        if self._next_end is None:
            self._drop_wakeup()
            return
        now = self._clock()
        due = max(min(self._next_end[0], now + SHELVE_RECHECK_SECONDS), now + not_before)
        if self._wakeup is not None:
            if not not_before and self._wakeup_due <= due:
                return
            self._wakeup.cancel()
        self._wakeup_due = due
        self._wakeup = asyncio.get_running_loop().call_later(max(due - now, 0.0), self._wake)

    def _drop_wakeup(self) -> None:
        if self._wakeup is not None:
            self._wakeup.cancel()
            self._wakeup = None

    def _wake(self) -> None:
        self._wakeup = None
        task = asyncio.get_running_loop().create_task(
            self._on_wakeup(), name="forge-ot-alarm-shelve-wakeup"
        )
        self._wakeup_tasks.add(task)
        task.add_done_callback(self._wakeup_tasks.discard)

    async def _on_wakeup(self) -> None:
        try:
            await self.end_due_shelves()
        except Exception as error:
            # Shown on the stats, and tried again: a wake-up that fails must not be the last.
            self._wakeup_failures += 1
            self._last_wakeup_failure = f"{type(error).__name__}: {error}"
            logger.exception("Ending the shelves that are due failed")
            self._set_wakeup(not_before=SHELVE_RECHECK_SECONDS)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    async def _trigger_internal(
        self,
        *,
        name: str,
        tag_path: str,
        priority: AlarmPriority,
        value: Any,
        setpoint: Any,
        description: str,
        area: str,
        equipment_id: str,
        alarm_type: AlarmType,
    ) -> tuple[str, AlarmEvent | None]:
        """The condition holds: for the alarm that exists, or for a new one.

        Returns the alarm's id and the event that was made, if one was. An alarm that
        exists for this tag and type is never given a second instance, whatever state it is
        in (FB-335). Must hold self._lock.
        """
        dedup_key = f"{tag_path}:{alarm_type.value}"
        inst = self._existing(dedup_key)
        if inst is not None:
            inst.value = value
            return inst.alarm_id, await self._sample(inst, holds=True)

        # Flood check
        if not self._flood_check(area):
            logger.warning("Alarm flood suppression: area=%s at max capacity", area)
            return "", None

        # New alarm instance
        inst = AlarmInstance(
            name=name,
            alarm_type=alarm_type,
            state=AlarmState.NORMAL,
            priority=priority,
            tag_path=tag_path,
            value=value,
            setpoint=setpoint,
            area=area,
            equipment_id=equipment_id,
            description=description,
        )

        result = self._move(inst, AlarmAction.TRIGGER)
        self._instances[inst.alarm_id] = inst
        self._tag_alarm_index[dedup_key] = inst.alarm_id
        self._total_triggered += 1

        event = self._make_event(inst, result)
        self._record_event(event)
        await self._notify(event)
        return inst.alarm_id, event

    def _existing(self, dedup_key: str) -> AlarmInstance | None:
        """The one alarm instance for a tag and type, when there is one."""
        alarm_id = self._tag_alarm_index.get(dedup_key)
        return self._instances.get(alarm_id) if alarm_id else None

    @staticmethod
    def _holds(inst: AlarmInstance) -> bool:
        """Whether the alarm already says its condition holds.

        For an alarm that is suppressed, shelved or out of service, that is the state it
        will return to: the state machine keeps the condition there while the alarm is put
        away.
        """
        said = inst._state_before_admin if inst.state in _PUT_AWAY else inst.state
        return said in (AlarmState.ACTIVE_UNACK, AlarmState.ACTIVE_ACK)

    async def _sample(self, inst: AlarmInstance, *, holds: bool) -> AlarmEvent | None:
        """One sample of the condition of an alarm that exists. Must hold self._lock.

        A sample is a level: the condition holds, or it does not. The state machine takes
        events: it began (TRIGGER), it ended (CLEAR). The engine's part is to turn one into
        the other, so the machine is asked only when the sample differs from what the alarm
        already says; a repeated sample changes nothing and makes no event. What the event
        means for the alarm, in every state, is the machine's decision and never made here
        (FB-335: a put-away alarm was given a second instance, and a repeated clear sample
        recorded an event each time).
        """
        if holds == self._holds(inst):
            return None
        action = AlarmAction.TRIGGER if holds else AlarmAction.CLEAR
        try:
            result = self._move(inst, action)
        except InvalidTransitionError:
            return None
        if holds:
            inst.timestamp = datetime.now(UTC)
            self._total_triggered += 1
        else:
            self._total_cleared += 1
        event = self._make_event(inst, result)
        self._record_event(event)
        if inst.state == AlarmState.NORMAL:
            self._remove_instance(inst)
        await self._notify(event)
        return event

    async def _evaluate_threshold(
        self,
        config: AlarmConfig,
        threshold: ThresholdConfig,
        value: Any,
        quality: str,
    ) -> AlarmEvent | None:
        """Evaluate a single threshold. Must hold self._lock.

        Returns the generated event if a state change occurred, else None.
        """
        # Quality alarms
        if threshold.alarm_type == AlarmType.QUALITY:
            if quality != "GOOD":
                _, event = await self._trigger_internal(
                    name=f"{config.tag_path}:QUALITY",
                    tag_path=config.tag_path,
                    priority=threshold.priority,
                    value=quality,
                    setpoint="GOOD",
                    description=threshold.description or f"Quality degraded to {quality}",
                    area=config.area,
                    equipment_id=config.equipment_id,
                    alarm_type=AlarmType.QUALITY,
                )
                return event
            else:
                # Quality restored — try to clear
                return await self._try_clear_by_type(config.tag_path, AlarmType.QUALITY)
            return None

        # Numeric thresholds require float-convertible value
        try:
            fval = float(value)
        except (TypeError, ValueError):
            return None

        sp = threshold.setpoint
        db = threshold.deadband
        triggered = False

        if threshold.alarm_type in (AlarmType.HI, AlarmType.HIHI):
            triggered = fval >= sp
            # Check deadband for clear
            clear_val = sp - db
            clear_condition = fval < clear_val
        elif threshold.alarm_type in (AlarmType.LO, AlarmType.LOLO):
            triggered = fval <= sp
            clear_val = sp + db
            clear_condition = fval > clear_val
        elif threshold.alarm_type == AlarmType.DIGITAL:
            triggered = bool(value)
            clear_condition = not bool(value)
        else:
            return None

        if triggered:
            _, event = await self._trigger_internal(
                name=f"{config.tag_path}:{threshold.alarm_type.value}",
                tag_path=config.tag_path,
                priority=threshold.priority,
                value=value,
                setpoint=sp,
                description=threshold.description or f"{threshold.alarm_type.value} alarm",
                area=config.area,
                equipment_id=config.equipment_id,
                alarm_type=threshold.alarm_type,
            )
            return event
        elif clear_condition:
            return await self._try_clear_by_type(config.tag_path, threshold.alarm_type)

        return None

    async def _try_clear_by_type(self, tag_path: str, alarm_type: AlarmType) -> AlarmEvent | None:
        """The condition does not hold: tell the alarm, if there is one. Must hold self._lock."""
        inst = self._existing(f"{tag_path}:{alarm_type.value}")
        return None if inst is None else await self._sample(inst, holds=False)

    def _flood_check(self, area: str) -> bool:
        """Return True if area has capacity for another alarm."""
        if not area:
            return True
        count = sum(
            1
            for inst in self._instances.values()
            if inst.area == area and inst.state != AlarmState.NORMAL
        )
        return count < self._max_active_per_area

    def _remove_instance(self, inst: AlarmInstance) -> None:
        """Remove a NORMAL alarm from tracking."""
        self._instances.pop(inst.alarm_id, None)
        dedup_key = f"{inst.tag_path}:{inst.alarm_type.value}"
        if self._tag_alarm_index.get(dedup_key) == inst.alarm_id:
            self._tag_alarm_index.pop(dedup_key, None)

    def _make_event(
        self,
        inst: AlarmInstance,
        result: TransitionResult,
        *,
        operator: str = "",
        detail: str = "",
    ) -> AlarmEvent:
        """Build a journal event from an instance + transition result."""
        return AlarmEvent(
            alarm_id=inst.alarm_id,
            name=inst.name,
            alarm_type=inst.alarm_type.value,
            previous_state=result.previous_state.value,
            new_state=result.new_state.value,
            action=result.action.value,
            priority=inst.priority.value,
            tag_path=inst.tag_path,
            value=inst.value,
            setpoint=inst.setpoint,
            area=inst.area,
            equipment_id=inst.equipment_id,
            operator=operator,
            detail=detail,
        )

    def _record_event(self, event: AlarmEvent) -> None:
        """Append event to journal (bounded deque handles eviction)."""
        self._journal.append(event)

    async def _notify(self, event: AlarmEvent) -> None:
        """Notify all registered listeners of a state change."""
        for listener in self._listeners:
            try:
                await listener(event)
            except Exception:
                logger.exception("Alarm listener error")
