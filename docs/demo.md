# 2-minute demo script

Before recording: `docker compose up` (or the dev servers), open http://localhost:8080, browser
at about 1280 px wide, zoom 100%. Have these ready in the Ask box history: the Five9 question.
Total: about 2:00. Say the words in quotes; the rest is what to click.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:15 | **Holdings** | "This is a research desk built only from public SEC data. It reads Anson's latest 13F, the quarterly list of what the fund holds, and takes the top 15 positions. Each row shows the latest filing from that company and its tone." |
| 0:15–0:35 | Click **Five9** → Company page; click the **Deal Value** row to open its quote | "For every filing, an LLM writes a summary and pulls out the key numbers. The important part: code then checks every number against the filing text. Here, $325 million comes with the exact sentence from the 8-K. If the quote isn't in the filing, the field is flagged amber instead of shown as fact." |
| 0:35–0:50 | Point at the chart and the two tone badges | "Tone comes from two independent sources: the LLM, and FinBERT, a finance sentiment model running locally. When they disagree, it's flagged for a human rather than averaged away." |
| 0:50–1:10 | **Morning Brief** | "Every weekday at 6:30 the pipeline runs and writes this brief: what was filed since the previous business day, biggest positions first, with anything unverified or disputed at the top. It prints to PDF or goes out as email-ready HTML." |
| 1:10–1:35 | **Ask**: "How much did Five9 pay for Level AI?" → answer; then "What was Anson Funds' return this year?" | "Ask answers only from the filings, with quotes that are checked the same way. And when the filings don't contain the answer, it says 'Not found in the filings' instead of guessing." |
| 1:35–1:50 | **Ownership** | "For operations: every 13D and 13G the fund has filed, the reports required above 5% ownership, with the current stake and exits. 373 reports since 2013; the newer ones are read exactly from XML." |
| 1:50–2:00 | **Status** | "Runs, errors and cost are logged: about 2,400 tokens per filing, free on Groq's tier. 95% of extracted fields are backed by a verified quote; accuracy against hand labels is the next step." |

## If asked

- **Why an LLM at all?** Filings are unstructured text; rules can read the 8-K item codes (and agree with the LLM 96% of the time where they apply), but not the deal value or who was appointed.
- **What if the model makes something up?** The quote check catches it: the value's numbers must appear in a quote that exists in the filing. 8 of 157 fields failed and are shown as unverified.
- **Why Groq, not Claude?** Free tier for a prototype; every call goes through one interface (`desk/llm.py`), so the provider is a config change.
- **What's missing?** Accuracy against hand labels (M6), auth, a hosted deployment, transcripts and prices.
