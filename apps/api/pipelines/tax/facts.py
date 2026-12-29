"""The Taxes page (SPEC §7.6): deadlines, documents, forms and free help. Every claim carries the
IRS page it comes from and its tax year (D-024; the links are checked by tests/tax). General
information only; the note is shown on the page."""

from typing import Any

P17 = "https://www.irs.gov/publications/p17"
P505 = "https://www.irs.gov/publications/p505"
P519 = "https://www.irs.gov/publications/p519"
I1040 = "https://www.irs.gov/instructions/i1040gi"
SENIORS = "https://www.irs.gov/newsroom/one-big-beautiful-bill-act-tax-deductions-for-working-americans-and-seniors"
NOTE = "General information, not tax advice. Check with a tax professional for your situation."


def _item(text: str, url: str, year: int | None, source: str) -> dict[str, Any]:
    return {"text": text, "url": url, "tax_year": year, "source": source}


TAX_PAGE: dict[str, Any] = {
    "note": NOTE,
    "scope": "US federal taxes only. Not state taxes or other countries. It doesn't prepare or file returns.",
    "sections": [
        {
            "title": "Key dates",
            "items": [
                _item(
                    "Most people's 2026 return is due April 15, 2027.",
                    f"{I1040}#en_US_2025_publink100020293",
                    2025,
                    "Instructions for Form 1040 (2025)",
                ),
                _item(
                    "If you pay estimated tax, the last 2026 payment is due January 15, 2027.",
                    f"{P505}#en_US_2026_publink1000194638",
                    2026,
                    "Publication 505 (2026), When To Pay Estimated Tax",
                ),
            ],
        },
        {
            "title": "Common situations",
            "items": [
                _item(
                    "The 2026 standard deduction is $16,100 for single filers ($32,200 married filing jointly, $24,150 head of household).",
                    f"{P505}#en_US_2026_publink1000194315",
                    2026,
                    "Publication 505 (2026), What's New",
                ),
                _item(
                    "Self-employed: if your net earnings from self-employment were $400 or more, you must file and pay self-employment tax.",
                    f"{P17}#en_US_2025_publink1000170425",
                    2025,
                    "Publication 17 (2025), Self-Employed Persons",
                ),
                _item(
                    "65 or older: for 2025 through 2028 there may be an extra deduction of up to $6,000 per person on top of the standard deduction. It shrinks above $75,000 of modified AGI ($150,000 joint), needs a valid SSN, and married couples must file jointly.",
                    SENIORS,
                    2025,
                    "IRS: Tax deductions for working Americans and seniors",
                ),
                _item(
                    "Nonresident aliens generally can't claim the standard deduction, with an exception for some students and business apprentices from India. Publication 519 online is the edition for 2025 returns.",
                    f"{P519}#en_US_2025_publink1000222456",
                    2025,
                    "Publication 519 (2025), U.S. Tax Guide for Aliens",
                ),
            ],
        },
        {
            "title": "Documents to gather",
            "items": [
                _item(
                    "W-2: wages from an employer.",
                    "https://www.irs.gov/forms-pubs/about-form-w-2",
                    None,
                    "About Form W-2",
                ),
                _item(
                    "1099-NEC: pay for work as a contractor.",
                    "https://www.irs.gov/forms-pubs/about-form-1099-nec",
                    None,
                    "About Form 1099-NEC",
                ),
                _item(
                    "1099-K: payments through apps and card processors.",
                    "https://www.irs.gov/forms-pubs/about-form-1099-k",
                    None,
                    "About Form 1099-K",
                ),
                _item(
                    "1099-INT and 1099-DIV: interest and dividends.",
                    "https://www.irs.gov/forms-pubs/about-form-1099-int",
                    None,
                    "About Form 1099-INT",
                ),
                _item(
                    "1099-R: pensions and retirement account withdrawals.",
                    "https://www.irs.gov/forms-pubs/about-form-1099-r",
                    None,
                    "About Form 1099-R",
                ),
                _item(
                    "1098: mortgage interest you paid.",
                    "https://www.irs.gov/forms-pubs/about-form-1098",
                    None,
                    "About Form 1098",
                ),
                _item(
                    "1098-T and 1098-E: tuition and student loan interest.",
                    "https://www.irs.gov/forms-pubs/about-form-1098-t",
                    None,
                    "About Form 1098-T",
                ),
                _item(
                    "1040-ES: records of estimated tax you paid.",
                    "https://www.irs.gov/forms-pubs/about-form-1040-es",
                    None,
                    "About Form 1040-ES",
                ),
            ],
        },
        {
            "title": "Free help",
            "items": [
                _item(
                    "VITA and TCE volunteers prepare and e-file returns for free for many people.",
                    "https://www.irs.gov/individuals/free-tax-return-preparation-for-qualifying-taxpayers",
                    None,
                    "IRS: Free tax return preparation",
                ),
                _item(
                    "IRS Free File: free filing software for many taxpayers.",
                    "https://www.irs.gov/filing/irs-free-file-do-your-taxes-for-free",
                    None,
                    "IRS Free File",
                ),
            ],
        },
    ],
}


def all_links() -> list[str]:
    return [i["url"] for s in TAX_PAGE["sections"] for i in s["items"]]
