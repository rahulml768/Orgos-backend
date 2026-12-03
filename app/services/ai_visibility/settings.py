"""AI visibility knobs, from the environment so each deployment sizes its own work and spend."""
import os

#: Buyer questions in the fixed weekly set; each is asked of every connected engine.
QUESTIONS = max(3, min(int(os.getenv("AI_VISIBILITY_QUESTIONS", "10")), 30))
#: Companies one heartbeat tick may scan; the rest wait for the next tick.
PER_TICK = max(1, int(os.getenv("AI_VISIBILITY_PER_TICK", "3")))
#: Of those, how many are scanned at once.
PARALLEL = max(1, int(os.getenv("AI_VISIBILITY_PARALLEL", "3")))
#: A scan still "running" after this long is taken over by another worker.
STALE_MINUTES = 20                 # a scan takes about two minutes; one this old was cut off (a restart)
#: A failed scan is tried again after this, at most MAX_ATTEMPTS times in its week.
RETRY_AFTER_MINUTES = 60
MAX_ATTEMPTS = 3
#: Weeks of history the API returns for the trend.
HISTORY_WEEKS = 12
#: Competitors tracked by name in the answers.
MAX_COMPETITORS = 8
