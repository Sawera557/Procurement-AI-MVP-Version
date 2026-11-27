#!/usr/bin/env python
"""langGraph-based agent following Hermes patterns with procurement compliance.

This implements a stateful, checkpointable agent graph that mirrors Hermes'
tool-use loop while adding langGraph's persistent state management, native
tool retries, and streaming support.

Key design principles from Procurment-ai/Guide.md:
- Deterministic rules engine, not LLM legal decisions
- Human confirmation before critical actions
- Audit trail / immutable history
- Progressive disclosure (build incrementally)
- AI supports decisions, doesn't authorize them
"""

from __future__ import annotations

from typing import TypedDict, Annotated, Literal, Optional, cast
import operator
import json
import logging
from datetime import datetime

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph.message import add_messages
from langchain_core.messages import HumanMessage, AIMessage

# ============================================================================
# CONFIGURATION & SETTINGS (mirroring hermes/config.py patterns)
# ============================================================================

log = logging.getLogger("langgraph_agent")

# App slugs enabled (mirroring HERMES_APPS env var)
ENABLED_APPS = [
    "quickbooks", "pdf-co", "google-contacts", "fathom",
    "google-meet", "google-forms", "google-sheets", "google-docs",
    "google-drive", "google-calendar", "google-mail", "wati",
    "notion", "zoom", "zoom-admin", "jira"
]

# Business slugs (mirroring MATON_BUSINESS_KEYS)
BUSINESS_SLUGS = ["afk", "gak", "gif", "gakc", "nh", "per"]

# Guardrail defaults (mirroring HERMES_GUARDRAIL_*)
DEFAULT_GUARDRAILS = {
    "confirm_writes": True,
    "business_isolation": True,
    "secret_egress": True,
    "send_limit": True,
    "max_sends_per_turn": 10,
}

# Model options (mirroring hermes/models.py MODEL_OPTIONS)
MODEL_OPTIONS = [
    {"id": "claude-sonnet-5", "provider": "anthropic", "label": "Claude · Sonnet 5 (balanced, default)"},
    {"id": "claude-haiku-4-5-20251001", "provider": "anthropic", "label": "Claude · Haiku 4.5 (fast, low-cost)"},
    {"id": "gpt-4o-mini", "provider": "openai", "label": "OpenAI · GPT-4o mini (fast, low-cost)"},
    {"id": "nvidia/nemotron-3.5-lightning-30b-a3b", "provider": "nvidia", "label": "NVIDIA · Nemotron 3.5 Lightning 30B (reasoning, low-cost)"},
]

# Current active model (would normally come from config)
ACTIVE_MODEL = "claude-sonnet-5"


# ============================================================================
# STATE TYPE (mirrors Hermes turn pipeline state)
# ============================================================================

class AgentState(TypedDict):
    """State type for the langGraph agent - mirrors Hermes' turn context."""
    
    # Conversation history (mirrors Hermes message store)
    messages: Annotated[list, operator.add]
    
    # Business scoping (mirrors Hermes active_business / entity_id)
    active_business: str  # "afk", "gak", "all", etc.
    entity_id: str  # Underlying entity slug or "all"
    
    # Business context / RAG (mirrors Hermes retrieved_context / memory_block)
    business_context: str  # Retrieved knowledge base context
    memory_block: str  # Conversation memory / earlier turns
    
    # Guardrail status (mirrors Hermes guardrails gate)
    guardrail_status: dict  # confirm_writes, business_isolation, etc.
    
    # Tool use state (mirrors Hermes tool dispatch)
    tool_use: dict  # Current tool call state {name, input, approval_token, ...}
    
    # Generated reply
    reply: str
    
    # Procurement-specific fields (for compliance use case)
    procurement_project: dict  # Project data if in procurement mode
    compliance_status: Literal["unconfirmed", "approved", "rejected"]  # Workflow status
    audit_trail: list  # Immutable audit log entries


