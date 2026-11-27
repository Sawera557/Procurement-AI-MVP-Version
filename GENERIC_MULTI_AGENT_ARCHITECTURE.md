# Generic Multi-Agent Architecture

## Design Principles

1. **Framework-agnostic** - Works with any LLM provider (Claude, OpenAI, Gemini, NVIDIA NIM, etc.)
2. **Loose coupling** - Agents are configuration, not framework-specific code
3. **Optional orchestration** - Can run as single-agent or multi-agent collaboration
4. **Tool sovereignty** - Agents control their own tool access; tools are globally registered
5. **Business isolation** - Optional per-business scoping, but not required
6. **Stateless orchestration** - Orchestrator doesn't retain state between turns

---

## 1. Agent Definition

An agent is a JSON/YAML configuration:

```yaml
# agent.yaml
name: "Market Analyst"
slug: "market-analyst"
description: "Analyzes market data and competitor information"
business: "nh"  # optional: null = all businesses

# System prompt (the agent's role/persona)
system_prompt: |
  You are a Market Analyst. Your job is to turn competitor and market data into decisions.
  Never invent numbers - every figure must trace to a tool result or cited source.

# Tool whitelist - tools this agent may use (from global tool registry)
tools:
  - "web_search"
  - "web_fetch" 
  - "search_business_knowledge"
  - "reviews_data"  # agent-specific tool
  - "create_artefact"

# Modes - named variants of the same agent
modes:
  - key: "full-report"
    label: "Full report"
    autonomy: "readonly"  # readonly | draft | full
    instructions: "Run all method steps and save a report"
    tools: []  # optional: narrow tool list for this mode
    allowed_apps: []  # optional: narrow app access for this mode

  - key: "scorecard"
    label: "Competitor scorecard"
    autonomy: "readonly"
    instructions: "Output one table ranked by rating and review count"
    tools:
      - "web_search"
      - "search_business_knowledge"

# Default mode
default_mode: "full-report"

# Autonomy behavior (how writes are handled)
# - readonly: no write tools offered
# - draft: can create drafts (e.g., Gmail drafts), cannot send
# - full: every write is shown to user for approval
```

**Key fields:**
- `name` / `slug` - Agent identity
- `system_prompt` - The agent's role/persona
- `tools` - Whitelist from global tool registry
- `modes` - Named variants with autonomy, narrowed tools, app allowlists
- `default_mode` - Fallback mode
- `business` - Optional scope (null = all businesses)

---

## 2. Global Tool Registry

Tools are registered once, globally:

```yaml
# tool-registry.yaml
tools:
  web_search:
    description: "Search the live web"
    schema:
      type: object
      properties:
        query:
          type: string
    requires_auth: false
    category: "research"

  web_fetch:
    description: "Read a web page or PDF"
    schema:
      type: object
      properties:
        url:
          type: string
          format: uri
    requires_auth: false
    category: "research"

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
    requires_auth: true  # needs OAuth
    category: "communication"

  # ... more tools
```

**Tool metadata:**
- `description` - Human-readable description
- `schema` - JSON Schema for tool inputs
- `requires_auth` - Whether OAuth/credentials are needed
- `category` - Logical grouping (research, communication, data, etc.)

---

## 3. Router / Coordinator

The router decides which agent(s) to use for a given message. Two patterns:

### Pattern A: Intent-based routing (simple)

```
User message → Router → Best-matching agent + mode → Single agent turn
```

**Router logic:**
1. Extract intent keywords from user message
2. Score each agent against the message (business mentions, keywords in prompt, intent keywords)
3. Pick best-matching agent + mode
4. Run that agent's turn

### Pattern B: Orchestration (complex)

```
User message → Orchestrator → Decompose → Call Agent A → Get results → Call Agent B → Synthesize → Final answer
```

**Orchestrator logic:**
1. Parse user request into sub-tasks
2. Map each sub-task to appropriate agent(s)
3. Execute agents sequentially or in parallel
4. Collect results
5. Synthesize into final answer
6. Cite sources from each agent's tool calls

---

## 4. Turn Execution

Each agent turn follows the same canonical pattern:

