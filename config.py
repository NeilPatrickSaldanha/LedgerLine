# Settings you can change without touching the pipeline code.

# Set this to False to send every invoice to a human (nothing is auto-approved).
AUTO_APPROVE_ENABLED = True

# The customer's own business name(s). An invoice whose vendor looks like one
# of these is never valid, because we do not pay ourselves.
OWN_BUSINESS_NAMES = ["Harbourline Dental Studio"]

# The time zone used to show times on the web pages. The database always
# keeps UTC; only the display changes.
DISPLAY_TIMEZONE = "America/Toronto"