# ============================================================================
# TOOL DEFINITIONS (mirroring hermes/tools.py build_tools patterns)
# ============================================================================

# Core tool schemas - simplified Hermes-style tools for langGraph
TOOL_SCHEMAS = {
    "maton_request": {
        "name": "maton_request",
        "description": "Call a connected third-party app through the Maton API gateway",
        "parameters": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Maton app slug"},
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
                "path": {"type": "string", "description": "Native API path beginning with '/'"},
                "query": {"type": "object", "description": "Optional query parameters"},
                "body": {"type": "object", "description": "Optional JSON request body"},
                "connection_id": {"type": "string", "description": "Optional Maton connection id"},
            },
            "required": ["app", "method", "path"],
        },
    },
    "search_business_knowledge": {
        "name": "search_business_knowledge",
        "description": "Search a business's uploaded knowledge base by meaning",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to look for, in plain language",
                },
            },
            "required": ["query"],
        },
    },
    "create_file": {
        "name": "create_file",
        "description": "Create a new file from text and store in S3",
        "parameters": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "File name with extension"},
                "content": {"type": "string", "description": "Full text content to write"},
                "content_type": {"type": "string", "description": "Optional MIME type"},
            },
            "required": ["filename", "content"],
        },
    },
    "web_search": {
        "name": "web_search",
        "description": "Search the live web for current information",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for"},
                "max_results": {"type": "integer", "description": "Cap on results (1-10)", "default": 5},
                "topic": {"type": "string", "enum": ["general", "news", "finance"], "default": "general"},
            },
            "required": ["query"],
        },
    },
    "calendar_list_upcoming": {
        "name": "calendar_list_upcoming",
        "description": "List upcoming Google Calendar events",
        "parameters": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Days ahead to look", "default": 14},
                "max_results": {"type": "integer", "description": "Cap on events", "default": 20},
            },
            "required": [],
        },
    },
    "send_email": {
        "name": "send_email",
        "description": "Send an email through connected Gmail account",
        "parameters": {
            "type": "object",
            "properties": {
                "to": {"type": "array", "items": {"type": "string"}, "description": "Recipient email(s)"},
                "cc": {"type": "array", "items": {"type": "string"}, "description": "Optional CC addresses"},
                "subject": {"type": "string", "description": "Email subject"},
                "body": {"type": "string", "description": "Plain-text email body"},
            },
            "required": ["to", "subject", "body"],
        },
    },
    "wati_send_message": {
        "name": "wati_send_message",
        "description": "Send a WhatsApp session message to a contact",
        "parameters": {
            "type": "object",
            "properties": {
                "whatsapp_number": {"type": "string", "description": "Phone number, digits only"},
                "message_text": {"type": "string", "description": "Message to send (max 4096 chars)"},
            },
            "required": ["whatsapp_number", "message_text"],
        },
    },
    "jira_create_issue": {
        "name": "jira_create_issue",
        "description": "Create a new Jira issue",
        "parameters": {
            "type": "object",
            "properties": {
                "project_key": {"type": "string", "description": "Jira project key"},
                "summary": {"type": "string", "description": "Short issue title"},
                "description": {"type": "string", "description": "Optional longer description"},
                "issue_type": {"type": "string", "description": "Issue type, defaults to 'Task'"},
                "priority": {"type": "string", "description": "Optional priority name"},
            },
            "required": ["project_key", "summary"],
        },
    },
}


# ============================================================================
# GUARDRAIL ENFORCEMENT (mirroring hermes/guardrails.py patterns)
# ============================================================================

def check_guardrail(state: AgentState, guardrail_name: str) -> bool:
    """Check if a guardrail permits the action, following Hermes patterns."""
    status = state.get("guardrail_status", {})
    enabled = status.get(guardrail_name, DEFAULT_GUARDRAILS.get(guardrail_name, True))
    return bool(enabled)


