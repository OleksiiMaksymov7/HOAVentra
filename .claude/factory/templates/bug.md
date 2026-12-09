# Bug content checklist

A bug is behaviour that contradicts an approved requirement or an obvious expectation. Create with
`factory item new --type bug --title "<what is wrong, where>"`, then fill:

| Field | Content |
|---|---|
| reproduction | numbered steps from a known state, with data used |
| expected | what should happen, with the requirement or rule it comes from |
| actual | what happens instead, with the exact message or screenshot reference |
| environment | version or commit, environment, browser or device, account role |
| impact | who is affected, how often, workaround, data at risk |

```
factory item set <KEY> --bug reproduction="..." --bug expected="..." --bug actual="..." \
  --bug environment="..." --bug impact="..."
```

Also required: scope (the fix only), non-goals, acceptance criteria (at least: the reproduction no
longer fails; a regression test covers it), test plan, Definition of Done.

Rules:

- Reproduce before fixing. Not reproducible: make it a spike with the question "under which
  conditions does this occur".
- Find the cause, not only the symptom; state it in the implementation outline.
- The regression test must fail on the commit before the fix.
- Severity and priority come from the person or the tracker; propose, do not decide.
- Security bugs: keep details out of public trackers; follow the project's disclosure process.
