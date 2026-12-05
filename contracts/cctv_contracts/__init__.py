"""Shared contracts between the CCTV edge agent, the cloud backend and the web app.

Everything that crosses a process boundary is defined here exactly once:

* ``enums``: zone types, roles, activity states, severities, statuses
* ``geometry``: coordinate conventions, polygon/line maths, homography (CV-FR-04)
* ``schedule``: weekly time windows, shifts and breaks with timezone handling
* ``rules``: the rule model (subject + metric + operator + threshold + duration +
  schedule + scope + severity + cooldown + actions), metric catalog,
  comparison semantics and starter templates (CV-FR-80)
* ``config``: the configuration document the cloud pushes to an edge box
* ``messages``: everything the edge box sends to the cloud (events, metrics, ...)
* ``commands``: request/reply commands the cloud sends to an edge box
* ``subjects``: NATS subject naming
* ``logs``: the JSON log line schema every service writes, with level and scrubbing helpers
* ``log_throttle``: a repeat throttle for log lines written inside hot loops
* ``version``: the workspace version (root ``package.json``, else ``APP_VERSION``, else ``dev``)
"""

SCHEMA_VERSION = 1

__all__ = ["SCHEMA_VERSION"]
