"""
Multi-Agent Runtime Extension

Builds on the minimal_runtime.py core with:
- Multiple agent support
- Intent-based agent routing
- Simple sequential orchestration
- Updated policy gate per-agent
- Conversation persistence with agent tracking

Follows the same patterns: capability stratification, 
execution context, policy gate, approval flow.
"""

import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# 1. Core Types (same as minimal_runtime, re-exported for convenience)
# ---------------------------------------------------------------------------

class Capability(Enum):
    READ = "read"
    DRAFT = "draft"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


class PermissionResult(Enum):
    GRANTED = "granted"
    DENIED = "denied"
    NEEDS_APPROVAL = "needs_approval"


@dataclass
class ToolCapability:
    name: str
    capability: Capability
    requires_auth: bool
    description: str = ""


@dataclass
class ExecutionContext:
    user_id: str
    business_id: str
    allowed_capabilities: Set[Capability]
    approved_tools: Set[str]
    session_id: str
    turn_index: int = 0
    # Multi-agent tracking
    current_agent: Optional[str] = None  # slug of agent currently in turn
    # Workflow state
    workflow_id: Optional[str] = None
    # Approval tracking per tool+args
    approved_token_bindings: Set[str] = field(default_factory=set)


@dataclass
class Mode:
    key: str
    label: str
    autonomy: str  # "readonly" | "draft" | "full"
    instructions: str
    permitted_capabilities: Set[Capability] = field(default_factory=set)


@dataclass
class Agent:
    slug: str
    name: str
    business_id: str
    system_prompt: str
    tools: List[ToolCapability]
    modes: Dict[str, Mode]
    default_mode: str
    enabled: bool = True


# ---------------------------------------------------------------------------
# 2. Global Tool Registry
# ---------------------------------------------------------------------------

TOOL_REGISTRY: Dict[str, ToolCapability] = {}


def register_tool(tool: ToolCapability) -> None:
    TOOL_REGISTRY[tool.name] = tool


# ---------------------------------------------------------------------------
# 3. Agent Registry & Routing
# ---------------------------------------------------------------------------

def compute_effective_permissions(
    agent: Agent,
    mode: Mode,
    context: ExecutionContext,
) -> Set[str]:
    """Intersection of agent tools ∣ mode permitted caps ∣ context allowed caps."""
    agent_tool_names = {t.name for t in agent.tools}
    mode_caps = mode.permitted_capabilities if mode.permitted_capabilities else {Capability.READ}
    permitted_by_mode = {t.name for t in agent.tools if t.capability in mode_caps}
    permitted_by_context = {
        t.name for t in agent.tools if t.capability in context.allowed_capabilities
    }
    return permitted_by_mode & permitted_by_context


def route_agent_by_intent(message: str, agents: List[Agent]) -> Optional[Agent]:
    """Simple intent-based agent selection.

    Returns the best-matching agent or None if no good fit.
    Scores each agent against the message and picks the highest-scoring one.
    """
    txt = message.lower()
    best_agent = None
    best_score = 0

    # Intent keywords mapped to agents
    AGENT_INTENTS = {
        "rating": 5, "review": 5, "complaint": 5, "theme": 5,
        "price": 3, "pricing": 3, "launch": 3,
        "property": 5, "house": 5, "rent": 5, "deal": 5,
        "underwrite": 5, "cap rate": 5, "cash-on-cash": 5,
        "vacancy": 5, "lease": 5, "renewal": 5, "billboard": 5,
        "site": 3, "acquisition": 3,
        "research": 5, "regulation": 5, "compliance": 5,
        "grant": 5, "funding": 5, "competitor": 5,
        "weather": 5, "forecast": 5, "crop": 5, "plant": 5,
        "harvest": 5, "labour": 5, "labor": 5, "yield": 5,
        "risk": 3, "price": 3, "market": 3, "buyer": 5,
        "export": 3, "offtaker": 3, "certification": 3,
    }

    MODE_BONUS = {
        "find deals": 3, "underwrite": 3, "fill vacancy": 3,
        "quick answer": 3, "deep research": 3,
        "weekly brief": 3, "weather risk": 3,
        "market prices": 3,
    }

    for agent in agents:
        if not agent.enabled:
            continue
        score = 0

        # 1) Business mention (strongest signal)
        if agent.business_id and agent.business_id in txt:
            score += 10

        # 2) Keywords from agent name/description via tool names
        for tool in agent.tools:
            for kw in tool.name.lower().split():
                if kw in txt:
                    score += 2

        # 3) Intent keywords
        for kw, weight in AGENT_INTENTS.items():
            if kw in txt:
                score += weight

        # 4) Mode preference boost
        for mode in agent.modes.values():
            for kw, weight in MODE_BONUS.items():
                if kw in txt and (kw in mode.label.lower() or kw in mode.instructions.lower()):
                    score += weight

        if score > best_score:
            best_score = score
            best_agent = agent

    if best_score >= 3:
        return best_agent
    return None


