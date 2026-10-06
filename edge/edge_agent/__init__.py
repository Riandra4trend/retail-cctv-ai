"""Edge agent of the Retail/Cafe CCTV AI product (PRD 1, ``docs/architecture.md`` section 3).

The agent runs on one edge box per store. It pulls camera streams, applies privacy masks,
detects / tracks / classifies people, computes zone, queue, occupancy and activity analytics,
evaluates the rules at 1 Hz, cuts blurred clips for events and forwards everything through a
durable SQLite outbox to the cloud (NATS JetStream or HTTPS). Raw video never leaves the box.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
