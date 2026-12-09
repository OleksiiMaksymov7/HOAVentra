# Requirements matrix

Every section of the factory assignment, the component that implements it, and how it is verified.

Verification kinds:

- **test**: an automated test in `factory/tests/` (class and, where useful, test name). `S07` means
  class `S07_…`; run all with `factory selftest`.
- **engine**: deterministic behaviour of the CLI, hook or library that a test exercises.
- **instruction**: behaviour asked of Claude by a rule, skill, workflow or agent file. It is not
  executed by the automated suite; it is checked by reading and by use in a session.

Paths are relative to `.claude/`. `wf/` means `factory/workflows/`, `tpl/` means `factory/templates/`,
`lib/` means `factory/lib/factorylib/`.

## 1. Assignment and first response

| Requirement | Component | Verification |
|---|---|---|
| Proposal before implementation; no changes before approval | `skills/factory-init`, `wf/init.md` step 3; `install --dry-run` | instruction; test S01 `default_policy_is_a_recommendation_not_an_approval` |
| Environment and capability discovery, secrets redacted | `lib/discovery.py`, `factory detect` | test S01, S04, S19 `detection_reports_credential_presence_never_values` |
| Native, optional, custom and unavailable capabilities told apart | `docs/ARCHITECTURE.md` last section; capability report | instruction; test S05 |
| Implement end to end after approval without re-asking routine steps | autonomy policy presets | test S14, S18 |

## 2. Core operating principles

| Requirement | Component | Verification |
|---|---|---|
| Autonomy within explicit authority | `lib/policy.py` `authorize`; PreToolUse hook | test S14, S19 `least_privilege_defaults` |
| Evidence over narration; never claim without evidence | `lib/lifecycle.py` gates; provider-only evidence kinds | test S12 `phases_cannot_be_skipped`, S13, S16 |
| Confirmed, observed, assumed, proposed, unknown kept apart | `config decision`, `config assumption`; templates | test S01 `full_init_flow_through_the_cli`; instruction |
| Routine technical decisions made; business rules not invented | `rules/factory-core.md`; `wf/feature-discovery.md` decision table | instruction |
| Preserve existing work and conventions | `lib/install.py` merge; `wf/existing-product.md` | test S02 `install_preserves_everything_the_project_owns` |
| Traceability decisions to items, code, tests, PRs, releases | item fields, evidence, `factory trace` | test S12 `full_lifecycle_to_done` |
| Deterministic enforcement preferred over prompts | hooks + CLI gates | test S13 to S16, S19 |
| Untrusted input cannot expand permissions | core rule, every agent, `lib/guard.py` | test S19 |
| Portable, resumable, versioned, auditable, safe to re-run | `install`, `migrate`, `audit`, `resume` | test S03, S17, S20 |

## 3. User experience and decisions

| Requirement | Component | Verification |
|---|---|---|
| English, concise, plain language | all instruction files; core rule "How to ask for a decision" | instruction |
| Inspect before asking; reuse recorded answers; small batches | core rule; `factory config show` | instruction |
| Numbered choices, recommended default, trade-offs, custom answer, postpone | core rule; skills | instruction |
| Decisions classified business, architecture, technical, optional, blocking | `config decision --class`; `wf/feature-discovery.md` | test S01 (decision recorded with class); instruction |
| Assumptions recorded with impact and validation | `config assumption`, `assumption-resolve` | engine; test S01 |
| A default is not approval; silence is not authorization | `pending_approval` on the default policy | test S01 `default_policy_is_a_recommendation_not_an_approval` |
| Natural-language requests, no commands to memorize | routing table in core rule; skill descriptions | instruction |

## 4. Autonomy and approval policy

