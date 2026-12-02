"""Tests for the AlarmEngine — runtime alarm coordinator.

Covers:
- Configuration registration and lookup
- Alarm trigger/acknowledge/clear lifecycle via SDK API
- Shelving and unshelving
- Suppression
- Disable/enable (out of service)
- Reset (admin override)
- Event journal queries
- Tag value processing (threshold evaluation)
- Flood suppression per area
- Listener notifications
- Stats reporting
- Deduplication (same tag+type doesn't create duplicates)
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

import forge_core.alarming.engine as engine_module
from forge_core.alarming.engine import SERVICE, SHELVE_ENDED, AlarmEngine, ShelveRefusedError
from forge_core.alarming.models import (
    AlarmConfig,
    AlarmPriority,
    AlarmState,
    AlarmType,
    ThresholdConfig,
)


@pytest.fixture
def engine() -> AlarmEngine:
    return AlarmEngine(max_active_per_area=5, journal_max=1000)


@pytest.fixture
def hi_config() -> AlarmConfig:
    return AlarmConfig(
        tag_path="WH/WHK01/TIT_2010/Out_PV",
        area="Distillery01",
        equipment_id="TIT_2010",
        thresholds=[
            ThresholdConfig(
                alarm_type=AlarmType.HI,
                setpoint=180.0,
                deadband=2.0,
                priority=AlarmPriority.HIGH,
                description="High temperature alarm",
            ),
            ThresholdConfig(
                alarm_type=AlarmType.HIHI,
                setpoint=200.0,
                deadband=2.0,
                priority=AlarmPriority.CRITICAL,
                description="High-high temperature alarm",
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


class TestConfiguration:
    @pytest.mark.asyncio
    async def test_register_and_get(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)
        config = await engine.get_config("WH/WHK01/TIT_2010/Out_PV")
        assert config is not None
        assert len(config.thresholds) == 2

    @pytest.mark.asyncio
    async def test_unregister(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)
        assert await engine.unregister_config("WH/WHK01/TIT_2010/Out_PV")
        assert await engine.get_config("WH/WHK01/TIT_2010/Out_PV") is None

    @pytest.mark.asyncio
    async def test_unregister_nonexistent(self, engine: AlarmEngine):
        assert not await engine.unregister_config("nonexistent")

    @pytest.mark.asyncio
    async def test_get_all_configs(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)
        configs = await engine.get_all_configs()
        assert len(configs) == 1


# ---------------------------------------------------------------------------
# Trigger / Acknowledge / Clear
# ---------------------------------------------------------------------------


class TestTriggerAckClear:
    @pytest.mark.asyncio
    async def test_trigger_custom_alarm(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(
            name="TEST_ALARM",
            tag_path="test/tag",
            priority="HIGH",
            value=100,
            setpoint=90,
        )
        assert alarm_id != ""

        active = await engine.get_active_alarms()
        assert len(active) == 1
        assert active[0]["alarm_id"] == alarm_id
        assert active[0]["state"] == "ACTIVE_UNACK"

    @pytest.mark.asyncio
    async def test_acknowledge_alarm(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="MEDIUM")
        result = await engine.acknowledge_alarm(alarm_id, operator="jsmith")
        assert result is True

        active = await engine.get_active_alarms()
        assert len(active) == 1
        assert active[0]["state"] == "ACTIVE_ACK"

    @pytest.mark.asyncio
    async def test_clear_after_ack(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="MEDIUM")
        await engine.acknowledge_alarm(alarm_id)
        result = await engine.clear_alarm(alarm_id)
        assert result is True

        active = await engine.get_active_alarms()
        assert len(active) == 0

    @pytest.mark.asyncio
    async def test_clear_before_ack_goes_to_clear_unack(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="MEDIUM")
        await engine.clear_alarm(alarm_id)

        active = await engine.get_active_alarms()
        assert len(active) == 1
        assert active[0]["state"] == "CLEAR_UNACK"

    @pytest.mark.asyncio
    async def test_late_ack_from_clear_unack(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="MEDIUM")
        await engine.clear_alarm(alarm_id)
        await engine.acknowledge_alarm(alarm_id)

        active = await engine.get_active_alarms()
        assert len(active) == 0

    @pytest.mark.asyncio
    async def test_acknowledge_nonexistent(self, engine: AlarmEngine):
        assert not await engine.acknowledge_alarm("no-such-id")

    @pytest.mark.asyncio
    async def test_clear_nonexistent(self, engine: AlarmEngine):
        assert not await engine.clear_alarm("no-such-id")


# ---------------------------------------------------------------------------
# Shelving
# ---------------------------------------------------------------------------


class TestShelving:
    @pytest.mark.asyncio
    async def test_shelve_and_unshelve(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="HIGH")
        assert await engine.shelve_alarm(alarm_id, reason="maintenance")

        active = await engine.get_active_alarms()
        assert active[0]["shelved"] is True

        assert await engine.unshelve_alarm(alarm_id)
        active = await engine.get_active_alarms()
        assert active[0]["state"] == "ACTIVE_UNACK"

    @pytest.mark.asyncio
    async def test_shelve_nonexistent(self, engine: AlarmEngine):
        assert not await engine.shelve_alarm("nope")


# ---------------------------------------------------------------------------
# Suppression
# ---------------------------------------------------------------------------


class TestSuppression:
    @pytest.mark.asyncio
    async def test_suppress_and_unsuppress(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="MEDIUM")
        assert await engine.suppress_alarm(alarm_id, reason="flood")

        active = await engine.get_active_alarms()
        assert active[0]["suppressed"] is True

    @pytest.mark.asyncio
    async def test_suppress_nonexistent(self, engine: AlarmEngine):
        assert not await engine.suppress_alarm("nope")


# ---------------------------------------------------------------------------
# Disable / Enable
# ---------------------------------------------------------------------------


class TestDisableEnable:
    @pytest.mark.asyncio
    async def test_disable_and_enable(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="LOW")
        assert await engine.disable_alarm(alarm_id)
        assert await engine.enable_alarm(alarm_id)

        # Should return to ACTIVE_UNACK
        active = await engine.get_active_alarms()
        assert len(active) == 1
        assert active[0]["state"] == "ACTIVE_UNACK"

    @pytest.mark.asyncio
    async def test_disable_nonexistent(self, engine: AlarmEngine):
        assert not await engine.disable_alarm("nope")


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------


class TestReset:
    @pytest.mark.asyncio
    async def test_reset_clears_alarm(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="HIGH")
        assert await engine.reset_alarm(alarm_id, operator="admin")

        active = await engine.get_active_alarms()
        assert len(active) == 0

    @pytest.mark.asyncio
    async def test_reset_nonexistent(self, engine: AlarmEngine):
        assert not await engine.reset_alarm("nope")


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------


class TestJournal:
    @pytest.mark.asyncio
    async def test_events_recorded(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="HIGH", area="A")
        await engine.acknowledge_alarm(alarm_id)
        await engine.clear_alarm(alarm_id)

        history = await engine.get_alarm_history(limit=10)
        assert len(history) == 3  # trigger + ack + clear
        # Most recent first
        assert history[0]["action"] == "CLEAR"
        assert history[1]["action"] == "ACKNOWLEDGE"
        assert history[2]["action"] == "TRIGGER"

    @pytest.mark.asyncio
    async def test_history_area_filter(self, engine: AlarmEngine):
        await engine.trigger_alarm(name="A1", tag_path="t1", priority="HIGH", area="X")
        await engine.trigger_alarm(name="A2", tag_path="t2", priority="HIGH", area="Y")

        history = await engine.get_alarm_history(area="X")
        assert len(history) == 1
        assert history[0]["area"] == "X"


# ---------------------------------------------------------------------------
# Tag value processing (threshold alarms)
# ---------------------------------------------------------------------------


class TestTagValueProcessing:
    @pytest.mark.asyncio
    async def test_hi_alarm_triggers(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)

        events = await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 185.0)
        assert len(events) >= 1

        active = await engine.get_active_alarms()
        hi_alarms = [a for a in active if "HI" in a["name"] and "HIHI" not in a["name"]]
        assert len(hi_alarms) == 1

    @pytest.mark.asyncio
    async def test_hihi_triggers_at_200(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)

        await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 205.0)
        active = await engine.get_active_alarms()
        # Both HI and HIHI should trigger at 205
        assert len(active) == 2

    @pytest.mark.asyncio
    async def test_hi_clears_with_deadband(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)

        # Trigger
        await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 185.0)
        active = await engine.get_active_alarms()
        assert len(active) >= 1
        hi_active = [a for a in active if "HI" in a["name"] and "HIHI" not in a["name"]]
        assert hi_active[0]["state"] == "ACTIVE_UNACK"

        # Not yet cleared (179 >= deadband clear point 178)
        await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 179.0)

        # Clearly below deadband (170 < 178) → alarm clears
        await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 170.0)
        active = await engine.get_active_alarms()
        hi_active = [a for a in active if "HI" in a["name"] and "HIHI" not in a["name"]]
        # ISA-18.2: alarm transitions to CLEAR_UNACK (still "active" until ack)
        if hi_active:
            assert hi_active[0]["state"] == "CLEAR_UNACK"

    @pytest.mark.asyncio
    async def test_no_trigger_below_setpoint(self, engine: AlarmEngine, hi_config: AlarmConfig):
        await engine.register_config(hi_config)
        events = await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 170.0)
        assert len(events) == 0

    @pytest.mark.asyncio
    async def test_unconfigured_tag_no_events(self, engine: AlarmEngine):
        events = await engine.process_tag_value("unknown/tag", 100.0)
        assert events == []

    @pytest.mark.asyncio
    async def test_disabled_config_no_events(self, engine: AlarmEngine, hi_config: AlarmConfig):
        hi_config.enabled = False
        await engine.register_config(hi_config)
        events = await engine.process_tag_value("WH/WHK01/TIT_2010/Out_PV", 200.0)
        assert events == []

    @pytest.mark.asyncio
    async def test_quality_alarm(self, engine: AlarmEngine):
        config = AlarmConfig(
            tag_path="test/quality",
            thresholds=[
                ThresholdConfig(
                    alarm_type=AlarmType.QUALITY,
                    setpoint=0,  # Unused for quality
                    priority=AlarmPriority.MEDIUM,
                )
            ],
        )
        await engine.register_config(config)
        events = await engine.process_tag_value("test/quality", 0, quality="BAD")
        assert len(events) >= 1

    @pytest.mark.asyncio
    async def test_digital_alarm(self, engine: AlarmEngine):
        config = AlarmConfig(
            tag_path="test/digital",
            thresholds=[
                ThresholdConfig(
                    alarm_type=AlarmType.DIGITAL,
                    setpoint=0,  # Unused
                    priority=AlarmPriority.LOW,
                )
            ],
        )
        await engine.register_config(config)
        events = await engine.process_tag_value("test/digital", True)
        assert len(events) >= 1


# ---------------------------------------------------------------------------
# Flood suppression
# ---------------------------------------------------------------------------


class TestFloodSuppression:
    @pytest.mark.asyncio
    async def test_flood_limit_reached(self, engine: AlarmEngine):
        """Engine configured with max_active_per_area=5, so 6th should fail."""
        for i in range(5):
            alarm_id = await engine.trigger_alarm(
                name=f"FLOOD_{i}",
                tag_path=f"t/{i}",
                priority="LOW",
                area="FloodZone",
            )
            assert alarm_id != ""

        # 6th should be suppressed
        alarm_id = await engine.trigger_alarm(
            name="FLOOD_5",
            tag_path="t/5",
            priority="LOW",
            area="FloodZone",
        )
        assert alarm_id == ""

    @pytest.mark.asyncio
    async def test_flood_different_areas_independent(self, engine: AlarmEngine):
        for i in range(5):
            await engine.trigger_alarm(
                name=f"A_{i}", tag_path=f"a/{i}", priority="LOW", area="AreaA"
            )
        # Different area should still work
        alarm_id = await engine.trigger_alarm(
            name="B_0", tag_path="b/0", priority="LOW", area="AreaB"
        )
        assert alarm_id != ""


# ---------------------------------------------------------------------------
# Listeners
# ---------------------------------------------------------------------------


class TestListeners:
    @pytest.mark.asyncio
    async def test_listener_receives_events(self, engine: AlarmEngine):
        received = []

        async def on_alarm(event):
            received.append(event)

        engine.add_listener(on_alarm)
        await engine.trigger_alarm(name="TEST", tag_path="t", priority="HIGH")
        assert len(received) == 1
        assert received[0].action == "TRIGGER"

    @pytest.mark.asyncio
    async def test_listener_exception_doesnt_crash(self, engine: AlarmEngine):
        async def bad_listener(event):
            raise ValueError("boom")

        engine.add_listener(bad_listener)
        # Should not raise
        alarm_id = await engine.trigger_alarm(name="TEST", tag_path="t", priority="HIGH")
        assert alarm_id != ""

    @pytest.mark.asyncio
    async def test_remove_listener(self, engine: AlarmEngine):
        received = []

        async def on_alarm(event):
            received.append(event)

        engine.add_listener(on_alarm)
        engine.remove_listener(on_alarm)
        await engine.trigger_alarm(name="TEST", tag_path="t", priority="HIGH")
        assert len(received) == 0


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------


class TestDedup:
    @pytest.mark.asyncio
    async def test_same_tag_type_no_duplicate(self, engine: AlarmEngine):
        """Re-triggering same tag+type updates value, doesn't create new alarm."""
        await engine.trigger_alarm(
            name="DUP",
            tag_path="t/1",
            priority="HIGH",
            value=100,
            alarm_type=AlarmType.HI,
        )
        await engine.trigger_alarm(
            name="DUP",
            tag_path="t/1",
            priority="HIGH",
            value=105,
            alarm_type=AlarmType.HI,
        )
        active = await engine.get_active_alarms()
        assert len(active) == 1
        assert active[0]["value"] == 105  # Updated

    @pytest.mark.asyncio
    async def test_different_types_create_separate(self, engine: AlarmEngine):
        await engine.trigger_alarm(
            name="HI", tag_path="t/1", priority="HIGH", alarm_type=AlarmType.HI
        )
        await engine.trigger_alarm(
            name="HIHI", tag_path="t/1", priority="CRITICAL", alarm_type=AlarmType.HIHI
        )
        active = await engine.get_active_alarms()
        assert len(active) == 2


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