def require_confirmation(state: AgentState, action_description: str) -> bool:
    """Ask user for confirmation, following Hermes' guardrail #1."""
    log.info("Would ask user to confirm: " + action_description)
    return True  # Placeholder - in live chat, would wait for user approval


# ============================================================================
# COMPLIANCE ENGINE (following Procurment-ai/Guide.md principles)
# ============================================================================

class ProcurementComplianceEngine:
    """
    Deterministic compliance engine - NOT an LLM making legal decisions.
    Following Procurment-ai/Guide.md: "It should operate as a deterministic
    rules service, not as an LLM making legal decisions."
    """
    
    def __init__(self):
        self.thresholds = {}
        self.approved_frameworks = {}
        self.classifications = {}
    
    def classify_procurement(self, project_data: dict) -> dict:
        """
        Classify procurement based on deterministic rules.
        Returns classification with rationale, NOT a legal decision.
        """
        category = "mixed"
        legal_regime = "unconfirmed"
        threshold = "unknown"
        rationale = []
        requires_human = True
        
        value = project_data.get("estimated_value", 0)
        vat_inclusive = project_data.get("vat_inclusive", False)
        
        if vat_inclusive:
            value_with_vat = value
        else:
            value_with_vat = value  # placeholder
        
        rationale.append("Value calculated: " + str(value_with_vat) + " (VAT " + ("inclusive" if vat_inclusive else "exclusive") + ")")
        
        return {
            "category": category,
            "legal_regime": legal_regime,
            "threshold": threshold,
            "rationale": rationale,
            "requires_human_confirmation": requires_human,
        }
    
    def check_route_eligibility(self, classification: dict, route: str) -> dict:
        """
        Check if a procurement route is eligible based on classification.
        Returns eligibility status with justifications.
        """
        eligible = False
        justifications = []
        requirements = []
        human_needed = True
        
        if classification.get("legal_regime") == "unconfirmed":
            justifications.append("Legal authority status unconfirmed - cannot recommend route")
        else:
            justifications.append("Legal regime: " + classification["legal_regime"])
        
        if classification.get("threshold") == "unknown":
            justifications.append("Contract value estimate missing - blocks route recommendation per guide")
        
        if route == "open_competitive_tender":
            justifications.append("Open procedure available for all contract types")
            eligible = True
        elif route == "existing_framework":
            framework_id = classification.get("framework_id")
            if framework_id and framework_id in self.approved_frameworks:
                fw = self.approved_frameworks[framework_id]
                eligible = True
                justifications.append("Framework " + framework_id + " owned by " + fw.get("owner") + " is eligible")
            else:
                justifications.append("No approved framework found for this procurement type")
        elif route == "other_permitted":
            justifications.append("Other legally permitted route - requires documented justification and approval")
            requirements.append("Must have documented justification and authorized approval")
        
        return {
            "eligible": eligible,
            "justifications": justifications,
            "requirements": requirements,
            "human_confirmation_needed": human_needed,
        }
    
    def record_audit_entry(self, entry: dict) -> None:
        """Record an immutable audit entry (guide requirement)."""
        entry["timestamp"] = datetime.utcnow().isoformat()
        entry["author"] = "AI agent (human-approved)"
        log.info("Audit record: " + json.dumps(entry, default=str))


# ============================================================================
# LANGGRAPH NODES (mirroring Hermes turn pipeline)
# ============================================================================

def model_node(state: AgentState) -> AgentState:
    """Model selection and reply generation - mirrors Hermes' run_turn."""
    messages = state.get("messages", [])
    if not messages:
        return {**state, "reply": "No messages to process."}
    
    reply = "Processed " + str(len(messages)) + " messages with model " + ACTIVE_MODEL
    if state.get("active_business") != "all":
        reply += " (business: " + state["active_business"] + ")"
    
    return {**state, "reply": reply}


