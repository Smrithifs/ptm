<p align="center"><img src="docs/images/banner.jpg" alt="Udaan: your hustle, your credit, your udaan" width="100%"></p>

<h3 align="center">A lender helper platform that sees the business behind the QR code</h3>

<p align="center">
<a href="https://ilos6cadw8hmzmodoqboha.streamlit.app"><b>▶ Try the live demo</b></a>
· Voice in 4 languages · Reads handwritten khata · Every rupee labelled
</p>

---

## The problem

A shop can be busy on UPI all year and still be invisible to a lender.

- About **1.52 crore** of Paytm's 1.64 crore subscription merchants have no loan.
- SIDBI estimates a **₹30 lakh crore** MSME credit gap.
- In a 2026 Bengaluru study of 320 vendors and kirana owners, access to formal
  credit scored lowest of everything measured.

UPI shows money coming in. It does not show cash sales, supplier dues, udhaar or
profit. Those live in a handwritten khata and a pile of bills.

## The answer

**The merchant talks and shows. Udaan turns it into evidence. The lender decides.**

```mermaid
flowchart LR
    A[🎙️ Talk<br/>voice interview] --> C{Udaan<br/>cross-checks}
    B[📒 Show<br/>khata and bills] --> C
    P[📱 Payment data] --> C
    C --> D[Evidence file<br/>verified · on paper · only said]
    D --> E[🏦 Lender decides]
    E --> F[✅ Merchant accepts one offer]
```

## See it work

### It asks like a person, not a form

<table><tr>
<td width="50%" valign="top"><img src="docs/images/interview.jpg" alt="Voice interview"></td>
<td width="50%" valign="top">

- One question at a time, by voice or text
- **English, Hindi, Kannada and Tamil**
- Follows up when an answer and the records disagree
- "I don't know" is a valid answer

</td></tr></table>

### It reads the khata

<table><tr>
<td width="50%" valign="top">

- Handwritten cash book and stock register
- Supplier invoices and what is still due
- Stock received, sold and left
- The merchant checks each figure before it counts

</td>
<td width="50%" valign="top"><img src="docs/images/khata.jpg" alt="Stock register read from a khata page"></td>
</tr></table>

### It separates proof from claims

<table><tr>
<td width="50%" valign="top"><img src="docs/images/evidence.jpg" alt="Sales split by strength of evidence"></td>
<td width="50%" valign="top"><img src="docs/images/review.jpg" alt="Final review with next steps"></td>
</tr></table>

A stated ₹2,00,000 a month becomes **verified**, **backed by paper** and **not
yet proven**, with clear next steps for the rest. Udaan never says approve or
reject.

### The merchant stays in control

<img src="docs/images/offers.jpg" alt="Merchant accepts one offer" width="70%">

Accept one offer and the others close. A WhatsApp alert can be sent in the
merchant's language.

## What makes it different

| | Payment history alone | With Udaan |
|---|---|---|
| Sees | Money received digitally | Payments, cash book, bills and the merchant's answers |
| Cash-heavy shop | Looks small | Cash book shown as evidence |
| Supplier dues and udhaar | Not visible | Asked for and read |
| Lender gets | A transaction record | A sourced evidence file |

## Built to be trusted

- **A person decides.** No approve or reject, and no made-up credit score.
- **Traceable.** Each figure carries its source, method and period.
- **Explainable.** Cross-checks and repayment maths are rules, not a black box.
- **Consent first.** Recordings and photos go to AI only after the merchant
  switches it on.
- **Tested.** 179 automated tests pass.

## Business

The partner bank or NBFC lends and carries the risk. Paytm, as lending service
provider, earns a fee. The merchant pays nothing for the assessment.

| Target in 24 months | |
|---|---|
| Loans | 3 lakh |
| Disbursed (₹75,000 average) | ₹2,250 crore |
| Fee revenue (assumed 3%) | about ₹68 crore |

**Pilot:** 45 days, 500 merchants with no offer today. Success means at least
15% of completed files get a lender sanction.

## Under the hood

| Layer | Tools |
|---|---|
| App | Python, Streamlit, Pydantic, pandas |
| Reading khata and bills | Google Gemini |
| Speech | Sarvam AI, Gemini fallback, browser voices |
| Storage | SQLite, with an append-only evidence ledger and audit log |
| Sign-in and alerts | Google, mobile code (shown on screen in the demo), WhatsApp |

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Try it in two minutes

1. Open the [live demo](https://ilos6cadw8hmzmodoqboha.streamlit.app) and press
   **Start**.
2. Enter a mobile number and use the code shown on screen.
3. Use the business name `sri sai stores` to get its sample khata and invoice.
4. Answer a few questions, add both pages and read the final review.

## Run it yourself

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
streamlit run app.py --server.port 8510
```

Add `LLM_PROVIDER`, `LLM_API_KEY`, `SARVAM_API_KEY`, `ADMIN_ID` and
`ADMIN_PASSWORD` to `.env`. Without an AI key the app runs in offline demo mode.
Run `pytest` for the tests.

<sub>All merchants, payment data and documents in this demo are synthetic.
Merchant counts are as given in the challenge brief. Sources:
<a href="https://www.sidbi.in/blog/the-msme-credit-gap-in-india-what-does-the-data-say">SIDBI</a>,
<a href="https://icert.org.in/upi-driven-financial-empowerment-of-street-vendors-and-kirana-store-owners-in-bengaluru/">Bengaluru study</a>.</sub>