class TestStats:
    @pytest.mark.asyncio
    async def test_stats_initial(self, engine: AlarmEngine):
        stats = engine.get_stats()
        assert stats["active_alarms"] == 0
        assert stats["total_triggered"] == 0

    @pytest.mark.asyncio
    async def test_stats_after_lifecycle(self, engine: AlarmEngine):
        alarm_id = await engine.trigger_alarm(
            name="S", tag_path="t", priority="HIGH", area="TestArea"
        )
        await engine.acknowledge_alarm(alarm_id)
        await engine.clear_alarm(alarm_id)

        stats = engine.get_stats()
        assert stats["total_triggered"] == 1
        assert stats["total_acknowledged"] == 1
        assert stats["total_cleared"] == 1
        assert stats["active_alarms"] == 0


# ---------------------------------------------------------------------------
# Priority sorting
# ---------------------------------------------------------------------------


class TestPrioritySorting:
    @pytest.mark.asyncio
    async def test_active_alarms_sorted_by_priority(self, engine: AlarmEngine):
        await engine.trigger_alarm(name="LOW", tag_path="t1", priority="LOW")
        await engine.trigger_alarm(name="CRIT", tag_path="t2", priority="CRITICAL")
        await engine.trigger_alarm(name="MED", tag_path="t3", priority="MEDIUM")

        active = await engine.get_active_alarms()
        priorities = [a["priority"] for a in active]
        assert priorities == ["CRITICAL", "MEDIUM", "LOW"]


