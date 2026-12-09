# Delivery plan: <product name>

Status: draft | approved by <name> on <date>

## Branching and pull requests

- Default branch: <name>; protected: <rules found or proposed>
- Branch naming: <pattern>
- One work item, one branch, one pull request. Merge method: <merge | squash | rebase>
- Required checks and reviews: <list>

## Pipeline

| Stage | What runs | Blocks merge | Blocks release |
|---|---|---|---|
| build | | | |
| static checks | | | |
| tests | | | |
| security scans | | | |
| package | | | |

## Environments

| Environment | Purpose | Deployed from | Approval | Data |
|---|---|---|---|---|

## Release

Versioning: <scheme>. Release notes: <where>. Cadence: <on merge | scheduled | on request>.

## Deployment and rollback

- Method: <pipeline, strategy>
- Verification: <health and smoke checks>
- Rollback: <exact method, who may trigger it, expected time>
- Data migrations: <forward and back strategy>

## Secrets and configuration

<Where secrets live, who can read them, how they rotate. Never in the repository.>

## Observability and support

<Logs, metrics, alerts, on-call or owner, incident process.>

## Approvals mapped to the factory

| Decision | Factory gate or action | Who |
|---|---|---|
| requirement baseline | gate `requirements_baseline` | |
| final acceptance | gate `final_acceptance` | |
| merge to default branch | action `merge`, gate `merge` | |
| production deployment | action `deploy`, gate `deploy` | |
| rollback | action `rollback` | |
