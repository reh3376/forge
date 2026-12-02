"""forge_ot.alarming: what turns a plant floor's tag values into alarms, and carries them on.

The ISA-18.2 engine, its state machine and its models live in forge-core
(``forge_core.alarming``), shared with the hub (FB-420 part 1). Here:

- ``detector``: thresholds (HI, HIHI, LO, LOLO), digital, rate of change and quality, from
  tag values, into the engine;
- ``api``: the dict-based alarm API handler a module can serve;
- ``integrations``: MQTT, RabbitMQ, CMMS work requests, historian notes and scripting hooks,
  as listeners of an engine.
"""
