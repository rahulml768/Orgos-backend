"""AI visibility tracking: the same buyer questions asked of the AI answer engines every week.

settings        - knobs from the environment
repository      - tracking config and weekly scans in the database (one scan per company per week)
questions       - the fixed buyer questions, written once from the company profile
scoring         - a scan summarised, and two scans compared (pure)
tracker         - the heartbeat worker: claims due companies, scans, reports
report          - what the founder is told each week
planner_context - this week's gaps, handed to the marketing planner
service         - what the API offers: status, start, edit
"""
