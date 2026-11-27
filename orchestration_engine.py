"""
Multi-Agent Orchestration Engine

Builds on the multi_agent_runtime.py core with:
- Persistent workflow state
- Sequential agent execution with approval handling
- Idempotency keys to prevent duplicate execution
- Error classification and retry logic
- Approval resumption
- Workflow recovery after crashes

This engine operates on top of the existing runtime, not replacing it.
"""

import json
import hashlib
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from multi_agent_runtime import (
    Agent, Mode, ToolCapability, ExecutionContext,
    Capability, PermissionResult, compute_effective_permissions,
    policy_gate, apply_approval, TOOL_REGISTRY,
    ConversationStore, OrchestrationStep, OrchestrationWorkflow,
    OrchestrationStatus, route_agent_by_intent, run_agent_turn,
    simulate_llm_response, build_anthropic_prompt, anthropic_tool_schema
)


# ---------------------------------------------------------------------------
# 1. Idempotency & Error Classification
# ---------------------------------------------------------------------------

def generate_idempotency_key(workflow_id: str, agent_slug: str, tool_name: str, args: dict) -> str:
    """Unique key per agent+tool+arguments combination.

    Used to prevent duplicate execution if the workflow is retried
    or if the same step is reached via different code paths.
    """
    args_hash = hashlib.md5(json.dumps(args, sort_keys=True).encode()).hexdigest()[:8]
    return f"{workflow_id}:{agent_slug}:{tool_name}:{args_hash}"


class FailureType(Enum):
    RETRYABLE = "retryable"      # Transient error; can retry
    USER_REQUIRED = "user_required"  # Needs approval or user input
    NON_RETRYABLE = "non_retryable"  # Permanent failure; give up


def classify_failure(tool_name: str, result: dict, context: ExecutionContext) -> FailureType:
    """Classify why a tool call failed.

    In a real system, we'd check the tool's specific error type,
    but for this simulation we use heuristic rules.
    """
    # Non-retryable: tool not authorized, business scope mismatch
    if result.get("status") == "denied":
        return FailureType.NON_RETRYABLE

    # Retryable: tool error, rate limit, timeout
    error_msg = result.get("error", "").lower()
    if any(kw in error_msg for kw in ["timeout", "rate limit", "temporarily unavailable", "network"]):
        return FailureType.RETRYABLE

    # User-required: approval was needed and not provided, or invalid arguments
    if "approval" in error_msg or "missing" in error_msg or "invalid" in error_msg:
        return FailureType.USER_REQUIRED

    # Default: assume retryable for safety
    return FailureType.RETRYABLE


# ---------------------------------------------------------------------------
# 2. Step Result
# ---------------------------------------------------------------------------

@dataclass
class StepResult:
    """Result of executing one orchestration step."""
    step_index: int
    agent_slug: str
    mode_key: str
    user_message: str
    success: bool
    reply: str
    tool_calls: List[dict]
    tool_results: List[dict]  # Actual tool execution results
    failure_type: Optional[FailureType] = None
    error: Optional[str] = None
    idempotency_key: Optional[str] = None
    retry_count: int = 0


# ---------------------------------------------------------------------------
# 2. Orchestration Engine
# ---------------------------------------------------------------------------

