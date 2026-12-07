# Evaluation

`python -m eval.run` prints label-free metrics from the database; `--ask` also runs the
question set in `ask_questions.json` (one LLM call per question, cached afterwards).

## Labels (M6, pending)

`labels.json` is a list of hand-labelled filings. Until it has entries, accuracy is reported
as "needs labels". Format:

```json
[
  {"accession": "0001193125-26-475778", "event_type": "M&A",
   "fields": {"deal_value": "$325.0 million", "counterparty": "Level AI"}}
]
```

Event types: M&A, Financing, Earnings/Guidance, Management change, Activism/Proxy,
Legal/Regulatory, Other. Field names are the ones the dashboard shows for that type.

## Ask question set

`ask_questions.json`: `expect` is a string the answer must contain (checked against the
filings by hand when the set was written), or `null` when the filings don't hold the answer
and the right reply is "Not found in the filings."
