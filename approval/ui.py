# Every page is built with page(). To add a page, call page() with your own HTML.

import html
from datetime import datetime
from zoneinfo import ZoneInfo

from config import DISPLAY_TIMEZONE
from db.ledger import get_pending_invoices

# All the colors live here as CSS variables. Change a color once, and every
# page changes with it.
PAGE_STYLE = """
    :root {
        --bg: #f3f4f6;
        --card: #ffffff;
        --text: #1f2933;
        --muted: #6b7280;
        --border: #e5e7eb;
        --green: #2e7d32;
        --red: #c62828;
        --blue: #1565c0;
        --amber: #b26a00;
        --green-soft: #e8f5e9;
        --red-soft: #fdecea;
        --blue-soft: #e3f2fd;
        --amber-soft: #fff4e0;
    }
    * { box-sizing: border-box; }
    body {
        margin: 0;
        background-color: var(--bg);
        color: var(--text);
        font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
        font-size: 17px;
        line-height: 1.4;
    }

    /* Top navigation bar */
    .nav {
        background-color: var(--text);
        color: white;
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 8px 24px;
        padding: 12px 24px;
    }
    .nav-brand { font-size: 20px; font-weight: bold; margin-right: auto; }
    .nav a {
        color: #d1d5db;
        text-decoration: none;
        font-weight: 600;
        padding: 6px 12px;
        border-radius: 6px;
    }
    .nav a:hover { background-color: #374151; color: white; }
    .nav a:focus-visible { outline: 3px solid #93c5fd; }
    .nav a.active { background-color: white; color: var(--text); }
    .nav-count {
        display: inline-block;
        background-color: var(--amber);
        color: white;
        font-size: 13px;
        border-radius: 999px;
        padding: 1px 8px;
        margin-left: 6px;
    }

    /* Page container */
    .container { max-width: 960px; margin: 0 auto; padding: 24px 16px 48px 16px; }
    .page-title { font-size: 28px; font-weight: bold; margin: 8px 0 2px 0; }
    .page-subtitle { color: var(--muted); margin-bottom: 18px; }
    .muted { color: var(--muted); }
    .small { font-size: 0.8em; }
    .unknown { color: var(--muted); font-style: italic; }

    /* Message banner */
    .banner {
        max-width: 960px;
        margin: 16px auto 0 auto;
        padding: 12px 18px;
        border-radius: 8px;
        font-weight: bold;
        /* A starting height to shrink from, and a CSS-only animation: wait 5s,
           then fade out and collapse over 0.5s. "forwards" keeps the final state. */
        max-height: 200px;
        animation: banner-disappear 0.5s ease 5s forwards;
    }
    @keyframes banner-disappear {
        to {
            opacity: 0;
            max-height: 0;
            margin-top: 0;
            padding-top: 0;
            padding-bottom: 0;
            border-width: 0;
            overflow: hidden;
        }
    }
    .banner-green { background-color: var(--green-soft); color: var(--green); border: 1px solid var(--green); }
    .banner-red { background-color: var(--red-soft); color: var(--red); border: 1px solid var(--red); }
    .banner-amber { background-color: var(--amber-soft); color: var(--amber); border: 1px solid var(--amber); }

    /* Badges */
    .badge {
        display: inline-block;
        font-size: 13px;
        font-weight: bold;
        border-radius: 999px;
        padding: 2px 10px;
        white-space: nowrap;
    }
    .badge-green { background-color: var(--green-soft); color: var(--green); }
    .badge-red { background-color: var(--red-soft); color: var(--red); }
    .badge-blue { background-color: var(--blue-soft); color: var(--blue); }
    .badge-amber { background-color: var(--amber-soft); color: var(--amber); }
    .badge-grey { background-color: var(--border); color: var(--muted); }

    /* Last action bar */
    .last-bar {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 6px 16px;
        background-color: var(--card);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 10px 16px;
        margin-bottom: 20px;
    }
    .last-bar .spacer { margin-left: auto; }
    .last-bar a { color: var(--blue); font-weight: 600; }

    /* Invoice cards */
    .card {
        background-color: var(--card);
        border: 1px solid var(--border);
        border-radius: 12px;
        padding: 20px;
        margin-bottom: 20px;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
    }
    .card-header {
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        align-items: flex-start;
        gap: 12px;
        margin-bottom: 16px;
    }
    .vendor-name { font-size: 24px; font-weight: bold; overflow-wrap: anywhere; }
    .amount { font-size: 24px; font-weight: bold; text-align: right; }
    .header-box { padding: 6px 10px; border-radius: 8px; }
    .grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
        gap: 12px;
        margin-bottom: 16px;
    }
    .cell { border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; overflow-wrap: anywhere; }
    .cell-label { font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
    .cell-value { font-size: 18px; font-weight: 600; }
    .flagged { background-color: var(--red-soft); border-color: #f5b5b0; }
    .low { color: var(--red); font-weight: 600; }
    .why-box {
        background-color: var(--amber-soft);
        border: 1px solid #f3d29a;
        border-radius: 8px;
        padding: 10px 16px;
        margin-bottom: 16px;
    }
    .why-box b { color: var(--amber); }
    .why-box ul { margin: 6px 0 0 0; padding-left: 20px; }
    .meta { color: var(--muted); font-size: 14px; margin-bottom: 16px; overflow-wrap: anywhere; }

    .file-link { color: var(--blue); font-weight: 600; }

    /* Buttons */
    .button-row { display: flex; flex-wrap: wrap; gap: 12px; }
    .button-row form { margin: 0; }
    .btn {
        display: inline-block;
        color: white;
        font-family: inherit;
        font-size: 18px;
        font-weight: bold;
        text-decoration: none;
        text-align: center;
        border: none;
        border-radius: 8px;
        padding: 14px 28px;
        min-width: 130px;
        cursor: pointer;
    }
    .btn:hover { filter: brightness(1.12); }
    .btn:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }
    .btn-green { background-color: var(--green); }
    .btn-red { background-color: var(--red); }
    .btn-blue { background-color: var(--blue); }

    /* Forms (used by the Fix page) */
    .form-field { margin-bottom: 16px; }
    .form-field label { display: block; font-weight: 600; margin-bottom: 4px; }
    .form-field input, .form-field select {
        width: 100%;
        font-family: inherit;
        font-size: 17px;
        color: var(--text);
        background-color: var(--card);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 10px 12px;
    }
    .form-field input:focus-visible, .form-field select:focus-visible { outline: 3px solid #93c5fd; }
    .form-field.has-error input, .form-field.has-error select { border-color: var(--red); }
    .error-text { color: var(--red); font-size: 14px; margin-top: 4px; }
    .form-hint { color: var(--muted); font-size: 14px; margin-top: 4px; }
    .cancel-link { color: var(--muted); font-weight: 600; align-self: center; }

    /* Empty state */
    .empty-card {
        background-color: var(--card);
        border: 1px solid var(--border);
        border-radius: 12px;
        padding: 48px 24px;
        text-align: center;
        max-width: 520px;
        margin: 40px auto;
        font-size: 20px;
    }

    /* History table */
    table {
        width: 100%;
        background-color: var(--card);
        border: 1px solid var(--border);
        border-radius: 8px;
        border-collapse: collapse;
    }
    th, td { padding: 12px 14px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--border); overflow-wrap: anywhere; }
    th { background-color: var(--bg); color: var(--muted); font-size: 13px; text-transform: uppercase; letter-spacing: 0.05em; }
    /* History table: the "Invoice" header and the Amount cells (amount + currency) stay on one line */
    th:nth-child(2), td:nth-child(2), td:nth-child(4) { white-space: nowrap; }

    /* Narrow windows: table rows turn into stacked blocks */
    @media (max-width: 640px) {
        .nav { padding: 12px 16px; }
        .amount { text-align: left; }
        table, tbody, tr, td { display: block; width: 100%; }
        tr.head-row { display: none; }
        tr { border-bottom: 2px solid var(--border); padding: 6px 0; }
        td { border-bottom: none; padding: 4px 14px; }
        .btn { width: 100%; }
        .button-row form { width: 100%; }
    }
"""