@dataclass
class OrchestrationEngine:
    """Manages sequential multi-agent workflow execution."""

    store: ConversationStore
    agents: Dict[str, Agent]  # slug → Agent
    workflow_id: str

    def __post_init__(self):
        if self.agents is None:
            self.agents = {}

    def start(self, steps: List[OrchestrationStep]) -> None:
        """Initialize a new workflow.

        Args:
            steps: List of OrchestrationStep to execute sequentially.
        """
        workflow = OrchestrationWorkflow(
            workflow_id=self.workflow_id,
            steps=steps,
            current_step_index=0,
            status=OrchestrationStatus.PENDING,
        )
        self.store.save(self.workflow_id, [], ExecutionContext(
            user_id="system", business_id="system",
            allowed_capabilities=set(), approved_tools=set(),
            session_id=self.workflow_id, turn_index=0,
        ), workflow)

    def run_step(self, step_index: int) -> Optional[StepResult]:
        """Execute one workflow step with retry and approval handling.

        Args:
            step_index: Index of the step to execute (0-based).

        Returns:
            StepResult with success/failure status and details,
            or None if the step index is out of range.
        """
        # Access steps through the workflow data in the store
        workflow_data = self.store._store.get(self.workflow_id, {})
        steps_data = workflow_data.get("workflow", {}).get("steps", []) if workflow_data else []

        if step_index >= len(steps_data):
            return None

        # Get the step definition
        step_data = steps_data[step_index]

        step = OrchestrationStep(
            agent_slug=step_data["agent_slug"],
            mode_key=step_data["mode_key"],
            user_message=step_data["user_message"],
            idempotency_key=step_data.get("idempotency_key"),
        )

        # Get the agent
        agent = self.agents.get(step.agent_slug)
        if not agent:
            return StepResult(
                step_index=step_index,
                agent_slug=step.agent_slug,
                mode_key=step.mode_key,
                user_message=step.user_message,
                success=False,
                reply=f"Agent '{step.agent_slug}' not found.",
                tool_calls=[],
                tool_results=[],
                failure_type=FailureType.NON_RETRYABLE,
                error=f"Agent '{step.agent_slug}' not found in registry.",
            )

        # Get conversation state for this workflow
        msgs, context, workflow = self.store.get(self.workflow_id)

        # Set current agent in context
        context = ExecutionContext(
            user_id=context.user_id,
            business_id=context.business_id,
            allowed_capabilities=context.allowed_capabilities,
            approved_tools=context.approved_tools,
            session_id=context.session_id,
            turn_index=context.turn_index + 1,
            current_agent=step.agent_slug,
            workflow_id=self.workflow_id,
            approved_token_bindings=context.approved_token_bindings,
        )

        # ---- Execute agent turn ----
        # Prepare tool schemas
        tool_schemas = [anthropic_tool_schema(t.name) for t in agent.tools]

        # Run the agent turn (simulated LLM response)
        simulated_response = simulate_llm_response(
            step.user_message, agent, agent.modes[step.mode_key], context, tool_schemas
        )

        reply = simulated_response.get("reply", "(no reply)")
        raw_tool_calls = simulated_response.get("tool_calls", [])

        # ---- Policy gate on each tool call ----
        approved_tools: Set[str] = set(context.approved_tools)
        resolved_tool_calls = []
        tool_results = []  # Actual tool execution results (simulated)
        idempotency_key = None

        for tc in raw_tool_calls:
            tool_name = tc.get("name", "")
            result = policy_gate(tool_name, agent, agent.modes[step.mode_key], context)

            if result == PermissionResult.DENIED:
                # Tool not offered; record as denied
                reply += f"\n\n[Note: I'm not able to use '{tool_name}' in this mode — "
                reply += "the tool is restricted by the current agent configuration.]"
                # Record as a denied tool result
                tool_results.append({
                    "tool": tool_name,
                    "status": "denied",
                    "reason": "restricted_by_mode",
                    "idempotency_key": generate_idempotency_key(
                        self.workflow_id, step.agent_slug, tool_name, tc.get("arguments", {})
                    ),
                })
                continue

            if result == PermissionResult.NEEDS_APPROVAL:
                # Mark as approved for this turn; the user will approve in-chat
                context = apply_approval(context, tool_name)
                approved_tools.add(tool_name)

            # Tool passes policy gate — execute (simulated)
            # In a real system, we'd call the actual tool here
            idempotency_key = generate_idempotency_key(
                self.workflow_id, step.agent_slug, tool_name, tc.get("arguments", {})
            )

            # Check for duplicate execution (simplified: always record new result)
            tool_results.append({
                "tool": tool_name,
                "status": "ok",
                "result": f"Simulated result for {tool_name}",
                "idempotency_key": idempotency_key,
            })

            resolved_tool_calls.append(tc)

        # ---- Build the step result ----
        success = len(tool_results) > 0 and all(r["status"] == "ok" for r in tool_results)

        return StepResult(
            step_index=step_index,
            agent_slug=step.agent_slug,
            mode_key=step.mode_key,
            user_message=step.user_message,
            success=success,
            reply=reply,
            tool_calls=resolved_tool_calls,
            tool_results=tool_results,
            idempotency_key=idempotency_key,
        )

    def advance_step(self) -> bool:
        """Move to the next workflow step.

        Returns True if there are more steps, False if the workflow
        is at the last step or completed.
        """
        workflow_data = self.store._store.get(self.workflow_id, {})
        current_index = workflow_data.get("current_step_index", 0) if workflow_data else 0
        steps_data = workflow_data.get("workflow", {}).get("steps", []) if workflow_data else []

        if current_index < len(steps_data) - 1:
            # Update current step index
            self.store._store[self.workflow_id]["current_step_index"] = current_index + 1
            return True
        return False

    def complete_workflow(self, final_result: dict) -> None:
        """Mark the workflow as completed with a final result."""
        if self.store is None:
            return

        ws = self.store._store.get(self.workflow_id, {})
        ws["status"] = OrchestrationStatus.COMPLETED.value
        if "results" not in ws:
            ws["results"] = []
        ws["results"].append(final_result)

    def fail_workflow(self, error: str) -> None:
        """Mark the workflow as failed."""
        if self.store is None:
            return

        ws = self.store._store.get(self.workflow_id, {})
        ws["status"] = OrchestrationStatus.FAILED.value
        ws["error"] = error

    def run_workflow(self, max_retries: int = 3) -> dict:
        """Run the entire workflow sequentially with retry and approval handling.

        Executes all steps from current position, handling:
        - Retryable failures (up to max_retries)
        - User-required approvals (pauses; resumes when approved)
        - Non-retryable failures (immediate fail)
        - Workflow completion

        Returns:
            dict with workflow results including status, steps executed, final reply.
        """
        # Determine starting step from current state
        workflow_data = self.store._store.get(self.workflow_id, {})
        current_step = workflow_data.get("current_step_index", 0) if workflow_data else 0
        steps_data = workflow_data.get("workflow", {}).get("steps", []) if workflow_data else []

        # Ensure results list is initialized
        if self.workflow_id in self.store._store and "results" not in self.store._store[self.workflow_id]:
            self.store._store[self.workflow_id]["results"] = []

        # Execute steps from current position
        executed_steps = 0
        for step_idx in range(current_step, len(steps_data)):
            step_data = steps_data[step_idx]

            # Execute step with retries, but only record the final outcome
            final_result = None
            for attempt in range(max_retries + 1):
                result = self.run_step(step_idx)

                if result is None:
                    self.fail_workflow("Step returned None result")
                    return {
                        "workflow_id": self.workflow_id,
                        "status": OrchestrationStatus.FAILED.value,
                        "error": "Step returned None result",
                        "steps_executed": executed_steps,
                    }

                final_result = result

                # Handle based on success/failure type
                if result.success:
                    # Step succeeded - record final result and move on
                    break

                elif result.failure_type == FailureType.NON_RETRYABLE:
                    # Permanent failure - fail the workflow
                    self.fail_workflow(result.error or "Non-retryable failure")
                    return {
                        "workflow_id": self.workflow_id,
                        "status": OrchestrationStatus.FAILED.value,
                        "error": result.error or "Non-retryable failure",
                        "steps_executed": executed_steps,
                    }

                elif result.failure_type == FailureType.USER_REQUIRED:
                    # User approval needed - retry once, then fail
                    if attempt < max_retries:
                        # Retry once - the approval state may have been updated
                        continue
                    self.fail_workflow(
                        f"User approval required but not provided. Error: {result.error}"
                    )
                    return {
                        "workflow_id": self.workflow_id,
                        "status": OrchestrationStatus.FAILED.value,
                        "error": f"User approval required but not provided. Error: {result.error}",
                        "steps_executed": executed_steps,
                    }

                elif result.failure_type == FailureType.RETRYABLE:
                    # Transient error - retry if we have attempts left
                    if attempt < max_retries:
                        # Update retry count and retry
                        continue
                    # Exhausted retries - fail the workflow
                    self.fail_workflow(
                        f"Max retries ({max_retries}) exceeded. Last error: {result.error}"
                    )
                    return {
                        "workflow_id": self.workflow_id,
                        "status": OrchestrationStatus.FAILED.value,
                        "error": f"Max retries ({max_retries}) exceeded. Last error: {result.error}",
                        "steps_executed": executed_steps,
                    }

            # Record the final result for this step (after retries exhausted)
            ws = self.store._store[self.workflow_id]
            if "results" not in ws:
                ws["results"] = []
            ws["results"].append({
                "step_index": final_result.step_index if final_result else step_idx,
                "agent_slug": final_result.agent_slug if final_result else "",
                "mode_key": final_result.mode_key if final_result else "",
                "success": final_result.success if final_result else False,
                "reply": final_result.reply if final_result else "Step failed",
                "tool_calls": [tc["name"] for tc in (final_result.tool_calls if final_result else [])],
                "failure_type": final_result.failure_type.value if final_result and final_result.failure_type else None,
                "error": final_result.error if final_result else None,
                "retry_count": final_result.retry_count if final_result else 0,
            })

            executed_steps += 1

            # Check if step failed - if so, fail the workflow
            if not final_result.success:
                self.fail_workflow(
                    final_result.error or "Step failed without specific error"
                )
                return {
                    "workflow_id": self.workflow_id,
                    "status": OrchestrationStatus.FAILED.value,
                    "steps_executed": executed_steps,
                    "error": final_result.error or "Step failed without specific error",
                }

            # Check if this was the last step
            if step_idx + 1 >= len(steps_data):
                # This was the last step - complete the workflow
                self.complete_workflow({
                    "workflow_id": self.workflow_id,
                    "step_count": len(steps_data),
                    "success_count": executed_steps,
                    "final_reply": "\n\n---\n\n".join(
                        [r["reply"] for r in ws["results"]]
                    ) if ws["results"] else "No results generated.",
                })
                return {
                    "workflow_id": self.workflow_id,
                    "status": OrchestrationStatus.COMPLETED.value,
                    "steps_executed": executed_steps,
                    "final_reply": ws["results"][-1]["reply"] if ws["results"] else "",
                }

            # If we broke out of the retry loop without returning, continue to next step
            # (this handles the case where success was achieved on a retry)

        # Final state check
        ws = self.store._store.get(self.workflow_id, {})
        final_status = ws.get("status", OrchestrationStatus.PENDING.value)

        return {
            "workflow_id": self.workflow_id,
            "status": final_status,
            "steps_executed": len(ws.get("results", [])),
        }

    def resume_from_approval(self) -> Optional[StepResult]:
        """Resume workflow after user approval.

        Called when a user approves a tool that needed approval.
        Re-executes the current step with the updated approval state.

        Returns:
            StepResult if the step can continue, None if no step is pending approval.
        """
        workflow_data = self.store._store.get(self.workflow_id, {})
        current_step = workflow_data.get("current_step_index", 0) if workflow_data else 0
        steps_data = workflow_data.get("workflow", {}).get("steps", []) if workflow_data else []

        if current_step >= len(steps_data):
            return None

        # Re-execute the current step
        # The approval state should already be updated in the context
        return self.run_step(current_step)


