"""Test the run_workflow method with retry and approval handling."""
import sys
sys.path.insert(0, r'D:\Test-branch-gandi\AI-Personal-Assistant-Hermes')

from orchestration_engine import (
    OrchestrationEngine, OrchestrationStep, FailureType,
    generate_idempotency_key, orchestrate_complex_request
)
from multi_agent_runtime import (
    ExecutionContext, Capability, PermissionResult, ToolCapability,
    Agent, Mode, register_tool, ConversationStore
)

# Register tools
register_tool(ToolCapability('reviews_data', Capability.READ, False, 'reviews corpus'))
register_tool(ToolCapability('web_search', Capability.READ, False, 'web search'))

# Define agents
market_agent = Agent(
    slug='market-analyst', name='Market Analyst', business_id='nh',
    system_prompt='You are a Market Analyst.',
    tools=[ToolCapability('reviews_data', Capability.READ, False),
           ToolCapability('web_search', Capability.READ, False)],
    modes={'readonly': Mode('readonly', 'Read-only', 'readonly', 'R', permitted_capabilities={Capability.READ}),
           'full-report': Mode('full-report', 'Full report', 'full', 'Full report', permitted_capabilities={Capability.READ})},
    default_mode='readonly',
)

research_agent = Agent(
    slug='research', name='Research Agent', business_id=None,
    system_prompt='You are a Research Agent.',
    tools=[ToolCapability('web_search', Capability.READ, False)],
    modes={'quick': Mode('quick', 'Quick answer', 'readonly', 'Quick answer', permitted_capabilities={Capability.READ})},
    default_mode='quick',
)

agents = {'market-analyst': market_agent, 'research': research_agent}

# Test 1: Run workflow with the enhanced engine (fresh store)
print("=" * 60)
print("Test 1: run_workflow basic execution (fresh store)")
print("=" * 60)

from multi_agent_runtime import ConversationStore as CS
store1 = CS()
engine = OrchestrationEngine(store=store1, agents=agents, workflow_id="test-wf-1")

# Define steps
steps = [
    OrchestrationStep(
        agent_slug="research",
        mode_key="quick",
        user_message="What are complaint themes for Nour Hammam?",
    ),
    OrchestrationStep(
        agent_slug="market-analyst",
        mode_key="full-report",
        user_message="Analyze the findings",
    ),
]

engine.start(steps)

# Run the full workflow with retries
result = engine.run_workflow(max_retries=2)
print(f"Workflow status: {result.get('status')}")
print(f"Steps executed: {result.get('steps_executed')}")
final_status_1 = "completed" if result.get('status') == 'completed' else f"failed ({result.get('status')})"
print(f"Final status: {final_status_1}")
print()

# Test 2: Run orchestrate_complex_request (fresh store)
print("=" * 60)
print("Test 2: orchestrate_complex_request (fresh store)")
print("=" * 60)

store2 = CS()
result2 = orchestrate_complex_request(
    "What are complaint themes for Nour Hammam and provide market analysis?",
    agents,
    store2,
)
print(f"Workflow ID: {result2.get('workflow_id')}")
print(f"Steps executed: {result2.get('steps_executed')}")
print(f"Final reply: {result2.get('final_reply')[:80]}...")
print(f"Status: {result2.get('status')}")
final_status_2 = "completed" if result2.get('status') == 'completed' else f"failed ({result2.get('status')})"
print(f"Final status: {final_status_2}")
print()

# Test 3: Verify workflow state persistence (test 1 store)
print("=" * 60)
print("Test 3: Workflow state persistence (test 1 store)")
print("=" * 60)

ws = store1._store.get(engine.workflow_id, {})
print(f"Workflow ID in store: {engine.workflow_id}")
print(f"Workflow status: {ws.get('status')}")
print(f"Results count: {len(ws.get('results', []))}")
print(f"Current step index: {ws.get('current_step_index', 'N/A')}")
print()

# Test 4: Verify workflow state persistence (test 2 store)
print("=" * 60)
print("Test 4: Workflow state persistence (test 2 store)")
print("=" * 60)

ws2 = store2._store.get(result2.get('workflow_id'), {})
print(f"Workflow ID in store: {result2.get('workflow_id')}")
print(f"Workflow status: {ws2.get('status')}")
print(f"Results count: {len(ws2.get('results', []))}")
print()

print("All run_workflow tests completed!")