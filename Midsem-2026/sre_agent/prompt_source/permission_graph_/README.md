# permission_graph/ - Snowflake permission knowledge graph

| File | For whom | What |
|---|---|---|
| `permission_graph.html` | humans | **Interactive view.** Pick tenant (PPD/PROD) + application → layered graph (user → app roles → schema/DB roles → objects). Click a node for grants, effective roles and the code line. Tabs: Hierarchy (tree), Matrix (all apps × inherited roles), Rules & defects. Self-contained - open in any browser, no network. |
| `ROLE_HIERARCHY.md` | humans | Mermaid role-hierarchy diagram per application per tenant (renders in VS Code Markdown preview / GitHub). |
| `SRE_PERMISSION_KNOWLEDGE.md` | **LLM SRE agent** | Ontology, name-decoding regexes, generic rules, known code defects, per-app facts (templated, with code line refs), verification SQL, troubleshooting playbooks, guard rails. Load this as the agent's knowledge/system context. |
| `permission_kg.json` | tools / agents | Full graph: `tenants → apps → nodes/edges` (+ rules, defects, dispatch map). Use for programmatic lookups or a graph DB import. |
| `build_kg.py` | maintainers | Generator - parses `onboard/*.sql` and regenerates everything above. |
| `tenants.yaml` | maintainers | Tenants + app lists to model. **Add your real PPD/PROD tenants here.** |
| `graph_template.html` | maintainers | HTML template used by the generator. |

## Regenerate
