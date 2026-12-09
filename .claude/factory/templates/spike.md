# Spike content checklist

A spike buys knowledge for a decision. It is time-boxed and ends with an answer, not with
production code. Create with `factory item new --type spike --title "<the question>"`, then fill:

| Field | Content |
|---|---|
| question | the one question to answer, and the decision that depends on it |
| timebox | the maximum effort before reporting back, whatever the state |
| deliverable | the form of the answer: recommendation, comparison, measurement, prototype to discard |

```
factory item set <KEY> --spike question="..." --spike timebox="..." --spike deliverable="..."
```

Acceptance criteria for a spike describe the answer: "the note states whether X supports Y, with
evidence"; "the comparison covers criteria A, B and C".

## Result note

- Question:
- Answer (one paragraph):
- Evidence: <sources with dates and versions, measurements, code read>
- Confidence: high | medium | low, and why
- Options and recommendation:
- What remains unknown:
- Follow-up items proposed:

Prototype code written during a spike stays on its branch and is not merged; the follow-up item
implements properly.