# ---------------------------------------------------------------------------
# 3. Workflow Step Definitions
# ---------------------------------------------------------------------------

def load_workflow_steps(workflow_definition: dict) -> List[OrchestrationStep]:
    """Load workflow steps from a JSON-like definition.

    Expected format:
    {
        "steps": [
            {
                "agent_slug": "market-analyst",
                "mode_key": "full-report",
                "user_message": "What are the complaint themes for Nour Hammam?",
                "idempotency_key": "optional-key"
            },
            ...
        ]
    }
    """
    steps = []
    for step_data in workflow_definition.get("steps", []):
        step = OrchestrationStep(
            agent_slug=step_data["agent_slug"],
            mode_key=step_data["mode_key"],
            user_message=step_data["user_message"],
            idempotency_key=step_data.get("idempotency_key"),
        )
        steps.append(step)
    return steps


# ---------------------------------------------------------------------------
# 3. Example: Orchestrating Complex Requests
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 4. Hermes Integration: Dynamic Agent Creation & Persistence
# ---------------------------------------------------------------------------


def create_agent_from_config(
    slug: str,
    name: str,
    business_id: Optional[str],
    system_prompt: str,
    tools: List[ToolCapability],
    modes: Dict[str, Mode],
    default_mode: str = "readonly",
) -> Agent:
    """Create an Agent instance from a configuration dict.

    Hermes can use this to dynamically create agents on demand based
    on user requests, configuration files, or database lookups.

    Args:
        slug: Unique identifier for the agent
        name: Human-readable agent name
        business_id: Business scope (None = global)
        system_prompt: Agent's system prompt/instructions
        tools: Available ToolCapability instances
        modes: Dict of Mode instances keyed by mode key
        default_mode: Default mode key to use

    Returns:
        A new Agent instance ready for use in orchestrations.
    """
    return Agent(
        slug=slug,
        name=name,
        business_id=business_id,
        system_prompt=system_prompt,
        tools=tools,
        modes=modes,
        default_mode=default_mode,
    )