# ---------------------------------------------------------------------------
# 4. Policy Gate (updated for multi-agent)
# ---------------------------------------------------------------------------

def compute_effective_permissions(
    agent: Agent,
    mode: Mode,
    context: ExecutionContext,
) -> Set[str]:
    """Return the set of tool NAMES that are effective given agent + mode + context.

    Golden rule: effective permissions must NEVER expand beyond what's configured.
    If the result is empty → deny.
    """
    agent_tool_names = {t.name for t in agent.tools}
    mode_caps = mode.permitted_capabilities if mode.permitted_capabilities else {Capability.READ}
    permitted_by_mode = {t.name for t in agent.tools if t.capability in mode_caps}
    permitted_by_context = {
        t.name for t in agent.tools if t.capability in context.allowed_capabilities
    }
    return permitted_by_mode & permitted_by_context


def policy_gate(
    tool_name: str,
    agent: Agent,
    mode: Mode,
    context: ExecutionContext,
) -> PermissionResult:
    """The critical checkpoint — called BEFORE every tool dispatch.

    Checks:
    1. Tool in agent's whitelist?
    2. Tool's capability permitted by mode's permitted_capabilities?
    3. Tool's capability permitted by context's allowed_capabilities?
    4. Draft/Write/Destructive → NEEDS_APPROVAL if not already approved this turn
    """
    # 1. Is this tool in the agent's whitelist?
    if tool_name not in {t.name for t in agent.tools}:
        return PermissionResult.DENIED

    # 2. Is the tool's capability permitted by the mode?
    if TOOL_REGISTRY[tool_name].capability not in mode.permitted_capabilities:
        return PermissionResult.DENIED

    # 3. Is the tool's capability permitted by the execution context?
    if TOOL_REGISTRY[tool_name].capability not in context.allowed_capabilities:
        return PermissionResult.DENIED

    # 4. Draft/write/destructive need approval (unless already approved this turn)
    if TOOL_REGISTRY[tool_name].capability in (
        Capability.DRAFT,
        Capability.WRITE,
        Capability.DESTRUCTIVE,
    ):
        if tool_name in context.approved_tools:
            return PermissionResult.GRANTED  # already approved
        return PermissionResult.NEEDS_APPROVAL

    # Read tools: always granted within effective permissions
    return PermissionResult.GRANTED


def apply_approval(context: ExecutionContext, tool_name: str) -> ExecutionContext:
    """Mark a tool as approved for this turn (one-time token concept)."""
    new_approved = set(context.approved_tools)
    new_approved.add(tool_name)
    return ExecutionContext(
        user_id=context.user_id,
        business_id=context.business_id,
        allowed_capabilities=context.allowed_capabilities,
        approved_tools=new_approved,
        session_id=context.session_id,
        turn_index=context.turn_index + 1,
        current_agent=context.current_agent,
        workflow_id=context.workflow_id,
        approved_token_bindings=context.approved_token_bindings,
    )


