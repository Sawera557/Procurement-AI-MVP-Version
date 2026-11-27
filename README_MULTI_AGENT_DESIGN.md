# Multi-Agent Design: General vs Hermes-Specific

## Overview

I've created a **general-purpose multi-agent architecture** that is NOT tied to Hermes, FastAPI, Claude, or any specific platform. This is documented in `GENERIC_MULTI_AGENT_ARCHITECTURE.md`.

The current Hermes multi-agents implementation (§14 of CASE_STUDY_HERMES_FULL.md) is **platform-specific** and addresses Hermes' particular stack (FastAPI on Vercel, Claude/OpenAI/NIM providers, Maton gateway, Postgres, etc.). The generic design below can be implemented in any language, with any LLM provider, and for any domain.

---

## Key Differences

| Aspect | Hermes Multi-Agents | Generic Design |
|---|---|---|
| **Framework** | FastAPI + Vercel + Postgres + Maton | Language/stack agnostic |
| **LLM Provider** | Claude, OpenAI, NVIDIA NIM | Any (Claude, OpenAI, Gemini, Llama, etc.) |
| **Agent storage** | Postgres `hermes_agents` table | YAML/JSON config or any DB |
| **Tool registry** | Hardcoded in `hermes/tools.py` | Separate registry, language-agnostic |
| **Orchestration** | Manual tab selection, no auto-orchestration | Intent-based router + optional orchestrator |
| **Business scope** | Per-conversation lock + agent.business | Optional per-agent + per-conversation |
| **Modes** | Built into agent model | First-class citizen in agent config |
| **State** | Conversation store persists state | Stateless between turns (state optional) |
| **Deployment** | One Vercel function | Anywhere (Docker, Cloud Functions, VM, etc.) |

---

## The 3-Layer Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    APPLICATION LAYER                        │
│  - Router: which agent + mode for this message?             │
│  - Executor: run the agent turn (prompt + tools + provider) │
│  - Persist: conversation store, memory, artifacts           │
└─────────────────────────────────────────────────────────────┘
           │
           ▼
┌─────────────────────────────────────────────────────────────┐
│                    DOMAIN LAYER                             │
│  - Agent definitions (config: name, prompt, tools, modes)   │
│  - Tool registry (global: description, schema, auth req.)   │
│  - Business isolation (optional: per-credential scoping)   │
│  - Provider adapters (Claude, OpenAI, Gemini wrappers)     │
└─────────────────────────────────────────────────────────────┘
           │
           ▼
┌─────────────────────────────────────────────────────────────┐
│                    INFRASTRUCTURE LAYER                     │
│  - LLM API calls (Anthropic, OpenAI, Gemini, etc.)         │
│  - OAuth / credential management                           │
│  - File storage (S3, local, Drive)                       │
│  - Database (Postgres, Mongo, SQLite, etc.)               │
│  - Vector store (for RAG / semantic search)               │
└─────────────────────────────────────────────────────────────┘
```

---

## Agent Configuration (YAML Example)

```yaml
# agents.yaml
agents:
  - name: "Market Analyst"
    slug: "market-analyst"
    business: null  # null = all businesses
    system_prompt: |
      You are a Market Analyst. Analyze market data and competitors.
      Never invent numbers - every figure must come from tool results.
    tools:
      - "web_search"
      - "web_fetch"
      - "search_business_knowledge"
    modes:
      - key: "research"
        label: "Research"
        autonomy: "readonly"
        instructions: "Search for information and cite sources"
        tools: []  # empty = use all agent.tools
      - key: "report"
        label: "Full report"
        autonomy: "readonly"
        instructions: "Run full analysis and save artifact"
        tools:
          - "create_artefact"
    default_mode: "research"

  - name: "Email Writer"
    slug: "email-writer"
    business: null
    system_prompt: |
      You are an Email Writer. Help compose emails based on user intent.
      Draft emails, never send without explicit approval.
    tools:
      - "send_email"
      - "search_business_knowledge"
    modes:
      - key: "draft"
        label: "Draft only"
        autonomy: "draft"
        instructions: "Compose email draft, hold for approval"
      - key: "send"
        label: "Send with approval"
        autonomy: "full"
        instructions: "Compose and send email after user approval"
    default_mode: "draft"

# tool-registry.yaml
tools:
  web_search:
    description: "Search the live web"
    schema:
      type: object
      properties:
        query:
          type: string
    category: research
    requires_auth: false
  send_email:
    description: "Send an email"
    schema:
      type: object
      properties:
        to:
          type: string
        subject:
          type: string
        body:
          type: string
    category: communication
    requires_auth: true  # needs OAuth credentials
  web_fetch:
    description: "Read a web page or PDF"
    schema:
      type: object
      properties:
        url:
          type: string
          format: uri
    category: research
    requires_auth: false
