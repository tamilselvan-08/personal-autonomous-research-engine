"""Plan version lifecycle (Phase 4). The single place that decides which plan status changes
are legal and which actions a user may take on a version. Pure: no I/O.

    generated ──start review──► under_review ──approve──► approved ──revoke──► approval_revoked
                                    │  │                                            │
                     request changes│  │reject                         start review ─┘
                                    ▼  ▼
                     changes_requested  rejected

Any non-final version becomes ``superseded`` when a newer version of the same task is
saved (edit or regeneration). ``superseded`` and ``rejected`` are final for that version;
the user continues with a new version.
"""

from enum import StrEnum

from app.models.enums import PlanStatus, TaskStatus

P = PlanStatus

TRANSITIONS: dict[PlanStatus, frozenset[PlanStatus]] = {
    P.GENERATED: frozenset({P.UNDER_REVIEW, P.SUPERSEDED}),
    P.UNDER_REVIEW: frozenset({P.APPROVED, P.CHANGES_REQUESTED, P.REJECTED, P.SUPERSEDED}),
    P.CHANGES_REQUESTED: frozenset({P.UNDER_REVIEW, P.SUPERSEDED}),
    P.APPROVED: frozenset({P.APPROVAL_REVOKED, P.SUPERSEDED}),
    P.APPROVAL_REVOKED: frozenset({P.UNDER_REVIEW, P.SUPERSEDED}),
    P.REJECTED: frozenset({P.SUPERSEDED}),
    P.SUPERSEDED: frozenset(),
}

# Task states in which a plan can be reviewed, edited or approved. A task that was edited
# after planning is back in DRAFT: its plans no longer match it, so it must be re-planned.
REVIEWABLE_TASK_STATUSES = frozenset({TaskStatus.AWAITING_APPROVAL, TaskStatus.APPROVED})


class ReviewAction(StrEnum):
    START_REVIEW = "start_review"
    REQUEST_CHANGES = "request_changes"
    REJECT = "reject"
    EDIT = "edit"
    APPROVE = "approve"
    REVOKE_APPROVAL = "revoke_approval"


ACTION_TARGET: dict[ReviewAction, PlanStatus] = {
    ReviewAction.START_REVIEW: P.UNDER_REVIEW,
    ReviewAction.REQUEST_CHANGES: P.CHANGES_REQUESTED,
    ReviewAction.REJECT: P.REJECTED,
    ReviewAction.APPROVE: P.APPROVED,
    ReviewAction.REVOKE_APPROVAL: P.APPROVAL_REVOKED,
}


class InvalidPlanTransition(ValueError):
    def __init__(self, current: PlanStatus, target: PlanStatus) -> None:
        super().__init__(
            f"A plan that is {current.value.replace('_', ' ')} can't become "
            f"{target.value.replace('_', ' ')}."
        )
        self.current = current
        self.target = target


def can_transition(current: PlanStatus, target: PlanStatus) -> bool:
    return target in TRANSITIONS[current]


def assert_transition(current: PlanStatus, target: PlanStatus) -> None:
    if not can_transition(current, target):
        raise InvalidPlanTransition(current, target)


def allowed_actions(
    status: PlanStatus, *, is_latest: bool, task_status: TaskStatus
) -> list[ReviewAction]:
    """What the UI may offer for a version. The API re-checks every action."""
    if not is_latest or task_status not in REVIEWABLE_TASK_STATUSES:
        return []
    actions: list[ReviewAction] = []
    approved_task = task_status is TaskStatus.APPROVED
    for action, target in ACTION_TARGET.items():
        if not can_transition(status, target):
            continue
        if action is ReviewAction.APPROVE and approved_task:
            continue
        if action is ReviewAction.REVOKE_APPROVAL and not approved_task:
            continue
        actions.append(action)
    if status is not P.SUPERSEDED:
        actions.append(ReviewAction.EDIT)
    return actions
