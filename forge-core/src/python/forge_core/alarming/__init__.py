"""forge_core.alarming: the ISA-18.2 alarm engine (IEC 62682), shared by the hub and the modules.

Moved from forge-ot (FB-420 part 1, ``docs/decisions/unreliable-data-alerts.md``): the hub
raises alarms of its own, and a hub may import forge-core but no module (D-17). What only a
plant-floor module needs stays in forge-ot: the detector that turns tag values into alarms,
the dict-based API handler, and the MQTT, RabbitMQ, CMMS and scripting integrations
(``forge_ot.alarming``).

- a 7-state alarm lifecycle: NORMAL, ACTIVE_UNACK, ACTIVE_ACK, CLEAR_UNACK, and the
  administrative SUPPRESSED, SHELVED and OUT_OF_SERVICE (the vocabulary is
  ``forge_core.models.alarm``);
- table-driven transitions (``state_machine``), proved by the skill
  ``verify-alarm-state-machine``;
- one alarm per condition, flood suppression per area, shelves that end by time, and an
  event journal (``engine``).
"""

from forge_core.alarming.engine import AlarmEngine, ShelveRefusedError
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
from forge_core.alarming.state_machine import AlarmStateMachine

__all__ = [
    "AlarmAction",
    "AlarmConfig",
    "AlarmEngine",
    "AlarmEvent",
    "AlarmInstance",
    "AlarmPriority",
    "AlarmState",
    "AlarmStateMachine",
    "AlarmType",
    "Shelve",
    "ShelveRefusedError",
    "ThresholdConfig",
]
