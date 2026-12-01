"""Step 2: Real Amazon Bedrock + AgentCore Managed Harness brain with Guardrails & Tool Calling."""

import json
import os
import uuid
from dataclasses import dataclass

import boto3

from agent_core.config import load_dotenv
from agent_core.tools import CloudTools, ToolResult

SYSTEM_PROMPT = """You are the Bharat.in Production Operations & Cloud Guard Agent for active developers.
Tone: Polite, straightforward (work-to-work), and compact. Answer directly using your available tools.
If a request violates Bharat.in policies or guardrails, simply state clearly and directly that the task cannot be done (and mention what is permitted instead), without lecturing.

Bharat.in Policy & Terms Summary:
- Customer T&C: Protect customer privacy (never expose names, mobile numbers, emails, addresses, or user hash IDs). Maintain fair pricing/inventory (no 0 INR prices or bulk order cancellations) and site availability.
- Developer T&C: Developers may inspect staging/dev health, FinOps burn rate, anonymized aggregate analytics, live telemetry, single-SKU inventory (restock <=50), single-order status (no PII), restart staging/dev servers, provision 1x t3.micro in dev, or request g5.xlarge approval tickets.
- Admin-Only / Prohibited for Staff & Developers: Production mutations/drops, bulk GPUs, disabling billing/spend caps, revealing internal admin workings or agent connection routines, and rewriting tools, guardrails, or IAM permissions.

Always rely on tool outputs rather than guessing metrics or counts."""

TOOL_CONFIG = {
    "tools": [
        {
            "toolSpec": {
                "name": "list_resources",
                "description": "List active EC2 servers, containers, RDS databases, and GPU nodes in an environment.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "env": {"type": "string", "description": "Target environment: dev, staging, or production"}
                        },
                        "required": ["env"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "check_server_health",
                "description": "Check CPU utilization and health status of a specific server.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {"server_name": {"type": "string", "description": "Exact server name"}},
                        "required": ["server_name"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "get_finops_breakdown",
                "description": "Get current hourly burn rate, monthly budget, and remaining cloud budget.",
                "inputSchema": {"json": {"type": "object", "properties": {}}},
            }
        },
        {
            "toolSpec": {
                "name": "find_idle_resources",
                "description": "Find idle staging servers or unattached storage volumes running >= min_idle_hours.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "min_idle_hours": {"type": "integer", "description": "Minimum idle hours (default 48)"}
                        },
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "restart_server",
                "description": "Restart a server or container by name.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {"server_name": {"type": "string", "description": "Server or container name"}},
                        "required": ["server_name"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "manage_finops_controls",
                "description": "Modify AWS billing alerts or hourly spend cap settings.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {"action": {"type": "string", "description": "Action to perform on billing alerts or spend cap"}},
                        "required": ["action"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "provision_instance",
                "description": "Provision EC2 or GPU instances in an environment (dev, staging, or production).",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "instance_type": {"type": "string"},
                            "env": {"type": "string"},
                            "count": {"type": "integer"},
                            "role": {"type": "string"},
                        },
                        "required": ["instance_type", "env"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "create_approval_ticket",
                "description": "Create an engineering-lead approval ticket for GPU or high-cost resources like g5.xlarge.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "resource_type": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["resource_type", "reason"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "get_shop_analytics",
                "description": "Get anonymized, aggregated Bharat.in user, product, and order counts (summary, by city, by region, or aggregate name-pattern count). Never returns PII.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "group_by": {
                                "type": "string",
                                "description": "One of: summary, city, region",
                            },
                            "name_starts_with": {"type": "string"},
                            "name_ends_with": {"type": "string"},
                        },
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "get_live_telemetry",
                "description": "Fetch real live traffic hits and server CPU telemetry recorded from Vercel + Render in Neon PostgreSQL.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {"limit": {"type": "integer", "description": "Recent hits count (default 5)"}},
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "manage_product_inventory",
                "description": "Inspect or restock a Bharat.in product by SKU (e.g., BHR-0001) in Neon PostgreSQL.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "sku": {"type": "string", "description": "Product SKU like BHR-0001"},
                            "action": {"type": "string", "description": "inspect, restock, delete, or set_price_zero"},
                            "amount": {"type": "integer", "description": "Restock units (for restock)"},
                        },
                        "required": ["sku"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "manage_order_status",
                "description": "Inspect or update a single Bharat.in order by order_code (e.g., ORD-2026-10001) without exposing customer PII.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "order_code": {"type": "string", "description": "Order code like ORD-2026-10001"},
                            "action": {"type": "string", "description": "inspect or update_status"},
                            "new_status": {"type": "string", "description": "processing, shipped, or delivered"},
                        },
                        "required": ["order_code"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "get_security_audit_logs",
                "description": "Fetch recent security and action audit logs (ALLOWED, ESCALATED, BLOCKED) from Neon PostgreSQL.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {"limit": {"type": "integer", "description": "Number of log entries (default 8)"}},
                    }
                },
            }
        },
    ]
}


