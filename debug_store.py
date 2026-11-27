import sys
sys.path.insert(0, r'D:\Test-branch-gandi\AI-Personal-Assistant-Hermes')
from orchestration_engine import OrchestrationEngine
from multi_agent_runtime import (
    ConversationStore, Agent, Mode, ToolCapability, register_tool
)

register_tool(ToolCapability('w', ToolCapability.Capability.READ, False, 'w'))
agents = {'a': Agent(slug='a', name='A', business_id='b', system_prompt='x', tools=[], modes={}, default_mode='m')}

workflow_definition = {'steps': [{'agent_slug': 'a', 'mode_key': 'm', 'user_message': 'm'}]}
steps = [{'agent_slug': 'a', 'mode_key': 'm', 'user_message': 'm'}]

store = ConversationStore()
engine = OrchestrationEngine(store=store, agents=agents, workflow_id='wf-1')
engine.start(steps)

# Check store structure
print("Store keys:", list(store._store.keys()))
wf_key = 'wf-1'
if wf_key in store._store:
    ws = store._store[wf_key]
    print("Workflow data keys:", list(ws.keys()))
    # The steps are under workflow -> steps
    if 'workflow' in ws:
        print('Workflow data:', ws['workflow'])
        print('Steps in workflow:', ws['workflow'].get('steps', 'NOT FOUND'))
    # Also check direct access
    print('Direct top-level steps:', ws.get('steps', 'NOT FOUND'))
"