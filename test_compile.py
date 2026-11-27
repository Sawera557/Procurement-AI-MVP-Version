from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

# Simple test
workflow = StateGraph(__name__)
workflow.add_node("test", lambda x: x)
workflow.add_edge("test", END)

# Try different compile methods
try:
    app = workflow.compile()
    print("compile() succeeded without args")
except Exception as e:
    print(f"compile() failed: {e}")

# Try with MemorySaver
try:
    ms = MemorySaver()
    app = workflow.compile()
    # Store memory reference on the app
    app.checkpoint_saver = ms
    print("compile succeeded, memory saver attached separately")
except Exception as e:
    print(f"compile with ms failed: {e}")

# Try the pattern from langGraph docs
try:
    ms = MemorySaver()
    app = workflow.compile(checkpoint_saver=ms)
    print("compile with checkpoint_saver succeeded")
except Exception as e:
    print(f"compile with checkpoint_saver failed: {e}")

print("\nDone")