def badge(text, color):
    # A small rounded label. color is one of: green, red, blue, amber, grey.
    # The text is escaped because it may come from the database.
    return f'<span class="badge badge-{html.escape(color)}">{html.escape(str(text))}</span>'


def local_time(utc_string):
    # Turn a stored UTC time like 2026-12-02T01:28:43.295Z into the display
    # time zone, formatted like "Dec 1, 2026, 8:28 PM". The result is escaped.
    # If the text can't be read as a time, show it as it is.
    if utc_string is None:
        return ""
    try:
        text = str(utc_string).replace("Z", "+00:00")
        moment = datetime.fromisoformat(text)
        local = moment.astimezone(ZoneInfo(DISPLAY_TIMEZONE))
    except Exception:
        return html.escape(str(utc_string))

    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    if local.hour >= 12:
        am_pm = "PM"
    else:
        am_pm = "AM"
    hour_12 = local.hour % 12
    if hour_12 == 0:
        hour_12 = 12

    result = f"{month_names[local.month - 1]} {local.day}, {local.year}, {hour_12}:{local.minute:02d} {am_pm}"
    return html.escape(result)


def build_nav_html(active_tab):
    # The top bar: brand on the left, then the Pending (with a count badge)
    # and History links. The active tab gets the "active" class.
    pending_count = len(get_pending_invoices())

    pending_class = ""
    history_class = ""
    if active_tab == "pending":
        pending_class = " class='active'"
    if active_tab == "history":
        history_class = " class='active'"

    count_html = ""
    if pending_count > 0:
        count_html = f"<span class='nav-count'>{pending_count}</span>"

    return (
        "<nav class='nav'>"
        "<span class='nav-brand'>LedgerLine</span>"
        f"<a href='/pending'{pending_class}>Pending{count_html}</a>"
        f"<a href='/history'{history_class}>History</a>"
        "</nav>"
    )


def page(title, active_tab, body_html, message=None):
    """Return a full HTML page with the shared nav bar, styles and message banner.

    message is None, or a pair (text, color) where color is green, red or amber.
    body_html must already be escaped by the caller.
    """
    banner_html = ""
    if message is not None:
        text, color = message
        banner_html = f"<div class='banner banner-{html.escape(color)}'>{html.escape(text)}</div>"

    return (
        "<!doctype html><html lang='en'><head>"
        "<meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)} - LedgerLine</title>"
        f"<style>{PAGE_STYLE}</style>"
        "</head><body>"
        + build_nav_html(active_tab)
        + banner_html
        + f"<div class='container'>{body_html}</div>"
        + "</body></html>"
    )