```
1. Build system prompt = base_persona + agent.system_prompt + mode.instructions + shared_rules
2. Build tool list = global_registry ∩ agent.tools ∩ (mode.tools if specified)
3. Narrow allowed_apps = agent.allowed_apps ∩ (mode.allowed_apps if specified)
4. Determine autonomy:
   - If mode.autonomy = "readonly" → no write tools offered
   - If mode.autonomy = "draft" → write tools offered but writes are held for approval
   - If mode.autonomy = "full" → all tools offered, but interactive writes held for approval
5. Provider call (Claude/OpenAI/Gemini) with the above constraints
6. Tool execution with autonomy gates
7. Return result
```

**Autonomy gates (applied at execution time, not just prompt level):**
- `readonly` - Tools removed from schema entirely
- `draft` - Write tools removed; draft-creation tools kept; `send_email` removed
- `full` + interactive - Every write requires explicit user approval token
- `full` + unattended - Stricter autonomy, writes never auto-approved

---

## 5. Business Isolation (optional)

Business scoping is separate from agent design:

```
Optional business field on agent (null = all businesses)

If set:
- Every tool call includes `business` parameter
- Tool execution scopes to that business's credentials
- Vector searches filter by business entity

If null:
- Tools can operate across all businesses
- Business is per-conversation, set by user or context
```

---

## 6. Example: Market Agent across platforms

### Claude (Anthropic) format:

```json
{
  "model": "claude-3-5-sonnet-20240620",
  "system": "You are the Market Analyst...",
  "tools": [
    {"name": "web_search", "input_schema": {...}},
    {"name": "web_fetch", "input_schema": {...}}
  ],
  "tool_choice": "auto",
  "max_tokens": 4000
}
```

### OpenAI format:

```json
{
  "model": "gpt-4o",
  "messages": [
    {"role": "system", "content": "You are the Market Analyst..."},
    {"role": "user", "content": "What are the complaint themes..."}
  ],
  "tools": [
    {"type": "function", "function": {"name": "web_search", "description": "...", "parameters": {...}}},
    {"type": "function", "function": {"name": "web_fetch", "description": "...", "parameters": {...}}}
  ],
  "tool_choice": "auto"
}
```

### Gemini format:

```json
{
  "model": "gemini-1.5-pro",
  "system_instruction": "You are the Market Analyst...",
  "tools": [
    {"declared_type": "function", "function_declaration": {"name": "web_search", "description": "...", "parameters": {...}}}
  ],
  "tool_config": {"timeout": 30}
}
```

**All three formats convey the same agent configuration** - the difference is in serialization, not substance.

---

## 7. Minimal Implementation (pseudocode)

```python
# Router - intent-based agent selection
def route_agent(message: str, agents: list[Agent], tool_registry: ToolRegistry) -> Agent | None:
    best = None
    best_score = 0
    
    txt = message.lower()
    
    for agent in agents:
        score = 0
        
        # 1) Business mention
        if agent.business and agent.business in txt:
            score += 10
        
        # 2) Keywords from agent prompt
        for kw in agent.keywords or []:
            if kw in txt:
                score += 2
        
        # 3) Intent keywords
        for kw, weight in AGENT_INTENTS.items():
            if kw in txt:
                score += weight
        
        # 4) Mode keywords
        if agent.modes:
            for mode in agent.modes:
                if mode.keyword in txt or mode.label.lower().includes(txt):
                    score += mode.weight
        
        if score > best_score:
            best_score = score
            best = agent
    
    if best_score >= 3:
        return best
    return None


# Executor - run one agent turn
def execute_agent_turn(agent: Agent, message: str, autonomy: str | None = None, 
                       business: str | None = None, tool_registry: ToolRegistry | None = None) -> TurnResult:
    # 1. Resolve mode (default or as specified)
    mode = agent.modes_by_key.get(agent.default_mode) or agent.modes[0]
    
    # 2. Build tool list
    tools = tool_registry.get_tools(agent.tools)
    if mode.tools:
        tools = [t for t in tools if t.name in mode.tools]
    
    # 3. Narrow by autonomy
    if autonomy == "readonly":
        tools = [t for t in tools if not t.is_write]
    elif autonomy == "draft":
        tools = [t for t in tools if t.name not in SEND_TOOLS]
    
    # 4. Build prompt
    prompt = build_prompt(agent.system_prompt, mode.instructions, shared_rules)
    
    # 5. Call provider
    result = provider_call(
        model=agent.preferred_model or DEFAULT_MODEL,
        system prompt=prompt,
        tools=tools,
        autonomy=autonomy,
        business=business,
    )
    
    return result
```

