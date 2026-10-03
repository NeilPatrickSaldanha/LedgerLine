import html

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from db.ledger import get_pending_invoices, init_db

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
"""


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


def build_why_held_html(problem_list):
    # List the problem fields in plain words, like "Amount, Tax".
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


def build_page(body_html, invoice_count):
    # Wrap the page content with the title, subtitle, and style block.
    if invoice_count == 1:
        subtitle = "1 invoice waiting, oldest first"
    else:
        subtitle = f"{invoice_count} invoices waiting, oldest first"

    return (
        "<!doctype html><html><head>"
        "<meta charset='utf-8'>"
        f"<style>{PAGE_STYLE}</style>"
        "</head><body>"
        "<div class='page-title'>Invoices waiting for review</div>"
        f"<div class='page-subtitle'>{subtitle}</div>"
        + body_html
        + "</body></html>"
    )


@app.get("/pending", response_class=HTMLResponse)
def pending():
    invoices = get_pending_invoices()

    if len(invoices) == 0:
        empty_html = "<div class='empty-box'>Nothing waiting for review.</div>"
        return HTMLResponse(build_page(empty_html, 0))

    # Build the table rows, one invoice per row.
    rows_html = ""
    for invoice in invoices:
        problem_list = get_problem_list(invoice["problem_fields"])
        fields = invoice["fields"]

        # "Why held" column: plain-English list of problem fields.
        why_held_html = f"<td>{build_why_held_html(problem_list)}</td>"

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
            + "</tr>"
        )

        rows_html += row_html

    table_html = (
        "<table>"
        "<tr>"
        "<th>Why held</th><th>Waiting since</th><th>Vendor</th><th>Date</th>"
        "<th>Amount</th><th>Tax</th><th>Currency</th><th>Category</th><th>Source File</th>"
        "</tr>"
        + rows_html
        + "</table>"
    )

    return HTMLResponse(build_page(table_html, len(invoices)))
