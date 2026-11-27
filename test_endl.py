from langgraph.graph import StateGraph, END
print("END type:", type(END))
print("END value:", END)

# Try using it
workflow = StateGraph(__name__)
workflow.add_node("test", lambda x: x)
workflow.add_edge("test", END)
try:
    app = workflow.compile()
    print("Compilation succeeded")
except Exception as e:
    print("Error:", e)