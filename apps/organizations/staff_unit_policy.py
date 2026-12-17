from __future__ import annotations

from apps.organizations.models import OrganizationalUnit


def is_staff_assignable_unit(unit: OrganizationalUnit) -> bool:
    """Reject Board/Commission units and every descendant beneath them."""
    excluded_types = {OrganizationalUnit.UnitType.BOARD, OrganizationalUnit.UnitType.COMMISSION}
    current = unit
    visited = set()
    while current is not None:
        current_id = getattr(current, "pk", None)
        if current_id is not None:
            if current_id in visited:
                return False
            visited.add(current_id)
        if current.unit_type in excluded_types:
            return False
        current = current.parent
    return True


def staff_assignable_unit_queryset(queryset=None, *, association_id=None):
    """Apply employee-unit scope to a queryset, including the complete parent chain."""
    base = queryset if queryset is not None else OrganizationalUnit.objects.all()
    nodes_qs = OrganizationalUnit.objects.all()
    if association_id is not None:
        nodes_qs = nodes_qs.filter(association_id=association_id)
        base = base.filter(association_id=association_id)

    nodes = {
        pk: (parent_id, unit_type)
        for pk, parent_id, unit_type in nodes_qs.values_list("pk", "parent_id", "unit_type")
    }
    excluded_types = {OrganizationalUnit.UnitType.BOARD, OrganizationalUnit.UnitType.COMMISSION}
    memo = {}

    def is_blocked(unit_id, visiting=None):
        if unit_id in memo:
            return memo[unit_id]
        if unit_id not in nodes:
            return False
        if visiting is None:
            visiting = set()
        if unit_id in visiting:
            return True
        parent_id, unit_type = nodes[unit_id]
        if unit_type in excluded_types:
            memo[unit_id] = True
            return True
        visiting = set(visiting)
        visiting.add(unit_id)
        blocked = bool(parent_id and is_blocked(parent_id, visiting))
        memo[unit_id] = blocked
        return blocked

    allowed_ids = [unit_id for unit_id in nodes if not is_blocked(unit_id)]
    return base.filter(pk__in=allowed_ids) if allowed_ids else base.none()