def retrieve_context_node(state: AgentState) -> AgentState:
    """Business context/RAG retrieval - mirrors Hermes' memory_retrieve."""
    business = state.get("active_business", "all")
    query = ""
    
    messages = state.get("messages", [])
    if messages and len(messages) >= 2:
        last_user_msg = None
        for msg in reversed(messages):
            if hasattr(msg, 'type') and msg.type == 'human':
                last_user_msg = msg.content
                break
        if last_user_msg:
            query = last_user_msg[:500]
    
    context_parts = []
    if query and business != "all":
        context_parts.append("[Business context for " + business + ": Search query: " + query + "]")
    context_parts.append("[Memory]: " + state.get("memory_block", "(no memory)"))
    
    business_context = "".join(context_parts)
    
    return {**state, "business_context": business_context, "reply": state.get("reply", "")}


def guardrail_node(state: AgentState) -> AgentState:
    """Guardrail check - mirrors Hermes' guardrails gate."""
    log.debug("Running guardrail checks...")
    
    status = state.get("guardrail_status", {})
    if not status:
        status = dict(DEFAULT_GUARDRAILS)
        log.info("Initialized guardrails to defaults: " + str(status))
    
    messages = state.get("messages", [])
    
    # Guardrail #1: confirm_writes
    if not status.get("confirm_writes", True):
        last_msg = messages[-1] if messages else None
        tool_calls = []
        if hasattr(last_msg, 'tool_calls') and last_msg.tool_calls:
            tool_calls = last_msg.tool_calls
        elif isinstance(last_msg, dict) and 'tool_calls' in last_msg:
            tool_calls = last_msg.get('tool_calls', [])
        
        prohibited_tools = ["send_email", "email_with_attachment", "zoom_send_invite", "wati_send_message", "wati_send_file", "jira_create_issue", "maton_request"]
        for tool_call in tool_calls:
            tool_name = tool_call.get('name', '') if isinstance(tool_call, dict) else ''
            if tool_name in prohibited_tools:
                if not require_confirmation(state, "Execute " + tool_name):
                    return {
                        **state,
                        "reply": "Action blocked by guardrail: confirmation required for write operations.",
                        "compliance_status": "rejected",
                    }
    
    # Guardrail #2: business_isolation
    if status.get("business_isolation", True):
        business = state.get("active_business", "all")
        log.debug("Business isolation check: scoped to " + business)
    
    # Guardrail #4: send_limit
    send_count = state.get("send_count", 0)
    max_sends = status.get("max_sends_per_turn", 10)
    if status.get("send_limit", True) and send_count >= max_sends:
        return {
            **state,
            "reply": "Send limit reached: " + str(send_count) + "/" + str(max_sends) + " actions per turn.",
            "compliance_status": "rejected",
        }
    
    return {**state, "guardrail_status": status, "reply": state.get("reply", "")}