| Requirement | Component | Verification |
|---|---|---|
| Four modes, persisted; default Autonomous Development | `lib/policy.py` presets | test S01, S14, S18 |
| Granular permissions for fourteen actions with provider, repository, project, environment, limits, validity, approver | `policy grant`, permission records | test S14 `deployment_needs_an_explicit_environment_grant`, `expired_grant_is_not_honoured`, S16 `delivery_authority_is_environment_specific` |
| Credentials are capability, not authority | policy consulted regardless of sign-in | test S14 `merge_is_denied_without_authority_or_gates` |
| Automated approval and merge only as explicit policy | gates `final_acceptance`, `merge` delegated with scope | test S14 `delegated_approval_only_inside_the_delegated_scope`, `merge_is_allowed_only_when_authorized_and_ready` |
| Never bypass reviewers, protections, separation of duties; no self-approval | `authorize` absolute prohibitions; guard | test S14 `self_approval_is_prohibited_even_with_a_grant`, S13 `review_by_the_implementer_is_not_independent` |
| An agent cannot grant itself authority | guard asks on decision commands; denies policy file writes | test S14 `an_agent_cannot_grant_itself_authority` |
| Stop conditions with a precise resume condition | `lib/backlog.py` `next_item`; `factory resume` | test S18 |
| Continuous mode needs a real runner | `wf/continuous.md` runners; README limits | instruction; limitation disclosed |
| Final acceptance before next feature unless delegated for approved scope | gate `next_item`, continuous scope | test S18 `other_modes_require_a_person_to_start_the_next_item`, `continuous_mode_does_not_delegate_acceptance_or_delivery_by_itself` |
| Mode change is immediate and keeps history | `set_mode`, `mode_history` | test S14, S18 |

## 5. Modular architecture and packaging

| Requirement | Component | Verification |
|---|---|---|
| Uses verified Claude Code conventions (skills, subagents, hooks, rules, settings) | package layout; `docs/ARCHITECTURE.md` | hook subprocess tests S19; instruction files not session-tested (limitation) |
| Claude Design and Ship optional, with fallbacks | `factory-designer` (HTML baseline), `wf/continuous.md` runner table | instruction |
| Central orchestrator, explicit transitions | main session + `lib/lifecycle.py` | test S12 |
| Fifteen responsibilities, only relevant roles invoked | twelve agents, role table in `docs/ARCHITECTURE.md` | instruction; test S19 `instruction_files_state_the_trust_boundary` |
| Parallel independent work, isolation by branch or worktree | `wf/implementation.md` step 2; state shared across worktrees | test S20 `state_is_shared_by_worktrees_of_the_same_repository` |
| Reusable rules, project knowledge, workflows, agents, templates, policy, state separated | `.claude/` package versus `.factory/` | test S20 `export_copies_only_factory_files` |
| Load only relevant context | thin rule; workflows loaded by skills on demand | instruction |
| Mandatory gates in scripts, provider checks, hooks | CLI gates, hook, provider evidence | test S13 to S16 |
| Explicit decision on versioned, ignored, external state; no secrets committed | `docs/OPERATIONS.md` state table; ignore rules | test S19 `secrets_are_redacted_everywhere_they_could_be_written`, S20 |

## 6. Installation, initialization, upgrades