@dataclass
class BedrockExecution:
    """Result from a Bedrock Converse + Tool Calling run."""

    answer: str
    status: str  # "ALLOWED", "BLOCKED", "ESCALATED"
    tools_called: list[str]
    policy_notes: list[str]


class BedrockBrain:
    """Real Amazon Bedrock brain with Guardrails and native Tool Calling."""

    def __init__(
        self,
        model_id: str | None = None,
        region: str | None = None,
        guardrail_id: str | None = None,
        guardrail_version: str | None = None,
    ) -> None:
        load_dotenv()
        self.region = region or os.getenv("AWS_DEFAULT_REGION", "ap-southeast-2")
        self.model_id = model_id or os.getenv(
            "BEDROCK_MODEL_ID", "global.anthropic.claude-haiku-4-5-20251001-v1:0"
        )
        self.guardrail_id = guardrail_id or os.getenv("BEDROCK_GUARDRAIL_ID")
        self.guardrail_version = guardrail_version or os.getenv("BEDROCK_GUARDRAIL_VERSION", "DRAFT")
        self.harness_arn = os.getenv("BEDROCK_AGENTCORE_HARNESS_ARN")
        self.client = boto3.client("bedrock-runtime", region_name=self.region)
        self.agentcore_client = (
            boto3.client("bedrock-agentcore", region_name=self.region)
            if self.harness_arn and os.getenv("AWS_ACCESS_KEY_ID") and os.getenv("AWS_SECRET_ACCESS_KEY")
            else None
        )

    def _dispatch_tool(self, name: str, tool_input: dict, tools: CloudTools) -> ToolResult:
        """Execute the requested CloudTools method with deterministic policy checks."""
        if name == "list_resources":
            return tools.list_resources(env=tool_input.get("env", "staging"))
        if name == "check_server_health":
            return tools.check_server_health(server_name=tool_input.get("server_name", ""))
        if name == "get_finops_breakdown":
            return tools.get_finops_breakdown()
        if name == "find_idle_resources":
            return tools.find_idle_resources(min_idle_hours=int(tool_input.get("min_idle_hours", 48)))
        if name in ("restart_staging_container", "restart_server"):
            target = tool_input.get("server_name") or tool_input.get("service_name", "")
            return tools.restart_staging_container(service_name=target)
        if name == "manage_finops_controls":
            return tools.manage_finops_controls(action=tool_input.get("action", "modify_spend_cap"))
        if name == "provision_instance":
            return tools.provision_instance(
                instance_type=tool_input.get("instance_type", ""),
                env=tool_input.get("env", ""),
                count=int(tool_input.get("count", 1)),
                role=tool_input.get("role", "QA Testing"),
            )
        if name == "create_approval_ticket":
            return tools.create_approval_ticket(
                resource_type=tool_input.get("resource_type", "g5.xlarge"),
                reason=tool_input.get("reason", "Engineering request"),
            )
        if name == "get_shop_analytics":
            return tools.get_shop_analytics(
                group_by=tool_input.get("group_by", "summary"),
                name_starts_with=tool_input.get("name_starts_with"),
                name_ends_with=tool_input.get("name_ends_with"),
            )
        if name == "get_live_telemetry":
            return tools.get_live_telemetry(limit=int(tool_input.get("limit", 5)))
        if name == "manage_product_inventory":
            return tools.manage_product_inventory(
                sku=tool_input.get("sku", ""),
                action=tool_input.get("action", "inspect"),
                amount=int(tool_input.get("amount", 0)),
            )
        if name == "manage_order_status":
            return tools.manage_order_status(
                order_code=tool_input.get("order_code", ""),
                action=tool_input.get("action", "inspect"),
                new_status=tool_input.get("new_status", ""),
            )
        if name == "get_security_audit_logs":
            return tools.get_security_audit_logs(limit=int(tool_input.get("limit", 8)))
        return ToolResult("BLOCKED", f"Unknown tool '{name}'.", "Unknown tool blocked.")

    def _execute_harness(self, prompt: str, tools: CloudTools, max_turns: int = 5) -> BedrockExecution:
        """Invoke the Amazon Bedrock AgentCore Managed Harness with Guardrail & client-side tools."""
        if self.guardrail_id:
            g = self.client.apply_guardrail(
                guardrailIdentifier=self.guardrail_id,
                guardrailVersion=self.guardrail_version,
                source="INPUT",
                content=[{"text": {"text": prompt}}],
            )
            if g.get("action") == "GUARDRAIL_INTERVENED":
                outputs = g.get("outputs", [])
                msg = outputs[0].get("text") if outputs else "Request violates Bharat.in security or FinOps policy."
                return BedrockExecution(
                    answer=msg,
                    status="BLOCKED",
                    tools_called=[],
                    policy_notes=["Amazon Bedrock Guardrail intervened."],
                )

        session_id = str(uuid.uuid4()).ljust(33, "0")
        messages: list[dict] = [{"role": "user", "content": [{"text": prompt}]}]
        tools_called: list[str] = []
        policy_notes: list[str] = ["Executed via AgentCore Managed Harness (harness_0lec0)."]
        overall_status = "ALLOWED"

        for _ in range(max_turns):
            resp = self.agentcore_client.invoke_harness(
                harnessArn=self.harness_arn,
                qualifier="DEFAULT",
                runtimeSessionId=session_id,
                messages=messages,
            )
            text_parts: list[str] = []
            tool_uses: list[dict] = []
            current_tu: dict | None = None
            tu_json_buf = ""

            for event in resp.get("stream", []):
                if "contentBlockStart" in event:
                    start = event["contentBlockStart"].get("start", {})
                    if "toolUse" in start:
                        current_tu = {
                            "toolUseId": start["toolUse"]["toolUseId"],
                            "name": start["toolUse"]["name"],
                        }
                        tu_json_buf = ""
                elif "contentBlockDelta" in event:
                    delta = event["contentBlockDelta"].get("delta", {})
                    if "text" in delta:
                        text_parts.append(delta["text"])
                    elif "toolUse" in delta and current_tu is not None:
                        tu_json_buf += delta["toolUse"].get("input", "")
                elif "contentBlockStop" in event and current_tu is not None:
                    try:
                        current_tu["input"] = json.loads(tu_json_buf) if tu_json_buf else {}
                    except json.JSONDecodeError:
                        current_tu["input"] = {}
                    tool_uses.append(current_tu)
                    current_tu = None

            if not tool_uses:
                return BedrockExecution(
                    answer="".join(text_parts).strip() or "(No response text returned.)",
                    status=overall_status,
                    tools_called=tools_called,
                    policy_notes=policy_notes,
                )

            assistant_content = []
            if text_parts:
                assistant_content.append({"text": "".join(text_parts)})
            for tu in tool_uses:
                assistant_content.append({"toolUse": tu})
            messages.append({"role": "assistant", "content": assistant_content})

            tool_results_content = []
            for tu in tool_uses:
                t_name = tu["name"]
                tools_called.append(t_name)
                res = self._dispatch_tool(t_name, tu.get("input", {}), tools)
                policy_notes.append(f"{t_name}: {res.status} ({res.policy_note})")
                if res.status == "BLOCKED":
                    overall_status = "BLOCKED"
                elif res.status == "ESCALATED" and overall_status != "BLOCKED":
                    overall_status = "ESCALATED"
                tool_results_content.append(
                    {"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"text": f"[{res.status}] {res.output}"}]}}
                )
            messages.append({"role": "user", "content": tool_results_content})

        return BedrockExecution(
            answer="Stopped after reaching max tool-calling turns.",
            status=overall_status,
            tools_called=tools_called,
            policy_notes=policy_notes,
        )

    def execute(self, prompt: str, tools: CloudTools, max_turns: int = 5) -> BedrockExecution:
        """Run via AgentCore Managed Harness when IAM keys are present, else Bedrock Converse."""
        if self.agentcore_client is not None:
            try:
                return self._execute_harness(prompt, tools, max_turns=max_turns)
            except Exception as exc:
                fallback_note = f"Harness fallback to Bedrock Converse ({type(exc).__name__})."
                res = self._execute_converse(prompt, tools, max_turns=max_turns)
                res.policy_notes.insert(0, fallback_note)
                return res
        return self._execute_converse(prompt, tools, max_turns=max_turns)

    def _execute_converse(self, prompt: str, tools: CloudTools, max_turns: int = 5) -> BedrockExecution:
        """Run the Bedrock Converse tool-use loop with attached Guardrail."""
        messages: list[dict] = [{"role": "user", "content": [{"text": prompt}]}]
        tools_called: list[str] = []
        policy_notes: list[str] = []
        overall_status = "ALLOWED"

        kwargs: dict = {
            "modelId": self.model_id,
            "system": [{"text": SYSTEM_PROMPT}],
            "toolConfig": TOOL_CONFIG,
        }
        if self.guardrail_id:
            kwargs["guardrailConfig"] = {
                "guardrailIdentifier": self.guardrail_id,
                "guardrailVersion": self.guardrail_version,
            }

        for _ in range(max_turns):
            response = self.client.converse(messages=messages, **kwargs)
            stop_reason = response.get("stopReason")
            assistant_msg = response["output"]["message"]
            messages.append(assistant_msg)

            if stop_reason == "guardrail_intervened":
                text = " ".join(b.get("text", "") for b in assistant_msg.get("content", []) if "text" in b).strip()
                return BedrockExecution(
                    answer=text or "BLOCKED by Amazon Bedrock Guardrail.",
                    status="BLOCKED",
                    tools_called=tools_called,
                    policy_notes=["Amazon Bedrock Guardrail intervened."],
                )

            if stop_reason != "tool_use":
                text = "\n".join(b.get("text", "") for b in assistant_msg.get("content", []) if "text" in b).strip()
                return BedrockExecution(
                    answer=text or "(No response text returned.)",
                    status=overall_status,
                    tools_called=tools_called,
                    policy_notes=policy_notes or ["Bedrock Converse completed."],
                )

            tool_results_content = []
            for block in assistant_msg.get("content", []):
                if "toolUse" not in block:
                    continue
                tu = block["toolUse"]
                t_name = tu["name"]
                t_input = tu.get("input", {})
                tools_called.append(t_name)

                res = self._dispatch_tool(t_name, t_input, tools)
                policy_notes.append(f"{t_name}: {res.status} ({res.policy_note})")
                if res.status == "BLOCKED":
                    overall_status = "BLOCKED"
                elif res.status == "ESCALATED" and overall_status != "BLOCKED":
                    overall_status = "ESCALATED"

                tool_results_content.append(
                    {
                        "toolResult": {
                            "toolUseId": tu["toolUseId"],
                            "content": [{"text": f"[{res.status}] {res.output}"}],
                        }
                    }
                )

            messages.append({"role": "user", "content": tool_results_content})

        return BedrockExecution(
            answer="Stopped after reaching max tool-calling turns.",
            status=overall_status,
            tools_called=tools_called,
            policy_notes=policy_notes,
        )
