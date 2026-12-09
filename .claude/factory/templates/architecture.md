# Architecture: <product name>

Status: draft | approved by <name> on <date> | Requirements: <link>

## Context

<The system, its users and the external systems it talks to. One context diagram or a short list.>

## Quality attributes

| Attribute | Requirement | How the architecture meets it |
|---|---|---|

## Technology stack

| Layer | Choice | Version | ADR |
|---|---|---|---|

## Components

| Component | Responsibility | Owns data | Depends on |
|---|---|---|---|

## Data model

<Main entities, relations, ownership, sensitive fields, retention. Migration approach.>

## Interfaces

| Interface | Kind (API, event, file, UI) | Consumer | Compatibility rule |
|---|---|---|---|

## Cross-cutting concerns

- Authentication and authorization: <model, where enforced>
- Errors and resilience: <timeouts, retries, idempotency, degradation>
- Configuration and secrets: <where they live; never in the repository>
- Logging, metrics, tracing: <what is recorded; what must never be logged>
- Internationalisation, accessibility: <approach>

## Deployment view

<Environments, runtime topology, scaling, data stores, networks.>

## Threat model

| Asset | Threat | Mitigation | Residual risk |
|---|---|---|---|

## Requirement coverage

| Requirement | Component(s) | Failure behaviour | Tested by |
|---|---|---|---|

## Known limits and open decisions

- <what this architecture does not handle, and when that will matter>
