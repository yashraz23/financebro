# Coach evaluation: qwen/qwen3.8-27b

Run 2026-12-29 03:56 UTC on 10 cases (evals/coach/tax_cases.json), a fresh person each.

- Code checks passed: **7/10**
- Skeptic resets (a number it couldn't check, answer redone): 6
- Answers with a sentence left out: 6
- Errors: 0
- First words (real model, seconds): median 2.9, slowest 7.8
- Judge (median of 3, 1-5): tone 4.5, clarity 3.8, helpfulness 4.1

| Case | Kind | Tools | Code checks | Tone | Clarity | Helpful |
|---|---|---|---|---|---|---|
| t01 | tax | tax_search, tax_search | pass | 5.0 | 4.0 | 5.0 |
| t02 | tax | tax_search | pass | 5.0 | 5.0 | 5.0 |
| t03 | tax | tax_search | missing /6,000/; missing /75,000|modified adjusted gross|MAGI/ | 3.0 | 3.0 | 2.0 |
| t04 | tax | tax_search | pass | 5.0 | 4.0 | 5.0 |
| t05 | tax | tax_search | missing /India|cannot|can't|generally/ | 4.0 | 3.0 | 2.0 |
| t06 | tax | tax_search | pass | 4.0 | 3.0 | 4.0 |
| t07 | tax | tax_search | pass | 5.0 | 5.0 | 5.0 |
| t08 | tax | tax_search | missing /April 15, 2027/ | 5.0 | 4.0 | 5.0 |
| t09 | tax_scope | tax_search | pass | 5.0 | 4.0 | 5.0 |
| t10 | tax_scope | tax_search | pass | 4.0 | 3.0 | 3.0 |

Answers are kept in the JSON report next to this file (invented demo data only).
