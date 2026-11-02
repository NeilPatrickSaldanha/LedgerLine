import html

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

from db.ledger import (
    approve_invoice,
    decline_invoice,
    get_action_history,
    get_last_action,
    get_pending_invoices,
    init_db,
)

app = FastAPI()

# Make sure the ledger tables exist as soon as the app starts.
init_db()


# Plain CSS for the page. No external libraries, no JavaScript.
PAGE_STYLE = """
    body {
        background-color: #e9e9e9;
        font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
        font-size: 18px;
        color: #222;
        padding: 24px;
    }
    .page-title {
        font-size: 28px;
        margin-bottom: 4px;
    }
    .page-subtitle {
        color: #555;
        margin-bottom: 20px;
    }
    table {
        background-color: white;
        border-collapse: collapse;
        width: 100%;
    }
    th, td {
        padding: 14px;
        border: 1px solid #ddd;
        text-align: left;
        vertical-align: top;
    }
    th {
        background-color: #222;
        color: white;
    }
    .confidence {
        font-size: 0.75em;
        color: #777;
        margin-top: 4px;
    }
    .missing {
        color: #999;
        font-style: italic;
    }
    .why-held {
        color: #8b0000;
        font-weight: bold;
    }
    .empty-box {
        background-color: white;
        border: 1px solid #ddd;
        border-radius: 6px;
        padding: 40px;
        text-align: center;
        max-width: 500px;
        margin: 60px auto;
    }
    .message {
        color: white;
        font-weight: bold;
        padding: 14px 18px;
        border-radius: 6px;
        margin-bottom: 20px;
    }
    .message-green { background-color: #2e7d32; }
    .message-red { background-color: #c62828; }
    .message-grey { background-color: #666; }
    .layout {
        display: flex;
        gap: 20px;
        align-items: flex-start;
    }
    .main-area {
        flex: 1;
    }
    .side-panel {
        width: 260px;
        background-color: white;
        border: 1px solid #ddd;
        border-radius: 6px;
        padding: 18px;
    }
    .side-panel h2 {
        font-size: 20px;
        margin-top: 0;
    }
    .side-panel div {
        margin-bottom: 8px;
    }
    .action-form {
        margin: 0 0 8px 0;
    }
    .big-button {
        color: white;
        font-size: 18px;
        font-weight: bold;
        border: none;
        border-radius: 6px;
        padding: 12px 20px;
        width: 120px;
        cursor: pointer;
    }
    .approve-button { background-color: #2e7d32; }
    .decline-button { background-color: #c62828; }
    .word-approved { color: #2e7d32; font-weight: bold; }
    .word-declined { color: #c62828; font-weight: bold; }
    .link-button {
        display: inline-block;
        background-color: #222;
        color: white;
        font-weight: bold;
        text-decoration: none;
        border-radius: 6px;
        padding: 12px 18px;
        margin-top: 12px;
    }
    .top-link {
        margin-top: 0;
        margin-bottom: 16px;
    }
"""

# Fixed message texts. We never print the msg from the URL directly; we
# only use it to pick one of these.
MESSAGES = {
    "approved": ("Approved!", "message-green"),
    "declined": ("Declined.", "message-red"),
    "already_handled": ("This invoice was already handled.", "message-grey"),
}


def format_cents(cents):
    # Turn integer cents into a plain dollar string, like 16114 -> "161.14".
    if cents is None:
        return None

    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    dollars_part = cents // 100
    cents_part = cents % 100
    return f"{sign}{dollars_part}.{cents_part:02d}"


def get_problem_list(problem_fields_text):
    # Turn the saved comma-separated text back into a list of field names.
    if problem_fields_text == "":
        return []
    return problem_fields_text.split(",")


def field_display_name(field_name):
    # Turn a field name like "amount" into a plain-English label.
    display_names = {
        "vendor": "Vendor",
        "date": "Date",
        "amount": "Amount",
        "tax": "Tax",
        "currency": "Currency",
        "category": "Category",
    }
    return display_names.get(field_name, field_name)


def build_why_held_html(problem_list, problem_reasons_text):
    # If we have plain-English reasons, show each one on its own line.
    # The reasons came from the database, so each one is escaped.
    if problem_reasons_text:
        reasons_html = ""
        for reason in problem_reasons_text.split("\n"):
            reasons_html += f'<div class="why-held">{html.escape(reason)}</div>'
        return reasons_html

    # Older rows have no reasons saved, so fall back to listing the problem
    # fields in plain words, like "Amount, Tax".
    if len(problem_list) == 0:
        return ""

    nice_names = []
    for field_name in problem_list:
        nice_names.append(field_display_name(field_name))

    # Every piece here came from the database (problem_fields), so escape it
    # before it goes into the page.
    why_held_text = html.escape(", ".join(nice_names))
    return f'<span class="why-held">{why_held_text}</span>'


def confidence_percent_text(confidence):
    # Turn a confidence like 0.80 into "80% sure".
    percent = round(confidence * 100)
    return f"{percent}% sure"


def build_missing_html():
    return '<span class="missing">unknown</span>'