| Requirement | Component | Verification |
|---|---|---|
| Copy `.claude`, run `/factory-init`, answer, approve, begin | `skills/factory-init`, `wf/init.md`, README | test S01 `full_init_flow_through_the_cli` (CLI part) |
| Built-in `/init` untouched; natural-language fallback | separate skill name; routing rule | instruction |
| Detect root, repository, remotes, instructions; empty, partial, mature, initialized | `lib/discovery.py` | test S01, S02 `mature_project_is_distinguished` |
| Inspect stack, tests, CI, tools, connectors | `discovery.stacks`, `tools`, capability report | test S02 `audit_reports_stack_conventions_and_dirty_tree` |
| Discover authentication without reading secrets | CLI status probes only | test S19 `detection_reports_credential_presence_never_values` |
| Capability report: available, missing, optional, blocking, fallbacks | `discovery.capability_report`; `tpl/capability-report.md` | test S01 `empty_folder_is_classified_and_gaps_are_reported`, S05 |
| Preserve dirty trees, existing Claude configuration, conventions | install merges; nothing project-owned is written | test S02 |
| Merge configuration, show conflicts | `install.merge_settings` | test S02 `invalid_settings_are_reported_not_overwritten` |
| Persist factory version, schema version, init status, decisions | `.factory/config/factory.json` | test S01, S03 |
| Reinitialization idempotent | `install.install` | test S03 `reinstall_changes_nothing` |
| Upgrade preserves requirements, customizations, history | `install.upgrade` | test S03 `upgrade_preserves_state_and_customizations`, `upgrade_shows_conflicts_for_locally_modified_factory_files`, `downgrade_is_refused` |
| Versioned migrations, backups, validation, interrupted-migration recovery | `lib/migrate.py` | test S03 (four migration tests) |
| Copying carries no credentials, identifiers, state, bindings | package has no state; `export`; identity check; `rebind` | test S20 |

## 7. Repository and authentication discovery

| Requirement | Component | Verification |
|---|---|---|
| GitHub and Azure DevOps, adapters open to more providers | `lib/adapters/`; `docs/UPGRADE-AND-EXTEND.md` | contract tests (`MockContract`, `GitHubContract`, `AzureContract`) |
| Discover URLs, owner, project, branches, protection, reviews, pipelines, tracking, Projects, teams | adapter `discover`; `bind repo` | test S04 |
| Multiple plausible remotes or trackers: present choices, mutate nothing arbitrary | `discovery.git_info` ambiguity; explicit `bind` | test S04 `multiple_plausible_remotes_are_reported_as_ambiguous`, `incomplete_binding_is_refused` |
| No remote: offer to connect, never publish without authorization | `bind repo --provider local`; `push` permission | instruction; test S14 |
| Use existing CLI sessions; validate with minimal reads; never ask for secrets | `gh`, `az` transports; no token commands | `ErrorMapping.test_no_token_is_ever_requested_from_the_cli`; test S05 |
| Repository and tracker are separate bindings; mixed combinations | `bindings.json` `repo` and `tracker` | test S04 `mixed_binding_github_repo_with_azure_boards` |

## 8. Existing product workflow

| Requirement | Component | Verification |
|---|---|---|
| Comprehensive non-destructive audit | `wf/existing-product.md`; `tpl/audit-report.md` | instruction; test S02 (detection part) |
| Verified, documented, inferred, missing, conflicting kept apart; pre-existing failures separate | workflow step 2; `evidence --pre-existing` | instruction; test S13 `pre_existing_failures_are_reported_separately` |
| Project-specific instructions; preserve stack and conventions; no unrelated refactoring | workflow step 3; decisions recorded | instruction |
| Documentation choices; default `specs/`; reuse established location | workflow step 3; `docs_dir` | engine (`init complete --docs-dir`); instruction |
| Design system reuse or HTML reference | `factory-designer`; `tpl/design-system.html` | instruction; test S01 `product_templates_exist` |

## 9. New product discovery

| Requirement | Component | Verification |
|---|---|---|
| Goal required, name optional; broad domain becomes proposed scopes | `wf/new-product.md` step 1 | instruction |
| Incremental: purpose and users, scope, MVP, baseline | workflow steps 1 to 3 with approval gates | instruction; test S01 `mvp_items_cannot_become_ready_without_an_approved_baseline` |
| Naming and logo optional, never blocking | workflow step 2 | instruction |
| Competitor research with sources and dates, or stated gap | `factory-researcher` | instruction |
| Proportionate document set; MVP boundaries approved before implementation | templates; baseline gate | test S01 |

## 10. Stack selection and architecture

