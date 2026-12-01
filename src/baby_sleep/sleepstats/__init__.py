"""Sleep statistics: sleep sessions -> one row per sleep day -> summaries for time windows.

    sleep_sessions ──compute_daily()──► sleep_daily_stats ──summarize()──► WindowSummary
                     (on every write)       (one row per day)   (on read: 1/2/3/7/14/30 days)

Every modelling decision (what is night, what is a nap, a waking, a complete day) lives in
``rules.py`` and is documented in docs/SLEEP_METRICS.md.
"""
