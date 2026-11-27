"""Test orchestration engine."""
import sys
sys.path.insert(0, r'D:\Test-branch-gandi\AI-Personal-Assistant-Hermes')
from orchestration_engine import (
    OrchestrationEngine, OrchestrationStep, FailureType,
    generate_idempotency_key, classify_failure, load_workflow_steps,
    orchestrate_complex_request
)
from multi_agent_runtime import (
    ExecutionContext, Capability, PermissionResult, ToolCapability,
    Agent, Mode, register_tool, ConversationStore
)

# Register tools
register_tool(ToolCapability('reviews_data', Capability.READ, False, 'reviews corpus'))
register_tool(ToolCapability('web_search', Capability.READ, False, 'web search'))
register_tool(ToolCapability('weather_forecast', Capability.READ, False, 'weather forecast'))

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

# Define a workflow
workflow_definition = {
    "steps": [
        {"agent_slug": "research", "mode_key": "quick", "user_message": "What are complaint themes for Nour Hammam?"},
        {"agent_slug": "market-analyst", "mode_key": "full-report", "user_message": "Analyze the findings"},
    ]
}

steps = load_workflow_steps(workflow_definition)
print(f"Loaded {len(steps)} workflow steps")

# Create conversation store
store = ConversationStore()

# Create orchestration engine
engine = OrchestrationEngine(store=store, agents=agents, workflow_id="test-workflow-1")
engine.start(steps)

# Run the first step
print("Running step 0...")
result = engine.run_step(0)
if result:
    print(f"Step 0 result:")
    print(f"  Success: {result.success}")
    print(f"  Reply: {result.reply[:60]}...")
    print(f"  Tool calls: {len(result.tool_calls)}")
    print(f"  Idempotency key: {result.idempotency_key}")
else:
    print("Step 0 is out of range")

# Run the second step
print("\nRunning step 1...")
result2 = engine.run_step(1)
if result2:
    print(f"Step 1 result:")
    print(f"  Success: {result2.success}")
    print(f"  Reply: {result2.reply[:60]}...")
    print(f"  Tool calls: {len(result2.tool_calls)}")
else:
    print("Step 1 is out of range")

# Test orchestrate_complex_request
print("\n\nTesting orchestrate_complex_request...")
result = orchestrate_complex_request(
    "What are complaint themes for Nour Hammam and provide market analysis?",
    agents,
    store,
)
print(f"Workflow ID: {result.get('workflow_id')}")
print(f"Steps executed: {result.get('steps_executed')}")
print(f"Final reply: {result.get('final_reply')[:80]}...")
print(f"Status: {result.get('status')}")

print("\n✅ All orchestration tests completed!")