---

## 8. Comparison: Hermes vs Generic Design

| Aspect | Hermes (current) | Generic Design |
|---|---|---|
| **Agent storage** | Postgres `hermes_agents` table | JSON/YAML config files or DB table |
| **Tool registry** | Built into code (`hermes/tools.py`) | Separate registry, language-agnostic |
| **Provider** | FastAPI + Claude/OpenAI/NIM | Any LLM provider (Claude, OpenAI, Gemini, etc.) |
| **Orchestration** | Manual tab selection, no auto-orchestration | Intent-based router + optional orchestrator |
| **Business scope** | Per-conversation lock + agent.business | Optional per-agent + per-conversation |
| **Modes** | Built-in to agent model | First-class citizen in agent config |
| **Tool sovereignty** | Whitelist enforced at execution | Global registry + agent whitelist |
| **Statefulness** | Conversation store persists state | Stateless between turns (state in conversation store if needed) |

---

## 9. Getting Started: Minimal Viable Multi-Agent

```yaml
# agents.yaml
agents:
  - name: "Market Analyst"
    slug: "market-analyst"
    business: null  # all businesses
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
      - key: "report"
        label: "Full report"
        autonomy: "readonly"
        instructions: "Run full analysis and save artifact"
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
    description: "Search the web"
    schema: {type: object, properties: {query: {type: string}}}
    category: research
  send_email:
    description: "Send an email"
    schema: {type: object, properties: {to: {type: string}, subject: {type: string}, body: {type: string}}}
    requires_auth: true
    category: communication
```

```python
# minimal_router.py
from agents import load_agents_from_yaml()
from tool_registry import ToolRegistry

agents = load_agents_from_yaml()
registry = ToolRegistry.from_yaml("tool-registry.yaml")

while True:
    msg = input("> ")
    if msg.lower() in ["quit", "exit"]:
        break
    
    # Route to best agent
    agent = route_agent(msg, agents, registry)
    if not agent:
        print("I don't have an agent for that. Try rephrasing.")
        continue
    
    # Execute turn
    result = execute_agent_turn(agent, msg, autonomy="full" if agent.modes[0].autonomy == "full" else "readonly")
    
    print(f"\n{agent.name}: {result.reply}\n")
```

---

## 10. Migration Path from Hermes

If someone wants to move from Hermes' multi-agents to this generic design:

1. **Export Hermes agents** → Convert `hermes_agents` table rows to YAML
2. **Map Hermes tools** → Create tool-registry.yaml from `hermes/tools.py`
3. **Map Hermes modes** → Convert mode definitions to the generic format
4. **Choose provider** → Adapt prompt building and tool execution for the target LLM
5. **Router logic** → Use the intent-based router or implement custom routing
6. **Optional: Orchestrator** → If needed, add orchestration layer on top

The core concepts map directly:
- Hermes `agent.system_prompt` → Generic `system_prompt`
- Hermes `agent.tools` → Generic tool registry whitelist
- Hermes `agent.modes` → Generic modes (same concept, different serialization)
- Hermes `turn_plan()` autonomy logic → Generic autonomy gates
- Hermes `prompt_block()` → Generic system prompt assembly

---

## 11. Benefits of This Design

| Benefit | Impact |
|---|---|
| **Framework-agnostic** | Works with any LLM provider or infrastructure |
| **Agent portability** | Move agents between platforms without rewriting |
| **Tool sovereignty** | Clear ownership of tools; easy to audit |
| **Optional orchestration** | Start simple, add complexity later |
| **Business isolation** | Optional; don't force if not needed |
| **Modes as first-class** | Named variants from day one |
| **Minimal start** | One agent + one mode = working system |
| **Extensible** | Add agents, tools, modes without breaking changes |

---

## 12. Next Steps

1. **Prototype the router** - Intent-based agent selection with 2-3 sample agents
2. **Build tool registry** - Define 5-10 common tools with schemas
3. **Implement one agent end-to-end** - From config → prompt → tool call → response
4. **Add mode support** - Demonstrate same agent with different modes
5. **Optional: Orchestrator** - For multi-agent collaboration patterns

This design gives you a multi-agent system that's not tied to Hermes, FastAPI, or any single infrastructure - it's a general-purpose architecture anyone can implement in their preferred language and stack.