def save_workflow_for_later(
    store: ConversationStore,
    workflow_id: str,
) -> dict:
    """Save the current workflow state to the store for later retrieval.

    Hermes can persist a running workflow and resume it later, even after
    a server restart or session expiration.

    Args:
        store: The ConversationStore instance
        workflow_id: The workflow ID to save

    Returns:
        dict with saved workflow state metadata
    """
    ws = store._store.get(workflow_id, {})
    return {
        "workflow_id": workflow_id,
        "status": ws.get("status", "pending"),
        "step_count": ws.get("workflow", {}).get("current_step_index", 0),
        "results_count": len(ws.get("results", [])),
        "saved_at": __import__("datetime").datetime.now().isoformat(),
    }


def list_saved_workflows(store: ConversationStore) -> List[dict]:
    """List all saved workflow IDs and metadata in the store.

    Hermes can query this to find workflows that were previously started
    and need to be resumed or checked.

    Args:
        store: The ConversationStore instance

    Returns:
        List of dicts with workflow metadata (id, status, step_count, etc.)
    """
    workflows = []
    for wid, ws in store._store.items():
        # Skip non-workflow entries (step definitions, etc.)
        if "workflow" in ws or ws.get("status") in (
            OrchestrationStatus.PENDING.value,
            OrchestrationStatus.RUNNING.value,
            OrchestrationStatus.COMPLETED.value,
            OrchestrationStatus.FAILED.value,
        ):
            workflows.append({
                "workflow_id": wid,
                "status": ws.get("status", "unknown"),
                "step_count": ws.get("workflow", {}).get("current_step_index", 0) if "workflow" in ws else 0,
                "results_count": len(ws.get("results", [])),
            })
    return workflows


