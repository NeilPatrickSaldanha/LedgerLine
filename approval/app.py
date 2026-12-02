import html

from fastapi import FastAPI, Form
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from approval.fix_form import CATEGORY_LIST, validate_fix_form
from approval.files import resolve_invoice_file
from approval.gate import THRESHOLD
from approval.ui import badge, local_time, page
from db.ledger import (
    approve_invoice,
    decline_invoice,
    fix_invoice,
    get_action_history,
    get_last_action,
    get_pending_invoices,
    get_stored_path,
    init_db,
)

app = FastAPI()

# Make sure the ledger tables exist as soon as the app starts.
init_db()

# Fixed message texts and banner colors. We never print the msg from the URL
# directly; we only use it to pick one of these.
MESSAGES = {
    "approved": ("Approved!", "green"),
    "declined": ("Declined.", "red"),
    "already_handled": ("This invoice was already handled.", "amber"),
    "fixed": ("Fixed. Check it, then press Approve when you are ready.", "green"),
    "nochange": ("Nothing was changed.", "amber"),
    "already_decided": ("This invoice was already decided, so it can't be fixed.", "amber"),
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


def get_message(msg):
    # Pick a known message for page(), or None for anything else.
    if msg not in MESSAGES:
        return None
    return MESSAGES[msg]


def build_missing_html():
    # Italic grey "unknown" for a value we do not have.
    return '<span class="unknown">unknown</span>'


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
        currency_text = " " + html.escape(str(currency))
    return f"{html.escape(amount_dollars)}{currency_text}"


def build_action_badge(action):
    # Colored badge for an action: Approved green, Fixed blue, else Declined red.
    if action == "approved":
        return badge("Approved", "green")
    if action == "fixed":
        return badge("Fixed", "blue")
    return badge("Declined", "red")


def build_source_badge(extraction_source, source_file):
    # Digital / Scan / Photo badge. "digital" means the PDF had real text.
    # Anything else was read by the vision model: a photo file is "Photo",
    # a scanned PDF is "Scan".
    if extraction_source == "digital":
        return badge("Digital", "green")

    file_name = str(source_file).lower()
    if file_name.endswith((".jpg", ".jpeg", ".png", ".heic")):
        return badge("Photo", "amber")
    return badge("Scan", "amber")


def build_confidence_html(confidence):
    # "xx% sure" in muted text. Under the gate threshold it turns red.
    percent = round(confidence * 100)
    css_class = "muted small"
    if confidence < THRESHOLD:
        css_class = "low small"
    return f"<div class='{css_class}'>{percent}% sure</div>"


def build_why_held_html(problem_list, problem_reasons_text):
    # The amber "Why held" box, one bullet per reason. Reasons came from the
    # database, so each one is escaped. Older rows have no saved reasons, so
    # we fall back to the problem field names in plain words.
    bullets_html = ""
    if problem_reasons_text:
        for reason in problem_reasons_text.split("\n"):
            bullets_html += f"<li>{html.escape(reason)}</li>"
    else:
        for field_name in problem_list:
            bullets_html += f"<li>{html.escape(field_display_name(field_name))}</li>"

    if bullets_html == "":
        return ""
    return f"<div class='why-box'><b>Why held</b><ul>{bullets_html}</ul></div>"


def build_grid_cell(field_name, label, value_html, confidence, problem_list):
    # One small box in the field grid: label, value, "xx% sure".
    # value_html must already be escaped by the caller.
    css_class = "cell"
    if field_name in problem_list:
        css_class = "cell flagged"
    return (
        f"<div class='{css_class}'>"
        f"<div class='cell-label'>{html.escape(label)}</div>"
        f"<div class='cell-value'>{value_html}</div>"
        f"{build_confidence_html(confidence)}"
        "</div>"
    )


def build_last_action_bar():
    # The slim "Last action" bar. Every value is escaped.
    last_action = get_last_action()

    if last_action is None:
        return (
            "<div class='last-bar'><span class='muted'>No actions yet.</span>"
            "<span class='spacer'><a href='/history'>View previous actions →</a></span></div>"
        )

    details_html = ""
    if last_action.get("details"):
        details_html = f"<span class='muted small'>{html.escape(str(last_action['details']))}</span>"

    return (
        "<div class='last-bar'>"
        "<span class='muted'>Last action:</span>"
        f"<b>{build_vendor_html(last_action['vendor'])}</b>"
        f"<span>{build_amount_html(last_action['amount_cents'], last_action['currency'])}</span>"
        f"{build_action_badge(last_action['action'])}"
        f"<span class='muted'>{local_time(last_action['created_at'])}</span>"
        f"{details_html}"
        "<span class='spacer'><a href='/history'>View previous actions →</a></span>"
        "</div>"
    )


def build_button_row(ledger_id):
    # Approve and Decline are small forms that POST to their routes.
    # Fix is a plain link to the Fix page (GET), so it is not a form.
    ledger_id_text = html.escape(str(ledger_id))
    return (
        "<div class='button-row'>"
        f"<form method='post' action='/approve/{ledger_id_text}'>"
        "<button class='btn btn-green' type='submit'>Approve</button></form>"
        f"<a class='btn btn-blue' href='/fix/{ledger_id_text}'>Fix</a>"
        f"<form method='post' action='/decline/{ledger_id_text}'>"
        "<button class='btn btn-red' type='submit'>Decline</button></form>"
        "</div>"
    )


def build_invoice_card(invoice):
    # One card for one pending invoice. Every database value is escaped.
    problem_list = get_problem_list(invoice["problem_fields"])
    fields = invoice["fields"]

    # Header: vendor on the left, amount + currency on the right. A flagged
    # field gets a light red background.
    vendor_class = "header-box"
    if "vendor" in problem_list:
        vendor_class = "header-box flagged"
    amount_class = "header-box amount"
    if "amount" in problem_list:
        amount_class = "header-box amount flagged"

    header_html = (
        "<div class='card-header'>"
        f"<div class='{vendor_class}'>"
        f"<div class='vendor-name'>{build_vendor_html(invoice['vendor'])}</div>"
        f"{build_confidence_html(fields['vendor']['confidence'])}</div>"
        f"<div class='{amount_class}'>"
        f"<div>{build_amount_html(invoice['amount_cents'], invoice['currency'])}</div>"
        f"{build_confidence_html(fields['amount']['confidence'])}"
        f"<div>{build_source_badge(invoice['extraction_source'], invoice['source_file'])}</div></div>"
        "</div>"
    )

    # Grid of the other fields: date, tax, currency, category.
    if invoice["invoice_date"] is None:
        date_html = build_missing_html()
    else:
        date_html = html.escape(str(invoice["invoice_date"]))

    # If tax_cents is NULL show "unknown", never 0.
    tax_dollars = format_cents(invoice["tax_cents"])
    if tax_dollars is None:
        tax_html = build_missing_html()
    else:
        tax_html = html.escape(tax_dollars)

    if invoice["currency"] is None:
        currency_html = build_missing_html()
    else:
        currency_html = html.escape(str(invoice["currency"]))

    if invoice["category"] is None:
        category_html = build_missing_html()
    else:
        category_html = html.escape(str(invoice["category"]))

    grid_html = (
        "<div class='grid'>"
        + build_grid_cell("date", "Date", date_html, fields["date"]["confidence"], problem_list)
        + build_grid_cell("tax", "Tax", tax_html, fields["tax"]["confidence"], problem_list)
        + build_grid_cell("currency", "Currency", currency_html, fields["currency"]["confidence"], problem_list)
        + build_grid_cell("category", "Category", category_html, fields["category"]["confidence"], problem_list)
        + "</div>"
    )

    # Muted line: source file name, a "View invoice" link (only if the file
    # was saved), and when it started waiting.
    link_html = ""
    if invoice["stored_path"]:
        link_html = (
            f" · <a class='file-link' href='/file/{html.escape(str(invoice['ledger_id']))}' "
            "target='_blank' rel='noopener'>View invoice</a>"
        )
    meta_html = (
        "<div class='meta'>"
        f"{html.escape(str(invoice['source_file']))}{link_html} · Waiting since {local_time(invoice['created_at'])}"
        "</div>"
    )

    return (
        "<div class='card'>"
        + header_html
        + grid_html
        + build_why_held_html(problem_list, invoice["problem_reasons"])
        + meta_html
        + build_button_row(invoice["ledger_id"])
        + "</div>"
    )


@app.get("/history", response_class=HTMLResponse)
def history():
    actions = get_action_history()

    if len(actions) == 1:
        subtitle = "1 action, newest first"
    else:
        subtitle = f"{len(actions)} actions, newest first"

    if len(actions) == 0:
        body_html = "<div class='empty-card'>No actions yet.</div>"
    else:
        # One table row per action. Every database value is escaped. If the
        # action has details (old -> new), they show in muted text under the vendor.
        rows_html = ""
        for action in actions:
            details_html = ""
            if action.get("details"):
                details_html = f"<div class='muted small'>{html.escape(str(action['details']))}</div>"

            # The vendor name opens the PDF in a new tab, if a file was saved.
            vendor_html = build_vendor_html(action["vendor"])
            if action["stored_path"]:
                vendor_html = (
                    f"<a class='file-link' href='/file/{html.escape(str(action['ledger_id']))}' "
                    f"target='_blank' rel='noopener'>{vendor_html}</a>"
                )

            rows_html += (
                "<tr>"
                f"<td>{local_time(action['created_at'])}</td>"
                f"<td>#{html.escape(str(action['ledger_id']))}</td>"
                f"<td><b>{vendor_html}</b>{details_html}</td>"
                f"<td>{build_amount_html(action['amount_cents'], action['currency'])}</td>"
                f"<td>{build_action_badge(action['action'])}</td>"
                "</tr>"
            )

        body_html = (
            "<table>"
            "<tr class='head-row'><th>Time</th><th>Invoice</th><th>Vendor</th><th>Amount</th><th>Action</th></tr>"
            + rows_html
            + "</table>"
        )

    body_html = (
        "<div class='page-title'>Previous actions</div>"
        f"<div class='page-subtitle'>{subtitle}</div>"
        + body_html
    )
    return HTMLResponse(page("History", "history", body_html))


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

    if len(invoices) == 1:
        subtitle = "1 invoice waiting, oldest first"
    else:
        subtitle = f"{len(invoices)} invoices waiting, oldest first"

    body_html = (
        "<div class='page-title'>Invoices waiting for review</div>"
        f"<div class='page-subtitle'>{subtitle}</div>"
        + build_last_action_bar()
    )

    # Empty state, or one card per invoice (oldest first).
    if len(invoices) == 0:
        body_html += "<div class='empty-card'>All caught up. Nothing is waiting for review.</div>"
    else:
        for invoice in invoices:
            body_html += build_invoice_card(invoice)

    return HTMLResponse(page("Pending", "pending", body_html, get_message(msg)))


def find_pending_invoice(ledger_id):
    # Look for this invoice among the pending ones. None if it is not pending.
    for invoice in get_pending_invoices():
        if invoice["ledger_id"] == ledger_id:
            return invoice
    return None


def current_form_values(invoice):
    # The invoice's saved values as the text shown in the Fix form boxes.
    # Unknown values become an empty box (tax blank means unknown).
    values = {}
    values["vendor"] = invoice["vendor"] or ""
    values["date"] = invoice["invoice_date"] or ""
    values["amount"] = format_cents(invoice["amount_cents"]) or ""
    values["tax"] = format_cents(invoice["tax_cents"]) or ""
    values["currency"] = invoice["currency"] or ""
    values["category"] = invoice["category"] or ""
    return values


def build_text_field(field_name, label, values, errors, hint=""):
    # One labeled text box, with its red error text underneath if any.
    # Everything shown is escaped.
    css_class = "form-field"
    error_html = ""
    if field_name in errors:
        css_class = "form-field has-error"
        error_html = f"<div class='error-text'>{html.escape(errors[field_name])}</div>"

    hint_html = ""
    if hint != "":
        hint_html = f"<div class='form-hint'>{html.escape(hint)}</div>"

    return (
        f"<div class='{css_class}'>"
        f"<label for='{field_name}'>{html.escape(label)}</label>"
        f"<input type='text' id='{field_name}' name='{field_name}' value='{html.escape(values[field_name], quote=True)}'>"
        f"{hint_html}{error_html}</div>"
    )


def build_category_field(values, errors):
    # The category dropdown. The current value is pre-selected.
    options_html = "<option value=''>Choose a category</option>"
    for category in CATEGORY_LIST:
        selected = ""
        if category == values["category"]:
            selected = " selected"
        options_html += f"<option value='{html.escape(category, quote=True)}'{selected}>{html.escape(category)}</option>"

    css_class = "form-field"
    error_html = ""
    if "category" in errors:
        css_class = "form-field has-error"
        error_html = f"<div class='error-text'>{html.escape(errors['category'])}</div>"

    return (
        f"<div class='{css_class}'>"
        "<label for='category'>Category</label>"
        f"<select id='category' name='category'>{options_html}</select>"
        f"{error_html}</div>"
    )


def build_fix_page(invoice, values, errors):
    # The whole Fix page: a card with the form, built with page().
    ledger_id_text = html.escape(str(invoice["ledger_id"]))

    form_html = (
        f"<form method='post' action='/fix/{ledger_id_text}'>"
        + build_text_field("vendor", "Vendor", values, errors)
        + build_text_field("date", "Date", values, errors, "Format: YYYY-MM-DD")
        + build_text_field("amount", "Amount", values, errors)
        + build_text_field("tax", "Tax", values, errors, "Leave blank if unknown")
        + build_text_field("currency", "Currency", values, errors, "3 letters, like CAD")
        + build_category_field(values, errors)
        + "<div class='button-row'>"
        "<button class='btn btn-blue' type='submit'>Save</button>"
        "<a class='cancel-link' href='/pending'>Cancel</a>"
        "</div></form>"
    )

    body_html = (
        f"<div class='page-title'>Fix invoice #{ledger_id_text}</div>"
        f"<div class='page-subtitle'>{html.escape(str(invoice['source_file']))} · "
        "Saving corrects the values. The invoice stays pending until you approve it.</div>"
        f"<div class='card'>{form_html}</div>"
    )
    return page("Fix invoice", "pending", body_html)


@app.get("/fix/{ledger_id}", response_class=HTMLResponse)
def fix_show(ledger_id: int):
    # Show the form with the current values. Only pending invoices can be fixed.
    invoice = find_pending_invoice(ledger_id)
    if invoice is None:
        return RedirectResponse("/pending?msg=already_decided", status_code=303)
    return HTMLResponse(build_fix_page(invoice, current_form_values(invoice), {}))


@app.post("/fix/{ledger_id}")
def fix_save(
    ledger_id: int,
    vendor: str = Form(""),
    date: str = Form(""),
    amount: str = Form(""),
    tax: str = Form(""),
    currency: str = Form(""),
    category: str = Form(""),
):
    # Only pending invoices can be fixed.
    invoice = find_pending_invoice(ledger_id)
    if invoice is None:
        return RedirectResponse("/pending?msg=already_decided", status_code=303)

    # Check what was typed. On errors, show the form again with the typed
    # values kept and the messages under the boxes.
    typed = {
        "vendor": vendor, "date": date, "amount": amount,
        "tax": tax, "currency": currency, "category": category,
    }
    clean_values, errors = validate_fix_form(typed)
    if len(errors) > 0:
        return HTMLResponse(build_fix_page(invoice, typed, errors))

    # Save. True means something changed; False means nothing did.
    if fix_invoice(ledger_id, clean_values):
        return RedirectResponse("/pending?msg=fixed", status_code=303)
    return RedirectResponse("/pending?msg=nochange", status_code=303)


@app.get("/file/{ledger_id}")
def show_file(ledger_id: int):
    # Look the path up by id (the browser never sends a path), check it is
    # safe, and show the PDF inline in the browser.
    stored_path = get_stored_path(ledger_id)
    real_path = resolve_invoice_file(stored_path)

    if real_path is None:
        body_html = (
            "<div class='empty-card'>File not found.</div>"
        )
        return HTMLResponse(page("File not found", "pending", body_html), status_code=404)

    return FileResponse(real_path, media_type="application/pdf")
