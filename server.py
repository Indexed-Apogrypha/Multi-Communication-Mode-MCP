"""
Session Modes MCP Server
========================
A local MCP server for Claude Desktop that manages conversational modes
with different formatting rules and guardrails.

Modes are defined in modes.json (editable) and the active mode persists
within a session via a state file. Claude can switch modes mid-conversation
and the server re-injects the full ruleset on every get_mode() call,
fighting context drift in long conversations.

Usage in Claude Desktop config:
{
  "mcpServers": {
    "session-modes": {
      "command": "python",
      "args": ["path/to/server.py"]
    }
  }
}
"""

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ConfigDict

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

SERVER_DIR = Path(__file__).parent.resolve()
MODES_CONFIG_PATH = SERVER_DIR / "modes.json"
STATE_PATH = SERVER_DIR / ".session_state.json"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_modes_config() -> dict:
    """Load the modes configuration from disk."""
    if not MODES_CONFIG_PATH.exists():
        raise FileNotFoundError(
            f"Mode config not found at {MODES_CONFIG_PATH}. "
            "Create a modes.json file — see the README for the schema."
        )
    with open(MODES_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_state() -> dict:
    """Load persisted session state (active mode, history)."""
    if STATE_PATH.exists():
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_state(state: dict) -> None:
    """Persist session state to disk."""
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _get_active_mode(state: dict, config: dict) -> str:
    """Return the currently active mode key, falling back to default."""
    return state.get("active_mode", config.get("default_mode", "conversation"))


def _format_mode_rules(mode_key: str, mode_def: dict) -> str:
    """Build a human/LLM-readable block of the mode's full ruleset."""
    lines = []
    lines.append(f"## Active Mode: {mode_def.get('label', mode_key)}")
    lines.append(f"**Key:** `{mode_key}`")
    lines.append(f"**Description:** {mode_def.get('description', 'No description.')}")
    lines.append("")

    # Formatting rules
    fmt = mode_def.get("formatting", {})
    if fmt:
        lines.append("### Formatting Rules")
        for k, v in fmt.items():
            lines.append(f"- **{k}:** {v}")
        lines.append("")

    # Guardrails
    guardrails = mode_def.get("guardrails", [])
    if guardrails:
        lines.append("### Guardrails (MUST follow)")
        for i, rule in enumerate(guardrails, 1):
            lines.append(f"{i}. {rule}")
        lines.append("")

    # Response prefix
    prefix = mode_def.get("response_prefix")
    if prefix:
        lines.append(f"### Response Prefix\nPrepend this to every response:\n> {prefix.strip()}")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Lifespan — load config once at startup
# ---------------------------------------------------------------------------

@asynccontextmanager
async def app_lifespan():
    config = _load_modes_config()
    state = _load_state()
    yield {"config": config, "state": state}


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

mcp = FastMCP("session_modes_mcp", lifespan=app_lifespan)


# ---------------------------------------------------------------------------
# Input models
# ---------------------------------------------------------------------------

class SetModeInput(BaseModel):
    """Input for switching the active mode."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    mode: str = Field(
        ...,
        description=(
            "The mode key to activate (e.g. 'working', 'learning', 'conversation'). "
            "Must match a key in modes.json."
        ),
        min_length=1,
        max_length=64,
    )


class AddModeInput(BaseModel):
    """Input for adding or overwriting a mode definition at runtime."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    mode: str = Field(
        ...,
        description="The key for the new mode (e.g. 'research').",
        min_length=1,
        max_length=64,
    )
    label: str = Field(
        ...,
        description="Human-readable label (e.g. 'Research Mode').",
        min_length=1,
        max_length=128,
    )
    description: str = Field(
        ...,
        description="One-sentence description of the mode's purpose.",
        min_length=1,
        max_length=512,
    )
    guardrails: list[str] = Field(
        default_factory=list,
        description="List of guardrail rules Claude must follow in this mode.",
    )
    formatting_structure: str = Field(
        default="natural",
        description="Formatting style: 'structured', 'scaffolded', 'natural', etc.",
    )
    citations_required: bool = Field(
        default=False,
        description="Whether Claude must cite sources for every factual claim.",
    )
    response_prefix: Optional[str] = Field(
        default=None,
        description="Optional prefix string to prepend to every response in this mode.",
    )