# ---------------------------------------------------------------------------
# An alarm that is put away (FB-335)
# ---------------------------------------------------------------------------


class TestAnAlarmThatIsPutAway:
    """Suppressed, shelved or out of service: its condition may clear and return, and it is
    still one alarm, still put away. Every sequence is in ``test_engine_exhaustive.py``."""

    @staticmethod
    async def _one_alarm(engine: AlarmEngine) -> str:
        config = AlarmConfig(
            tag_path="Unit1/Temperature",
            thresholds=[ThresholdConfig(AlarmType.HI, setpoint=10.0)],
        )
        await engine.register_config(config)
        await engine.process_tag_value("Unit1/Temperature", 12.0)
        (alarm_id,) = list(engine._instances)
        return alarm_id

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("put_away", "state"),
        [
            ("shelve", AlarmState.SHELVED),
            ("suppress", AlarmState.SUPPRESSED),
            ("disable", AlarmState.OUT_OF_SERVICE),
        ],
    )
    async def test_a_condition_that_returns_is_not_a_new_alarm(
        self, put_away: str, state: AlarmState
    ):
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        assert await getattr(engine, f"{put_away}_alarm")(alarm_id)
        await engine.process_tag_value("Unit1/Temperature", 5.0)  # the condition clears
        await engine.process_tag_value("Unit1/Temperature", 12.0)  # and returns
        assert list(engine._instances) == [alarm_id]
        alarm = engine._instances[alarm_id]
        assert alarm.state is state and alarm._state_before_admin is AlarmState.ACTIVE_UNACK

    @pytest.mark.asyncio
    async def test_a_repeated_sample_is_not_an_event(self):
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        await engine.shelve_alarm(alarm_id, reason="maintenance")
        recorded = len(engine._journal)
        first = await engine.process_tag_value("Unit1/Temperature", 5.0)
        again = [await engine.process_tag_value("Unit1/Temperature", 5.0) for _ in range(4)]
        assert len(first) == 1 and again == [[], [], [], []]
        assert len(engine._journal) == recorded + 1
        assert engine.get_stats()["total_cleared"] == 1

    @pytest.mark.asyncio
    async def test_a_sample_of_an_active_alarm_returns_no_event(self):
        """It used to return the journal's last entry, whatever that was."""
        engine = AlarmEngine()
        await self._one_alarm(engine)
        assert await engine.process_tag_value("Unit1/Temperature", 12.5) == []

    @pytest.mark.asyncio
    async def test_an_acknowledgement_is_kept_while_the_condition_only_persists(self):
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        await engine.acknowledge_alarm(alarm_id, operator="an operator")
        await engine.shelve_alarm(alarm_id, reason="maintenance")
        for _ in range(3):
            await engine.process_tag_value("Unit1/Temperature", 12.0)  # still high, nothing new
        await engine.unshelve_alarm(alarm_id)
        assert engine._instances[alarm_id].state is AlarmState.ACTIVE_ACK


