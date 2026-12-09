# Workflow: continuous and unattended operation

Goal: work through eligible backlog items one after another without a person in the loop, inside
explicit limits, and stop cleanly with a reason when a limit or a human gate is reached.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Preconditions (a person sets these)

```
factory policy set-mode continuous --by <name>
factory policy gate next_item delegated --by <name> --items FAC-0003,FAC-0004   # or --parents FAC-0001, or --all
factory policy set budgets.max_items_per_run 3 --by <name>
factory policy set budgets.max_run_minutes 240 --by <name>
```

Continuous mode never widens authority by itself: starting the next item is delegated only for the
scope the person named; merge, release and deployment stay human gates unless separately granted.
Requirement baselines are always approved by a person before an item is eligible.

## 2. The loop

```
factory run start
repeat:
  factory resume                     # reconcile; act on warnings first
  factory backlog next
    item is null  -> report stop_reason and resume_condition; end the run
    item is set   -> work it: implementation.md, testing.md, review.md, delivery.md
  factory run note "<KEY>: <outcome>; next: backlog next"
```

An item is eligible when it is `ready`, its baseline approval is valid, its dependencies are
delivered, it carries no stop flag or tracker conflict, and it is inside the delegated scope.
Order: priority, then age (item key).

Within an item, stop at the first human gate that is not delegated (acceptance, merge, deploy):
leave the item in its true phase (`awaiting_approval`, `ready_to_merge`), write the acceptance
package, and take the next eligible item only if the policy allows starting another.

## 3. Stop conditions

Stop the run, checkpoint, and report the reason and the resume condition when:

- `factory backlog next` returns a `stop_reason` (paused, no eligible work, item or time budget used
  up, next item needs approval);
- the policy answers `ask` or `deny` for a required action;
- an item fails past its budget (review rounds, CI attempts, test reruns);
- the tracker reports a conflict or a human change that contradicts recorded state;
- authentication to a provider is lost;
- anything irreversible would be needed.

A stopped run is a normal outcome. Never loosen a gate, widen scope or change the policy to keep going.

## 4. Runners

The loop needs something that starts sessions. Choose by environment; the factory state makes every
start a resume.

| Runner | Use |
|---|---|
| Interactive session | "work the backlog" in a session; ends when the session ends |
| `/loop` in a session | self-paced repetition of `/factory next` while the session is open |
| Headless CLI | `claude -p "/factory next" --permission-mode <as configured by the person>` from a scheduler (cron, CI schedule) |
| CI workflow | a scheduled or event-driven job that runs the headless CLI in the repository; credentials from the CI secret store |
| Cloud scheduled task | a scheduled cloud agent session on the repository |
| Pull request automation | where the organization uses managed pull request agents, let them watch CI and review comments; the factory still reads the facts with `factory pr sync` |

For any unattended runner:

- provider credentials come from the runner's secret store through `gh` or `az` sign-in, least
  privilege, never from files in the repository;
- run one runner per repository at a time. Leases protect single state writes and tracker item
  creation against concurrent processes; they do not coordinate two runners working the same item;
- set `FACTORY_ACTOR` to a name that identifies the runner in the audit trail;
- start the runner on the standard tier (`claude -p "/factory next" --model sonnet`). Agents are
  routed by `factory models route`; the top tier cannot be approved by an unattended run, so it is
  simply not used there unless the policy says `allow`;
- a person reviews `factory status` and `factory audit tail` regularly.

## 5. Pause and resume

`factory policy pause --reason "..." --by <name>` stops new consequential actions at once, for every
runner, because the hook reads the policy on each action. In-flight work is left in a recorded
state. `factory policy resume --by <name>` lifts it; the next start resumes from the checkpoint.
