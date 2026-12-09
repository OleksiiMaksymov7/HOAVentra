# Test strategy: <product name>

Status: draft | approved by <name> on <date>

## Principles

- Every acceptance criterion is proven by at least one automated test or recorded validation.
- Evidence belongs to a commit. A new commit needs new evidence.
- A test that did not run is not a pass.

## Levels

| Level | Used here | Tooling | Command | Runs when | Notes |
|---|---|---|---|---|---|
| unit | yes / no: reason | | | every change | |
| component | | | | | |
| integration | | | | | |
| database | | | | | |
| api | | | | | |
| e2e | | | | | |
| regression | | | | | |
| security | | | | | |
| accessibility | | | | | |
| performance | | | | | |
| smoke | | | | after deploy | |
| experiential | | | | before acceptance | |

## Environments and data

| Environment | Purpose | Data | Reset method |
|---|---|---|---|

Test data never contains real personal data or real credentials.

## Critical paths

<The flows whose failure is unacceptable, and the levels that protect each.>

## Non-functional testing

<Load profile and limits, security scanning, accessibility target, with tools and thresholds.>

## Flaky tests

<How a flake is recorded, quarantined and fixed; who owns it; rerun limit.>

## Reporting

<Where results are stored and how they are linked to work items and pull requests.>