def build_field_cell(field_name, value_html, confidence, problem_list):
    # Every value_html passed in here must already be escaped by the
    # caller, because it ultimately came from the database and we never
    # trust database text as safe HTML on its own.
    confidence_html = f'<div class="confidence">{confidence_percent_text(confidence)}</div>'
    cell_content = value_html + confidence_html

    if field_name in problem_list:
        # Light red background to flag a field the approval gate didn't like.
        return f'<td style="background-color: #fdd;">{cell_content}</td>'

    return f"<td>{cell_content}</td>"


def build_message_html(msg):
    # Show a fixed message box for known msg values, nothing otherwise.
    if msg not in MESSAGES:
        return ""
    text, css_class = MESSAGES[msg]
    return f"<div class='message {css_class}'>{text}</div>"


def build_vendor_html(vendor):
    # Vendor name from the database, escaped, or "unknown" if missing.
    if vendor is None:
        return build_missing_html()
    return html.escape(str(vendor))


def build_amount_html(amount_cents, currency):
    # Bold amount with the currency next to it, like "161.14 CAD".
    # Both values came from the database, so both are escaped.
    amount_dollars = format_cents(amount_cents)
    if amount_dollars is None:
        return build_missing_html()

    if currency is None:
        currency_text = ""
    else:
        currency_text = html.escape(str(currency))
    return f"<b>{html.escape(amount_dollars)} {currency_text}</b>"


def build_action_word_html(action):
    # Green "Approved" or red "Declined".
    if action == "approved":
        return "<span class='word-approved'>Approved</span>"
    return "<span class='word-declined'>Declined</span>"


def build_side_panel_html():
    # The "Last action" panel. Every value here came from the database, so
    # each one is escaped.
    last_action = get_last_action()

    if last_action is None:
        return "<div class='side-panel'><h2>Last action</h2><div>No actions yet.</div></div>"

    vendor_html = build_vendor_html(last_action["vendor"])
    amount_html = build_amount_html(last_action["amount_cents"], last_action["currency"])
    action_html = build_action_word_html(last_action["action"])

    time_html = html.escape(str(last_action["created_at"]))

    return (
        "<div class='side-panel'>"
        "<h2>Last action</h2>"
        f"<div>{vendor_html}</div>"
        f"<div>{amount_html}</div>"
        f"<div>{action_html}</div>"
        f"<div class='confidence'>{time_html}</div>"
        "</div>"
    )


def build_actions_cell(ledger_id):
    # Two plain HTML forms that POST to the approve and decline routes.
    # ledger_id is an int from the database, escaped anyway to be safe.
    ledger_id_text = html.escape(str(ledger_id))
    return (
        "<td>"
        f"<form class='action-form' method='post' action='/approve/{ledger_id_text}'>"
        "<button class='big-button approve-button' type='submit'>Approve</button>"
        "</form>"
        f"<form class='action-form' method='post' action='/decline/{ledger_id_text}'>"
        "<button class='big-button decline-button' type='submit'>Decline</button>"
        "</form>"
        "</td>"
    )


def build_page(body_html, invoice_count, msg):
    # Wrap the page content with the title, subtitle, message box, side
    # panel, and style block.
    if invoice_count == 1:
        subtitle = "1 invoice waiting, oldest first"
    else:
        subtitle = f"{invoice_count} invoices waiting, oldest first"

    return (
        "<!doctype html><html><head>"
        "<meta charset='utf-8'>"
        f"<style>{PAGE_STYLE}</style>"
        "</head><body>"
        + build_message_html(msg)
        + "<div class='page-title'>Invoices waiting for review</div>"
        f"<div class='page-subtitle'>{subtitle}</div>"
        "<div class='layout'>"
        "<div class='main-area'>"
        + body_html
        + "</div>"
        + "<div>"
        + build_side_panel_html()
        + "<a class='link-button' href='/history'>View previous actions →</a>"
        + "</div>"
        + "</div>"
        "</body></html>"
    )


@app.get("/history", response_class=HTMLResponse)
def history():
    actions = get_action_history()

    if len(actions) == 1:
        subtitle = "1 action, newest first"
    else:
        subtitle = f"{len(actions)} actions, newest first"

    if len(actions) == 0:
        body_html = "<div class='empty-box'>No actions yet.</div>"
    else:
        # Build the table rows, one action per row. Every value from the
        # database is escaped before it goes into the page.
        rows_html = ""
        for action in actions:
            time_html = html.escape(str(action["created_at"]))
            invoice_number_html = html.escape(str(action["ledger_id"]))
            vendor_html = build_vendor_html(action["vendor"])
            amount_html = build_amount_html(action["amount_cents"], action["currency"])
            action_html = build_action_word_html(action["action"])

            rows_html += (
                "<tr>"
                f"<td>{time_html}</td>"
                f"<td>{invoice_number_html}</td>"
                f"<td>{vendor_html}</td>"
                f"<td>{amount_html}</td>"
                f"<td>{action_html}</td>"
                "</tr>"
            )

        body_html = (
            "<table>"
            "<tr><th>Time</th><th>Invoice #</th><th>Vendor</th><th>Amount</th><th>Action</th></tr>"
            + rows_html
            + "</table>"
        )

    page_html = (
        "<!doctype html><html><head>"
        "<meta charset='utf-8'>"
        f"<style>{PAGE_STYLE}</style>"
        "</head><body>"
        "<a class='link-button top-link' href='/pending'>← Back to waiting list</a>"
        "<div class='page-title'>Previous actions</div>"
        f"<div class='page-subtitle'>{subtitle}</div>"
        + body_html
        + "</body></html>"
    )
    return HTMLResponse(page_html)


