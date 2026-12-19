# Kannada (kn) translation status — D11 / P1.2

> **Status: written but NOT reviewed by a native speaker.** All `kn` strings
> below are first drafts or placeholders. Do not present them to real users
> as reviewed translations. Hindi lines have had the same caveat.

## What is done

Real Kannada question templates were written for these interview slots in
`ai/interview.py` (all still marked for native-speaker review):

- `other_digital` — other apps / card sales
- `supplier_credit_days` — do suppliers give credit, for how many days
- `supplier_dues` — total the merchant owes suppliers
- `monthly_instalment` — total monthly EMI (was already Kannada)
- plus the pre-existing `monthly_sales`, `cash_sales`, `inventory_purchases`,
  `rent` templates

Hindi lines for `supplier_dues` and `receivables` were rewritten so the
direction of the obligation is unambiguous (merchant owes suppliers /
customers owe the merchant).

## What is NOT done — English placeholders remain

These `kn` templates are still English text, explicitly marked
`TODO-kn: English placeholder pending native review`:

- `wages`, `utilities`, `receivables`, `existing_debt`, `loan_purpose`,
  `requested_amount`
- `CONFIRM_TEMPLATES["kn"]` (the "You said ₹X, correct?" prompt)
- `CLARIFY_TEMPLATES["kn"][*]` — the P1.2 evidence-worded clarify questions
  all reuse the verified generic `cash_sales` kn template with `# TODO-kn`
  comments; type-specific Kannada wording is still pending

## Why they are not translated yet

During the D11 pass the agent's generation of novel Kannada sentences proved
unreliable: repeated attempts produced corrupted output — ASCII leakage
(literal "Scaling" tokens), truncated strings, and malformed dict literals
that briefly broke `ai/interview.py` (repaired; tests are green). Earlier
Kannada strings in the same file generated cleanly, so this appears to be an
intermittent generation failure rather than a missing capability in principle,
but it cannot be trusted for the remaining lines without a verification pass.

Shipping unverified machine-generated Kannada to merchants would be worse
than an honest English fallback, so the placeholders stay until either:

1. a native Kannada speaker reviews/writes the remaining lines, or
2. generation is retried with per-line verification (read-back check that the
   emitted string contains only Kannada/ASCII-punctuation codepoints).

## Review checklist for the native reviewer

- [ ] Verify the 5 new kn templates above are grammatical and use the
      correct formal register for a merchant interview.
- [ ] Write/verify the 6 remaining kn templates + the confirm prompt.
- [ ] Verify hi lines for `supplier_dues` / `receivables` read as intended.
- [ ] Confirm `bill_reader.py` / document-side strings if any kn text exists.
