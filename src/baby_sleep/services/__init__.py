"""Business logic, kept free of HTTP concerns so it can be reused by the CLI,
background jobs, the chatbot, and later planning / prediction features.

Suggested future modules:
    services/predictions.py   next wake-up / next sleep / next-24h schedule
    services/plans.py         sleep-planning schedules
    services/advice.py        technique recommendations, chatbot tools
"""
