"""Tool-use registry (Master Plan 1, Phase 3, plan §8).

Tools are registered with a name, a description, typed argument schemas,
and a callable. Calls validate argument presence and types before the
function runs, so a bad call fails loudly with :class:`ToolError` instead
of crashing inside a tool. The brain (and later, the agents) share this
one registry — there is no second, hidden tool list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from core_brain.code_exec import run_python_code
from core_brain.documents import read_document

# JSON-ish type names accepted in a tool's argument schema.
_ARG_TYPES: dict[str, type | tuple[type, ...]] = {
    "str": str,
    "int": int,
    "float": (int, float),
    "bool": bool,
    "list": list,
    "dict": dict,
}


class ToolError(Exception):
    """A tool call failed (unknown tool, bad arguments, or tool error)."""


@dataclass
class Tool:
    name: str
    description: str
    # argument name -> type name ("str", "int", "float", "bool", "list", "dict")
    parameters: dict[str, str] = field(default_factory=dict)
    # argument names the caller must supply (default: all of them)
    required: list[str] = field(default_factory=list)
    func: Callable[..., Any] | None = None

    def call(self, args: dict[str, Any]) -> Any:
        if self.func is None:
            raise ToolError(f"Tool {self.name!r} has no implementation.")
        for arg_name in self.required or list(self.parameters):
            if arg_name not in args:
                raise ToolError(f"Tool {self.name!r} is missing required argument {arg_name!r}.")
        for arg_name, value in args.items():
            if arg_name not in self.parameters:
                raise ToolError(f"Tool {self.name!r} has no argument {arg_name!r}.")
            expected = _ARG_TYPES[self.parameters[arg_name]]
            if not isinstance(value, expected) or (
                expected is bool and not isinstance(value, bool)
            ):
                raise ToolError(
                    f"Tool {self.name!r} argument {arg_name!r} must be "
                    f"{self.parameters[arg_name]}, got {type(value).__name__}."
                )
        try:
            return self.func(**args)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Tool {self.name!r} failed: {exc}") from exc


class ToolRegistry:
    """Register + call tools with typed arguments."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ToolError(f"Tool {tool.name!r} is already registered.")
        self._tools[tool.name] = tool

    def register_function(
        self,
        name: str,
        description: str,
        parameters: dict[str, str],
        func: Callable[..., Any],
        required: list[str] | None = None,
    ) -> None:
        self.register(
            Tool(
                name=name,
                description=description,
                parameters=parameters,
                required=required if required is not None else list(parameters),
                func=func,
            )
        )

    def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError(f"Unknown tool {name!r}. Available: {', '.join(self.list_tools())}.")
        return tool.call(args or {})

    def list_tools(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "required": tool.required or list(tool.parameters),
            }
            for tool in (self._tools[name] for name in self.list_tools())
        ]


def default_tools(documents_base_dir: str | None = None) -> ToolRegistry:
    """The shared tool registry the Core Brain uses (Master Plan 1,
    Phase 3) — the SAME implementations, built by one factory so the
    brain and the permission-checked registry (``agents.tool_registry``)
    can never drift apart. There is exactly one tool list.

    - ``read_document`` — read a plain-text / Markdown document.
    - ``run_code`` — run owner-authorized Python code.
    """
    registry = ToolRegistry()
    base_dir = documents_base_dir or "."
    registry.register_function(
        "read_document",
        "Read a plain-text (.txt) or Markdown (.md) document under the allowed directory.",
        {"path": "str"},
        lambda path: read_document(path, base_dir),
    )
    registry.register_function(
        "run_code",
        "Run owner-authorized Python code (python3 -c only, timeout, no shell). Owner only.",
        {"code": "str"},
        lambda code: run_python_code(code).stdout,
    )
    return registry