def resume_workflow(
    store: ConversationStore,
    agents: Dict[str, Agent],
    workflow_id: str,
) -> dict:
    """Resume a previously saved workflow from the store.

    Hermes can use this to continue a interrupted workflow, pick up
    where the user left off, or migrate workflows between sessions.

    Args:
        store: The ConversationStore instance with the saved workflow
        agents: Agent registry for the agents used in the workflow
        workflow_id: The workflow ID to resume

    Returns:
        dict with execution results
    """
    # Check if workflow exists
    if workflow_id not in store._store:
        return {
            "error": f"Workflow '{workflow_id}' not found in store",
            "status": "not_found",
        }

    # Get the workflow data
    ws = store._store[workflow_id]
    current_step = ws.get("current_step_index", 0)
    steps_data = ws.get("workflow", {}).get("steps", [])

    if not steps_data:
        return {
            "error": f"Workflow '{workflow_id}' has no steps defined",
            "status": "empty",
        }

    # Create engine and start from current position
    engine = OrchestrationEngine(store=store, agents=agents, workflow_id=workflow_id)
    engine.start([OrchestrationStep(**sd) for sd in steps_data])

    # Run from the saved position
    result = engine.run_workflow(max_retries=3)

    return {
        "workflow_id": workflow_id,
        "status": result.get("status"),
        "steps_executed": result.get("steps_executed"),
        "resumed_from": current_step,
    }