class RemoveModeInput(BaseModel):
    """Input for removing a mode definition."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    mode: str = Field(
        ...,
        description="The mode key to remove.",
        min_length=1,
        max_length=64,
    )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_mode",
    annotations={
        "title": "Get Active Mode Rules",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def get_mode(ctx=None) -> str:
    """Return the full ruleset for the currently active mode.

    Call this at the start of every turn to re-inject the active mode's
    guardrails, formatting rules, and response prefix into context.
    This is the primary mechanism for fighting instruction drift in
    long conversations.

    Returns:
        str: Markdown-formatted mode rules including guardrails,
             formatting requirements, and response prefix.
    """
    config = _load_modes_config()
    state = _load_state()
    active = _get_active_mode(state, config)
    modes = config.get("modes", {})

    if active not in modes:
        return (
            f"Error: Active mode '{active}' not found in config. "
            f"Available modes: {', '.join(modes.keys())}. "
            "Use set_mode to switch to a valid mode."
        )

    return _format_mode_rules(active, modes[active])


@mcp.tool(
    name="set_mode",
    annotations={
        "title": "Switch Active Mode",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def set_mode(params: SetModeInput) -> str:
    """Switch the active session mode.

    Updates the persisted state so the new mode stays active for all
    subsequent get_mode() calls until changed again.

    Args:
        params (SetModeInput): Contains the mode key to activate.

    Returns:
        str: Confirmation message followed by the full ruleset for the
             newly activated mode.
    """
    config = _load_modes_config()
    modes = config.get("modes", {})

    if params.mode not in modes:
        available = ", ".join(f"'{k}'" for k in modes.keys())
        return (
            f"Error: Mode '{params.mode}' does not exist. "
            f"Available modes: {available}. "
            "Use add_mode to create a new one, or check spelling."
        )

    state = _load_state()
    previous = _get_active_mode(state, config)
    state["active_mode"] = params.mode
    _save_state(state)

    rules = _format_mode_rules(params.mode, modes[params.mode])
    return (
        f"Mode switched: `{previous}` → `{params.mode}`\n\n"
        f"{rules}\n"
        f"---\n"
        f"These rules are now active. Follow them for all subsequent responses."
    )


@mcp.tool(
    name="list_modes",
    annotations={
        "title": "List Available Modes",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def list_modes() -> str:
    """List all available modes with their descriptions and active status.

    Returns:
        str: Markdown-formatted list of all modes showing key, label,
             description, guardrail count, and which mode is active.
    """
    config = _load_modes_config()
    state = _load_state()
    active = _get_active_mode(state, config)
    modes = config.get("modes", {})

    lines = ["# Available Session Modes\n"]
    for key, mode_def in modes.items():
        marker = " ← ACTIVE" if key == active else ""
        guardrail_count = len(mode_def.get("guardrails", []))
        lines.append(f"### `{key}`{marker}")
        lines.append(f"**{mode_def.get('label', key)}** — {mode_def.get('description', 'No description.')}")
        lines.append(f"Guardrails: {guardrail_count} | Citations required: {mode_def.get('formatting', {}).get('citations_required', False)}")
        lines.append("")

    return "\n".join(lines)


@mcp.tool(
    name="add_mode",
    annotations={
        "title": "Add or Update a Mode",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def add_mode(params: AddModeInput) -> str:
    """Add a new mode or overwrite an existing one.

    The mode definition is written to modes.json on disk so it persists
    across server restarts. Use this to create custom modes for specific
    workflows (e.g. 'research', 'code-review', 'writing').

    Args:
        params (AddModeInput): Full mode definition including key, label,
                                description, guardrails, and formatting.

    Returns:
        str: Confirmation that the mode was added/updated with a summary.
    """
    config = _load_modes_config()
    is_update = params.mode in config.get("modes", {})

    mode_def = {
        "label": params.label,
        "description": params.description,
        "formatting": {
            "structure": params.formatting_structure,
            "citations_required": params.citations_required,
            "use_headers": params.formatting_structure != "natural",
            "max_response_scope": "Follow mode-specific constraints.",
        },
        "guardrails": params.guardrails,
        "response_prefix": params.response_prefix,
    }

    config.setdefault("modes", {})[params.mode] = mode_def

    with open(MODES_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    action = "Updated" if is_update else "Added"
    return (
        f"{action} mode `{params.mode}` ({params.label}).\n"
        f"Guardrails: {len(params.guardrails)}\n"
        f"Citations required: {params.citations_required}\n\n"
        f"Use `set_mode` to activate it."
    )


@mcp.tool(
    name="remove_mode",
    annotations={
        "title": "Remove a Mode",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def remove_mode(params: RemoveModeInput) -> str:
    """Remove a mode definition from the config.

    Cannot remove the currently active mode — switch away first.

    Args:
        params (RemoveModeInput): Contains the mode key to remove.

    Returns:
        str: Confirmation that the mode was removed or an error message.
    """
    config = _load_modes_config()
    state = _load_state()
    active = _get_active_mode(state, config)

    if params.mode not in config.get("modes", {}):
        return f"Error: Mode '{params.mode}' does not exist."

    if params.mode == active:
        return (
            f"Error: Cannot remove the active mode '{params.mode}'. "
            f"Switch to a different mode first using set_mode."
        )

    del config["modes"][params.mode]

    with open(MODES_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    return f"Removed mode `{params.mode}`. Remaining modes: {', '.join(config['modes'].keys())}."


@mcp.tool(
    name="reset_session",
    annotations={
        "title": "Reset Session to Default Mode",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def reset_session() -> str:
    """Reset the session state back to the default mode.

    Clears the persisted state file and returns the default mode's rules.

    Returns:
        str: Confirmation of reset and the default mode's full ruleset.
    """
    config = _load_modes_config()
    default = config.get("default_mode", "conversation")
    modes = config.get("modes", {})

    # Clear state
    _save_state({"active_mode": default})

    if default in modes:
        rules = _format_mode_rules(default, modes[default])
        return f"Session reset. Default mode `{default}` is now active.\n\n{rules}"
    else:
        return f"Session reset. Default mode `{default}` is set but not found in config."


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
