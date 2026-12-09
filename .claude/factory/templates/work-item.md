# Work item content checklist

The factory stores work items in `.factory/state/items/` and mirrors them to the tracker. This
checklist is what a complete item contains; fill it through `factory item new|set|ac|link`.

| Field | Content | Required for ready |
|---|---|---|
| type | epic, feature, story, task, bug, debt, spike | yes |
| title | the outcome, not the activity ("Customers can export orders as CSV") | yes |
| problem | who is affected and what value the change brings | yes |
| context | what exists today, links to code and documents | no |
| scope | what is included | yes |
| non_goals | what is excluded ("None identified" if so) | yes |
| actors | who uses or is affected | yes |
| scenarios | main, alternate and failure flows | recommended |
| acceptance criteria | observable, testable, three to eight | yes |
| business_rules | limits, calculations, wording | when they exist |
| nfr | non-functional requirements with numbers | when they exist |
| data_api_effects | data, migration, interface and compatibility effects | when they exist |
| design_refs, spec_refs | links to design and specification | when they exist |
| implementation_outline | components, order of work, risks | before implementation |
| test_plan | levels that apply and how each criterion is proven | yes |
| definition_of_done | what must be true beyond the criteria (docs, migration run, flag removed) | yes |
| parent, depends_on, related | hierarchy and dependencies; `dependencies_reviewed=true` | yes (review) |
| owner, priority, estimate, milestone, iteration | only from the person or the tracker | no |
| open_questions | must be empty before ready | yes (empty) |
| tracker fields | required custom fields of the bound tracker | when the tracker requires them |

## Default Definition of Done

- every acceptance criterion has passing evidence on the delivered commit;
- all applicable test levels pass; regression suite passes;
- independent review passed; no open blocker, critical or high finding;
- documentation and release notes updated where behaviour changed;
- final acceptance recorded; merged through a pull request; tracker shows the final state.