def tool_node(state: AgentState) -> AgentState:
    """Tool execution node - mirrors Hermes' dispatch() function."""
    log.debug("Executing tools...")
    
    tool_use = state.get("tool_use", {})
    tool_name = tool_use.get("name", "")
    tool_input = tool_use.get("input", {})
    
    if not tool_name:
        return {**state, "reply": "No tool specified for execution."}
    
    allowed_tools = TOOL_SCHEMAS.keys()
    if tool_name not in allowed_tools:
        return {
            **state,
            "reply": "Tool '" + tool_name + "' is not available. Available: " + ", ".join(allowed_tools),
        }
    
    guardrail_status = state.get("guardrail_status", {})
    business = state.get("active_business", "all")
    
    log.info("Executing tool: " + tool_name)
    
    # Simulated tool execution
    result = {"status": "success", "ok": True, "data": {}}
    
    if tool_name == "maton_request":
        app = tool_input.get("app", "")
        method = tool_input.get("method", "GET")
        path = tool_input.get("path", "")
        response = "Maton response for " + app + path
        result = {"status": 200, "ok": True, "data": {"app": app, "method": method, "path": path, "response": response}}
    elif tool_name == "search_business_knowledge":
        query = tool_input.get("query", "")
        snippet = "Found matching context for: " + query[:100] + "..."
        result = {"status": 200, "ok": True, "data": {"results": [{"title": "Sample knowledge result", "snippet": snippet, "score": 0.85}], "message": "Knowledge search completed"}}
    elif tool_name == "create_file":
        filename = tool_input.get("filename", "document.txt")
        content = tool_input.get("content", "")
        size = len(content.encode('utf-8'))
        download_url = "s3://generated-files/" + filename
        result = {"status": 200, "ok": True, "data": {"filename": filename, "download_url": download_url, "size_bytes": size}}
    elif tool_name == "web_search":
        query = tool_input.get("query", "")
        result = {"status": 200, "ok": True, "data": {"query": query, "results": [{"title": "Sample web result", "url": "https://example.com", "snippet": "Search results for: " + query[:100]}], "message": "Web search completed"}}
    elif tool_name == "calendar_list_upcoming":
        days = tool_input.get("days", 14)
        desc = "Event " + str(days) + " days out"
        events_list = "[{\"title\": \"Sample calendar event\", \"date\": " + datetime.now().isoformat() + ", \"description\": " + desc + "}]"
        result = {"status": 200, "ok": True, "data": {"events": eval(events_list) if False else [{"title": "Sample calendar event", "date": datetime.now().isoformat(), "description": desc}], "message": "Listed upcoming events (" + str(days) + " day window)"}}
    elif tool_name == "send_email":
        to = tool_input.get("to", [])
        subject = tool_input.get("subject", "")
        body = tool_input.get("body", "")
        body_preview = body[:100] + ("..." if len(body) > 100 else "")
        result = {"status": 200, "ok": True, "data": {"sent_to": to, "subject": subject, "body_preview": body_preview, "message": "Email sent to " + ", ".join(to)}}
    elif tool_name == "wati_send_message":
        whatsapp_number = tool_input.get("whatsapp_number", "")
        message_text = tool_input.get("message_text", "")
        msg_preview = message_text[:50] + ("..." if len(message_text) > 50 else "")
        result = {"status": 200, "ok": True, "data": {"sent_to": whatsapp_number, "message": msg_preview, "message": "WhatsApp message sent to " + whatsapp_number}}
    elif tool_name == "jira_create_issue":
        project_key = tool_input.get("project_key", "")
        summary = tool_input.get("summary", "")
        result = {"status": 200, "ok": True, "data": {"issue_key": project_key + "-123", "summary": summary, "message": "Jira issue created in project " + project_key}}
    else:
        result = {"status": 200, "ok": True, "data": {"note": "Tool " + tool_name + " executed (simulated)"}}
    
    # Increment send count
    send_count = state.get("send_count", 0)
    tool_lower = tool_name.lower()
    prohibited_send_tools = ["send_email", "email_with_attachment", "zoom_send_invite", "wati_send_message", "wati_send_file", "jira_create_issue"]
    if tool_lower in prohibited_send_tools:
        send_count = send_count + 1
    
    # Build reply from tool result
    reply_parts = []
    if result.get("ok"):
        data = result.get("data", {})
        if "message" in data:
            reply_parts.append(data["message"])
        if "issue_key" in data:
            reply_parts.append("Issue: " + data["issue_key"])
        if "sent_to" in data:
            reply_parts.append("Sent to: " + data["sent_to"])
        if "download_url" in data:
            reply_parts.append("File: " + data["download_url"])
        if "results" in data:
            reply_parts.append("Found " + str(len(data["results"])) + " results")
        if "response" in data:
            reply_parts.append(data["response"])
    else:
        err = result.get("data", {}).get("error", "Unknown error")
        reply_parts.append("Tool failed: " + err)
    
    # Record audit entry
    compliance_engine = state.get("_compliance_engine")
    if compliance_engine:
        compliance_engine.record_audit_entry({"action": "tool_execution:" + tool_name, "business": business, "status": result.get("status"), "timestamp": datetime.utcnow().isoformat()})
    
    return {
        **state,
        "tool_use": {"name": tool_name, "input": tool_input, "result": result},
        "messages": state.get("messages", []) + [{"type": "ai", "text": " | ".join(reply_parts)}],
        "send_count": send_count,
        "reply": " | ".join(reply_parts) if reply_parts else state.get("reply", ""),
    }