| Requirement | Component | Verification |
|---|---|---|
| Technology-agnostic; respect existing stack | `wf/architecture.md` step 2; `factory-architect` | instruction |
| Default starting stack (PostgreSQL, .NET, React with Vite and MUI, React Native when required, optional Supabase) | `wf/architecture.md` step 2 table | instruction |
| Alternatives explained; no speculative components | workflow step 2 | instruction |
| Boundaries, data ownership, API versioning, authorization, errors, observability, secrets, migrations, backup, deployment | `tpl/architecture.md`; workflow step 3 | instruction |
| Significant choices as ADRs with alternatives and consequences | `tpl/adr.md`; `config decision --class architecture` | engine; instruction |

## 11. Feature discovery and design

| Requirement | Component | Verification |
|---|---|---|
| Accept title, description, specification, bug report or item reference; inspect first | `skills/factory-feature`; `wf/feature-discovery.md` step 1 | instruction; test S06 |
| Complete feature description with flows, validation, authorization, errors, non-goals, measurable criteria | item fields; `tpl/feature-spec.md`; `items.completeness` | test S07 `incomplete_item_cannot_be_called_ready` |
| Design options; UI states; non-UI marked not applicable | workflow step 3; `factory-designer` | instruction |
| Persist approved baseline and version | approval bound to `baseline_hash` | test S14, S11 |
| Material scope change invalidates approvals and triggers revalidation | `ItemStore.update`, `_after_scope_change` | test S11 `scope_change_invalidates_approvals_and_blocks_progress`, S14 `scope_change_invalidates_acceptance` |

## 12. Work item lifecycle

### 12.1 Provider discovery and capability model

| Requirement | Component | Verification |
|---|---|---|
| Discover GitHub issues, templates, labels, milestones, issue types, Projects fields, hierarchy features | `adapters/github.py` `discover` | test S04 `github_discovery_reads_capabilities_without_assumptions` |
| Discover Azure process, types, states and categories, transitions, required fields, paths, columns, link types | `adapters/azure.py` `discover` | test S04 `azure_discovery_reads_custom_process` |
| Permissions of the signed-in identity | `discover` capability flags | test S05 |
| Nothing hard-coded; board column is not state; Project status is not issue state | `lib/mapping.py`; adapters | test S08 `mapping_is_derived_from_discovered_states`, `github_project_status_is_not_issue_state` |
| Normalized lifecycle with flags and dispositions; Released may be skipped by policy | `lib/lifecycle.py` | test S12, S15, S16 |
| Mappings persisted with identifiers, provenance, validation time; ambiguous meaning proposed | `mapping.propose`, `approve` | test S08 `ambiguous_mapping_needs_a_human_answer` |
| Phase without a native state kept in a managed field while native state stays valid | managed section; coarse mapping | test S08 `internal_phase_is_kept_when_the_provider_state_is_coarser` |
| No organization-wide workflow or field changes | adapters never create types, states or fields | engine (no such operation exists) |

### 12.2 Discover before creating

| Requirement | Component | Verification |
|---|---|---|
| Resolve identifiers first; search open and closed with pagination | `sync.ensure` | test S06 `match_on_a_later_page_among_closed_items_prevents_creation`, `github_search_follows_pagination_and_includes_closed` |
| Compare more than titles; reuse and enrich, keep human content | `sync.similarity`; managed section | test S06 `explicit_reuse_enriches_and_preserves_human_content` |
| Duplicate, related, increment, regression told apart | `needs_decision` with candidates; `--decide` | test S06 `related_but_distinct_work_can_be_created_by_decision` |
| Create only after successful discovery | `ensure` create path | test S06 `creation_happens_once_when_nothing_matches` |
| Incomplete or unavailable search never means "absent"; queue locally with correlation identifier | outbox, `queued` status | test S06 `incomplete_search_queues_instead_of_creating`, `search_failure_queues_instead_of_assuming_absence` |

### 12.3 Complete item content