```

---

## Router: Intent-Based Agent Selection

```python
# router.py - Simple intent-based router

AGENT_INTENTS = {
    # Market analyst
    "rating": 5, "review": 5, "complaint": 5, "theme": 5,
    "price": 3, "pricing": 3, "launch": 3,
    # Property/deals
    "property": 5, "house": 5, "rent": 5, "deal": 5,
    "underwrite": 5, "cap rate": 5,
    # Research
    "research": 5, "regulation": 5, "compliance": 5,
    "grant": 5, "funding": 5,
    # Email
    "email": 5, "send": 3, "draft": 3,
}

def route_agent(message: str, agents: list[dict], tool_registry: object) -> dict | None:
    """Return the best-matching agent, or None if no good fit."""
    txt = message.lower()
    best = None
    best_score = 0
    
    for agent in agents:
        score = 0
        
        # 1) Business mention (strongest signal)
        if agent.get("business") and agent["business"] in txt:
            score += 10
        
        # 2) Keywords from agent prompt/description
        for kw in agent.get("keywords", []):
            if kw in txt:
                score += 2
        
        # 3) Intent keywords
        for kw, weight in AGENT_INTENTS.items():
            if kw in txt:
                score += weight
        
        # 4) Mode keywords
        for mode in agent.get("modes", []):
            if mode.get("keyword") and mode["keyword"] in txt:
                score += mode.get("weight", 3)
        
        if score > best_score:
            best_score = score
            best = agent
    
    if best_score >= 3:
        return best
    return None
```

---

## Turn Execution Pattern

```python
# executor.py - Run one agent turn (provider-agnostic)

def execute_agent_turn(agent: dict, message: str, 
                       autonomy: str | None = None,
                       business: str | None = None,
                       tool_registry: object | None = None) -> dict:
    """
    Execute one turn for the given agent.
    Returns: {reply, tool_calls, thinking, stop_reason, usage, ...}
    """
    
    # 1. Resolve mode
    mode = agent["modes_by_key"].get(agent["default_mode"]) or agent["modes"][0]
    
    # 2. Build tool list
    if tool_registry:
        tools = tool_registry.get_tools(agent["tools"])
    else:
        tools = []  # no tools if no registry
    
    # Narrow by mode's tool list
    if mode.get("tools"):
        tools = [t for t in tools if t["name"] in mode["tools"]]
    
    # 3. Narrow by autonomy
    if autonomy == "readonly":
        tools = [t for t in tools if not t.get("is_write", False)]
    elif autonomy == "draft":
        tools = [t for t in tools if t["name"] not in SEND_TOOLS]  # no send_email etc.
    # "full" = keep all tools, autonomy enforced at execution time
    
    # 4. Narrow by allowed_apps (optional)
    # if mode.get("allowed_apps"):
    #     tools = [t for t in tools if t.get("allowed_apps", []) ∩ mode["allowed_apps"]]
    
    # 5. Build system prompt
    prompt = build_system_prompt(
        base_persona="You are a helpful AI assistant.",
        agent_prompt=agent["system_prompt"],
        mode_instructions=mode["instructions"],
        shared_rules="Never invent numbers. Cite sources.",
        autonomy_line=get_autonomy_line(autonomy or mode["autonomy"]),
    )
    
    # 6. Call the LLM provider
    # This adapts to whichever provider you're using:
    # - Anthropic: use _anthropic_turn()
    # - OpenAI: use _openai_turn()
    # - Gemini: use gemini_call()
    # - etc.
    result = provider_call(
        model=agent.get("preferred_model") or DEFAULT_MODEL,
        system_prompt=prompt,
        tools=tools,
        autonomy=autonomy,
        business=business,
    )
    
    return result
```

---

## Provider Adapters (3 examples)

### Anthropic (Claude)

```python
def anthropic_call(model, system_prompt, tools, autonomy, business):
    # Build Anthropic message format
    message = {
        "model": model,
        "system": system_prompt,
        "tools": [t["schema"] for t in tools],
        "tool_choice": "auto",
    }
    # Send to Anthropic API
    response = anthropic_client.messages.create(**message)
    # Parse into canonical format
    return canonicalize_anthropic_response(response)
```

### OpenAI

```python
def openai_call(model, system_prompt, tools, autonomy, business):
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]
    
    # Add tools to the last message
    last_msg = messages[-1]
    last_msg["tool_call"] = [t["schema"] for t in tools]
    
    response = openai_client.chat.completions.create(
        model=model,
        messages=messages,
        tools=[t["schema"] for t in tools],
        tool_choice="auto",
    )
    
    return canonicalize_openai_response(response)
