import sys
sys.path.insert(0, r"D:\Test-branch-gandi\AI-Personal-Assistant-Hermes")

from langgraph_agent import build_agent_graph, procurement_workflow_demo

# Build the graph
app = build_agent_graph()
print("Graph built successfully!")
print("Graph type:", type(app))

# Run the workflow demo
procurement_workflow_demo()
print("\n\nDemo completed successfully!")