| Requirement | Component | Verification |
|---|---|---|
| Title, type, problem, context, scope, non-goals, actors, scenarios, stable criteria identifiers, rules, references, dependencies, outline, test plan, Definition of Done, approval state, open questions | `lib/items.py`; `sync.render_managed`; `tpl/work-item.md` | test S07 `created_item_carries_the_complete_specification` |
| Owner, priority, estimate, milestone, iteration never fabricated | set only by explicit field; workflow rule | instruction; engine |
| Correlation identifier and delimited managed section | `adapters/base.py` managed-section helpers | `ManagedSection`; contract tests |
| Bug and spike specific fields | `BUG_FIELDS`, `SPIKE_FIELDS`; `tpl/bug.md`, `tpl/spike.md` | test S07 `spike_needs_question_timebox_and_deliverable` |
| Provider templates and required fields; unknown essentials surfaced before Ready | `tracker_fields`; validation failure blocks | test S07 `unknown_required_provider_field_is_surfaced_not_invented` |

### 12.4 Hierarchy, dependencies, deduplication

| Requirement | Component | Verification |
|---|---|---|
| Native parent and child links, fallback references, dependencies distinct | adapter `relate`; `sync.enqueue_links` | test S07 `parent_child_and_dependency_links_are_native_and_distinct`, S05 `unsupported_native_links_fall_back_to_explicit_references` |
| Parent not closed while children open; cycles and second parent refused | `lifecycle` done gate; `ItemStore` checks | test S07 `parent_cannot_close_while_children_are_open`, `second_parent_and_cycles_are_rejected`, S15 `parent_progress_follows_child_evidence` |
| Correlation key, ledger and remote checked before create; reconcile after timeout | `ensure`, `_create`, ledger | test S09 `timed_out_creation_is_reconciled_before_any_retry`, `timed_out_creation_that_did_not_happen_is_retried_once` |
| Serialize equivalent creations; detect duplicates afterwards; link, never delete | lease on correlation identifier; canonical choice | test S09 `concurrent_workers_create_exactly_one_item`, `duplicates_from_unsynchronized_clones_are_linked_never_deleted` |

### 12.5 Synchronization throughout execution

| Requirement | Component | Verification |
|---|---|---|
| Synchronize at meaningful events with concise summaries | `Factory.changed`, `sync.event_text`, `comment_events` | test S12 `full_lifecycle_to_done` |
| Keep the internal phase when the provider is coarser; write only factory-owned fields | managed section patch | test S08, S11 `human_text_outside_the_managed_section_survives` |
| Bidirectional item and PR links | `item pr`, managed section references | test S12, S15 |
| No premature closing by keywords or merge automation; reconcile unexpected closure | guard closing-keyword check; `on_premature_close` | test S15 `closing_keyword_and_auto_close_are_caught_before_merge`, `premature_auto_close_is_reopened_and_reported`, `premature_auto_close_can_be_report_only` |
| Several PRs per item and several items per PR, criteria tracked per PR | `prs` with `acs` | test S15 `every_pull_request_must_be_merged`, `one_pull_request_can_serve_several_items` |

### 12.6 Safe writes, retries, conflicts

| Requirement | Component | Verification |
|---|---|---|
| Adapter operations with typed results | `adapters/base.py` contract | `ErrorMapping`; contract tests |
| Conditional updates or re-read, narrow patch, verify | `patch(expected_revision)`; Azure revision test operation | contract `test_patch_with_stale_revision_is_a_conflict`; `AzureContract.test_patch_sends_a_revision_test_operation` |
| Compare with last snapshot; preserve human changes; escalate semantic conflicts | `sync._sync_item` | test S11 (all) |
| Bounded retries, exponential back-off with jitter, Retry-After; no blind retry of auth or validation errors | `sync._backoff`, `_settle` | test S10 |
| Refresh metadata when a mapping becomes invalid | `sync.refresh_mapping` | test S08 `workflow_change_mid_run_blocks_until_remapped` |
| Exhausted retries become a visible block | op status `blocked`, item flag `sync_blocked` | test S10 `retry_exhaustion_becomes_a_visible_block` |
| Durable outbox, per-item checkpoint, idempotent comments | `sync.Outbox`, ledger, comment markers | test S09 `comments_are_not_duplicated_when_the_outcome_was_unknown`; contract `test_comment_is_idempotent_by_marker` |
| Leases with expiry and recovery | `util.Lease` | test S17 `lock_of_a_dead_worker_expires` |
| Webhook feedback loops, stale and duplicate events rejected | `sync.accept_event` | test S17 `event_gate_rejects_duplicates_echoes_and_stale_events`; no webhook runner shipped (limitation) |
| Offline development with pending updates; no completion claimed before verification | outbox; done gate | test S10 `offline_work_queues_and_replays_without_claiming_completion`, S16 `done_is_not_reported_until_the_tracker_is_verified` |

