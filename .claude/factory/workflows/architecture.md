# Workflow: stack, architecture, design system, test strategy

Goal: decisions a team can build on, each traceable to a requirement, each recorded.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Inputs

Approved requirements with non-functional numbers (load, latency, availability, data volume,
compliance, budget, team skills, deadline). If a number that drives a decision is missing, ask for
it or record an assumption with its impact. For an existing product: the audit report.

## 2. Technology selection (new product, or a new component)

1. Write the selection criteria first, weighted by the requirements: fitness for the problem, team
   familiarity, maturity and support horizon, licence, operating cost, hosting constraints, security
   posture, hiring market.
2. `factory-researcher` verifies current facts for two or three realistic candidates (versions,
   support status, licences, limits) with sources and dates.
3. `factory-architect` compares against the criteria and recommends. Prefer mainstream, well
   documented technology and the fewest moving parts that meet the numbers.
4. One ADR per choice from `templates/adr.md`: context, options, decision, consequences, and what
   would make you revisit it.

Starting point when the person has no preference and nothing in the requirements argues otherwise
(verify current supported versions and compatibility before recommending):

| Layer | Default | Notes |
|---|---|---|
| Database | PostgreSQL | |
| Backend API | .NET | |
| Web | React with Vite and MUI | |
| Mobile | React Native | only when the requirements need a mobile app |
| Managed backend | Supabase | optional; state whether it replaces or complements the API, and avoid duplicating API responsibilities |

Explain alternatives in terms of delivery effort, maintainability, operations, cost, licensing,
security and team constraints. Do not add mobile, microservices, complex infrastructure or
speculative extensibility because a stack could support them.

In an existing product the stack is given. A change of stack is a product decision with an ADR and
a person's approval, never a side effect of a feature.

## 3. Architecture document

`templates/architecture.md`: context and boundaries, components and responsibilities, data model and
ownership, interfaces and contracts, cross-cutting concerns (authentication, authorization, errors,
logging, configuration, secrets, observability), API versioning, validation, tenancy where needed,
schema migrations, backup and restore, deployment view, threat model (with `factory-security`),
and the quality attributes with how each is met. Draw only the diagrams that carry information.

Check the result against each requirement: which component delivers it, what happens when that
component fails, how it is tested.

## 4. Design system and flows

`factory-designer` produces the primary user flows and `templates/design-system.html` (tokens,
typography, spacing, colour with contrast values, components with states). For an existing product:
an inventory of the current system and the gaps. A design tool, when available in the session, is
optional; the HTML page is the portable baseline.

## 5. Test strategy

`factory-qa` fills `templates/test-strategy.md`: the levels this product uses and why, tooling per
level, environments and test data, what runs on every change and what runs before release, coverage
expectations for critical paths, non-functional testing, and how experiential validation is done.
The factory's twelve levels are the checklist; the strategy states which apply by default.

## 6. Delivery plan

`factory-devops` fills `templates/delivery-plan.md`: branching and pull request rules, CI stages,
environments, release and versioning, deployment method, rollback, secrets handling, monitoring, and
who approves what. Map each approval to a factory gate and each external step to a policy action.

## 7. Approval and recording

Present architecture and design direction as one package: the decisions, the alternatives rejected,
the risks, and the cost. A person approves unless the `architecture` and `design` gates are delegated.

```
factory config decision --class architecture --title "<decision>" --decision "<what>" --alternatives "<rejected>" --consequences "<cost and risk>" --by <name>
```

When product-level decisions change scope, revisit the affected work items: the CLI invalidates
baseline approvals of items whose scope fields change.
