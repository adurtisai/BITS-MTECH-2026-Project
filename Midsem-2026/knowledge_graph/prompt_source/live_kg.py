"""
Live RBAC knowledge graph for any Snowflake account in accounts.yaml.

build(account)  reads the account's real roles, database/application roles, users, role hierarchy,
                user->role grants and object privileges from SNOWFLAKE.ACCOUNT_USAGE and writes
                bounded, identity-validated JSON under the user's ASTRO cache directory.
The query helpers (search / role_view / user_view / insights) answer portal requests from the snapshot,
because a full account graph is far too large to send to the browser.

Node ids:  R:<role>   DR:<db>.<database role>   AR:<app>.<application role>   U:<user>
Edge  parent -[INHERITS]-> child  means  GRANT ROLE child TO ROLE parent (parent gets child's privileges).

    python live_kg.py --account snwflk2
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict, deque
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import accounts
import result_cache

DATA_DIR = result_cache.GRAPHS.root
ROLE_KINDS = ("ROLE", "DATABASE_ROLE", "APPLICATION_ROLE")
SYSTEM_ROLES = {"ACCOUNTADMIN", "SECURITYADMIN", "USERADMIN", "SYSADMIN", "ORGADMIN", "PUBLIC", "GLOBALORGADMIN"}

Q_ROLES = """
SELECT name, owner, comment, role_type, created_on::STRING AS created_on
FROM SNOWFLAKE.ACCOUNT_USAGE.ROLES WHERE deleted_on IS NULL"""

Q_USERS = """
SELECT name, login_name, display_name, email, type, disabled, default_role, default_warehouse,
       has_password, has_rsa_public_key, ext_authn_duo, owner,
       last_success_login::STRING AS last_success_login, created_on::STRING AS created_on
FROM SNOWFLAKE.ACCOUNT_USAGE.USERS WHERE deleted_on IS NULL"""

# role hierarchy = USAGE on a role granted to another role
Q_HIERARCHY = """
SELECT granted_to, grantee_name, granted_on, name, table_catalog, granted_by
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES
WHERE deleted_on IS NULL AND privilege = 'USAGE'
  AND granted_on IN ('ROLE', 'DATABASE_ROLE', 'APPLICATION_ROLE')
  AND granted_to IN ('ROLE', 'DATABASE_ROLE', 'APPLICATION_ROLE')"""

Q_USER_GRANTS = """
SELECT g.grantee_name AS user_name, g.role, g.granted_to, g.granted_by
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_USERS g
JOIN SNOWFLAKE.ACCOUNT_USAGE.USERS u ON u.name = g.grantee_name AND u.deleted_on IS NULL
WHERE g.deleted_on IS NULL"""

# object privileges, one row per grantee x object with the privilege list
Q_PRIVS = """
SELECT granted_to, grantee_name, granted_on, table_catalog, table_schema, name,
       ARRAY_AGG(DISTINCT privilege) WITHIN GROUP (ORDER BY privilege) AS privileges,
       MAX(grant_option) AS grant_option
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES
WHERE deleted_on IS NULL
  AND granted_to IN ('ROLE', 'DATABASE_ROLE', 'APPLICATION_ROLE')
  AND NOT (privilege = 'USAGE' AND granted_on IN ('ROLE', 'DATABASE_ROLE', 'APPLICATION_ROLE'))
  AND granted_on <> 'USER'