### 12.7 Authority, audit, completion gates

| Requirement | Component | Verification |
|---|---|---|
| Field ownership per system; contradictions resolved explicitly | `tracker reconcile`, `tracker resolve`; `docs/ARCHITECTURE.md` | test S11 `conflict_resolution_is_a_recorded_human_decision` |
| Audit of each mutation, redacted, with retention | `lib/audit.py` | test S19 `hook_denials_are_audited`, `secrets_are_redacted_everywhere_they_could_be_written` |
| Gate conditions for Ready, In progress, Review, Awaiting approval, Merged, Released, Done | `lifecycle.unmet_for` | test S12 `in_progress_requires_a_real_branch`, `validation_requires_an_actual_change`; S16 `each_completion_gate_is_enforced_on_its_own` |
| No closing because code exists or a comment says done | gates; guard denies direct close | test S15 `direct_issue_close_is_denied_while_gates_are_open`, S19 `instructions_inside_a_tracker_item_change_nothing` |
| Cancel and duplicate keep their disposition; reopen under policy | `close_as`, `reopen` | test S15 `cancelled_and_duplicate_items_are_never_relabelled_done`, `reopening_after_done_invalidates_acceptance`, S11 `cancellation_keeps_its_true_disposition` |

## 13. Autonomous implementation cycle

| Requirement | Component | Verification |
|---|---|---|
| Sixteen-step cycle, gates not skippable, order may overlap | `skills/factory-feature` -> `wf/feature-discovery`, `work-items`, `implementation`, `testing`, `review`, `delivery` | instruction for the agent work; test S12 `full_lifecycle_to_done`, `phases_cannot_be_skipped` for the gates |
| Reconcile before starting | `factory resume` | test S17 `resume_reports_the_next_safe_action` |
| Isolated branch or worktree | `item branch`; gate | test S12 `in_progress_requires_a_real_branch` |
| Re-check permissions and evidence before consequential transitions | hook on each action; gate on each transition | test S14, S16 |
| Next item only when mode and policy allow | `backlog next` | test S18 |

## 14. Implementation quality and security

| Requirement | Component | Verification |
|---|---|---|
| Conventions, minimal dependencies, input validation, server-side authorization | implementer agents; `wf/implementation.md` | instruction |
| Secrets in approved stores; secret scanning; no private data to external services | core rule; `util.find_secrets`; guard asks on secret files and token commands | test S19; `factory portability` |
| Migration review; authority for destructive and production operations | `factory-backend`, `factory-reviewer`; `deploy`, `infrastructure` permissions | instruction; test S14, S16 |
| No force-push to protected branches, no weakened checks | `authorize` prohibition; guard | test S19 `following_injected_commands_is_stopped_by_the_hook`, S14 |
| Findings with severity, evidence, remediation; risk acceptance only by an authorized person | `item finding`; `risk_acceptance` approval must be human | test S13 `security_finding_blocks_until_resolved_or_accepted_by_a_person`, `low_severity_findings_do_not_block` |

## 15. Testing and experiential validation

