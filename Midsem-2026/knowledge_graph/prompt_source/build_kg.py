"""
build_kg.py - Build the Snowflake PERMISSION KNOWLEDGE GRAPH for DXP tenants.

Source of truth = the provisioning code that sets up every PPD / PROD tenant:
  onboard/snowflake_ms_app_grants_sp.sql        (per application: roles, users, warehouse, grants)
  onboard/plt_snowflake_schema_role_setup_sp.sql (schema C/W/R role pattern)
  onboard/plt_snowflake_create_schema_sp.sql     (schema ownership pattern)
  onboard/plt_snowflake_external_stage_setup_sp.sql (SYS stage / integration pattern)

It statically parses every `snowflake.execute({sqlText: `...`})` inside each `<app>_app()` function,
resolves the JavaScript variables for a concrete tenant (client code + env), and emits:

  permission_kg.json          machine-readable graph (nodes + edges + rules + defects), per tenant/app
  ROLE_HIERARCHY.md           Mermaid role hierarchy per application (renders in VS Code / GitHub)
  SRE_PERMISSION_KNOWLEDGE.md LLM-oriented knowledge graph for the SRE agent
  permission_graph.html       interactive graphical view (self-contained, no network)

Usage:
  python build_kg.py                                # tenants from tenants.yaml
  python build_kg.py --live snwflk2 --tenant T001-p1-001   # compare with real grants (ACCOUNT_USAGE)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ONBOARD = HERE.parent / "onboard"
GRANTS_SP = ONBOARD / "snowflake_ms_app_grants_sp.sql"

# --------------------------------------------------------------------------------------------
# 1. Tenant variable resolution (mirrors the top of snowflake_ms_app_grants_sp)
# --------------------------------------------------------------------------------------------
SPECIAL_WH = {"VEGASYS": "VEGA", "VEGAENT": "VEGA"}


def global_vars(client: str, env: str, app: str, oauth_id: str = "<AZURE_SP_OBJECT_ID>") -> dict[str, str]:
    p, cc, en, an = "DXP", client.upper(), env.upper(), app.upper()
    if an in ("IDXHUB_CLIENT_SPOKE", "IDXHUB_HUB_SPOKE"):
        an_eff = "FLOWX_INTEGRATION"
    else:
        an_eff = an
    if cc == "CLIENT":
        db = f"{cc}_{en}"
    elif cc == "QDSX":
        db = f"{p}_{cc}_{en}_DB"
    else:
        db = f"{cc}_{p}_{en}_DB"
    is_prod = en in ("PROD", "PROD01", "PROD02")
    if cc.startswith("A"):
        cfg, ops = f"{p}_CONFIG_{en}_DB", f"{p}_OPS_{en}_DB"
    else:
        cfg = f"{p}_CONFIG_PROD_DB" if is_prod else f"{p}_CONFIG_PPD_DB"
        ops = f"{p}_OPS_PROD_DB" if is_prod else f"{p}_OPS_PPD_DB"
    if cc == "QDSX":
        wh = f"{p}_{cc}_{en}_{an_eff}_QUERY_WH"
    elif an in SPECIAL_WH:
        wh = f"{cc}_{p}_{en}_ODIN_QUERY_WH"
    else:
        wh = f"{cc}_{p}_{en}_{an_eff}_QUERY_WH"
    rm = f"{cc}_{en}_RM" if en == "PROD" else f"{cc}_NONPROD_RM"
    c_role = f"{db}_{an_eff}_RL"
    if an in ("IDXHUB_CLIENT_SPOKE", "IDXHUB_HUB_SPOKE"):
        c_role = f"{db}_FLOWX_INTEGRATION_RL"
    xhub = "XHUB_DXP_QA_DB" if en == "QA" else "XHUB_DXP_PROD_DB"  # original: non-QA non-PROD also -> PROD
    return {
        "v_program_name": p, "v_client_code": cc, "v_env_name": en, "v_app_name": an_eff, "IN_APP_NAME": app,
        "v_oauth_id": oauth_id, "IN_OAUTH_ID": oauth_id, "v_xhub_hub_db_name": xhub,
        "v_client_db_name": db, "v_config_db_name": cfg, "v_ops_db_name": ops,
        "v_database_r_role": f"{db}_R_RL", "v_warehouse_name": wh, "v_resource_monitor": rm,
        "client_app_c_role": c_role, "client_app_w_role": f"{db}_{an_eff}_W_RL",
        "client_app_r_role": f"{db}_{an_eff}_R_RL",
    }


_TOKEN = re.compile(r'\s*(?:"([^"]*)"|\'([^\']*)\'|([A-Za-z_]\w*)((?:\.\w+\([^)]*\))*))\s*')


def eval_concat(expr: str, env: dict[str, str]) -> str | None:
    """Evaluate the simple JS string expressions used for local vars: "a" + v.toUpperCase() + v.charAt(0)."""
    expr = expr.strip().rstrip(";")
    if "?" in expr:  # ternary (mdma C001 BUAT special-case) -> take the else branch
        expr = expr.rsplit(":", 1)[1]
    out = []
    for part in expr.split("+"):
        m = _TOKEN.fullmatch(part)
        if not m:
            return None
        if m.group(1) is not None or m.group(2) is not None:
            out.append(m.group(1) if m.group(1) is not None else m.group(2))
            continue
        name, calls = m.group(3), m.group(4) or ""
        if name not in env:
            return None
        val = env[name]
        for call in re.findall(r"\.(\w+)\(([^)]*)\)", calls):
            if call[0] == "toUpperCase":
                val = val.upper()
            elif call[0] == "toLowerCase":
                val = val.lower()
            elif call[0] == "charAt":
                val = val[int(call[1] or 0)] if val else ""
            elif call[0] == "trim":
                val = val.strip()
            else:
                return None
        out.append(val)
    return "".join(out)


# --------------------------------------------------------------------------------------------
# 2. Parse the procedure into functions -> statements
# --------------------------------------------------------------------------------------------
SQL_RE = re.compile(r"sqlText\s*:\s*`([^`]*)`")
FUNC_RE = re.compile(r"^\s*function\s+(\w+)\s*\(")
LOCAL_RE = re.compile(r"^\s*(?:var|let)\s+(\w+)\s*=\s*(.+?);?\s*$")
DISPATCH_RE = re.compile(r'IN_APP_NAME\s*==\s*"([A-Z0-9_]+)"')
CALL_RE = re.compile(r"var\s+out_func\s*=\s*(\w+)\(")


def strip_block_comments(lines: list[str]) -> list[str]:
    out, in_c = [], False
    for ln in lines:
        res, i = "", 0
        while i < len(ln):
            if in_c:
                j = ln.find("*/", i)
                if j < 0:
                    i = len(ln)
                else:
                    in_c, i = False, j + 2
            else:
                j = ln.find("/*", i)
                k = ln.find("`", i)
                if j < 0 or (0 <= k < j and ln.find("`", k + 1) > j):  # /* inside a template string
                    res += ln[i:] if j < 0 else ln[i:j + 2]
                    i = len(ln) if j < 0 else j + 2
                else:
                    res += ln[i:j]
                    in_c, i = True, j + 2
        out.append(res)
    return out


def parse_procedure(path: Path) -> tuple[dict, dict, list]:
    raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    lines = strip_block_comments(raw)
    funcs: dict[str, dict] = {}
    cur, depth, base = None, 0, 0
    dispatch: dict[str, str] = {}
    pending_app = None
    for no, ln in enumerate(lines, 1):
        code = re.sub(r"`[^`]*`", "``", ln)
        if code.lstrip().startswith("//"):
            continue
        m = FUNC_RE.match(code)
        if m:
            cur = {"name": m.group(1), "line": no, "stmts": [], "locals": []}
            funcs[cur["name"]] = cur
            depth, base = 0, None
        dm = DISPATCH_RE.search(code)
        if dm:
            pending_app = dm.group(1)
        cm = CALL_RE.search(code)
        if cm and pending_app:
            dispatch[pending_app] = cm.group(1)
            pending_app = None
        if cur is not None:
            lm = LOCAL_RE.match(code)
            if lm and lm.group(1) not in ("set_tag_value", "out_func", "result"):
                cur["locals"].append((lm.group(1), raw[no - 1].strip().split("=", 1)[1].strip().rstrip(";"), no))
            sm = SQL_RE.search(ln)
            if sm:
                cur["stmts"].append({"sql": " ".join(sm.group(1).split()), "line": no,
                                     "conditional": base is not None and depth > base + 1})
            opens, closes = code.count("{"), code.count("}")
            if base is None and opens:
                base = depth
            depth += opens - closes
            if base is not None and depth <= base and closes:
                cur = None
    # common block: statements outside any function before the first function (create roles, WH, RM)
    common = []
    first_fn = min((f["line"] for f in funcs.values()), default=len(lines))
    for no, ln in enumerate(lines[:first_fn - 1], 1):
        if ln.lstrip().startswith("//"):
            continue
        sm = SQL_RE.search(ln)
        if sm:
            common.append({"sql": " ".join(sm.group(1).split()), "line": no, "conditional": False})
    return funcs, dispatch, common


# --------------------------------------------------------------------------------------------
# 3. SQL statement -> graph facts
# --------------------------------------------------------------------------------------------
OBJ_TYPES = r"(TABLES|VIEWS|DYNAMIC TABLES|MATERIALIZED VIEWS|FUNCTIONS|PROCEDURES|SEQUENCES|FILE FORMATS|STAGES|STREAMS|TASKS|EXTERNAL TABLES|SCHEMAS|PIPES|ALERTS|SECRETS|NOTEBOOKS|STREAMLITS|MODELS|SEMANTIC VIEWS|CORTEX SEARCH SERVICES)"
R_ROLE_TO_ROLE = re.compile(r"^GRANT\s+(?:DATABASE\s+)?ROLE\s+([\w\.\"$]+)\s+TO\s+ROLE\s+([\w\.\"$]+)", re.I)
R_ROLE_TO_USER = re.compile(r"^GRANT\s+ROLE\s+([\w\.\"$]+)\s+TO\s+USER\s+([\w\.\"\-<>$]+)", re.I)
R_BULK = re.compile(rf"^(GRANT|REVOKE)\s+(.+?)\s+ON\s+(ALL|FUTURE)\s+{OBJ_TYPES}\s+IN\s+(SCHEMA|DATABASE)\s+([\w\.\"$]+)\s+(?:TO|FROM)\s+ROLE\s+([\w\.\"$]+)", re.I)
R_OBJ = re.compile(r"^(GRANT|REVOKE)\s+(.+?)\s+ON\s+(DATABASE|SCHEMA|WAREHOUSE|INTEGRATION|ACCOUNT|TABLE|VIEW|STAGE|FUNCTION|PROCEDURE|DYNAMIC TABLE|TAG|RESOURCE MONITOR|EXTERNAL VOLUME|COMPUTE POOL|USER)\s*([\w\.\"$()]*)\s+(?:TO|FROM)\s+ROLE\s+([\w\.\"$]+)", re.I)
R_REVOKE_ROLE = re.compile(r"^REVOKE\s+ROLE\s+([\w\.\"$]+)\s+FROM\s+ROLE\s+([\w\.\"$]+)", re.I)
R_CREATE = re.compile(r"^CREATE\s+(?:OR\s+REPLACE\s+)?(ROLE|USER|WAREHOUSE|RESOURCE MONITOR|NETWORK POLICY|SCHEMA|DATABASE|STORAGE INTEGRATION|STAGE|DATABASE ROLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w\.\"\-<>$]+)", re.I)
R_ALTER_NP = re.compile(r"^ALTER\s+USER\s+([\w\"\-<>$]+)\s+SET\s+NETWORK_POLICY\s*=\s*([\w$]+)", re.I)
R_ALTER_WH_RM = re.compile(r"^ALTER\s+WAREHOUSE\s+([\w$]+)\s+SET\s+RESOURCE_MONITOR\s*=\s*([\w$]+)", re.I)
R_ALTER_USER_DEF = re.compile(r"^ALTER\s+USER\s+([\w\"\-<>$]+)\s+SET\s+DEFAULT_(ROLE|WAREHOUSE)\s*=\s*([\w$]+)", re.I)
R_USER_DEFAULTS = re.compile(r"DEFAULT_ROLE\s*=\s*([\w$]+).*?DEFAULT_WAREHOUSE\s*=\s*([\w$]+)", re.I)


def clean(name: str) -> str:
    return name.strip().strip('"').strip(";").upper() if not name.startswith('"<') else name.strip('"')


def resolve(sql: str, env: dict[str, str], unknown: set) -> str:
    def rep(m):
        v = m.group(1).strip()
        if v in env:
            return env[v]
        base = v.split(".")[0]
        if base in env and v.endswith(".toUpperCase()"):
            return env[base].upper()
        if base in env and v.endswith(".toLowerCase()"):
            return env[base].lower()
        unknown.add(v)
        return "{" + v + "}"
    return re.sub(r"\$\{([^}]+)\}", rep, sql)


def classify(name: str, ctx: dict) -> str:
    n = name.upper()
    db, cfg, ops = ctx["v_client_db_name"], ctx["v_config_db_name"], ctx["v_ops_db_name"]
    if n in ("SYSADMIN", "ACCOUNTADMIN", "SECURITYADMIN", "USERADMIN", "PUBLIC"):
        return "system_role"
    if n in (ctx["client_app_c_role"], ctx["client_app_w_role"], ctx["client_app_r_role"]):
        return "app_role"
    if n.endswith("_RL"):
        for d in (db, cfg, ops):
            if n in (f"{d}_RW_RL", f"{d}_W_RL", f"{d}_R_RL", f"{d}_POLICY_ADMIN_RL"):
                return "database_role"
            if n.startswith(d + "_") and re.search(r"_(C|W|R)_RL$", n):
                return "schema_role"
        if re.search(r"_(C|W|R|RW)_RL$", n):
            return "foreign_role"   # role of another DB (XHUB, replication, DFSSCD ...)
        return "functional_role"
    return "role"


def role_meta(name: str, ctx: dict) -> dict:
    """Decompose a role name -> database / schema / access level (C=create, W=write, R=read, RW=owner)."""
    n = name.upper()
    for d in sorted({ctx["v_client_db_name"], ctx["v_config_db_name"], ctx["v_ops_db_name"]}, key=len, reverse=True):
        if n.startswith(d + "_"):
            rest = n[len(d) + 1:]
            m = re.fullmatch(r"(?:(\w+?)_)?(C|W|R|RW)_RL", rest)
            if m:
                return {"database": d, "schema": m.group(1), "level": m.group(2)}
            m = re.fullmatch(r"(\w+?)_RL", rest)
            if m:
                return {"database": d, "schema": None, "level": "APP", "app": m.group(1)}
    m = re.fullmatch(r"(\w+_DB)_(?:(\w+?)_)?(C|W|R|RW)_RL", n)
    if m:
        return {"database": m.group(1), "schema": m.group(2), "level": m.group(3)}
    return {}


class Graph:
    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []

    def node(self, nid: str, ntype: str, **attrs) -> str:
        n = self.nodes.setdefault(nid, {"id": nid, "type": ntype, "apps": []})
        if ntype != "role" and n["type"] in ("role", "object"):
            n["type"] = ntype
        for k, v in attrs.items():
            if v not in (None, "", {}):
                n[k] = v
        return nid

    def edge(self, src: str, dst: str, etype: str, app: str, line: int, conditional: bool, **attrs):
        e = {"src": src, "dst": dst, "type": etype, "app": app, "line": line}
        if conditional:
            e["conditional"] = True
        e.update({k: v for k, v in attrs.items() if v not in (None, "", [])})
        self.edges.append(e)
        for nid in (src, dst):
            if nid in self.nodes and app not in self.nodes[nid]["apps"]:
                self.nodes[nid]["apps"].append(app)


def obj_id(kind: str, name: str) -> str:
    return f"{kind.upper()}:{clean(name)}" if name else kind.upper()


def ingest(g: Graph, stmt: dict, ctx: dict, app: str, unknown: set, unparsed: list):
    sql = resolve(stmt["sql"], ctx, unknown).rstrip(";").strip()
    ln, cond = stmt["line"], stmt["conditional"]

    def role(n):
        n = clean(n)
        return g.node(n, classify(n, ctx), **role_meta(n, ctx))

    if m := R_ROLE_TO_ROLE.match(sql):
        child, parent = role(m.group(2)), role(m.group(1))
        g.edge(child, parent, "INHERITS", app, ln, cond)          # child receives parent's privileges
    elif m := R_ROLE_TO_USER.match(sql):
        u = g.node(clean(m.group(2)), "user")
        g.edge(u, role(m.group(1)), "HAS_ROLE", app, ln, cond)
    elif m := R_REVOKE_ROLE.match(sql):
        g.edge(role(m.group(2)), role(m.group(1)), "REVOKED_INHERITS", app, ln, cond)
    elif m := R_BULK.match(sql):
        verb, privs, scope, otype, ctype, cname, r = m.groups()
        container = g.node(obj_id(ctype, cname), ctype.lower())
        etype = ("OWNS" if "OWNERSHIP" in privs.upper() else "PRIV") + ("" if verb.upper() == "GRANT" else "_REVOKED")
        g.edge(role(r), container, etype, app, ln, cond, privileges=[p.strip().upper() for p in privs.split(",")],
               scope=scope.upper(), object_type=otype.upper())
    elif m := R_OBJ.match(sql):
        verb, privs, otype, oname, r = m.groups()
        target = g.node(obj_id(otype, oname), otype.lower().replace(" ", "_"))
        etype = ("OWNS" if "OWNERSHIP" in privs.upper() else "PRIV") + ("" if verb.upper() == "GRANT" else "_REVOKED")
        g.edge(role(r), target, etype, app, ln, cond, privileges=[p.strip().upper() for p in privs.split(",")],
               scope="OBJECT")
    elif m := R_CREATE.match(sql):
        kind, name = m.group(1).upper(), clean(m.group(2))
        if kind == "ROLE":
            role(name)
        elif kind == "USER":
            attrs = {}
            if d := R_USER_DEFAULTS.search(sql):
                attrs = {"default_role": d.group(1).upper(), "default_warehouse": d.group(2).upper()}
            attrs["auth"] = "EXTERNAL_OAUTH (Azure SP object id)" if name.startswith("<") or name == ctx["v_oauth_id"].upper() else "local process user"
            g.node(name, "user", **attrs)
            g.edge(app_node(g, app), name, "CREATES", app, ln, cond)
        else:
            nid = g.node(obj_id(kind.replace(" ", "_"), name), kind.lower().replace(" ", "_"))
            if kind == "RESOURCE MONITOR":
                g.nodes[nid]["detail"] = "100 credits/week; notify 50/75/85%, suspend 95%, suspend_immediate 100%"
            if kind == "WAREHOUSE":
                g.nodes[nid]["detail"] = "XSMALL, auto_suspend 60s, auto_resume, 1 cluster"
            g.edge(app_node(g, app), nid, "CREATES", app, ln, cond, replace=("OR REPLACE" in sql.upper()) or None)
    elif m := R_ALTER_NP.match(sql):
        u = g.node(clean(m.group(1)), "user")
        g.edge(u, g.node(obj_id("NETWORK_POLICY", m.group(2)), "network_policy"), "RESTRICTED_BY", app, ln, cond)
    elif m := R_ALTER_WH_RM.match(sql):
        g.edge(g.node(obj_id("WAREHOUSE", m.group(1)), "warehouse"),
               g.node(obj_id("RESOURCE_MONITOR", m.group(2)), "resource_monitor"), "LIMITED_BY", app, ln, cond)
    elif m := R_ALTER_USER_DEF.match(sql):
        u = g.node(clean(m.group(1)), "user")
        g.nodes[u][f"default_{m.group(2).lower()}"] = m.group(3).upper()
    else:
        unparsed.append({"app": app, "line": ln, "sql": sql[:300]})


def app_node(g: Graph, app: str) -> str:
    return g.node(f"APP:{app}", "application")


# --------------------------------------------------------------------------------------------
# 4. Structural rules from the other procedures (hand-modelled from their code)
# --------------------------------------------------------------------------------------------
RULES = {
    "schema_roles": {
        "source": "plt_snowflake_schema_role_setup_sp.sql / plt_snowflake_create_schema_sp.sql",
        "pattern": "<DB>_<SCHEMA>_{C|W|R}_RL for every schema except PUBLIC, INFORMATION_SCHEMA",
        "C": "USAGE on DB+schema; CREATE TABLE, DYNAMIC TABLE, VIEW, FUNCTION, SEQUENCE, PROCEDURE, FILE FORMAT, TASK, STREAM; "
             "SELECT all/future tables+views+streams; USAGE functions/procedures/sequences/file formats; MONITOR,OPERATE tasks; "
             "OWNS FUTURE tables/views/functions/procedures/sequences/file formats/streams (NOT tasks)",
        "W": "USAGE on DB+schema; SELECT,INSERT,UPDATE,DELETE,TRUNCATE all/future tables; SELECT,OPERATE dynamic tables; "
             "SELECT views; USAGE functions/procedures/stages",
        "R": "USAGE on DB+schema; SELECT tables/views; USAGE functions/procedures/stages (all + future)",
        "rollup": "<SCHEMA>_C_RL -> <DB>_RW_RL ; <SCHEMA>_W_RL -> <DB>_W_RL ; <SCHEMA>_R_RL -> <DB>_R_RL ; every role -> SYSADMIN",
        "ownership": "Schema owned by <DB>_RW_RL (COPY CURRENT GRANTS); schemas are WITH MANAGED ACCESS",
        "db_owner_extra": "<DB>_RW_RL has EXECUTE TASK ON ACCOUNT",
    },
    "sys_schema": {
        "source": "plt_snowflake_external_stage_setup_sp.sql",
        "pattern": "<DB>.SYS holds only external stages. SYS_C_RL owns all/future stages + CREATE STAGE; SYS_W_RL/SYS_R_RL USAGE on stages",
        "integration": "STORAGE INTEGRATION <DB>_<APP>_INT (azure://<storageacct>.blob.core.windows.net/<container>) USAGE -> SYS_C/W/R",
        "stage": "<DB>.SYS.<DB>_<APP>_EXT_STG_1",
        "app_link": "SYS_C_RL -> <APP>_RL ; SYS_W_RL -> <APP>_W_RL ; SYS_R_RL -> <APP>_R_RL",
        "apps": ["FLOWX_INTEGRATION", "WHSA", "INFO360", "MKTDL", "VEGAENT"],
        "container": "client code (lower); VEGAENT/VEGASYS -> 'opturo'; UNLOAD -> 'unload'",
    },
    "app_common": {
        "source": "snowflake_ms_app_grants_sp.sql (header)",
        "roles": "<DB>_<APP>_RL (C, used by OAuth user), <DB>_<APP>_W_RL, <DB>_<APP>_R_RL - all granted to SYSADMIN",
        "warehouse": "<CC>_DXP_<ENV>_<APP>_QUERY_WH (VEGASYS/VEGAENT share _ODIN_QUERY_WH; QDSX: DXP_QDSX_<ENV>_<APP>_QUERY_WH)",
        "resource_monitor": "PROD: <CC>_PROD_RM ; else <CC>_NONPROD_RM (100 credits weekly)",
        "oauth_user": "\"<Azure SP object id>\" DEFAULT_ROLE=<DB>_<APP>_RL DEFAULT_WAREHOUSE=<WH>; granted <DB>_<APP>_RL",
        "azure_link": "Azure app role value session:role:<DB>_<APP>_RL on resource app snowflake-<env>-oauth-spn01",
    },
    "tags": {
        "source": "plt_snowflake_dxp_wh_tag_sp.sql",
        "tags": "DXP_TAG_DB.TAGS.{METERING_CATEGORY, SUB_METERING_CATEGORY, CLIENT_CODE, ENVIRONMENT, ENVIRONMENT_USAGE, ENVIRONMENT_INDEX, TENANT_ID} on each app warehouse",
    },
}


def detect_defects(funcs: dict, dispatch: dict, common: list) -> list[dict]:
    d = []
    for app, fn in sorted(dispatch.items()):
        if fn not in funcs:
            d.append({"id": f"MISSING_FUNCTION_{app}", "severity": "high",
                      "text": f"App {app} dispatches to {fn}() which does not exist -> proc returns 'Failed: ... {fn} is not defined'"})
    defined_not_dispatched = sorted(set(funcs) - set(dispatch.values()))
    for fn in defined_not_dispatched:
        d.append({"id": f"UNREACHABLE_{fn}", "severity": "low", "text": f"function {fn}() exists but no APP_NAME dispatches to it"})
    d += [
        {"id": "ALWAYS_TRUE_CONDITION", "severity": "low",
         "text": "Header uses v_client_code != 'config' || v_client_code != 'CONFIG' ... which is always true: warehouse + resource monitor are created for every client incl. CONFIG/OPS"},
        {"id": "XHUB_NONPROD_POINTS_TO_PROD", "severity": "high",
         "text": "v_xhub_hub_db_name = XHUB_DXP_PROD_DB for every env except QA. Effect: in PPD/DEV tenants the app role "
                 "<DB>_FLOWX_INTEGRATION_RL (flowx_integration_app, idxhub_hub_spoke_app, idxhub_client_spoke_app) is granted XHUB_DXP_PROD_DB_{CONFIG,DMA,DWH,...}_R_RL "
                 "-> a non-prod OAuth user can read PROD XHUB data. Expected by design? confirm; otherwise env-segregation breach"},
        {"id": "RM_PROD01_IS_NONPROD", "severity": "medium",
         "text": "Resource monitor name is <CC>_PROD_RM only when env == 'PROD'; PROD01/PROD02 get <CC>_NONPROD_RM"},
        {"id": "NETWORK_POLICY_OR_REPLACE", "severity": "medium",
         "text": "Some apps use CREATE OR REPLACE NETWORK POLICY -> re-running resets the IP allow list to the hard-coded values"},
        {"id": "UNRECOGNIZED_APP", "severity": "info",
         "text": "Unknown APP_NAME returns 'Unrecongnized APPLICATION_NAME' (typo, not an error) - deploy.sh does not catch it"},
    ]
    return d


# --------------------------------------------------------------------------------------------
# 5. Build per tenant
# --------------------------------------------------------------------------------------------
def build(tenants: list[dict]) -> dict:
    funcs, dispatch, common = parse_procedure(GRANTS_SP)
    kg = {"generated": dt.date.today().isoformat(), "source": str(GRANTS_SP.name), "rules": RULES,
          "dispatch": dispatch, "defects": detect_defects(funcs, dispatch, common), "tenants": {}}
    for t in tenants:
        tkey = f"{t['tenant']}|{t['env'].upper()}"
        tg = {"tenant": t["tenant"], "client": t["client"].upper(), "env": t["env"].upper(),
              "label": t.get("label", ""), "apps": {}}
        for app in t.get("apps") or sorted(dispatch):
            fn = dispatch.get(app.upper())
            ctx = global_vars(t["client"], t["env"], app)
            g, unknown, unparsed = Graph(), set(), []
            app_node(g, ctx["v_app_name"])
            for st in common:
                ingest(g, st, ctx, ctx["v_app_name"], unknown, unparsed)
            if fn in funcs:
                local = dict(ctx)
                for name, expr, _ in funcs[fn]["locals"]:
                    val = eval_concat(expr, local)
                    local[name] = val if val is not None else "{" + name + "}"
                for st in funcs[fn]["stmts"]:
                    ingest(g, st, local, ctx["v_app_name"], unknown, unparsed)
            status = "ok" if fn in funcs else ("missing_function" if fn else "unknown_app")
            tg["apps"][app.upper()] = {
                "function": fn, "function_line": funcs[fn]["line"] if fn in funcs else None, "status": status,
                "app_role": ctx["client_app_c_role"], "write_role": ctx["client_app_w_role"],
                "read_role": ctx["client_app_r_role"], "warehouse": ctx["v_warehouse_name"],
                "resource_monitor": ctx["v_resource_monitor"], "client_db": ctx["v_client_db_name"],
                "config_db": ctx["v_config_db_name"], "ops_db": ctx["v_ops_db_name"],
                "external_stage": ctx["v_app_name"] in RULES["sys_schema"]["apps"],
                "nodes": list(g.nodes.values()), "edges": g.edges,
                "unresolved_vars": sorted(unknown), "unparsed": unparsed,
            }
        kg["tenants"][tkey] = tg
    return kg


# --------------------------------------------------------------------------------------------
# 6. Graph helpers used by the renderers
# --------------------------------------------------------------------------------------------
def inherit_closure(app: dict, start: str) -> dict[str, list[str]]:
    """role -> path from start (effective roles reachable through INHERITS)."""
    adj = defaultdict(set)
    for e in app["edges"]:
        if e["type"] in ("INHERITS", "HAS_ROLE"):
            adj[e["src"]].add(e["dst"])
    revoked = {(e["src"], e["dst"]) for e in app["edges"] if e["type"] == "REVOKED_INHERITS"}
    seen, stack = {start: [start]}, [start]
    while stack:
        cur = stack.pop()
        for nxt in sorted(adj[cur]):
            if (cur, nxt) in revoked or nxt in seen:
                continue
            seen[nxt] = seen[cur] + [nxt]
            stack.append(nxt)
    return seen


def mermaid_for(app_name: str, app: dict) -> str:
    ids, lines = {}, ["flowchart LR"]

    def nid(x):
        if x not in ids:
            ids[x] = f"n{len(ids)}"
        return ids[x]

    types = {n["id"]: n["type"] for n in app["nodes"]}
    seen_edges = set()
    for e in app["edges"]:
        if e["type"] not in ("INHERITS", "HAS_ROLE"):
            continue
        if (e["src"], e["dst"]) in seen_edges:
            continue
        seen_edges.add((e["src"], e["dst"]))
        lines.append(f'  {nid(e["src"])}["{e["src"]}"] --> {nid(e["dst"])}["{e["dst"]}"]')
    wh = f'WAREHOUSE:{app["warehouse"]}'
    lines.append(f'  {nid(app["app_role"])} -. USAGE,MONITOR .-> {nid(wh)}[("{app["warehouse"]}")]')
    for x, i in ids.items():
        t = types.get(x, "")
        cls = {"user": "user", "app_role": "app", "schema_role": "schema", "database_role": "db",
               "system_role": "sys", "foreign_role": "foreign"}.get(t, "obj")
        lines.append(f"  class {i} {cls}")
    lines += ["  classDef user fill:#fde68a,stroke:#b45309,color:#111",
              "  classDef app fill:#bfdbfe,stroke:#1d4ed8,color:#111",
              "  classDef schema fill:#bbf7d0,stroke:#15803d,color:#111",
              "  classDef db fill:#ddd6fe,stroke:#6d28d9,color:#111",
              "  classDef sys fill:#fecaca,stroke:#b91c1c,color:#111",
              "  classDef foreign fill:#fbcfe8,stroke:#be185d,color:#111",
              "  classDef obj fill:#e5e7eb,stroke:#374151,color:#111"]
    return "\n".join(lines)


def write_hierarchy_md(kg: dict, path: Path):
    out = ["# Snowflake Role Hierarchy per Application", "",
           f"Generated {kg['generated']} from `{kg['source']}` by `build_kg.py`. Regenerate after any procedure change.",
           "", "Arrow `A --> B` means **A is granted role B** (A inherits all privileges of B).",
           "Colours: yellow = user, blue = application role, green = schema role, purple = database role, "
           "pink = role of another database, red = system role, grey = object.", "",
           "Generic rule for every schema (from `plt_snowflake_schema_role_setup_sp`):", "",
           "```mermaid", "flowchart LR",
           '  C["&lt;DB&gt;_&lt;SCHEMA&gt;_C_RL<br/>create + read"] --> RW["&lt;DB&gt;_RW_RL<br/>DB owner"]',
           '  W["&lt;DB&gt;_&lt;SCHEMA&gt;_W_RL<br/>DML"] --> DW["&lt;DB&gt;_W_RL"]',
           '  R["&lt;DB&gt;_&lt;SCHEMA&gt;_R_RL<br/>read"] --> DR["&lt;DB&gt;_R_RL"]',
           '  RW --> S[SYSADMIN]', '  DW --> S', '  DR --> S', "```", "",
           "(read as: SYSADMIN is granted DB roles, DB roles are granted schema roles.)", ""]
    for tkey, t in kg["tenants"].items():
        out += [f"## Tenant {t['tenant']} - {t['env']} {('(' + t['label'] + ')') if t['label'] else ''}", ""]
        for app_name, app in sorted(t["apps"].items()):
            out += [f"### {app_name}", ""]
            if app["status"] != "ok":
                out += [f"> Status: **{app['status']}** (dispatches to `{app['function']}`)", ""]
                continue
            out += [f"- Login user: OAuth user `\"<Azure SP object id>\"` → default role `{app['app_role']}`, "
                    f"warehouse `{app['warehouse']}` (monitor `{app['resource_monitor']}`)",
                    f"- Code: `{kg['source']}` function `{app['function']}()` line {app['function_line']}", "",
                    "```mermaid", mermaid_for(app_name, app), "```", ""]
    path.write_text("\n".join(out), encoding="utf-8")


# --------------------------------------------------------------------------------------------
# 7. LLM knowledge file for the SRE agent
# --------------------------------------------------------------------------------------------
def write_sre_md(kg: dict, path: Path):
    o = []
    o += ["# SRE KNOWLEDGE GRAPH - Snowflake permissions for DXP tenants",
          "",
          "<!-- Audience: an LLM SRE agent. Facts are compact triples. Generated by permission_graph/build_kg.py -->",
          f"generated: {kg['generated']} | source: onboard/{kg['source']} (+ schema/stage/tag procs) | "
          "model = what the provisioning code GRANTS; verify live with the queries in section 6.",
          "",
          "## 0. How to use this file",
          "1. Identify tenant/env/app from the error (user name, role name, warehouse name, DB name).",
          "2. Decode names with section 2 regexes.",
          "3. Find the expected grants in section 5 (per app) or the generic rules in section 3.",
          "4. Run the verification SQL in section 6 and diff expected vs actual.",
          "5. Apply the playbook in section 7. Never grant directly to users - grant roles to roles, as the model does.",
          "",
          "## 1. Ontology",
          "| Node type | Meaning |",
          "|---|---|",
          "| application | an DXP micro-service (PORTAL, LEDG, ...) - one Azure SPN + one Snowflake OAuth user |",
          "| user | `\"<Azure SP object id>\"` (External OAuth) or local process user `S<E>OADP_<CC>_<ENV>_<APP>_USR*` |",
          "| app_role | `<DB>_<APP>_RL` (C, default role of OAuth user), `<DB>_<APP>_W_RL`, `<DB>_<APP>_R_RL` |",
          "| schema_role | `<DB>_<SCHEMA>_C_RL / _W_RL / _R_RL` |",
          "| database_role | `<DB>_RW_RL` (owner), `<DB>_W_RL`, `<DB>_R_RL`, `<DB>_POLICY_ADMIN_RL` (account roles, not DATABASE ROLE objects) |",
          "| foreign_role | role of a shared/other DB (XHUB_DXP_*, DXP_CONFIG_*, DXP_OPS_*, SFDB_* replication, *_DFSSCD_DB) |",
          "| system_role | SYSADMIN etc. - every created role is granted to SYSADMIN |",
          "| warehouse / resource_monitor / network_policy / integration / stage / schema / database | objects |",
          "",
          "| Edge | Direction / meaning |",
          "|---|---|",
          "| INHERITS | `A INHERITS B` = `GRANT ROLE B TO ROLE A` (A gets B's privileges) |",
          "| HAS_ROLE | user has role (`GRANT ROLE r TO USER u`) |",
          "| PRIV | role has privileges on object; scope OBJECT / ALL (existing) / FUTURE (new objects) |",
          "| OWNS | ownership (incl. FUTURE ownership - new objects in the schema are owned by that role) |",
          "| *_REVOKED | code explicitly revokes it (final state = absent) |",
          "| CREATES | app provisioning creates the object |",
          "| RESTRICTED_BY | user -> network policy |  LIMITED_BY | warehouse -> resource monitor |",
          "| conditional | edge only applied in some branch (env/client specific) - check the code line |",
          "",
          "## 2. Name decoding (regex)",
          "```",
          "client DB      ^(?P<CC>[A-Z0-9]+)_DXP_(?P<ENV>[A-Z0-9]+)_DB$            e.g. T001_DXP_PROD_DB",
          "app role       ^(?P<DB>\\w+_DB)_(?P<APP>[A-Z0-9_]+?)_RL$                 e.g. T001_DXP_PROD_DB_PORTAL_RL",
          "app W/R role   ^(?P<DB>\\w+_DB)_(?P<APP>[A-Z0-9_]+?)_(W|R)_RL$",
          "schema role    ^(?P<DB>\\w+_DB)_(?P<SCHEMA>[A-Z0-9]+)_(C|W|R)_RL$        (ambiguous with app W/R role - check schema list)",
          "db role        ^(?P<DB>\\w+_DB)_(RW|W|R)_RL$",
          "warehouse      ^(?P<CC>\\w+)_DXP_(?P<ENV>\\w+)_(?P<APP>\\w+)_QUERY_WH$",
          "res. monitor   ^(?P<CC>\\w+)_(PROD|NONPROD)_RM$",
          "OAuth user     ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$  (= Azure SP object id)",
          "process user   ^S(?P<E>[A-Z])OADP_(?P<CC>\\w+)_.*_(USR(_01)?|ATT_ETL(_\\d+)?)$",
          "Azure SPN      snowflake-<tenant>-<prod|ppd>-oauth-<app>-client-spn01   (app role value session:role:<DB>_<APP>_RL)",
          "env -> shared  PROD/PROD01/PROD02 -> DXP_CONFIG_PROD_DB, DXP_OPS_PROD_DB ; others -> DXP_CONFIG_PPD_DB, DXP_OPS_PPD_DB",
          "               (client code starting with 'A' -> DXP_CONFIG_<ENV>_DB) ; QA tenants use DXP_CONFIG_QA_DB in deploy.sh",
          "```",
          "",
          "## 3. Generic rules (apply to every tenant)"]
    for k, v in kg["rules"].items():
        o.append(f"### {k}")
        for kk, vv in v.items():
            o.append(f"- **{kk}**: {vv if not isinstance(vv, list) else ', '.join(vv)}")
        o.append("")
    o += ["### Effective privilege chain (how a login gets access)",
          "`OAuth user -HAS_ROLE-> <DB>_<APP>_RL -INHERITS-> <DB>_<SCHEMA>_{C|W|R}_RL -PRIV-> schema objects` and "
          "`<DB>_<APP>_RL -PRIV(USAGE,MONITOR)-> <APP>_QUERY_WH -LIMITED_BY-> <CC>_*_RM`. "
          "Only the default role is active at login unless the token requests another role it holds; "
          "secondary roles are not configured by the provisioning code.", "",
          "## 4. Known defects / traps in the provisioning code"]
    for d in kg["defects"]:
        o.append(f"- [{d['severity']}] **{d['id']}** - {d['text']}")
    # Tenants differ only by names -> write facts once with placeholders, keep per-tenant blocks only if they differ
    o += ["", "## 5. Per application facts (templated)", "",
          "Placeholders: `<DB>` client DB, `<CONFIG>` config DB, `<OPS>` ops DB, `<CC>` client code, `<ENV>` env code. "
          "Substitute with the tenant table below. `?` = conditional edge, `Lnnn` = line in onboard/" + kg["source"] + ".", "",
          "| tenant | env | <CC> | <DB> | <CONFIG> | <OPS> | resource monitor | note |", "|---|---|---|---|---|---|---|---|"]
    for t in kg["tenants"].values():
        a0 = next(iter(t["apps"].values()))
        o.append(f"| {t['tenant']} | {t['env']} | {t['client']} | {a0['client_db']} | {a0['config_db']} | {a0['ops_db']} | {a0['resource_monitor']} | {t['label']} |")
    o.append("")

    def templ(text: str, a: dict, t: dict) -> str:
        for real, ph in sorted([(a["client_db"], "<DB>"), (a["config_db"], "<CONFIG>"), (a["ops_db"], "<OPS>"),
                                (f"{t['client']}_DXP_{t['env']}_", "<CC>_DXP_<ENV>_"), (a["resource_monitor"], "<RM>")],
                               key=lambda x: -len(x[0])):
            text = text.replace(real, ph)
        return text

    def app_lines(app_name, a, t) -> list[str]:
        L = []
        if a["status"] != "ok":
            return L
        L.append(f"- roles: C={a['app_role']} W={a['write_role']} R={a['read_role']}")
        L.append(f"- warehouse={a['warehouse']} monitor={a['resource_monitor']} external_stage={a['external_stage']}")
        for u in [n for n in a["nodes"] if n["type"] == "user"]:
            L.append(f"- user {u['id']}: auth={u.get('auth', '?')} default_role={u.get('default_role', '-')} "
                     f"default_wh={u.get('default_warehouse', '-')}")
        by_type, seen = defaultdict(list), set()
        for e in a["edges"]:
            key = (e["src"], e["dst"], e["type"], tuple(e.get("privileges", [])), e.get("scope"), e.get("object_type"))
            if key in seen or e["type"] == "CREATES":
                continue
            seen.add(key)
            c = "?" if e.get("conditional") else ""
            if e["type"] in ("INHERITS", "REVOKED_INHERITS", "HAS_ROLE", "RESTRICTED_BY", "LIMITED_BY"):
                by_type[e["type"]].append(f"{e['src']} -> {e['dst']}{c} L{e['line']}")
            else:
                ot = f" {e['scope']} {e.get('object_type', '')}".rstrip()
                by_type[e["type"]].append(f"{e['src']}: {','.join(e.get('privileges', []))} ON{ot} {e['dst']}{c} L{e['line']}")
        for et in ("HAS_ROLE", "INHERITS", "REVOKED_INHERITS", "OWNS", "PRIV", "OWNS_REVOKED", "PRIV_REVOKED",
                   "RESTRICTED_BY", "LIMITED_BY"):
            if by_type.get(et):
                L.append(f"- {et}:")
                L += [f"  - {x}" for x in by_type[et]]
        eff = inherit_closure(a, a["app_role"])
        L.append(f"- EFFECTIVE roles of {a['app_role']}: {', '.join(sorted(r for r in eff if r != a['app_role']))}")
        if a["unparsed"]:
            L.append(f"- not modelled ({len(a['unparsed'])} stmts): " + " | ".join(u["sql"][:90] for u in a["unparsed"][:5]))
        return [templ(x, a, t) for x in L]

    tlist = list(kg["tenants"].values())
    all_apps = sorted({an for t in tlist for an in t["apps"]})
    for app_name in all_apps:
        variants = {}
        for t in tlist:
            if app_name in t["apps"]:
                a = t["apps"][app_name]
                variants.setdefault("\n".join(app_lines(app_name, a, t)), []).append((t, a))
        t0, a0 = next(iter(variants.values()))[0]
        o.append(f"### APP {app_name}  (status={a0['status']}, code=onboard/{kg['source']}:{a0['function_line']} {a0['function']}())")
        if len(variants) == 1:
            o += [next(iter(variants))] if next(iter(variants)) else []
        else:
            for body, ts in variants.items():
                o.append(f"- variant for tenants: {', '.join(x[0]['tenant'] + '/' + x[0]['env'] for x in ts)}")
                o.append(body)
        o.append("")
    o += ["## 6. Verification SQL (run with a role that can read ACCOUNT_USAGE; data lags up to ~2h)",
          "```sql",
          "-- roles held by an app user / role (direct)",
          "SHOW GRANTS TO USER \"<sp_object_id>\";",
          "SHOW GRANTS TO ROLE <DB>_<APP>_RL;",
          "-- full effective hierarchy of a role (recursive)",
          "WITH RECURSIVE h AS (",
          "  SELECT grantee_name AS role, name AS inherited, 1 AS lvl FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES",
          "   WHERE granted_on='ROLE' AND privilege='USAGE' AND deleted_on IS NULL AND grantee_name='<ROLE>'",
          "  UNION ALL",
          "  SELECT g.grantee_name, g.name, h.lvl+1 FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES g JOIN h ON g.grantee_name=h.inherited",
          "   WHERE g.granted_on='ROLE' AND g.privilege='USAGE' AND g.deleted_on IS NULL AND h.lvl<10)",
          "SELECT * FROM h ORDER BY lvl;",
          "-- why is an action denied?",
          "CALL EXPLAIN_PRIVILEGES(statement => '<failing sql>', missing_only => true, for_role => '<ROLE>');",
          "-- future grants on a schema",
          "SHOW FUTURE GRANTS IN SCHEMA <DB>.<SCHEMA>;",
          "-- user defaults / network policy / login failures",
          "DESC USER \"<sp_object_id>\";",
          "SELECT event_timestamp, user_name, reported_client_type, error_code, error_message FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY",
          " WHERE user_name='<USER>' AND event_timestamp > DATEADD(day,-1,CURRENT_TIMESTAMP()) ORDER BY 1 DESC;",
          "-- warehouse / monitor state",
          "SHOW WAREHOUSES LIKE '<WH>'; SHOW RESOURCE MONITORS LIKE '<CC>_%RM';",
          "-- compare model vs live: python permission_graph/build_kg.py --live <connection> --tenant <tenant> --env <ENV>",
          "```",
          "",
          "## 7. Troubleshooting playbooks",
          "| Symptom / error | Likely cause in this model | Check | Fix (follow the model) |",
          "|---|---|---|---|",
          "| `SQL access control error: Insufficient privileges to operate on schema X` | app role does not inherit `<DB>_X_C_RL` / `_W_RL` | section 5 INHERITS for the app; `SHOW GRANTS TO ROLE <APP>_RL` | `GRANT ROLE <DB>_X_<lvl>_RL TO ROLE <DB>_<APP>_RL` or re-run `SNOWFLAKE_MS_APP_GRANTS_SP` |",
          "| `Object 'DB.SCHEMA.T' does not exist or not authorized` | missing SELECT via schema R/W role, or table created before ALL grant and FUTURE grant missing | `SHOW FUTURE GRANTS IN SCHEMA`; `SHOW GRANTS ON TABLE` | re-run `plt_snowflake_schema_role_setup_sp('<DB>')` (re-applies ALL + FUTURE) |",
          "| New table owned by wrong role / other apps can't see it | FUTURE OWNERSHIP sits with `<SCHEMA>_C_RL`; object created by a different role (managed access schema) | `SHOW TABLES` owner column | `GRANT OWNERSHIP ON TABLE ... TO ROLE <DB>_<SCHEMA>_C_RL COPY CURRENT GRANTS` |",
          "| `No active warehouse` / `Warehouse ... cannot be used` | user default warehouse missing or role lacks USAGE | `DESC USER`; `SHOW GRANTS ON WAREHOUSE <WH>` | `GRANT USAGE,MONITOR ON WAREHOUSE <WH> TO ROLE <APP>_RL`; `ALTER USER ... SET DEFAULT_WAREHOUSE` |",
          "| Warehouse suspended unexpectedly | resource monitor `<CC>_*_RM` hit 95/100% of 100 weekly credits (shared by ALL apps of the client) | `SHOW RESOURCE MONITORS` used_credits | raise quota / move app to its own monitor (change request) |",
          "| OAuth login: `Incorrect username or password` / `Invalid OAuth access token` | Snowflake user name != Azure SP object id, or token role claim missing | `DESC USER`; Azure: app role assignment (admin consent) for `session:role:<APP>_RL` | re-run Azure step 1 with EnableAdminConsent=1; recreate user with the correct object id |",
          "| `Role '<X>' specified in the connect string is not granted to this user` | token requests role not granted to user | `SHOW GRANTS TO USER` | `GRANT ROLE <DB>_<APP>_RL TO USER \"<oid>\"` |",
          "| Process user `...USR_01` login blocked: IP not allowed | user network policy `..._NP` (CREATE OR REPLACE resets list) | `DESC NETWORK POLICY` | add IP via change; note re-provisioning resets it |",
          "| `Failed: ... is not defined` from SNOWFLAKE_MS_APP_GRANTS_SP | dispatch to missing function (see defects: VEGA, SSCD_HUB) | section 4 | fix the procedure |",
          "| Stage `..._EXT_STG_1` access denied / 403 from Azure | app role lacks SYS_*_RL, or Azure storage consent / Blob role missing for integration | `DESC INTEGRATION <DB>_<APP>_INT` (AZURE_CONSENT_URL, MULTI_TENANT_APP_NAME) | grant SYS role; Azure admin grants `Storage Blob Data Contributor` to the Snowflake app |",
          "| Task fails `EXECUTE TASK` | owner role chain lacks `<DB>_RW_RL` (has EXECUTE TASK ON ACCOUNT); tasks are NOT future-owned by C role | `SHOW TASKS` owner | run task as role inheriting `<DB>_RW_RL` |",
          "| Masking/row policy admin errors | `<DB>_POLICY_ADMIN_RL` only created for some apps | section 5 | follow the app's code path |",
          "",
          "## 8. Guard rails for the SRE agent",
          "- Diagnose first (SHOW / EXPLAIN_PRIVILEGES / ACCOUNT_USAGE), propose the minimal GRANT that matches this model, and ask for approval before any GRANT/REVOKE in PPD or PROD.",
          "- Never grant ACCOUNTADMIN/SECURITYADMIN or privileges directly to users; never grant a PROD role into a PPD role or vice versa.",
          "- Prefer re-running the idempotent provisioning proc for the app over hand-made grants, except where defects (section 4) make it destructive (network policies).",
          "- ACCOUNT_USAGE lags; for just-made changes use SHOW GRANTS.",
          ""]
    path.write_text("\n".join(o), encoding="utf-8")


# --------------------------------------------------------------------------------------------
# 8. Interactive HTML
# --------------------------------------------------------------------------------------------
def write_html(kg: dict, path: Path):
    slim = {"generated": kg["generated"], "source": kg["source"], "defects": kg["defects"], "rules": kg["rules"],
            "tenants": {k: {**{kk: vv for kk, vv in t.items() if kk != "apps"},
                            "apps": {an: {kk: vv for kk, vv in a.items() if kk not in ("unparsed",)}
                                     for an, a in t["apps"].items()}} for k, t in kg["tenants"].items()}}
    tpl = (HERE / "graph_template.html").read_text(encoding="utf-8")
    data = json.dumps(slim, separators=(",", ":")).replace("</", "<\\/")
    html = tpl.replace("__KG_DATA__", data).replace("__GENERATED__", kg["generated"])
    path.write_text(html, encoding="utf-8")


# --------------------------------------------------------------------------------------------
# 9. Live comparison (optional) - expected (model) vs actual (ACCOUNT_USAGE) for a tenant
# --------------------------------------------------------------------------------------------
LIVE_SQL = """
SELECT grantee_name, granted_on, name, table_catalog, table_schema, privilege, grant_option
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES
WHERE deleted_on IS NULL
  AND (grantee_name ILIKE %(p)s OR name ILIKE %(p)s)
