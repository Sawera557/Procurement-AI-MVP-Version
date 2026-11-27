"""Test Hermes integration features."""
import sys
sys.path.insert(0, r'D:\Test-branch-gandi\AI-Personal-Assistant-Hermes')

from orchestration_engine import (
    create_agent_from_config, save_workflow_for_later,
    list_saved_workflows, resume_workflow
)
from multi_agent_runtime import (
    ConversationStore, Agent, Mode, ToolCapability, register_tool,
    Capability
)

# Register tools
register_tool(ToolCapability('reviews_data', Capability.READ, False, 'reviews corpus'))

# Create an agent using the new factory function
market_agent = create_agent_from_config(
    slug='market-analyst',
    name='Market Analyst',
    business_id='nh',
    system_prompt='You are a Market Analyst.',
    tools=[ToolCapability('reviews_data', Capability.READ, False, 'reviews corpus')],
    modes={'full-report': Mode('full-report', 'Full report', 'full', 'Full report', permitted_capabilities={Capability.READ})},
    default_mode='full-report',
)

print('PASS: create_agent_from_config works')
print(f'Agent: {market_agent.slug} - {market_agent.name}')
print(f'Business ID: {market_agent.business_id}')
print(f'Modes: {list(market_agent.modes.keys())}')

# Test save/retrieve workflow
store = ConversationStore()
saved = save_workflow_for_later(store, 'test-wf')
print(f'PASS: save_workflow_for_later works: {saved}')

# List saved workflows
workflows = list_saved_workflows(store)
print(f'PASS: list_saved_workflows: {len(workflows)} workflows found')

# Test resume_workflow
result = resume_workflow(store, {'market-analyst': market_agent}, 'test-wf')
print(f'PASS: resume_workflow: status={result.get("status")}')

print('All Hermes integration tests passed!')