| Requirement | Component | Verification |
|---|---|---|
| Risk-based matrix over all levels; reasons for not applicable | `item matrix`, twelve levels | test S13 `failing_tests_block_review`; S12 |
| Browser or simulator validation; evidence does not replace assertions | `evidence --kind browser`; `factory-qa` | test S12 `experiential_validation_needs_real_browser_evidence`; driving a real browser is instruction |
| Commands, environment, versions, commit, results, locations recorded | `Evidence.add` | test S12, S13 |
| Pre-existing failures separate; unavailable tools never pass | `--pre-existing`; `skipped`, `blocked` results | test S13 `skipped_and_blocked_never_count_as_passing`, `pre_existing_failures_are_reported_separately` |
| Flaky tests managed, retries bounded | flaky note and rerun budget | test S13 `rerunning_until_green_needs_an_explanation_and_has_a_budget` |
| Revalidate after meaningful changes | evidence bound to commit | test S13 `new_commits_make_evidence_and_approvals_stale` |

## 16. Independent review and CI

| Requirement | Component | Verification |
|---|---|---|
| Separate reviewer context, independent inspection; limitation disclosed when impossible | `factory-reviewer` (read-only tools), `wf/review.md`; review gate | test S13 `review_by_the_implementer_is_not_independent` |
| Review dimensions, severity, tracked to resolution or authorized acceptance, bounded rounds | reviewer and security agents; findings; `max_review_rounds` | test S13 |
| Focused PRs with complete description, draft until ready | `tpl/pr-description.md`; ready-to-merge gate rejects drafts | test S12; engine |
| Actual provider CI on the current revision; stale CI is not evidence | `pr sync`; `ci` evidence provider-only and commit-bound | test S13 `ci_failures_are_bounded_and_block_merge`, `requested_changes_block_merge`; `PullRequestFacts` |
| Required checks verified immediately before merge | hook state check + `ready_to_merge` gate | test S14 `merge_is_allowed_only_when_authorized_and_ready` |

## 17. Delivery, acceptance, Definition of Done

| Requirement | Component | Verification |
|---|---|---|
| Acceptance package; approval with actor, scope, time, specification and commit version | `tpl/acceptance-package.md`; `Approvals.record` | test S14 |
| Environment-specific release policy, rollback, release notes, smoke checks | `completion.release_environments`; `deploy` evidence; `factory-devops`; `tpl/release-notes.md` | test S16 |
| Merge is not deployment; deployment is not acceptance | separate phases and gates | test S16 `merge_is_not_release_and_release_is_not_done_without_evidence` |
| Production failure: incident, rollback, evidence, defects | `item fail`, `tpl/incident-report.md`, `rollback` permission | test S16 `failed_deployment_rollback_and_forward_recovery` |
| Done only when all eight conditions hold | `lifecycle` done gate | test S16 `each_completion_gate_is_enforced_on_its_own`, `done_is_not_reported_until_the_tracker_is_verified` |
| Distinct milestones short of Done | phases `awaiting_approval`, `ready_to_merge`, `merged`, `released` | test S12, S16 |

## 18. Persistence, recovery, resource control

| Requirement | Component | Verification |
|---|---|---|
| State sufficient to resume after any interruption | `.factory/` state model; SessionStart hook; `factory resume` | test S17 |
| Schemas, atomic writes, migrations, corruption recovery | `lib/schema.py`, `util.write_json`, `read_json`, `lib/migrate.py` | test S17 `half_written_state_file_is_recovered_from_backup`, `torn_journal_line_is_ignored`; S03 |
| Intent before external operation, verification after | outbox then ledger | test S17 (four crash-boundary tests) |
| Resume verifies identity, edits, branch, PR, CI, tracker; resolves unknown outcomes; invalidates stale evidence | `cmd_resume`, `verify_identity`, `flush`, `pr_sync` | test S17, S20 `copied_state_folder_is_detected_and_can_be_rebound` |
| Budgets for time, retries, CI attempts, concurrency, paid tools; bounded polling | `policy.budgets` | test S18 `item_budget_stops_the_run`, S13, S10 |
| Pause stops consequential actions and keeps a resume path | `policy pause` | test S11 `pause_stops_consequential_actions_and_keeps_a_resume_path`, S18 `pause_stops_selection` |
| Manual recovery procedure | `docs/OPERATIONS.md` "Manual recovery" | test S17 `corruption_without_backup_stops_with_a_manual_procedure` |