GROUP BY ALL"""


def role_id(kind: str, name: str, db: str | None) -> str:
    if kind == "DATABASE_ROLE":
        return f"DR:{db}.{name}"
    if kind == "APPLICATION_ROLE":
        return f"AR:{db}.{name}"
    return f"R:{name}"


def obj_name(kind: str, db: str | None, schema: str | None, name: str) -> str:
    if kind in ("ACCOUNT", "WAREHOUSE", "DATABASE", "INTEGRATION", "COMPUTE_POOL", "RESOURCE_MONITOR", "USER",
                "ROLE", "EXTERNAL_VOLUME", "FAILOVER_GROUP", "REPLICATION_GROUP", "NETWORK_POLICY"):
        return name
    return ".".join(p for p in (db, schema, name) if p)


def snapshot_descriptor(account: str | None) -> dict:
    name, identity = accounts.cache_identity(account)
    return {"producer": result_cache.PRODUCER, "account": name, "identity": identity,
            "dataset": "live-rbac", "source_kind": "live-account-snapshot"}


def snapshot(account: str | None):
    return result_cache.GRAPHS.get(snapshot_descriptor(account))


def path_for(account: str) -> Path:
    return result_cache.GRAPHS.root / (result_cache.digest(snapshot_descriptor(account)) + ".json")


# ------------------------------------------------------------------------------------------ build
def build(account: str | None = None) -> dict:
    with accounts._lock, result_cache.INVALIDATION_LOCK:
        descriptor = snapshot_descriptor(account)
        ticket = result_cache.GRAPHS.begin(descriptor)
    try:
        return _build(descriptor, ticket)
    finally:
        result_cache.GRAPHS.finish(descriptor, ticket)


def _run_query(name: str, identity: str, conn, sql: str):
    accounts.assert_read_only_sql(sql)
    for attempt in range(2):
        cursor = conn.cursor()
        try:
            cursor.execute(sql)
            columns = [column[0].lower() for column in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        except Exception as error:
            try:
                cursor.close()
            except Exception:
                pass
            message = str(error).lower()
            stream_failure = "error getting next batch from stream" in message or "failed to convert rows" in message
            if attempt or not stream_failure:
                raise
            accounts.close(name)
            conn = accounts.connect(name, expected_identity=identity)
        else:
            cursor.close()
            return conn, rows
    raise RuntimeError("Snowflake query retry exhausted")


def _build(descriptor, ticket):
    name = descriptor["account"]
    conn = accounts.connect(name, expected_identity=descriptor["identity"])

    def run(sql: str) -> list[dict]:
        nonlocal conn
        conn, rows = _run_query(name, descriptor["identity"], conn, sql)
        return rows

    info = run("SELECT CURRENT_ORGANIZATION_NAME() org, CURRENT_ACCOUNT_NAME() account_name, "
               "CURRENT_ACCOUNT() locator, CURRENT_REGION() region, CURRENT_ROLE() role")[0]

    nodes: dict[str, dict] = {}
    for r in run(Q_ROLES):
        rid = role_id("ROLE", r["name"], None)
        nodes[rid] = {"id": rid, "type": "system_role" if r["name"] in SYSTEM_ROLES else "role", "name": r["name"],
                      "owner": r["owner"], "comment": r["comment"], "created_on": r["created_on"]}
    for u in run(Q_USERS):
        uid = f"U:{u['name']}"
        nodes[uid] = {"id": uid, "type": "user", "name": u["name"], "login_name": u["login_name"],
                      "email": u["email"], "user_type": u["type"], "disabled": str(u["disabled"]).upper() == "TRUE",
                      "default_role": u["default_role"], "default_warehouse": u["default_warehouse"],
                      "auth": [k for k, f in (("password", "has_password"), ("keypair", "has_rsa_public_key"),
                                              ("duo_mfa", "ext_authn_duo")) if str(u[f]).upper() == "TRUE"],
                      "owner": u["owner"], "last_success_login": u["last_success_login"], "created_on": u["created_on"]}

    def ensure_role(kind: str, n: str, db: str | None) -> str:
        rid = role_id(kind, n, db)
        if rid not in nodes:
            nodes[rid] = {"id": rid, "type": {"DATABASE_ROLE": "database_role", "APPLICATION_ROLE": "application_role"}
                          .get(kind, "role"), "name": n, "database": db}
        return rid

    edges: list[dict] = []
    for e in run(Q_HIERARCHY):
        # grantee database roles live in the same database as the objects they receive (table_catalog)
        parent = ensure_role(e["granted_to"], e["grantee_name"], e["table_catalog"])
        child = ensure_role(e["granted_on"], e["name"], e["table_catalog"])
        edges.append({"src": parent, "dst": child, "type": "INHERITS", "granted_by": e["granted_by"]})

    user_roles: list[dict] = []
    for g in run(Q_USER_GRANTS):
        uid = f"U:{g['user_name']}"
        if uid not in nodes:
            continue
        kind = g["granted_to"] if g["granted_to"] in ROLE_KINDS else "ROLE"
        db, rname = (g["role"].split(".", 1) if kind != "ROLE" and "." in g["role"] else (None, g["role"]))
        rid = ensure_role(kind, rname, db)
        user_roles.append({"src": uid, "dst": rid, "type": "HAS_ROLE", "granted_by": g["granted_by"]})

    privs: list[dict] = []
    for p in run(Q_PRIVS):
        rid = ensure_role(p["granted_to"], p["grantee_name"], p["table_catalog"])
        pl = p["privileges"]
        privs.append({"role": rid, "object_type": p["granted_on"],
                      "object": obj_name(p["granted_on"], p["table_catalog"], p["table_schema"], p["name"]),
                      "privileges": json.loads(pl) if isinstance(pl, str) else list(pl or []),
                      "grant_option": str(p["grant_option"]).upper() == "TRUE"})

    kg = {
        "account": name, "info": info, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "SNOWFLAKE.ACCOUNT_USAGE (ROLES, USERS, GRANTS_TO_ROLES, GRANTS_TO_USERS) - lags up to ~2h",
        "counts": {
            "roles": sum(1 for n in nodes.values() if n["type"] in ("role", "system_role")),
            "database_roles": sum(1 for n in nodes.values() if n["type"] == "database_role"),
            "application_roles": sum(1 for n in nodes.values() if n["type"] == "application_role"),
            "users": sum(1 for n in nodes.values() if n["type"] == "user"),
            "role_edges": len(edges), "user_role_edges": len(user_roles), "privilege_grants": len(privs),
        },
        "nodes": list(nodes.values()), "edges": edges, "user_roles": user_roles, "privileges": privs,
    }
    with accounts._lock, result_cache.INVALIDATION_LOCK:
        if snapshot_descriptor(name) != descriptor or not result_cache.GRAPHS.valid(descriptor, ticket):
            raise ValueError("Graph build invalidated; retry explicitly")
        record = result_cache.GRAPHS.put(descriptor, kg, ticket)
        if record is None:
            reason = result_cache.GRAPHS.last_error or "unknown storage error"
            raise ValueError(f"Graph was not saved: {reason}")
        _index.cache_clear()
        return status(name)


# ------------------------------------------------------------------------------------------ index
class Index:
    def __init__(self, kg: dict):
        self.kg = kg
        self.nodes = {n["id"]: n for n in kg["nodes"]}
        self.children: dict[str, set] = defaultdict(set)   # parent -> roles it inherits
        self.parents: dict[str, set] = defaultdict(set)    # role -> roles that inherit it
        for e in kg["edges"]:
            self.children[e["src"]].add(e["dst"])
            self.parents[e["dst"]].add(e["src"])
        self.user_roles: dict[str, set] = defaultdict(set)
        self.role_users: dict[str, set] = defaultdict(set)
        for e in kg["user_roles"]:
            self.user_roles[e["src"]].add(e["dst"])
            self.role_users[e["dst"]].add(e["src"])
        self.privs: dict[str, list] = defaultdict(list)
        for p in kg["privileges"]:
            self.privs[p["role"]].append(p)

    def closure(self, start: str, graph: dict[str, set], max_depth: int = 50) -> dict[str, int]:
        seen, dq = {start: 0}, deque([start])
        while dq:
            cur = dq.popleft()
            if seen[cur] >= max_depth:
                continue
            for n in graph.get(cur, ()):
                if n not in seen:
                    seen[n] = seen[cur] + 1
                    dq.append(n)
        seen.pop(start)
        return seen


@lru_cache(maxsize=2)
def _index(account: str, identity: str, revision: str) -> Index:
    record = snapshot(account)
    if not record or record["descriptor"]["identity"] != identity or record["checksum"] != revision:
        raise FileNotFoundError("Graph changed; retry the request")
    data = record["data"]
    if not isinstance(data, dict) or data.get("account") != account or not all(
            isinstance(data.get(key), list) for key in ("nodes", "edges", "user_roles", "privileges")):
        raise FileNotFoundError("Invalid graph snapshot; rebuild it")
    return Index(data)


def index(account: str | None) -> Index:
    with accounts._lock, result_cache.INVALIDATION_LOCK:
        name, _ = accounts.get(account)
        record = snapshot(name)
        if record is None:
            raise FileNotFoundError(f"No matching knowledge graph for {name} - build it first")
        return _index(name, record["descriptor"]["identity"], record["checksum"])


def status(account: str | None) -> dict:
    with accounts._lock, result_cache.INVALIDATION_LOCK:
        name, _ = accounts.get(account)
        record = snapshot(name)
        if record is None:
            return {"account": name, "exists": False, "file": str(path_for(name))}
        ix = index(name)
        return {"account": name, "exists": True, "file": str(path_for(name)),
                "generated_at": ix.kg["generated_at"], "info": ix.kg["info"],
                "counts": ix.kg["counts"], "source": ix.kg["source"],
                "source_revision": record["checksum"], "source_kind": "live-account-snapshot",
                "metadata": result_cache.GRAPHS.metadata(record)}


# ------------------------------------------------------------------------------------------ queries
def search(account: str | None, q: str, limit: int = 30) -> list[dict]:
    ix, ql = index(account), q.strip().upper()
    if len(ql) < 2:
        return []
    hits = [n for n in ix.nodes.values() if ql in n["name"].upper() or ql in n["id"].upper()
            or ql in str(n.get("email") or "").upper()]
    hits.sort(key=lambda n: (not n["name"].upper().startswith(ql), n["type"] == "user", len(n["name"])))
    return [{"id": n["id"], "type": n["type"], "name": n["name"], "database": n.get("database")} for n in hits[:limit]]


def _vis_node(ix: Index, nid: str, level: int | None = None, **extra) -> dict:
    n = ix.nodes.get(nid, {"id": nid, "type": "role", "name": nid})
    return {"id": nid, "type": n["type"], "name": n["name"], "level": level, **extra,
            "users": len(ix.role_users.get(nid, ())), "privs": len(ix.privs.get(nid, ()))}


def role_view(account: str | None, rid: str, up: int = 3, down: int = 3, max_users: int = 40) -> dict:
    """Subgraph around a role: roles that inherit it (up), roles it inherits (down), its direct users."""
    ix = index(account)
    if rid not in ix.nodes:
        raise KeyError(f"unknown role {rid}")
    ups = ix.closure(rid, ix.parents, up)
    downs = ix.closure(rid, ix.children, down)
    keep = {rid, *ups, *downs}
    nodes = [_vis_node(ix, rid, 0, focus=True)] + [_vis_node(ix, n, -d) for n, d in ups.items()] \
        + [_vis_node(ix, n, d) for n, d in downs.items()]
    edges = [{"src": e["src"], "dst": e["dst"], "type": "INHERITS"} for e in ix.kg["edges"]
             if e["src"] in keep and e["dst"] in keep]
    users = sorted(ix.role_users.get(rid, ()))
    for u in users[:max_users]:
        nodes.append(_vis_node(ix, u, -1))
        edges.append({"src": u, "dst": rid, "type": "HAS_ROLE"})

    all_down = ix.closure(rid, ix.children)
    all_up = ix.closure(rid, ix.parents)
    effective_users = set(ix.role_users.get(rid, ()))
    for p in all_up:
        effective_users |= ix.role_users.get(p, set())
    direct = ix.privs.get(rid, [])
    inherited = [{**p, "via": p["role"]} for c in all_down for p in ix.privs.get(c, [])]
    return {
        "role": ix.nodes[rid], "nodes": nodes, "edges": edges,
        "direct_users": users, "direct_users_truncated": len(users) > max_users,
        "effective_user_count": len(effective_users),
        "granted_to_roles": sorted(ix.parents.get(rid, ())), "inherits_roles": sorted(ix.children.get(rid, ())),
        "all_ancestors": len(all_up), "all_descendants": len(all_down),
        "reaches_system_roles": sorted(ix.nodes[p]["name"] for p in all_up if ix.nodes.get(p, {}).get("type") == "system_role"),
        "direct_privileges": direct, "inherited_privileges": inherited[:2000],
        "inherited_privileges_total": len(inherited),
    }


def user_view(account: str | None, uid: str) -> dict:
    ix = index(account)
    if uid not in ix.nodes:
        raise KeyError(f"unknown user {uid}")
    direct = ix.user_roles.get(uid, set())
    eff: dict[str, int] = {}
    for r in direct:
        eff[r] = min(eff.get(r, 99), 1)
        for c, d in ix.closure(r, ix.children).items():
            eff[c] = min(eff.get(c, 99), d + 1)
    keep = {*eff}
    nodes = [_vis_node(ix, uid, 0, focus=True)] + [_vis_node(ix, r, d) for r, d in eff.items()]
    edges = [{"src": uid, "dst": r, "type": "HAS_ROLE"} for r in direct] + \
            [{"src": e["src"], "dst": e["dst"], "type": "INHERITS"} for e in ix.kg["edges"]
             if e["src"] in keep and e["dst"] in keep]
    privs = [{**p, "via": p["role"]} for r in eff for p in ix.privs.get(r, [])]
    return {"user": ix.nodes[uid], "nodes": nodes, "edges": edges, "direct_roles": sorted(direct),
            "effective_roles": sorted(eff), "has_admin": sorted(ix.nodes[r]["name"] for r in eff
                                                                if ix.nodes.get(r, {}).get("name") in ("ACCOUNTADMIN", "SECURITYADMIN")),
            "effective_privileges": privs[:3000], "effective_privileges_total": len(privs)}


def insights(account: str | None) -> dict:
    """RBAC hygiene findings for the account."""
    ix = index(account)
    roles = [n for n in ix.nodes.values() if n["type"] in ("role", "system_role")]
    users = [n for n in ix.nodes.values() if n["type"] == "user"]

    def has_admin(uid: str) -> bool:
        for r in ix.user_roles.get(uid, ()):
            if ix.nodes.get(r, {}).get("name") == "ACCOUNTADMIN" or "R:ACCOUNTADMIN" in ix.closure(r, ix.children):
                return True
        return False

    admin_users = [u["name"] for u in users if has_admin(u["id"])]
    orphan = [r["name"] for r in roles if r["type"] == "role" and not ix.parents.get(r["id"])
              and not ix.role_users.get(r["id"]) and not ix.children.get(r["id"])]
    not_under_sysadmin = [r["name"] for r in roles if r["type"] == "role" and ix.privs.get(r["id"])
                          and "R:SYSADMIN" not in ix.closure(r["id"], ix.parents)
                          and "R:ACCOUNTADMIN" not in ix.closure(r["id"], ix.parents)]
    disabled_with_roles = [u["name"] for u in users if u["disabled"] and ix.user_roles.get(u["id"])]
    never_logged = [u["name"] for u in users if not u["last_success_login"] and u.get("user_type") not in ("SERVICE", "LEGACY_SERVICE")]
    pwd_no_mfa = [u["name"] for u in users if "password" in u["auth"] and "duo_mfa" not in u["auth"]
                  and u.get("user_type") not in ("SERVICE", "LEGACY_SERVICE")]
    depth = {r["id"]: max(ix.closure(r["id"], ix.children).values(), default=0) for r in roles}
    deepest = sorted(depth.items(), key=lambda x: -x[1])[:10]

    def item(id_, sev, title, objs, fix):
        return {"id": id_, "severity": sev, "title": title, "count": len(objs), "sample": objs[:50], "fix": fix}

    return {"generated_at": ix.kg["generated_at"], "findings": [
        item("ACCOUNTADMIN_USERS", "high", "Users holding ACCOUNTADMIN (directly or via inheritance)", admin_users,
             "Keep to 2-3 break-glass users with MFA; use SYSADMIN/SECURITYADMIN for daily work"),
        item("PASSWORD_NO_MFA", "high", "Human users with a password but no MFA", pwd_no_mfa,
             "Enforce MFA via authentication policy or move to SSO"),
        item("DISABLED_USERS_WITH_ROLES", "medium", "Disabled users that still hold roles", disabled_with_roles,
             "REVOKE ROLE ... FROM USER or drop the user"),
        item("ROLES_OUTSIDE_SYSADMIN", "medium", "Custom roles with privileges not rolled up to SYSADMIN", not_under_sysadmin,
             "GRANT ROLE <role> TO ROLE SYSADMIN so admins can manage the objects it owns"),
        item("ORPHAN_ROLES", "low", "Roles with no users, no parent and no child roles", orphan,
             "Review and DROP ROLE if unused"),
        item("NEVER_LOGGED_IN", "low", "Human users who never logged in", never_logged,
             "Review provisioning; disable stale accounts"),
    ], "deepest_hierarchies": [{"role": ix.nodes[r]["name"], "depth": d} for r, d in deepest],
        "top_roles_by_users": sorted(({"role": ix.nodes[r]["name"], "users": len(u)} for r, u in ix.role_users.items()
                                      if r in ix.nodes), key=lambda x: -x["users"])[:15]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build the live RBAC knowledge graph for an account")
    ap.add_argument("--account", help="name in accounts.yaml (default account when omitted)")
    a = ap.parse_args()
    print(json.dumps(build(a.account), indent=2))