"""


def live_compare(connection: str, kg: dict, tenant: str, env: str) -> dict:
    import snowflake.connector
    t = kg["tenants"][f"{tenant}|{env.upper()}"]
    db = next(iter(t["apps"].values()))["client_db"]
    conn = snowflake.connector.connect(connection_name=connection)
    cur = conn.cursor()
    cur.execute(LIVE_SQL, {"p": f"{db}%"})
    actual = {(r[0], r[2]) for r in cur.fetchall() if r[1] == "ROLE"}
    conn.close()
    report = {}
    for app_name, a in t["apps"].items():
        exp = {(e["src"], e["dst"]) for e in a["edges"] if e["type"] == "INHERITS" and not e.get("conditional")}
        exp -= {(e["src"], e["dst"]) for e in a["edges"] if e["type"] == "REVOKED_INHERITS"}
        report[app_name] = {"missing_in_snowflake": sorted(f"{c} -> {p}" for c, p in exp - actual)}
    app_roles = {a["app_role"] for a in t["apps"].values()}
    report["_extra_in_snowflake_for_app_roles"] = sorted(
        f"{c} -> {p}" for c, p in actual if c in app_roles and not any(
            (c, p) in {(e["src"], e["dst"]) for e in a["edges"]} for a in t["apps"].values()))
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tenants", default=str(HERE / "tenants.yaml"))
    ap.add_argument("--out", default=str(HERE))
    ap.add_argument("--live", help="Snowflake connection name (connections.toml) for model-vs-live diff")
    ap.add_argument("--tenant")
    ap.add_argument("--env")
    a = ap.parse_args()
    tenants = yaml.safe_load(Path(a.tenants).read_text(encoding="utf-8"))["tenants"]
    kg = build(tenants)
    out = Path(a.out)
    (out / "permission_kg.json").write_text(json.dumps(kg, indent=1), encoding="utf-8")
    write_hierarchy_md(kg, out / "ROLE_HIERARCHY.md")
    write_sre_md(kg, out / "SRE_PERMISSION_KNOWLEDGE.md")
    write_html(kg, out / "permission_graph.html")
    stats = {k: {"apps": len(t["apps"]), "edges": sum(len(x["edges"]) for x in t["apps"].values()),
                 "unparsed": sum(len(x["unparsed"]) for x in t["apps"].values()),
                 "unresolved": sorted({v for x in t["apps"].values() for v in x["unresolved_vars"]})}
             for k, t in kg["tenants"].items()}
    print(json.dumps(stats, indent=1))
    if a.live:
        print(json.dumps(live_compare(a.live, kg, a.tenant, a.env), indent=1))


if __name__ == "__main__":
    main()