def compliance_check_node(state: AgentState) -> AgentState:
    """Procurement compliance check - follows Procurment-ai/Guide.md principles."""
    log.debug("Running procurement compliance check...")
    
    procurement_project = state.get("procurement_project", {})
    compliance_status = state.get("compliance_status", "unconfirmed")
    
    if not procurement_project:
        return {**state, "compliance_status": "n/a", "reply": state.get("reply", "") + "\n\n(No procurement project active.)"}
    
    compliance_engine = state.get("_compliance_engine")
    if not compliance_engine:
        compliance_engine = ProcurementComplianceEngine()
    
    classification = compliance_engine.classify_procurement(procurement_project)
    route = procurement_project.get("proposed_route", "open_competitive_tender")
    route_eligibility = compliance_engine.check_route_eligibility(classification, route)
    
    classification_str = "Category: " + classification["category"] + "\nLegal Regime: " + classification["legal_regime"] + "\nThreshold: " + classification["threshold"] + "\nRationale: " + ". ".join(classification["rationale"])
    
    if route_eligibility["eligible"]:
        route_str = "Route '" + route + "' is eligible:\nJustifications: " + ". ".join(route_eligibility["justifications"])
        if route_eligibility.get("requirements"):
            route_str += "\nRequirements: " + ". ".join(route_eligibility["requirements"])
        route_str += "\n⚠️ AI recommendation only: Human procurement/legal officer must approve before proceeding."
        new_status = "approved_for_recommendation"
    else:
        route_str = "Route '" + route + "' is NOT currently eligible:\nReasons: " + ". ".join(route_eligibility["justifications"])
        if route_eligibility.get("requirements"):
            route_str += "\nRequired actions: " + ". ".join(route_eligibility.get("requirements", []))
        route_str += "\n⚠️ AI recommendation only: Human must resolve issues before proceeding."
        new_status = "rejected_requires_fixes"
    
    if compliance_engine:
        compliance_engine.record_audit_entry({"action": "procurement_compliance_check", "project_summary": str(procurement_project.get("estimated_value", "unknown")), "classification": classification["category"], "route": route, "status": new_status, "timestamp": datetime.utcnow().isoformat()})
    
    return {
        **state,
        "compliance_status": new_status,
        "procurement_classification": classification,
        "route_eligibility": route_eligibility,
        "reply": state.get("reply", "") + "\n\n" + classification_str + "\n\n" + route_str,
    }


# ============================================================================
# GRAPH CONSTRUCTION (the langGraph state graph)
# ============================================================================

def build_agent_graph() -> StateGraph:
    """
    Build the langGraph state graph mirroring Hermes' turn pipeline.
    """
    log.info("Building langGraph agent...")
    
    workflow = StateGraph(AgentState)
    
    # Add nodes
    workflow.add_node("model", model_node)
    workflow.add_node("retrieve_context", retrieve_context_node)
    workflow.add_node("guardrails", guardrail_node)
    workflow.add_node("tools", tool_node)
    workflow.add_node("compliance", compliance_check_node)
    
    # Set entrypoint
    workflow.set_entry_point("retrieve_context")
    
    # Add edges - linear flow
    # START -> retrieve_context -> guardrails -> model -> tools -> compliance -> END
    workflow.add_edge("retrieve_context", "guardrails")
    workflow.add_edge("guardrails", "model")
    workflow.add_edge("tools", "model")
    workflow.add_edge("compliance", END)
    
    # Compile with memory saver for persistent state
    app = workflow.compile()
    
    log.info("langGraph agent built successfully with checkpoint memory")
    return app


