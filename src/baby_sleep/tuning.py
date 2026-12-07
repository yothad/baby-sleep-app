"""Fixed values Yotam may want to change, in one place.

Each value here is a plain constant (no environment variable, no settings model), with a
comment saying what it does, its unit, and what is safe to change. To change one, edit it
in a normal PR (the tests and review run as usual); the change goes live with the next
deploy.

What belongs here: numbers that tune how the app behaves and that someone may reasonably
want to adjust, but that are the same on every server. Secrets and anything that differs
between staging and production stay in ``config.py`` (environment variables).
"""

# ---------- sign-in ----------

# How many seconds a sign-in token's "issued at" / "not before" time may be in the future
# and still be accepted (#104). Our server's clock may run a little behind Supabase's, so a
# brand-new token can look a few seconds ahead of us. Unit: seconds.
# Safe range: about 10 to 60. Lower risks signing people out when the clocks drift; higher
# accepts tokens stamped further ahead. It never affects expiry: an expired token is
# always refused at once.
TOKEN_CLOCK_LEEWAY_SECONDS = 30