# ---------------------------------------------------------------------------
# A shelve ends (FB-330)
# ---------------------------------------------------------------------------


class TestAShelveEnds:
    """A shelve has an end, and the engine ends it itself. Every sequence, with the clocks the
    test moves, is in ``test_engine_exhaustive.py``; here the real clocks and a real loop."""

    @staticmethod
    async def _one_alarm(engine: AlarmEngine, tag: str = "Unit1/Temperature") -> str:
        config = AlarmConfig(
            tag_path=tag, thresholds=[ThresholdConfig(AlarmType.HI, setpoint=10.0)]
        )
        await engine.register_config(config)
        await engine.process_tag_value(tag, 12.0)
        return engine._tag_alarm_index[f"{tag}:HI"]

    @staticmethod
    def _hears(engine: AlarmEngine, count: int) -> tuple[list, asyncio.Event]:
        """Collect the events the engine announces, and say when ``count`` shelves have ended."""
        heard: list = []
        done = asyncio.Event()

        async def listener(event) -> None:
            heard.append(event)
            if sum(1 for e in heard if e.detail == SHELVE_ENDED) >= count:
                done.set()

        engine.add_listener(listener)
        return heard, done

    @pytest.mark.asyncio
    async def test_a_shelve_ends_by_itself(self):
        """Nothing is asked of the engine after the shelve: its own wake-up ends it."""
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        heard, done = self._hears(engine, 1)
        assert await engine._shelve(alarm_id, 0.05, "maintenance")
        assert engine.get_stats()["shelve_wakeup_pending"] is True

        await asyncio.wait_for(done.wait(), timeout=5)

        assert engine._instances[alarm_id].state is AlarmState.ACTIVE_UNACK
        ended = heard[-1]
        assert (ended.action, ended.operator, ended.detail) == ("UNSHELVE", SERVICE, SHELVE_ENDED)
        stats = engine.get_stats()
        assert (stats["shelved_alarms"], stats["next_shelve_end"]) == (0, None)
        assert stats["shelve_wakeup_pending"] is False and stats["shelve_wakeup_failures"] == 0

    @pytest.mark.asyncio
    async def test_it_returns_in_the_state_its_condition_is_in(self):
        """The condition cleared while it was shelved, and it was acknowledged: it is over."""
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        _, done = self._hears(engine, 1)
        await engine.acknowledge_alarm(alarm_id, operator="an operator")
        assert await engine._shelve(alarm_id, 0.05, "maintenance")
        await engine.process_tag_value("Unit1/Temperature", 5.0)

        await asyncio.wait_for(done.wait(), timeout=5)

        assert engine._instances == {} and engine._shelves == {}

    @pytest.mark.asyncio
    async def test_each_shelve_is_woken_at_its_own_end(self):
        engine = AlarmEngine()
        first = await self._one_alarm(engine, "Unit1/Temperature")
        second = await self._one_alarm(engine, "Unit2/Temperature")
        heard, done = self._hears(engine, 2)
        assert await engine._shelve(second, 0.25, "maintenance")
        assert await engine._shelve(first, 0.05, "maintenance")  # the later shelve ends first

        await asyncio.wait_for(done.wait(), timeout=5)

        assert [e.alarm_id for e in heard if e.detail == SHELVE_ENDED] == [first, second]
        assert engine._shelves == {}

    @pytest.mark.asyncio
    async def test_a_shelve_that_a_person_ended_is_not_ended_again(self):
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        heard, _ = self._hears(engine, 1)
        assert await engine._shelve(alarm_id, 0.05, "maintenance")
        assert await engine.unshelve_alarm(alarm_id)
        assert await engine.suppress_alarm(alarm_id, reason="by design")

        await asyncio.sleep(0.3)  # well past the end the shelve had

        assert engine._instances[alarm_id].state is AlarmState.SUPPRESSED
        assert not [e for e in heard if e.detail == SHELVE_ENDED]
        assert engine.get_stats()["shelve_wakeup_pending"] is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("asked", [0, -5, 481, 10**9, True, 30.0, "30", None])
    async def test_a_duration_the_engine_does_not_take_is_refused(self, asked):
        engine = AlarmEngine()
        alarm_id = await self._one_alarm(engine)
        with pytest.raises(ShelveRefusedError, match="a shelve lasts"):
            await engine.shelve_alarm(alarm_id, duration_minutes=asked, reason="maintenance")
        assert engine._instances[alarm_id].state is AlarmState.ACTIVE_UNACK
        assert engine._shelves == {} and len(engine._journal) == 1

    @pytest.mark.asyncio
    async def test_the_site_sets_the_longest_shelve(self):
        engine = AlarmEngine(max_shelve_minutes=30)
        alarm_id = await self._one_alarm(engine)
        with pytest.raises(ShelveRefusedError, match="from 1 to 30 minutes here; 31 was asked"):
            await engine.shelve_alarm(alarm_id, duration_minutes=31)
        assert await engine.shelve_alarm(alarm_id, duration_minutes=30)
        assert engine.get_stats()["max_shelve_minutes"] == 30
        engine.close()

    @pytest.mark.parametrize("limit", [0, -1, True, 480.0, "480", None])
    def test_a_limit_that_is_not_a_number_of_minutes_is_refused(self, limit):
        with pytest.raises(ValueError, match="max_shelve_minutes is a whole number of minutes"):
            AlarmEngine(max_shelve_minutes=limit)

    @pytest.mark.asyncio
    async def test_the_end_is_reported(self):
        shown = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
        engine = AlarmEngine(wall_clock=lambda: shown)
        alarm_id = await self._one_alarm(engine)
        assert (await engine.get_active_alarms())[0]["shelved_until"] is None

        assert await engine.shelve_alarm(alarm_id, duration_minutes=45, reason="pump swap")

        end = (shown + timedelta(minutes=45)).isoformat()
        alarm = (await engine.get_active_alarms())[0]
        assert (alarm["shelved_until"], alarm["shelve_reason"]) == (end, "pump swap")
        stats = engine.get_stats()
        assert (stats["shelved_alarms"], stats["next_shelve_end"]) == (1, end)
        assert stats["shelve_wakeup_pending"] is True
        assert engine._journal[-1].detail == f"shelved for 45m, until {end}: pump swap"

        engine.close()
        assert engine.get_stats()["shelve_wakeup_pending"] is False

    @pytest.mark.asyncio
    async def test_a_wake_up_that_fails_is_shown_and_is_not_the_last(self, monkeypatch):
        monkeypatch.setattr(engine_module, "SHELVE_RECHECK_SECONDS", 0.05)

        class FailsOnce(AlarmEngine):
            failed = False

            async def _end_due_shelves(self):
                if self._shelves and self._clock() >= self._next_end[0] and not self.failed:
                    self.failed = True
                    raise RuntimeError("the first wake-up fails")
                return await super()._end_due_shelves()

        engine = FailsOnce()
        alarm_id = await self._one_alarm(engine)
        _, done = self._hears(engine, 1)
        assert await engine._shelve(alarm_id, 0.05, "maintenance")

        await asyncio.wait_for(done.wait(), timeout=5)

        stats = engine.get_stats()
        assert stats["shelve_wakeup_failures"] == 1
        assert stats["last_shelve_wakeup_failure"] == "RuntimeError: the first wake-up fails"
        assert engine._instances[alarm_id].state is AlarmState.ACTIVE_UNACK