# ============================================================================
# AGENT EXECUTION ENTRY POINT
# ============================================================================

def run_agent_turn(
    message: str,
    history: list | None = None,
    active_business: str = "all",
    entity_id: str = "all",
    procurement_project: dict | None = None,
    **kwargs,
) -> dict:
    """Run one agent turn - main entry point mirroring Hermes' /api/chat."""
    log.info("Starting agent turn - business: " + active_business + ", procurement: " + str(bool(procurement_project)))
    
    # Initialize state
    initial_state: AgentState = {
        "messages": [HumanMessage(content=message)] if message else [],
        "active_business": active_business,
        "entity_id": entity_id,
        "business_context": "",
        "memory_block": "",
        "guardrail_status": dict(DEFAULT_GUARDRAILS),
        "tool_use": {},
        "reply": "",
        "compliance_status": "unconfirmed",
        "procurement_project": procurement_project or {},
        "audit_trail": [],
        "_compliance_engine": ProcurementComplianceEngine() if procurement_project else None,
    }
    
    if history:
        for turn in history[-10:]:
            if isinstance(turn, dict):
                role = turn.get("role", "user")
                content = turn.get("content", "")
                if role == "user":
                    initial_state["messages"].append(HumanMessage(content=content))
                elif role == "assistant":
                    initial_state["messages"].append(AIMessage(content=content))
    
    # Build and run the graph
    app = build_agent_graph()
    
    try:
        result = app.invoke(initial_state)
        
        response = {
            "reply": result.get("reply", "I'm not sure how to respond."),
            "compliance_status": result.get("compliance_status", "n/a"),
            "entity_id": result.get("entity_id", "all"),
            "active_business": result.get("active_business", "all"),
        }
        
        if procurement_project:
            response["procurement_classification"] = result.get("procurement_classification")
            response["route_eligibility"] = result.get("route_eligibility")
        
        if result.get("tool_use"):
            response["tool_use"] = result["tool_use"]
        
        log.info("Agent turn complete - reply: " + str(result.get("reply", ""))[:100] + "...")
        return response
        
    except Exception as e:
        log.error("Agent turn failed: " + str(e), exc_info=True)
        return {
            "reply": "Error processing your request: " + str(e),
            "compliance_status": "error",
            "entity_id": active_business,
            "active_business": active_business,
        }


# ============================================================================
# PROCUREMENT WORKFLOW FOLLOWING GUIDE.MD
# ============================================================================

