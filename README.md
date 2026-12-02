# LedgerLine

A local-first invoice and receipt processor that extracts fields with an LLM, checks them with code, and asks a human to approve.

## Known limitations

Wrong-but-real dates are not caught by the automatic checks. If the model picks a date that really appears on the page but is the wrong one (for example the due date instead of the issue date), the quote and the value agree, so the checks pass. Only a human review catches this.