# ---------------------------------------------------------------------------
# 5. Multi-Agent Orchestration (simple sequential)
# ---------------------------------------------------------------------------

class OrchestrationStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"


@dataclass
class OrchestrationStep:
    """One step in a multi-agent workflow."""
    agent_slug: str
    mode_key: str
    user_message: str
    expected_output_type: str = "text"
    idempotency_key: Optional[str] = None


@dataclass
class OrchestrationWorkflow:
    """Simple sequential orchestration of agent turns."""
    workflow_id: str
    steps: List[OrchestrationStep]
    current_step_index: int = 0
    status: OrchestrationStatus = OrchestrationStatus.PENDING
    results: List[dict] = field(default_factory=list)
    error: Optional[str] = None

    def step(self) -> Optional[OrchestrationStep]:
        if self.current_step_index < len(self.steps):
            return self.steps[self.current_step_index]
        return None

    def advance(self) -> bool:
        """Move to next step. Returns True if there are more steps."""
        if self.current_step_index < len(self.steps):
            self.current_step_index += 1
            return True
        return False

    def complete(self, result: dict) -> None:
        self.status = OrchestrationStatus.COMPLETED
        self.results.append(result)

    def fail(self, error: str) -> None:
        self.status = OrchestrationStatus.FAILED
        self.error = error


# ---------------------------------------------------------------------------
# 6. Conversation Store (updated for multi-agent)
# ---------------------------------------------------------------------------

class ConversationStore:
    """Persistent conversation store with multi-agent support."""

    def __init__(self):
        self._store: Dict[str, Dict[str, Any]] = {}

    def get(self, session_id: str) -> Tuple[List[dict], ExecutionContext, Optional[OrchestrationWorkflow]]:
        data = self._store.get(
            session_id,
            {"messages": [], "context": None, "workflow": None},
        )
        msgs = data.get("messages", [])

        # Reconstruct context
        ctx_data = data.get("context")
        if ctx_data:
            ctx = ExecutionContext(
                user_id=ctx_data["user_id"],
                business_id=ctx_data["business_id"],
                allowed_capabilities=set(ctx_data["allowed_capabilities"]),
                approved_tools=set(ctx_data["approved_tools"]),
                session_id=session_id,
                turn_index=ctx_data.get("turn_index", 0),
                current_agent=ctx_data.get("current_agent"),
                workflow_id=ctx_data.get("workflow_id"),
                approved_token_bindings=set(ctx_data.get("approved_token_bindings", [])),
            )
        else:
            ctx = ExecutionContext(
                user_id="user-default",
                business_id="business-default",
                allowed_capabilities=set(),
                approved_tools=set(),
                session_id=session_id,
                turn_index=0,
            )

        # Reconstruct workflow
        wf_data = data.get("workflow")
        workflow = None
        if wf_data:
            steps = [
                OrchestrationStep(
                    agent_slug=s["agent_slug"],
                    mode_key=s["mode_key"],
                    user_message=s["user_message"],
                    expected_output_type=s.get("expected_output_type"),
                    idempotency_key=s.get("idempotency_key"),
                )
                for s in wf_data.get("steps", [])
            ]
            workflow = OrchestrationWorkflow(
                workflow_id=wf_data.get("workflow_id", str(uuid.uuid4())),
                steps=steps,
                current_step_index=wf_data.get("current_step_index", 0),
                status=OrchestrationStatus(wf_data.get("status", "pending")),
                results=wf_data.get("results", []),
                error=wf_data.get("error"),
        )

        return msgs, ctx, workflow

    def save(self, session_id: str, messages: List[dict], context: ExecutionContext, workflow: Optional[OrchestrationWorkflow] = None) -> None:
        self._store[session_id] = {
            "messages": messages,
            "context": {
                "user_id": context.user_id,
                "business_id": context.business_id,
                "allowed_capabilities": [c.value for c in context.allowed_capabilities],
                "approved_tools": [t for t in context.approved_tools],
                "turn_index": context.turn_index,
                "current_agent": context.current_agent,
                "workflow_id": context.workflow_id,
                "approved_token_bindings": [t for t in context.approved_token_bindings],
            },
            "workflow": {
                "workflow_id": workflow.workflow_id if workflow else None,
                "steps": [
                    {
                        "agent_slug": s.agent_slug,
                        "mode_key": s.mode_key,
                        "user_message": s.user_message,
                        "expected_output_type": s.expected_output_type,
                        "idempotency_key": s.idempotency_key,
                    }
                    for s in workflow.steps
                ] if workflow else [],
                "current_step_index": workflow.current_step_index if workflow else 0,
                "status": workflow.status.value if workflow else "pending",
                "results": workflow.results if workflow else [],
                "error": workflow.error if workflow else None,
            },
        }


