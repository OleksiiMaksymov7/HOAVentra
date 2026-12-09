# Workflow: new product

Goal: from an idea to an approved, buildable baseline: brief, MVP requirements, architecture,
design direction, test strategy, delivery plan, and an initial backlog. Stop at each approval.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Understand the idea

The product goal is required; a name is not. Ask for the goal, intended users, a description, and
any existing documents or designs. If only a broad domain is given, propose two or three focused
end-to-end product scopes with a recommended first audience and workflow, and let the person choose.
Proceed in increments: purpose and users, then scope, then MVP, then the approved baseline.

Read everything the person provided. Extract: the problem, who has it, what they do today, the
desired outcome, constraints (time, budget, platform, compliance), and what success looks like.
Do not start with technology.

Ask the business questions that change the shape of the product, at most five at a time, each with
a recommended answer. Good questions: who is the first user, what is the one job the first version
must do, what is explicitly out, what data is sensitive, where must it run, what would make this fail.
Technical choices are yours; do not ask the person to make them unless cost, vendor or compliance
is involved.

Record what stays unconfirmed:
`factory config assumption --text "..." --impact "..." --validation "..."`.

## 2. Product brief

Delegate to `factory-product-analyst` with `templates/product-brief.md`. Use `factory-researcher` in
parallel for facts the brief depends on (market, competitors, regulation, platform limits), with
sources and dates, evidence kept apart from inference. When browsing is unavailable, state the gap
and proceed on approved assumptions. Review the result
yourself: every statement is either from the person, from a cited source, or marked as an assumption.

After the scope is approved, suggest names if useful; naming may be deferred. Offer logo creation
as an option and ask for visual preferences only if the person wants it. Branding never blocks
discovery.

## 3. MVP requirements

`templates/mvp-requirements.md`: capabilities, user scenarios, acceptance criteria per capability,
business rules, non-functional requirements with numbers, data, integrations, explicit non-goals,
and release slices. The MVP is the smallest set that delivers the stated outcome; move the rest
to "later" with a reason.

**Approval gate: requirements.** Present brief and requirements as one package with the open
questions on top. Record the outcome: `factory config decision --class business --title "MVP baseline" --decision "<approved as is | approved with changes: ...>" --by <name>`.

## 4. Architecture, design, test strategy, delivery plan

Propose a proportionate document set and consolidate small documents: brief, roles and journeys, MVP
requirements with acceptance criteria and non-functional requirements, architecture and decisions,
domain and data model, API contracts, design system, test strategy, delivery plan, operational notes.

Follow `architecture.md`. These run in parallel after the requirements are approved:

- `factory-architect`: stack, `templates/architecture.md`, ADRs from `templates/adr.md`;
- `factory-designer`: flows and `templates/design-system.html`;
- `factory-qa`: `templates/test-strategy.md`;
- `factory-security`: threat model section of the architecture;
- `factory-devops`: `templates/delivery-plan.md` (environments, pipeline, release, rollback).

**Approval gate: architecture and design direction.** A person approves both unless the policy
delegates the gate (`factory policy show`, `gates`). Record each significant decision:
`factory config decision --class architecture --title "..." --decision "..." --alternatives "..." --consequences "..." --by <name>`.

## 5. Initial backlog

Follow `work-items.md`: one epic per capability, features or stories under it, each small enough to
review in one sitting, ordered by dependency and value. The first items are the walking skeleton:
repository scaffold, CI, one thin end-to-end slice, deployment to the first environment.
Every item gets acceptance criteria now; detailed specification happens when the item is picked up.

## 6. Close initialization

`factory init complete --by <name> --kind new --docs-dir <folder>`; then report: documents written,
decisions and assumptions recorded, backlog created, and the first item recommended to start.

## Rules

- Never fabricate market data, user research or metrics. "Unknown" with a plan to find out is a
  valid entry.
- Documents state decisions and reasons, not marketing. Keep each to what a builder needs.
- If the person changes direction after an approval, update the documents and ask again.