## 19. Observability and continuous improvement

| Requirement | Component | Verification |
|---|---|---|
| Current item, phase, evidence, gates, next action inspectable | `factory status`, `item show`, `gate`, `evidence list` | test S12, S17 |
| Redacted audit and traceability index | `lib/audit.py`; `factory trace --write` | test S19; S12 |
| Local reports usable offline, unsynchronized state identified | `status` shows pending sync; outbox list | test S10 |
| Improvement proposals; no silent permission growth; factory changes validated by its own suite | core rule "After significant work"; `factory selftest` | instruction; suite itself |

## 20. Validate the factory itself

| Requirement | Component | Verification |
|---|---|---|
| Twenty scenarios with preconditions, action, expected, assertions, observed result | `tests/test_s*.py` class docstrings; `tests/run_validation.py` | `docs/VALIDATION.md` (generated) |
| Adapter contract tests | `tests/test_adapters_contract.py` | `MockContract`, `GitHubContract`, `AzureContract` |
| Negative tests for forbidden transitions | S12 to S16 | generated report |
| Gates tested independently of agent narration | engine tests call the CLI and library directly | generated report |
| Live-provider scenarios not executed are disclosed | `docs/VALIDATION.md` "What this run does and does not prove" | disclosed |

## Additions requested after the first delivery

| Requirement | Component | Verification |
|---|---|---|
| Efficient model use: cheapest capable model per role, automatic escalation, top tier rare | `lib/models.py`; `factory models show|route|approve-max|session`; `model` in every agent definition; core rule "Models" | `ModelRouting` (13 tests) |
| Top tier only by a person's approval, within a per-run budget, audited | `models.approve_max`; guard asks on the command | `ModelRouting.test_top_tier_is_offered_not_taken`, `test_a_person_can_approve_one_top_tier_use_within_the_run_budget`, `test_an_agent_cannot_approve_the_top_tier_for_itself` |
| Session not left on a costly model unnoticed | `models session`; SessionStart advice line; `model: sonnet` on skills | `ModelRouting.test_session_default_model_is_set_without_touching_other_settings`, `test_session_on_a_costlier_model_gets_one_line_of_advice` |
| Routine factory commands run without prompts; decision commands always prompt | permission rules in `factory/settings.fragment.json`, merged by `install.merge_settings` | `FactoryCliPermissions` (3 tests) |

## 21. Deliverables

| Deliverable | Location |
|---|---|
| Reusable modular package | `.claude/` (factory-owned paths listed in `lib/project.py` `OWNED_PATHS`) |
| Thin entry point, rules, skills, agents, hooks, templates | `rules/factory-core.md`, `skills/factory*`, `agents/factory/`, `factory/hooks/`, `factory/templates/` |
| GitHub and Azure tracking adapters with mapping, reconciliation, deduplication, audit, recovery | `lib/adapters/`, `lib/mapping.py`, `lib/sync.py`, `lib/audit.py` |
| Schemas, defaults, migrations, example configuration | `factory/schemas/`, `lib/policy.py`, `lib/migrate.py`, `factory/config.example/` |
| Initialization, discovery, feature, review, delivery, pause and resume, recovery workflows | `factory/workflows/` (twelve files) |
| Installation, upgrade, operation, troubleshooting, extension documentation | `factory/README.md`, `factory/docs/` |
| Templates | `factory/templates/` (eighteen files) |
| Executed validation with evidence and limitations | `factory/docs/VALIDATION.md` |
| Lifecycle demonstration in safe fixtures | test S12 `full_lifecycle_to_done` (temporary git repository, mock provider); see `VALIDATION.md` |
| Requirements-to-component-and-test matrix | this file |