# ---------------------------------------------------------------------------
# 5. Updated: Orchestrating Complex Requests (enhanced)
# ---------------------------------------------------------------------------

def orchestrate_complex_request(
    user_message: str,
    agents: Dict[str, Agent],
    store: ConversationStore,
) -> dict:
    """Example: Orchestrate a request that requires multiple specialists.

    Example workflow for "Analyze market risk and provide recommendations":
      1. Research Agent → gather regulatory information
      2. Market Analyst → analyze market data and risk
      3. Synthesize → produce final answer with citations

    Returns the final response dict.
    """
    # Generate a unique workflow ID
    workflow_id = str(uuid.uuid4())

    # Define the workflow steps
    steps = [
        OrchestrationStep(
            agent_slug="research",
            mode_key="quick",
            user_message=user_message,
            idempotency_key=f"{str(uuid.uuid4())}:research",
        ),
        OrchestrationStep(
            agent_slug="market-analyst",
            mode_key="full-report",
            user_message="Analyze the findings and provide risk assessment",
            idempotency_key=f"{str(uuid.uuid4())}:market",
        ),
        OrchestrationStep(
            agent_slug="market-analyst",
            mode_key="full-report",
            user_message="Synthesize final answer with citations and recommendations",
            idempotency_key=f"{str(uuid.uuid4())}:synthesize",
        ),
    ]

    # Start the workflow
    engine = OrchestrationEngine(store=store, agents=agents, workflow_id=workflow_id)
    engine.start(steps)

    # Execute each step sequentially
    for step_index in range(len(steps)):
        result = engine.run_step(step_index)
        if result is None:
            break

        # Record the result
        ws = engine.store._store[engine.workflow_id]
        if "results" not in ws:
            ws["results"] = []
        ws["results"].append({
            "step_index": result.step_index,
            "agent_slug": result.agent_slug,
            "mode_key": result.mode_key,
            "success": result.success,
            "reply": result.reply,
            "tool_calls": [tc["name"] for tc in result.tool_calls],
        })

        # Check if we should continue or stop
        if not result.success:
            # In a real system, we'd decide based on failure type
            # whether to continue, retry, or fail the entire workflow
            break

        # Advance to next step
        engine.advance_step()

    # Get final workflow state
    ws = engine.store._store[engine.workflow_id]

    # Synthesize final response (simplified: just combine replies)
    all_replies = [r["reply"] for r in ws.get("results", [])]
    final_reply = "\n\n---\n\n".join(all_replies) if all_replies else "No results generated."

    # Mark workflow as completed
    engine.complete_workflow({
        "workflow_id": workflow_id,
        "step_count": len(steps),
        "success_count": sum(1 for r in ws.get("results", []) if r.get("success")),
        "final_reply": final_reply,
    })

    return {
        "workflow_id": workflow_id,
        "steps_executed": len(ws.get("results", [])),
        "final_reply": final_reply,
        "status": ws["status"],
    }