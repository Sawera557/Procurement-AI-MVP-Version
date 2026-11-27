import sys
sys.path.insert(0, r'D:\Test-branch-gandi\AI-Personal-Assistant-Hermes')
from minimal_runtime import (
    ExecutionContext, Capability, PermissionResult, ToolCapability,
    Agent, Mode, policy_gate, compute_effective_permissions,
    register_tool, TOOL_REGISTRY
)

# Register tool
register_tool(ToolCapability('web_search', Capability.READ, False, 'web search'))

# Define minimal agent
agent = Agent(
    slug='test',
    name='Test',
    business_id='biz',
    system_prompt='x',
    tools=[
        ToolCapability('web_search', Capability.READ, False),
    ],
    modes={
        'readonly': Mode('readonly', 'Read-only', 'readonly', 'R', permitted_capabilities={Capability.READ}),
    },
    default_mode='readonly',
)

# Context with READ only
ctx = ExecutionContext(
    user_id='u', business_id='b',
    allowed_capabilities={Capability.READ},
    approved_tools=set(),
    session_id='s',
    turn_index=0,
)

# Debug: what's the effective set?
eff = compute_effective_permissions(agent, agent.modes['readonly'], ctx)
print(f'effective permissions: {eff}')
print(f'web_search in effective: {"web_search" in eff}')
print(f'TOOL_REGISTRY["web_search"].capability: {TOOL_REGISTRY["web_search"].capability}')
print(f'Capability.READ: {Capability.READ}')

# policy gate
result = policy_gate('web_search', agent, agent.modes['readonly'], ctx)
print(f'policy_gate result: {result}')

# The problem: compute_effective_permissions returns set of strings (tool names)
# but the check 'tool_def.capability not in effective' compares a Capability enum
# to a set of strings. That's the mismatch.
# Let me check what compute_effective_permissions actually returns:
print(f'type of effective elements: {type(list(eff)[0]) if eff else "empty"}')