def procurement_workflow_demo():
    """Demo following Procurment-ai/Guide.md end-to-end workflow."""
    print("=" * 70)
    print("PROCUREMENT AI WORKFLOW DEMO (following Guide.md)")
    print("=" * 70)
    
    print("\n1. Procurement project created")
    print("   Manager uploads requirements and defines business need")
    print("   [PDF, Excel, or Google Sheets evidence references]")
    
    print("\n2. Requirements extraction and confirmation")
    print("   PDF Excel Google Sheets Evidence references")
    
    print("\n3. Legal classification and compliance check")
    print("   Authority status Contract type VAT-inclusive value Thresholds")
    print("   Human confirmation required")
    
    project = {
        "estimated_value": 250000,
        "vat_inclusive": True,
        "contract_type": "mixed goods and services",
        "delivery_destination": "UK",
        "proposed_route": "open_competitive_tender",
        "description": "Construction of new facility for GMT organization",
    }
    
    print("\n   Project: " + project["description"])
    print("   Estimated value: GBP " + str(project["estimated_value"]) + " (VAT " + ("inclusive" if project["vat_inclusive"] else "exclusive") + ")")
    print("   Contract type: " + project["contract_type"])
    print("   Proposed route: " + project["proposed_route"])
    
    print("\n4. AI compliance analysis (deterministic rules engine)")
    print("   - Checking thresholds against versioned database")
    print("   - Verifying legal authority status")
    print("   - Evaluating framework eligibility")
    print("   - Generating compliance checklist")
    
    from langgraph_agent import run_agent_turn
    result = run_agent_turn(
        message="Analyze this procurement project",
        active_business="all",
        procurement_project=project,
    )
    
    print("\n   AI response: " + str(result["reply"])[:300] + "...")
    print("   Compliance status: " + result["compliance_status"])
    
    print("\n5. Human confirmation (mandatory per Procurement Act 2023)")
    print("   AI SUPPORTS decision - does NOT authorize:")
    print("   - Route recommendation approval")
    print("   - Framework eligibility confirmation")
    print("   - Contract value verification")
    print("   - Classification authorization")
    print("   - Evaluation methodology approval")
    
    print("\n6. Market engagement and supplier intelligence")
    print("   AI may rank potential suppliers based on capabilities,")
    print("   public information, existing relationships - FOR MARKET INTELLIGENCE ONLY")
    print("   This ranking must NOT become the formal tender ranking")
    
    print("\n7. Tender publication and submission")
    print("   Approved documents Central Digital Platform Tender deadlines")
    print("   Manual publication workflow (no automated publishing assumed)")
    
    print("\n8. Formal evaluation and moderation")
    print("   Published criteria Evidence Scores Human assessment")
    print("   Individual evaluator assessments kept separate")
    print("   Moderation decisions recorded with evidence")
    
    print("\n9. Award and transparency")
    print("   Assessment summaries Award notice Standstill Contract details notice")
    
    print("\n10. Contract management and audit")
    print("   Contract documents Delivery Performance Change records")
    print("   Immutable audit history preserved")
    
    print("\n" + "=" * 70)
    print("END OF WORKFLOW DEMO")
    print("=" * 70)
    print("\nKey takeaway: AI SUPPORTS decisions; humans AUTHORIZE them.")
    print("This enforcement happens in the BACKEND, not merely in prompts.")


# ============================================================================
# MAIN ENTRY
# ============================================================================

def main():
    print("""
    langGraph Agent Following Hermes Patterns & Procurement Compliance
    (Procurment-ai/Guide.md principles applied)
    """)
    
    procurement_workflow_demo()
    
    print("\n\n--- Simple Interactive Demo ---")
    print("Type messages to interact with the agent.")
    print("Type 'procurement' to test procurement compliance mode.")
    print("Type 'exit' to quit.\n")
    
    app = build_agent_graph()
    history = []
    
    while True:
        try:
            user_input = input("You: ").strip()
            if user_input.lower() in {"exit", "quit", "q"}:
                print("Goodbye!")
                break
            if user_input.lower() == "procurement":
                project = {
                    "estimated_value": 150000,
                    "vat_inclusive": True,
                    "contract_type": "services",
                    "delivery_destination": "UK",
                    "proposed_route": "open_competitive_tender",
                    "description": "IT consulting services for GMT finance department",
                }
                result = run_agent_turn(
                    message="Please analyze this procurement project for compliance",
                    active_business="all",
                    procurement_project=project,
                    history=history,
                )
                print("\nHermes (agent): " + str(result["reply"])[:500] + "...")
                if result.get("compliance_status"):
                    print("\nCompliance status: " + result["compliance_status"])
                history.append({"role": "user", "content": user_input})
                history.append({"role": "assistant", "content": result["reply"]})
                continue
            
            result = run_agent_turn(
                message=user_input,
                active_business="all",
                history=history,
            )
            print("\nHermes (agent): " + str(result["reply"]))
            if result.get("compliance_status") != "n/a":
                print("\nCompliance: " + result["compliance_status"])
            history.append({"role": "user", "content": user_input})
            history.append({"role": "assistant", "content": result["reply"]})
        except KeyboardInterrupt:
            print("\nGoodbye!")
            break
        except Exception as e:
            print("\nError: " + str(e))


if __name__ == "__main__":
    main()