# Session Modes MCP Server

A local MCP server for Claude Desktop that lets you switch between conversational modes mid-session. Each mode defines its own formatting rules, guardrails, and behavioral constraints.

The key design principle: **every time Claude calls `get_mode()`, the active mode's full ruleset is re-injected into context**. This fights instruction drift in long conversations far more effectively than static system prompts that degrade as context fills up.

## Included Modes

| Mode | Purpose | Guardrails |
|------|---------|------------|
| `working` | Strictest. Every claim grounded, no speculation, no drift. | 7 rules including mandatory citations, no creative fills, explicit uncertainty flagging |
| `learning` | Structured learning via ADSDDD framework. Socratic, scaffolded. | 7 rules including understanding checks, concept-at-a-time pacing, guided correction |
| `conversation` | Minimal constraints. Natural, direct dialogue. | 3 rules — be direct, flag genuine uncertainty, match tone |

## Setup

### 1. Install dependencies

```bash
cd /path/to/session-modes-mcp
pip install -r requirements.txt
```

Or if you prefer a venv:

```bash
python -m venv .venv
.venv\Scripts\activate   # Windows
pip install -r requirements.txt
```

### 2. Add to Claude Desktop config

Open your Claude Desktop config file:
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`

Add the server entry:

```json
{
  "mcpServers": {
    "session-modes": {
      "command": "python",
      "args": ["C:\\path\\to\\session-modes-mcp\\server.py"]
    }
  }
}
```

If using a venv, point to the venv's python:

```json
{
  "mcpServers": {
    "session-modes": {
      "command": "C:\\path\\to\\session-modes-mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\session-modes-mcp\\server.py"]
    }
  }
}
```

### 3. Restart Claude Desktop

The server should appear in your MCP tools list.

## Usage

### Switch modes naturally

Just tell Claude:
- "Switch to working mode"
- "Let's go into learning mode"
- "Back to conversation"

Claude will call `set_mode` and receive the full ruleset.

### Project instructions (recommended)

For the best experience, add this to your Claude Desktop Project instructions:

```
At the start of every response, call get_mode() from the session-modes MCP server
to retrieve the active mode's rules. Follow all guardrails, formatting rules, and
response prefix instructions returned.

When I say "switch to [mode]" or "[mode] mode", call set_mode with the appropriate
mode key. Available modes: working, learning, conversation.

In working mode, be especially strict — no uncited claims, no speculation, no drift.
In learning mode, use the ADSDDD framework and check understanding before advancing.
In conversation mode, be natural and direct.
```

## Tools

| Tool | Description |
|------|-------------|
| `get_mode` | Returns the full ruleset for the active mode. Call every turn to fight drift. |
| `set_mode` | Switch to a different mode. Returns the new mode's full ruleset. |
| `list_modes` | Show all available modes with descriptions and active status. |
| `add_mode` | Create a new mode or overwrite an existing one. Persists to modes.json. |
| `remove_mode` | Delete a mode definition. Cannot remove the active mode. |
| `reset_session` | Reset to the default mode (conversation). |

## Customization

### Edit modes.json directly

The `modes.json` file is the source of truth. Edit it to tweak guardrails, add modes, or change defaults. The server reads it fresh on every tool call, so changes take effect immediately — no restart needed.

### Add modes via tool

You can also create modes mid-conversation:

> "Create a new mode called 'code-review' that requires citing line numbers, checking for security issues, and formatting responses as a review checklist."

Claude will call `add_mode` and the mode persists to `modes.json`.

### modes.json schema

```json
{
  "modes": {
    "mode_key": {
      "label": "Human-Readable Name",
      "description": "What this mode is for",
      "formatting": {
        "structure": "structured | scaffolded | natural",
        "citations_required": true,
        "use_headers": true,
        "max_response_scope": "Instruction for scope control"
      },
      "guardrails": [
        "Rule 1",
        "Rule 2"
      ],
      "response_prefix": "Optional prefix string or null"
    }
  },
  "default_mode": "conversation"
}
```

## How It Works

1. **State persistence:** The active mode is stored in `.session_state.json` next to the server. This means the mode survives across tool calls within a session.

2. **Config is re-read on every call:** The server reads `modes.json` fresh each time, so you can hot-edit the config without restarting.

3. **Drift resistance:** The `get_mode()` tool returns the **complete** ruleset every time it's called. When Claude calls this at the top of each turn, the rules are fresh in context — not buried 40k tokens back in the conversation.

4. **No external dependencies:** Pure local, stdio-based. No network calls, no API keys, no accounts.
