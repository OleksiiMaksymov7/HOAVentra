# Example configuration

These files show what an initialized project's `.factory/config/` looks like. They are
illustrations: do not copy them into a project. `/factory-init` (or `factory install` followed by
`factory bind` and `factory policy set-mode`) creates the real ones, validated against `../schemas/`.

| File | Shows |
|---|---|
| `factory.json` | versions, initialization record, project kind, one recorded decision |
| `policy.json` | mode `autonomous-development` approved by a person, the fourteen permissions, eight gates, budgets, completion and sync settings, the model routing table, and one scoped, time-limited grant (deployment to `staging`) |
| `bindings.json` | a GitHub repository bound together with an Azure DevOps tracker: the two bindings are independent |

Not shown: `mappings.json`. The tracker workflow mapping is derived from the tracker's own types,
states and transitions by `factory tracker discover` and `factory tracker map propose`, and approved by
a person; it is never written by hand.

No file in `.factory/config/` ever contains a credential. Names such as `OWNER`, `REPO`, `ORG` and
`PROJECT` are placeholders.