# ---------------------------------------------------------------------------
# 7. Runtime: One Agent Turn (multi-agent aware)
# ---------------------------------------------------------------------------

def run_agent_turn(
    session_id: str,
    user_message: str,
    agents: List[Agent],
    store: ConversationStore,
    requested_agent: Optional[Agent] = None,
    requested_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Run one agent turn in a multi-agent setting.

    If requested_agent is provided, use it; otherwise route by intent.
    If requested_mode is provided, use it; otherwise use the agent's default mode.
    """
    # ---- Resolve which agent ----
    agent = None  # Initialize first, so it's always bound
    if requested_agent:
        # Validate the requested agent is in our registry
        if requested_agent.slug in {a.slug for a in agents}:
            agent = requested_agent
    if not agent:
        agent = route_agent_by_intent(user_message, agents)

    if not agent:
        # No agent matched — return plain Hermes response
        return {
            "reply": "I'm not sure which specialist agent to use for that request. "
            "Please try rephrasing or select an agent explicitly.",
            "tool_calls": [],
            "session_id": session_id,
            "entity_id": "",
            "model_used": "none",
            "turn_complete": True,
            "no_agent_selected": True,
        }

    # ---- Resolve mode ----
    mode_key = requested_mode or agent.default_mode
    mode = agent.modes[mode_key]

    # ---- Load prior state ----
    msgs, context, workflow = store.get(session_id)

    # ---- If we have an active workflow, check its status ----
    if workflow and workflow.status != OrchestrationStatus.COMPLETED:
        # If there's a current step, we may want to continue it
        step = workflow.step()
        if step and workflow.current_step_index < len(workflow.steps):
            # For now, just treat this as a regular agent turn but keep the workflow context
            pass

    # ---- Add user message to history ----
    msgs.append({"role": "user", "content": user_message})

    # ---- Set current agent in context ----
    context = ExecutionContext(
        user_id=context.user_id,
        business_id=context.business_id,
        allowed_capabilities=context.allowed_capabilities,
        approved_tools=context.approved_tools,
        session_id=context.session_id,
        turn_index=context.turn_index + 1,
        current_agent=agent.slug,
        workflow_id=workflow.workflow_id if workflow else None,
        approved_token_bindings=context.approved_token_bindings,
    )

    # ---- Build prompt + tool schemas for this agent ----
    prompt = build_anthropic_prompt(agent, mode, context)
    tool_schemas = [anthropic_tool_schema(t.name) for t in agent.tools]

    # ---- Minimal LLM call ----
    simulated_response = simulate_llm_response(
        user_message, agent, mode, context, tool_schemas
    )

    # ---- Process the response ----
    reply = simulated_response.get("reply", "(no reply)")
    tool_calls = simulated_response.get("tool_calls", [])

    # ---- Policy gate on each tool call ----
    approved_tools: Set[str] = set(context.approved_tools)
    resolved_tool_calls = []

    for tc in tool_calls:
        tool_name = tc.get("name", "")
        result = policy_gate(tool_name, agent, mode, context)

        if result == PermissionResult.DENIED:
            reply += f"\n\n[Note: I'm not able to use '{tool_name}' in this mode — "
            reply += "the tool is restricted by the current agent configuration.]"
            continue

        if result == PermissionResult.NEEDS_APPROVAL:
            context = apply_approval(context, tool_name)
            approved_tools.add(tool_name)

        resolved_tool_calls.append(tc)

    # ---- Update conversation state ----
    assistant_msg = {
        "role": "assistant",
        "content": reply,
        "tool_calls": resolved_tool_calls if resolved_tool_calls else None,
    }
    msgs.append(assistant_msg)

    # ---- Persist ----
    store.save(session_id, msgs, context, workflow)

    # ---- Return result ----
    return {
        "reply": reply,
        "tool_calls": resolved_tool_calls,
        "session_id": session_id,
        "entity_id": context.business_id,
        "model_used": "simulated",
        "turn_complete": True,
        "selected_agent": agent.slug,
        "selected_mode": mode_key,
    }


# ---------------------------------------------------------------------------
# 7. Simulation (same as minimal_runtime)
# ---------------------------------------------------------------------------

def build_anthropic_prompt(agent: Agent, mode: Mode, context: ExecutionContext) -> str:
    parts = [
        "You are Hermes, a capable AI assistant.",
        f"\n\nROLE:\n{agent.system_prompt}",
        f"\nCURRENT MODE: {mode.label}",
        f"\nINSTRUCTIONS:\n{mode.instructions}",
        f"\nAUTONOMY: {mode.autonomy} — "
        + ("Read-only: no write tools offered. "
           "Every send/write is held for user approval." if mode.autonomy == "readonly"
            else "Draft: can create drafts (e.g. Gmail draft) but cannot send." if mode.autonomy == "draft"
            else "Full: every send/write is shown to the user for approval first."),
        "\nSHARED RULES:",
        "- Never invent a number, listing, review, price, name or URL.",
        "- Every figure must trace to a tool result or cited source.",
        "- If data is missing, say exactly what is missing and how to get it.",
        "- Separate FACTS (sourced) from JUDGEMENT (yours, labelled as such).",
    ]
    return "\n\n".join(p for p in parts if p)


def anthropic_tool_schema(tool_name: str) -> dict:
    tool_def = TOOL_REGISTRY.get(tool_name)
    if not tool_def:
        return {"name": tool_name, "description": "", "input_schema": {}}
    return {
        "name": tool_name,
        "description": tool_def.description,
        "input_schema": {"type": "object", "properties": {}},
    }


def simulate_llm_response(
    user_message: str,
    agent: Agent,
    mode: Mode,
    context: ExecutionContext,
    tool_schemas: List[dict],
) -> Dict[str, Any]:
    txt = user_message.lower()
    tool_calls: List[dict] = []
    reply_parts: List[str] = []

    can_write = mode.autonomy in ("full", "draft")

    if "complaint" in txt or "theme" in txt:
        if can_write and "reviews_data" in {t["name"] for t in tool_schemas}:
            tool_calls.append({
                "name": "reviews_data",
                "arguments": {"action": "analyze", "market": "minnesota"},
                "id": str(uuid.uuid4()),
            })
            reply_parts.append(
                "I'll analyze the complaint themes for Nour Hammam's Minnesota venues. "
                "Let me pull the review data first..."
            )
        else:
            reply_parts.append(
                "I can look at complaint and praise themes, but I need access to "
                "the reviews data tool. In your current mode the tool whitelist "
                "doesn't include reviews_data, or the autonomy restriction blocks it."
            )

    elif "property" in txt or "house" in txt or "rent" in txt:
        if can_write and "web_search" in {t["name"] for t in tool_schemas}:
            tool_calls.append({
                "name": "web_search",
                "arguments": {"query": "rental properties Minneapolis under $500k"},
                "id": str(uuid.uuid4()),
            })
            reply_parts.append(
                "I'll search for rental properties matching your criteria..."
            )
        else:
            reply_parts.append(
                "I can search for properties, but the current mode's tool whitelist "
                "or autonomy setting doesn't permit web_search. Please switch to a "
                "mode that includes it, or contact the owner."
            )

    elif "weather" in txt or "forecast" in txt:
        if "weather_forecast" in {t["name"] for t in tool_schemas} and can_write:
            tool_calls.append({
                "name": "weather_forecast",
                "arguments": {"days": 7},
                "id": str(uuid.uuid4()),
            })
            reply_parts.append(
                "I'll check the 7-day weather forecast for the farm location..."
            )
        else:
            reply_parts.append(
                "I don't have access to a weather forecast tool in the current mode. "
                "Switch to a mode that includes it, or ask the owner to add it."
            )

    else:
        available_tools = [
            t["name"] for t in tool_schemas if t["name"] in {tt.name for tt in agent.tools}
        ]
        if available_tools:
            reply_parts.append(
                f"I can help with: {', '.join(available_tools)}. What would you like to know?"
            )
        else:
            reply_parts.append(
                "I'm here to help! What question can I answer for you?"
            )

    if not tool_calls and not reply_parts:
        reply_parts.append(
            "I'm not sure how to respond to that in the current agent/mode configuration. "
            "Please check the agent selection and mode."
        )

    return {
        "reply": " ".join(reply_parts) if reply_parts else "Understood.",
        "tool_calls": tool_calls,
    }


# ---------------------------------------------------------------------------
# 8. Demo: Multi-Agent Runtime
# ---------------------------------------------------------------------------

def demo_multi_agent_runtime():
    """Demo: multiple agents, intent routing, and orchestration concepts."""

    # --- Register global tools ---
    register_tool(ToolCapability("reviews_data", Capability.READ, False, "reviews corpus"))
    register_tool(ToolCapability("web_search", Capability.READ, False, "web search"))
    register_tool(ToolCapability("weather_forecast", Capability.READ, False, "weather forecast"))

    # --- Define multiple agents ---
    market_agent = Agent(
        slug="nh-market-analyst",
        name="Market Analyst",
        business_id="nh",
        system_prompt=(
            "You are the Nour Hammam Market Analyst. Analyze competitor and market data "
            "into decisions for Nour Hammam. Never invent a number — every figure must trace "
            "to a tool result or cited source. Separate facts from judgement, labelled as such."
        ),
        tools=[
            ToolCapability("reviews_data", Capability.READ, False),
            ToolCapability("web_search", Capability.READ, False),
        ],
        modes={
            "readonly": Mode("readonly", "Read-only", "readonly", "Read-only mode", permitted_capabilities={Capability.READ}),
            "full-report": Mode("full-report", "Full market report", "full", "Run all method steps and save a report.", permitted_capabilities={Capability.READ}),
        },
        default_mode="readonly",
    )

    research_agent = Agent(
        slug="research",
        name="Research Agent",
        business_id=None,  # all businesses
        system_prompt=(
            "You are the Research Agent for all of Gandi's businesses. You answer questions "
            "that need outside evidence: markets, competitors, regulations, suppliers, grants, "
            "technology, people and companies. Method: break the question into sub-questions; "
            "search widely; prefer primary sources; cross-check important figures; note publication dates. "
            "Output: a short answer first, then findings with inline citations, then 'confidence & gaps'. "
            "Never fill a gap with a guess."
        ),
        tools=[
            ToolCapability("web_search", Capability.READ, False),
            ToolCapability("search_business_knowledge", Capability.READ, False),  # placeholder
        ],
        modes={
            "quick": Mode("quick", "Quick answer", "readonly", "At most 5 sources; one-screen answer.", permitted_capabilities={Capability.READ}),
            "deep": Mode("deep", "Deep research", "readonly", "Full method; save the report.", permitted_capabilities={Capability.READ}),
        },
        default_mode="quick",
    )

    farm_agent = Agent(
        slug="afk-farm-ops",
        name="Farm Operations",
        business_id="afk",
        system_prompt=(
            "You are AfroFarms' Farm Operations agent. Keep the farm on plan: crop calendar, "
            "planting/harvest windows, weather risk, labour, inputs, yield and cost versus plan. "
            "Use the AfroFarms playbooks and farm records. Use web sources for weather forecasts, "
            "citing them. Flag anything off-plan with: what, how far off, impact, recommended action, deadline."
        ),
        tools=[
            ToolCapability("weather_forecast", Capability.READ, False),
            ToolCapability("search_business_knowledge", Capability.READ, False),  # placeholder
        ],
        modes={
            "weekly-brief": Mode("weekly-brief", "Weekly ops brief", "readonly", "What's due this week and next.", permitted_capabilities={Capability.READ}),
            "weather": Mode("weather", "Weather risk", "readonly", "14-day forecast table.", permitted_capabilities={Capability.READ}),
        },
        default_mode="weekly-brief",
    )

    agents = [market_agent, research_agent, farm_agent]

    # --- Conversation store + session ---
    store = ConversationStore()
    session_id = str(uuid.uuid4())

    print("=" * 70)
    print("MULTI-AGENT RUNTIME DEMO")
    print("=" * 70)
    print(f"\nSession ID: {session_id}")
    print(f"Agents available: {', '.join(a.name for a in agents)}")
    print("=" * 70)

    # ---- Demo 1: Market Agent routing (intent-based) ----
    print("\n--- Demo 1: Market Analyst routing ---")
    print("User: 'What are the complaint themes for Nour Hammam spas?'")
    result1 = run_agent_turn(
        session_id,
        "What are the complaint themes for Nour Hammam spas?",
        agents,
        store,
    )
    print(f"Reply: {result1['reply'][:200]}...")
    print(f"Selected agent: {result1.get('selected_agent', 'none')}")
    print(f"Tool calls: {len(result1['tool_calls'])}")

    # ---- Demo 2: Research Agent routing ----
    print("\n--- Demo 2: Research Agent routing ---")
    print("User: 'What GLOBALG.A.P. IFA certification steps and typical cost for a Kenyan farm?'")
    result2 = run_agent_turn(
        session_id,
        "What GLOBALG.A.P. IFA certification steps and typical cost for a Kenyan farm?",
        agents,
        store,
    )
    print(f"Reply: {result2['reply'][:200]}...")
    print(f"Selected agent: {result2.get('selected_agent', 'none')}")
    print(f"Tool calls: {len(result2['tool_calls'])}")

    # ---- Demo 3: Farm Agent routing ----
    print("\n--- Demo 3: Farm Operations routing ---")
    print("User: 'What's the 7-day weather forecast for the farm?'")
    result3 = run_agent_turn(
        session_id,
        "What's the 7-day weather forecast for the farm?",
        agents,
        store,
    )
    print(f"Reply: {result3['reply'][:200]}...")
    print(f"Selected agent: {result3.get('selected_agent', 'none')}")
    print(f"Tool calls: {len(result3['tool_calls'])}")

    # ---- Demo 4: Orchestration concept ----
    print("\n--- Demo 4: Orchestration concept (sequential agent flow) ---")
    print("Concept: User asks a complex question that requires multiple specialists.")
    print("Example workflow:")
    print("  1. Research Agent → gather information about regulation")
    print("  2. Market Analyst → analyze market impact")
    print("  3. Synthesize → produce final answer with citations")
    print("\nNote: Full orchestration with workflow state, idempotency, and error handling")
    print("is a future enhancement built on this runtime foundation.")

    print("\n" + "=" * 70)
    print("Multi-agent runtime demo complete.")
    print("=" * 70)


if __name__ == "__main__":
    demo_multi_agent_runtime()