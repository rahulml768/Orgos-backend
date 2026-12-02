"""Routines: work the founder approves once and the team repeats on a schedule until it is stopped.

cadence    - when the next run is (pure)
repository - routines and their runs in the database (lease queue included)
service    - what a founder may do: create, start, pause, resume, cancel
executor   - one run: Alex and the team do the work, the delivery check reads it
release    - what the run raised goes out under the standing approval; money waits
report     - what the founder is told after each run
worker     - lease-based workers, any number per process
"""