```

### Gemini

```python
def gemini_call(model, system_prompt, tools, autonomy, business):
    # Gemini uses a different format
    tool_declarations = [
        {"name": t["name"], "description": t["description"], "parameters": t["schema"]}
        for t in tools
    ]
    
    response = gemini_client.generate_content(
        contents=user_message,
        system_instruction=system_prompt,
        tools=tool_declarations,
    )
    
    return canonicalize_gemini_response(response)
```

**All three adapters produce the same canonical output format:**
```python
{
    "reply": "The assistant's reply text",
    "tool_calls": [{"name": "web_search", "arguments": {...}}],  # or []
    "thinking": "Claude's extended thinking text (optional)",
    "stop_reason": "tool_use" | "end_turn" | "max_tokens",
    "usage": {"input_tokens": N, "output_tokens": N},
    "model_used": "gpt-4o" or "claude-3-5-sonnet-20240620" or "gemini-1.5-pro",
}
```

---

## Business Isolation (Optional)

```python
# Business scoping is separate from agent design

# If agent has business set:
if agent["business"]:
    # Every tool call includes business parameter
    # Tool execution scopes to that business's OAuth credentials
    # Vector searches filter by business entity ID
    tool_input["business"] = agent["business"]

# If agent.business is null:
# - Tools can operate across all businesses
# - Business is per-conversation, set by user or context
# - Conversation store tracks which business each turn is scoped to
```

---

## Migration from Hermes

If moving FROM Hermes' multi-agents TO this generic design:

1. **Export Hermes agents** → Convert `hermes_agents` table rows to YAML (as shown above)
2. **Map Hermes tools** → Create `tool-registry.yaml` from `hermes/tools.py` definitions
3. **Map Hermes modes** → Convert mode definitions to the generic format (autonomy, tools, allowed_apps)
4. **Choose provider** → Implement one of the three provider adapters (Anthropic/OpenAI/Gemini)
5. **Router logic** → Use the intent-based router or implement custom routing
6. **Conversation store** → Set up whatever conversation persistence you need (Postgres, Redis, etc.)
7. **Optional: Orchestrator** → Add if you need multi-agent collaboration

**What maps directly:**
- Hermes `agent.system_prompt` → Generic `system_prompt`
- Hermes `agent.tools` → Generic tool registry whitelist
- Hermes `agent.modes` → Generic modes (same concept, different serialization)
- Hermes `turn_plan()` autonomy logic → Generic autonomy gates
- Hermes `prompt_block()` → Generic system prompt assembly

---

## Benefits of This Design

| Benefit | Impact |
|---|---|
| **Framework-agnostic** | Works with any LLM provider or infrastructure |
| **Agent portability** | Move agents between platforms without rewriting |
| **Tool sovereignty** | Clear ownership; easy to audit tool access |
| **Optional orchestration** | Start simple (single agent), add complexity later |
| **Business isolation** | Optional; don't force if not needed for your use case |
| **Modes as first-class** | Named variants from day one, not an afterthought |
| **Minimal start** | One agent + one mode = working system |
| **Extensible** | Add agents, tools, modes without breaking changes |
| **Language-agnostic** | Config in YAML/JSON; logic in any language |

---

## Getting Started: 5-Minute Prototype

```bash
# 1. Install
pip install anthropic openai google-generativeai pyyaml

# 2. Create config files
# agents.yaml and tool-registry.yaml (as shown above)

# 3. Run the minimal prototype
python minimal_multi_agent.py
# Then just type messages like:
# "What are the complaint themes for Nour Hammam?"
# "Find properties in Minneapolis under $500k"
# "Send an email to the listing agent"
```

The `minimal_multi_agent.py` would load the configs, run the router, and execute one agent turn — no FastAPI, no Postgres, no Maton gateway required for the prototype.

---

## Conclusion

The Hermes multi-agents implementation is a **successful platform-specific realization** of multi-agent concepts (launched October 2026, 2,390 tests passed, owner-value ground truth validated).

The **generic design** above extracts the core abstractions (agent = config + prompt + tools + modes; router = intent-based selection; execution = provider-agnostic turn) so they can be implemented on any stack, with any LLM provider, for any domain.

You can:
1. **Use the Hermes implementation as-is** if you're in the Hermes ecosystem
2. **Adapt the generic design** if you want a multi-agent system on your own stack
3. **Mix and match** — take concepts from both, implement what you need

The full design is in `GENERIC_MULTI_AGENT_ARCHITECTURE.md` — read it for the complete picture including detailed YAML schemas, router logic, provider adapters, and migration steps.