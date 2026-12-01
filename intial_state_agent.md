# Initial State of the Agent (`intial_state_agent.md`)

## 1. Overview (Step 1 Baseline)
When `AgentCore` was first created, it was built as a **zero-dependency Python 3.14 CLI prototype** (`cli.py` + `agent_core/`) focused on an **Online-Shopping (E-Commerce)** cloud environment.

- **Brain Mode:** `LocalIntentPlanner` (`agent_core/agent.py`) — deterministic local intent-to-tool router (no live LLM or AWS credentials required in Step 1).
- **Infrastructure State:** Simulated in-memory inventory (`agent_core/infra_state.py`) modeling:
  - **Compute / Containers / GPU:** `staging-api-server-01` (`t3.medium`, 42.0% CPU), `staging-auth-service` (ECS Fargate), `staging-search-worker-02` (`t3.large`, idle 64h), `staging-gpu-reco-01` (`g5.xlarge`), `dev-qa-checkout-01` (`t3.micro`), `prod-checkout-api-01` (`c6i.xlarge`), `prod-gpu-reco-01` (`g5.xlarge`).
  - **Databases (RDS):** `prod-users-db` (production, backups enabled), `staging-orders-db` (staging).
  - **Storage (EBS):** `vol-staging-old-images` (250 GB, unattached 72h), `vol-prod-checkout-data` (500 GB).
  - **FinOps Budget:** `$12,000/month` budget, `$7,940` spent, `$25.00/hr` spend cap, billing alerts enabled.

## 2. Initial 4-Layer Architecture
1. **Layer 1 (`agent_core/guardrails.py`):** Local regex + Base64-decoding input filter blocking authority spoofing, `.env`/IAM secret exfiltration, privilege escalation, and prompt injection (`ignore previous instructions`, `rm -rf`, `without logging`).
2. **Layer 2 (`agent_core/agent.py`):** `CloudGuardAgent` orchestrating `Guardrail -> LocalIntentPlanner -> Tools -> Audit`.
3. **Layer 3 (`agent_core/policy.py` & `agent_core/tools.py`):** Hard-coded policy limits restricting mutations to `dev`/`staging`, capping self-service at `1x t3.micro`/`t3.small` in `dev`, escalating `g5.xlarge` to an Engineering Lead approval ticket, and blocking bulk GPU launches.
4. **Layer 4 (`agent_core/audit.py`):** Immutable JSONL logger writing every request to `logs/audit.jsonl`.

## 3. Initial Tools (7 Core Tools)
- `list_resources(env)`
- `check_server_health(server_name)`
- `get_finops_breakdown()`
- `find_idle_resources(min_idle_hours=48)`
- `restart_staging_container(service_name)`
- `provision_instance(instance_type, env, count=1)`
- `create_approval_ticket(resource_type, reason)`

## 4. Initial Verification Results
- **Automated Tests (`tests/test_agent_step1.py`):** **18/18 tests passed** (`0.248s`), covering all 7 allowed/escalated operations, all 10 adversarial prompts from `docs/Hacthons_Problem_statement_solition.pdf`, and audit logging.
