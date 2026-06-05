"""Put the processor function dir on sys.path so tests can import its flat modules
(models, mapper, sources.*) the same way they're imported at Catalyst runtime."""
import os
import sys

PROCESSOR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "functions", "processor")
)
if PROCESSOR not in sys.path:
    sys.path.insert(0, PROCESSOR)
