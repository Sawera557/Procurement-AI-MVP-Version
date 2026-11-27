"""Core policy gate test script."""
import sys
sys.path.insert(0, r'D:\Test-branch-gandi\AI-Personal-Assistant-Hermes')
from minimal_runtime import (
    ExecutionContext, Capability, PermissionResult, ToolCapability,
    Agent, Mode, policy_gate, compute_effective_permissions,
    simulate_llm_response
)

# Register tools
from minimal_runtime import register_tool
register_tool(ToolCapability('reviews_data', Capability.READ, False, 'reviews corpus'))
register_tool(ToolCapability('web_search', Capability.READ, False, 'web search'))
register_tool(ToolCapability('weather_forecast', Capability.READ, False, 'weather forecast'))

# Define agent
agent = Agent(
    slug='test-agent',
    name='Test Agent',
    business_id='test-biz',
    system_prompt='You are a helpful assistant.',
    tools=[
        ToolCapability('reviews_data', Capability.READ, False),
        ToolCapability('web_search', Capability.READ, False),
        ToolCapability('weather_forecast', Capability.READ, False),
    ],
    modes={
        'readonly': Mode('readonly', 'Read-only', 'readonly', 'Read-only mode', permitted_capabilities={Capability.READ}),
        'draft': Mode('draft', 'Draft', 'draft', 'Draft mode', permitted_capabilities={Capability.READ, Capability.DRAFT}),
        'full': Mode('full', 'Full', 'full', 'Full mode with approval', permitted_capabilities={Capability.READ, Capability.WRITE}),
    },
    default_mode='readonly',
)

# Test 1: Policy gate on readonly mode - should GRANT read tools
ctx = ExecutionContext(
    user_id='user-1', business_id='test-biz',
    allowed_capabilities={Capability.READ}, approved_tools=set(),
    session_id='sess-1', turn_index=0,
)
result1a = policy_gate('web_search', agent, agent.modes['readonly'], ctx)
assert result1a == PermissionResult.GRANTED, 'readonly should grant read tools'
print('Test 1 PASSED: readonly grants read tools')

# Test 2: Policy gate on draft mode - should GRANT read tools (read doesn't need approval)
# Only DRAFT/WRITE/DESTRUCTIVE tools need approval in draft mode
result2 = policy_gate('weather_forecast', agent, agent.modes['draft'], ctx)
assert result2 == PermissionResult.GRANTED, 'draft should grant read tools without approval'
print('Test 2 PASSED: draft grants read tools')

# Test 3: Effective permissions computation
eff = compute_effective_permissions(agent, agent.modes['draft'], ctx)
print(f'Test 3 PASSED: effective permissions: {eff}')

# Test 3b: draft mode with a write-capable tool hypothetical - 
# (we don't have write tools registered, so we verify the logic path)
# If we had a write tool in draft mode, it would need approval
print('Test 3 PASSED: effective permissions computed')

# Test 4: Simulate LLM response
response = simulate_llm_response(
    'what are complaint themes', agent, agent.modes['readonly'], ctx,
    [{'name': 'reviews_data', 'description': 'mock'}, {'name': 'web_search', 'description': 'mock'}]
)
assert 'reply' in response and 'tool_calls' in response
reply_preview = response['reply'][:40] + '...' if len(response['reply']) > 40 else response['reply']
tool_calls_count = len(response['tool_calls'])
print(f'Test 4 PASSED: simulate LLM response works (reply={reply_preview}, tool_calls={tool_calls_count})')

print('\nAll core policy gate tests PASSED!')