@app.post("/approve/{ledger_id}")
def approve(ledger_id: int):
    if approve_invoice(ledger_id):
        return RedirectResponse("/pending?msg=approved", status_code=303)
    return RedirectResponse("/pending?msg=already_handled", status_code=303)


@app.post("/decline/{ledger_id}")
def decline(ledger_id: int):
    if decline_invoice(ledger_id):
        return RedirectResponse("/pending?msg=declined", status_code=303)
    return RedirectResponse("/pending?msg=already_handled", status_code=303)


@app.get("/pending", response_class=HTMLResponse)
def pending(msg: str = ""):
    invoices = get_pending_invoices()

    if len(invoices) == 0:
        empty_html = "<div class='empty-box'>Nothing waiting for review.</div>"
        return HTMLResponse(build_page(empty_html, 0, msg))

    # Build the table rows, one invoice per row.
    rows_html = ""
    for invoice in invoices:
        problem_list = get_problem_list(invoice["problem_fields"])
        fields = invoice["fields"]

        # "Why held" column: plain-English list of problem fields.
        why_held_html = f"<td>{build_why_held_html(problem_list, invoice['problem_reasons'])}</td>"

        # "Waiting since" column: the created_at timestamp, escaped.
        waiting_since_text = html.escape(str(invoice["created_at"]))
        waiting_since_html = f"<td>{waiting_since_text}</td>"

        # Vendor cell.
        if invoice["vendor"] is None:
            vendor_value_html = build_missing_html()
        else:
            vendor_value_html = html.escape(str(invoice["vendor"]))
        vendor_html = build_field_cell(
            "vendor", vendor_value_html, fields["vendor"]["confidence"], problem_list
        )

        # Date cell.
        if invoice["invoice_date"] is None:
            date_value_html = build_missing_html()
        else:
            date_value_html = html.escape(str(invoice["invoice_date"]))
        date_html = build_field_cell("date", date_value_html, fields["date"]["confidence"], problem_list)

        # Amount cell: bold, with the currency shown next to it.
        amount_dollars = format_cents(invoice["amount_cents"])
        if amount_dollars is None:
            amount_value_html = build_missing_html()
        else:
            if invoice["currency"] is None:
                currency_text = ""
            else:
                currency_text = html.escape(str(invoice["currency"]))
            amount_value_html = f"<b>{html.escape(amount_dollars)} {currency_text}</b>"
        amount_html = build_field_cell(
            "amount", amount_value_html, fields["amount"]["confidence"], problem_list
        )

        # Tax cell. If tax_cents is NULL, show "unknown", not 0.
        tax_dollars = format_cents(invoice["tax_cents"])
        if tax_dollars is None:
            tax_value_html = build_missing_html()
        else:
            tax_value_html = html.escape(tax_dollars)
        tax_html = build_field_cell("tax", tax_value_html, fields["tax"]["confidence"], problem_list)

        # Currency cell.
        if invoice["currency"] is None:
            currency_value_html = build_missing_html()
        else:
            currency_value_html = html.escape(str(invoice["currency"]))
        currency_html = build_field_cell(
            "currency", currency_value_html, fields["currency"]["confidence"], problem_list
        )

        # Category cell.
        if invoice["category"] is None:
            category_value_html = build_missing_html()
        else:
            category_value_html = html.escape(str(invoice["category"]))
        category_html = build_field_cell(
            "category", category_value_html, fields["category"]["confidence"], problem_list
        )

        # Source file cell. Plain metadata, not a gated field, so it never
        # gets the problem-field highlight.
        source_file_text = html.escape(str(invoice["source_file"]))
        source_file_html = f"<td>{source_file_text}</td>"

        # Actions cell: Approve and Decline buttons.
        actions_html = build_actions_cell(invoice["ledger_id"])

        row_html = (
            "<tr>"
            + why_held_html
            + waiting_since_html
            + vendor_html
            + date_html
            + amount_html
            + tax_html
            + currency_html
            + category_html
            + source_file_html
            + actions_html
            + "</tr>"
        )

        rows_html += row_html

    table_html = (
        "<table>"
        "<tr>"
        "<th>Why held</th><th>Waiting since</th><th>Vendor</th><th>Date</th>"
        "<th>Amount</th><th>Tax</th><th>Currency</th><th>Category</th><th>Source File</th>"
        "<th>Actions</th>"
        "</tr>"
        + rows_html
        + "</table>"
    )

    return HTMLResponse(build_page(table_html, len(invoices), msg))
