"""Link B3 manifest rows into transitive groups and report split/route overlap."""

from check_splits import GROUPS


def find(parent, index):
    root = index
    while parent[root] != root:
        root = parent[root]
    while parent[index] != root:
        parent[index], index = root, parent[index]
    return root


def union(parent, sizes, left, right):
    left, right = find(parent, left), find(parent, right)
    if left == right:
        return
    if sizes[left] < sizes[right]:
        left, right = right, left
    parent[right] = left
    sizes[left] += sizes[right]


def keys_of(row):
    for field in ("sample", "sha256", *GROUPS):
        value = row.get(field)
        if value is not None:
            yield field, value
    for subject in row.get("subjects") or ():
        if subject is not None:
            yield "subjects", subject


def build_groups(rows):
    rows = list(rows)
    parent = list(range(len(rows)))
    sizes = [1] * len(rows)
    owners = {}
    for index, row in enumerate(rows):
        for key in keys_of(row):
            first = owners.setdefault(key, index)
            if first != index:
                union(parent, sizes, first, index)

    members_by_root = {}
    for index in range(len(rows)):
        members_by_root.setdefault(find(parent, index), []).append(index)

    groups = []
    conflicts = {}
    for members in sorted(members_by_root.values(), key=lambda members: members[0]):
        groups.append(tuple(members))
        splits = set()
        routes = set()
        for index in members:
            row = rows[index]
            if row.get("event") is not None:
                continue
            split = row.get("split")
            if split is not None:
                splits.add(split)
            route = row.get("route")
            if route is not None:
                routes.add(route)
        reasons = []
        if len(splits) > 1:
            reasons.append("split_overlap")
        if len(routes) > 1:
            reasons.append("route_overlap")
        if reasons:
            conflicts[members[0]] = tuple(reasons)
    return groups, conflicts
