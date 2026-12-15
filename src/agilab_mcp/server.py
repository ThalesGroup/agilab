"""Read-only MCP evidence by default, with opt-in approved experiment tasks."""

from __future__ import annotations

import argparse
import base64
import inspect
import json
from pathlib import Path
import sys
from typing import Any, Callable, Mapping

from agilab_mcp import manifest_tools
from agilab_mcp.artifact_preview import ArtifactPreview
from agilab_mcp.tool_contract import complete_descriptors, validate_schema
from agilab.security.secret_uri import redact_text


ToolFn = Callable[..., dict[str, Any] | ArtifactPreview]

# Standard JSON-RPC 2.0 error codes. Every failure previously reported -32000,
# so clients could not tell a malformed request from a server fault.
JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603
JSONRPC_SERVER_ERROR = -32000


def _agent_quickstart(**kwargs: Any) -> dict[str, Any]:
    """Curated 'start here' front door for agents.

    Combines the manifest-sourced overview with the live MCP tool list so a
    fresh agent gets everything it needs to orient from a single call.
    """
    overview = manifest_tools.agent_quickstart(**kwargs)
    overview["mcp_tools"] = [
        {"name": descriptor["name"], "description": descriptor["description"]}
        for descriptor in tool_descriptors()
    ]
    return overview


TOOLS: dict[str, ToolFn] = {
    "agent_quickstart": _agent_quickstart,
    "list_projects": manifest_tools.list_projects,
    "list_runs": manifest_tools.list_runs,
    "list_agent_runs": manifest_tools.list_agent_runs,
    "read_agent_run": manifest_tools.read_agent_run,
    "read_agent_trace": manifest_tools.read_agent_trace,
    "summarize_agent_run": manifest_tools.summarize_agent_run,
    "agent_handoff": manifest_tools.agent_handoff,
    "agent_next_actions": manifest_tools.agent_next_actions,
    "agent_context": manifest_tools.agent_context,
    "agent_lineage": manifest_tools.agent_lineage,
    "compare_agent_runs": manifest_tools.compare_agent_runs,
    "validate_agent_run": manifest_tools.validate_agent_run,
    "read_manifest": manifest_tools.read_manifest,
    "summarize_run": manifest_tools.summarize_run,
    "list_artifacts": manifest_tools.list_artifacts,
    "preview_artifact": manifest_tools.preview_artifact,
    "compare_runs": manifest_tools.compare_runs,
}


def _evidence_descriptors() -> list[dict[str, Any]]:
    return complete_descriptors([
        {
            "name": "agent_quickstart",
            "description": (
                "Curated 'start here' for agents: read-only boundary, recommended "
                "workflow, the live MCP tool list, and a condensed CLI/apps/skills "
                "overview with counts — without reading the full capabilities manifest."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "capabilities_path": {"type": "string"},
                    "max_items": {"type": "integer"},
                },
                "required": [],
            },
        },
        {"name": "read_agent_trace",
         "description": "Read a bounded page of a registered agent trace; follow next_cursor for more.",
         "inputSchema": {"type": "object", "required": ["manifest_path"],
             "properties": {"manifest_path": {"type": "string"},
                 "cursor": {"type": "string", "maxLength": 512},
                 "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                 "max_bytes": {"type": "integer", "minimum": 2048, "maximum": 65536}}}},
        {
            "name": "list_projects",
            "description": "List AGILAB project directories under an apps root.",
            "inputSchema": {
                "type": "object",
                "properties": {"apps_root": {"type": "string"}},
                "required": ["apps_root"],
            },
        },
        {
            "name": "list_runs",
            "description": "List AGILAB run_manifest.json files under a log root.",
            "inputSchema": {
                "type": "object",
                "properties": {"log_root": {"type": "string"}},
                "required": ["log_root"],
            },
        },
        {
            "name": "list_agent_runs",
            "description": "List redacted AGILAB agent-run evidence manifests.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "log_root": {"type": "string"},
                    "agent": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["", "planned", "pass", "fail", "timeout", "denied"],
                    },
                    "tag": {"type": "string"},
                    "metadata": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                    },
                    "protocol_adapter": {"type": "string"},
                    "capability": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 0},
                    "offset": {"type": "integer", "minimum": 0, "maximum": 100000},
                },
            },
        },
        {
            "name": "read_agent_run",
            "description": "Read and redact one AGILAB agent-run manifest.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "summarize_agent_run",
            "description": "Summarize one AGILAB agent-run manifest.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "agent_handoff",
            "description": "Render a compact AGILAB agent-run continuation card.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "agent_next_actions",
            "description": "Render deterministic next-action guidance from AGILAB agent-run evidence.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "agent_context",
            "description": "Build a safe AGILAB agent context pack from matching agent-run evidence.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "log_root": {"type": "string"},
                    "agent": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["", "planned", "pass", "fail", "timeout", "denied"],
                    },
                    "tag": {"type": "string"},
                    "metadata": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                    },
                    "protocol_adapter": {"type": "string"},
                    "capability": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 0},
                },
            },
        },
        {
            "name": "agent_lineage",
            "description": "Build a follow-up lineage graph from AGILAB agent-run evidence.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "log_root": {"type": "string"},
                    "run_id": {"type": "string"},
                },
                "required": ["run_id"],
            },
        },
        {
            "name": "compare_agent_runs",
            "description": "Compare two AGILAB agent-run manifests without reading output contents.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "left_manifest": {"type": "string"},
                    "right_manifest": {"type": "string"},
                },
                "required": ["left_manifest", "right_manifest"],
            },
        },
        {
            "name": "validate_agent_run",
            "description": "Validate an AGILAB agent-run manifest for safe read-side reuse.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "read_manifest",
            "description": "Read and redact one AGILAB run manifest.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "summarize_run",
            "description": "Summarize one AGILAB run manifest.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "list_artifacts",
            "description": "List artifacts recorded by one AGILAB run manifest.",
            "inputSchema": {
                "type": "object",
                "properties": {"manifest_path": {"type": "string"}},
                "required": ["manifest_path"],
            },
        },
        {
            "name": "preview_artifact",
            "description": (
                "Preview one manifest-registered PNG as an inline image with verified source "
                "SHA-256 and recorded validation status. Requires agilab[preview]. "
                "Local read-only tool: 5 MiB input, 4 million pixels, 1280-side thumbnail. "
                "Image pixels are shared with the calling client and are not redacted."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "manifest_path": {"type": "string"},
                    "artifact_name": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "required": ["manifest_path", "artifact_name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "compare_runs",
            "description": "Compare two AGILAB run manifests.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "left_manifest": {"type": "string"},
                    "right_manifest": {"type": "string"},
                },
                "required": ["left_manifest", "right_manifest"],
            },
        },
    ])


def tool_descriptors(task_store=None) -> list[dict[str, Any]]:
    descriptors = _evidence_descriptors()
    if task_store is not None:
        from agilab_mcp.task_tools import descriptors as task_descriptors
        descriptors.extend(task_descriptors())
    return descriptors


def server_manifest(task_store=None) -> dict[str, Any]:
    payload = {
        "schema": "agilab.mcp.server.v1",
        "name": "agilab-mcp",
        "mode": "read-only" if task_store is None else "registered-experiments",
        "tools": tool_descriptors(task_store),
        "dangerous_tools": []
        if task_store is None
        else [
            "submit_agent_task",
            "submit_agent_campaign",
            "start_agent_task",
            "cancel_agent_task",
        ],
        "policy": {
            "read_only": task_store is None,
            "local_files_only": task_store is None,
            "execution_tools_enabled": task_store is not None,
            "shell_enabled": False,
            "read_boundary": manifest_tools.read_boundary(),
        },
    }
    if task_store is not None:
        from agilab_mcp.task_tools import BOUNDARY
        payload["task_boundary"] = dict(BOUNDARY)
    return payload


def read_boundary_warning() -> str | None:
    """Return an operator warning when the read boundary is the wide default."""

    boundary = manifest_tools.read_boundary()
    if boundary["source"] != manifest_tools.READ_BOUNDARY_SOURCE_DEFAULT:
        return None
    if not boundary["includes_repository_root"]:
        return None
    return (
        f"agilab-mcp: {boundary['env_var']} is not set, so the read boundary "
        f"defaults to the repository checkout and every file under it "
        f"(including .git). Set {boundary['env_var']} to the directories this "
        f"server should expose. Effective roots: "
        f"{', '.join(boundary['roots'])}"
    )


def call_tool(
    name: str, arguments: Mapping[str, Any], *, task_store=None
) -> dict[str, Any] | ArtifactPreview:
    session = ProtocolSession(task_store=task_store)
    if name not in session.tools:
        raise ValueError(f"Unknown AGILAB MCP tool: {name}")
    descriptor = next(item for item in session.descriptors() if item["name"] == name)
    validate_schema(dict(arguments), descriptor["inputSchema"])
    return session.tools[name](**dict(arguments))


def _jsonrpc_response(
    request_id: Any,
    result: Any = None,
    error: Any = None,
    error_code: int = JSONRPC_SERVER_ERROR,
) -> dict[str, Any]:
    response = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        response["error"] = {"code": error_code, "message": _error_text(error)}
    else:
        response["result"] = result
    return response


def _error_text(error: Any) -> str:
    message = redact_text(str(error))
    if len(message) > 1000:
        return message[:1000] + " [truncated]"
    return message


def _tool_content(payload: Any, *, is_error: bool = False, structured: bool = False) -> dict[str, Any]:
    """Wrap a tool outcome in an MCP ``tools/call`` result.

    Tool *execution* failures are reported here with ``isError`` rather than as
    a JSON-RPC error, so the calling model sees the message and can correct
    itself. A JSON-RPC error means the request never ran, which a client is
    entitled to treat as a transport fault.
    """

    if isinstance(payload, ArtifactPreview) and not is_error:
        result = {
            "content": [
                {"type": "text", "text": json.dumps(payload.evidence, sort_keys=True)},
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(payload.png).decode("ascii"),
                },
            ]
        }
        if structured:
            result["structuredContent"] = payload.evidence
        return result
    text = payload if isinstance(payload, str) else json.dumps(payload, sort_keys=True)
    if is_error:
        text = _error_text(text)
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if structured and isinstance(payload, dict) and not is_error:
        result["structuredContent"] = payload
    if is_error:
        result["isError"] = True
    return result


def _handle_tools_call(request_id: Any, params: Any, *, structured: bool = False, session=None) -> dict[str, Any]:
    session = session if session is not None else ProtocolSession()
    if not isinstance(params, Mapping):
        return _jsonrpc_response(
            request_id,
            error="tools/call params must be an object",
            error_code=JSONRPC_INVALID_PARAMS,
        )

    name = str(params.get("name", ""))
    tool = session.tools.get(name)
    if tool is None:
        return _jsonrpc_response(
            request_id,
            error=f"Unknown AGILAB MCP tool: {name}",
            error_code=JSONRPC_INVALID_PARAMS,
        )

    arguments = params.get("arguments", {})
    if not isinstance(arguments, Mapping):
        return _jsonrpc_response(
            request_id,
            error="tools/call arguments must be an object",
            error_code=JSONRPC_INVALID_PARAMS,
        )

    # Bind before calling so an argument-shape mistake is reported as invalid
    # params, and is not confused with a TypeError raised inside the tool.
    try:
        inspect.signature(tool).bind(**dict(arguments))
        descriptor = next(item for item in session.descriptors() if item["name"] == name)
        validate_schema(dict(arguments), descriptor["inputSchema"])
    except (TypeError, ValueError) as exc:
        return _jsonrpc_response(
            request_id, error=exc, error_code=JSONRPC_INVALID_PARAMS
        )

    try:
        result = tool(**dict(arguments))
        validate_schema(result.evidence if isinstance(result, ArtifactPreview) else result,
                        descriptor["outputSchema"], "result")
    except Exception as exc:  # noqa: BLE001 - surfaced to the model as a tool error
        return _jsonrpc_response(
            request_id, _tool_content(f"{type(exc).__name__}: {exc}", is_error=True)
        )
    return _jsonrpc_response(request_id, _tool_content(result, structured=structured))


SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")


class ProtocolSession:
    """Negotiation belongs to one connection, never a module-global client."""
    def __init__(self, *, task_store=None) -> None:
        self.version = SUPPORTED_PROTOCOLS[0]
        self.task_store = task_store
        self.tools = dict(TOOLS)
        if task_store is not None:
            from agilab_mcp.task_tools import TaskTools
            self.tools.update(TaskTools(task_store).tools)
            self.tools["agent_quickstart"] = self.quickstart

    def descriptors(self):
        return tool_descriptors(self.task_store)

    def quickstart(self, **kwargs):
        from agilab_mcp.task_tools import BOUNDARY
        result = manifest_tools.agent_quickstart(**kwargs)
        result["read_only_boundary"]["scope"] = "Evidence tools only; selected task tools have the separate boundary below"
        result["task_boundary"] = dict(BOUNDARY)
        result["mcp_tools"] = [{"name": d["name"], "description": d["description"]} for d in self.descriptors()]
        result["recommended_workflow"].extend(
            [
                "Use list_task_actions and describe_task_action to inspect the registered plan and checks before submit_agent_task.",
                "Wait for local operator approval, then start_agent_task with the observed attempt. Poll read_agent_task. Cancellation is persistent.",
                "After reconnecting, use list_agent_tasks to recover task ids and current attempts. Recheck status before acting.",
                "Use read_agent_task_result for verified outcomes and compare_agent_tasks for two distinct observations on the same cohort and interpreter.",
                "For a scored series, preview plan_agent_campaign. Pass its sha256 as plan_sha256 to submit_agent_campaign with the same arguments. Approve locally and start each task separately.",
                "Recover with list_agent_campaigns and read_agent_campaign. Follow each next_action, then export_agent_campaign_notebook for a complete campaign.",
            ]
        )
        return result


def handle_jsonrpc(payload: Mapping[str, Any], *, session: ProtocolSession | None = None) -> dict[str, Any] | None:
    session = session if session is not None else ProtocolSession()
    method = payload.get("method")
    if "id" not in payload:
        # JSON-RPC notifications never receive responses. The server currently
        # has no notification side effects to perform.
        return None
    request_id = payload.get("id")
    try:
        if method == "initialize":
            params = payload.get("params", {})
            if not isinstance(params, Mapping):
                return _jsonrpc_response(request_id, error="initialize params must be an object",
                                         error_code=JSONRPC_INVALID_PARAMS)
            requested = params.get("protocolVersion", SUPPORTED_PROTOCOLS[0])
            if not isinstance(requested, str):
                return _jsonrpc_response(request_id, error="protocolVersion must be a string",
                                         error_code=JSONRPC_INVALID_PARAMS)
            session.version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1]
            return _jsonrpc_response(
                request_id,
                {
                    "protocolVersion": session.version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agilab-mcp", "version": "0.1.0"},
                    "instructions": (
                        "Call agent_quickstart first. It is read-only and returns "
                        "the safety boundary, recommended workflow, live tool list, "
                        "and compact capability overview."
                    ),
                },
            )
        if method == "tools/list":
            descriptors = session.descriptors()
            for descriptor in descriptors:
                if session.version < "2025-06-18":
                    descriptor.pop("outputSchema", None)
                if session.version < "2025-03-26":
                    descriptor.pop("annotations", None)
            return _jsonrpc_response(request_id, {"tools": descriptors})
        if method == "tools/call":
            return _handle_tools_call(request_id, payload.get("params", {}),
                                      structured=session.version >= "2025-06-18", session=session)
        if method == "notifications/initialized":
            return None
        return _jsonrpc_response(
            request_id,
            error=f"Unsupported method: {method}",
            error_code=JSONRPC_METHOD_NOT_FOUND,
        )
    except Exception as exc:  # noqa: BLE001 - last-resort server fault
        return _jsonrpc_response(
            request_id, error=exc, error_code=JSONRPC_INTERNAL_ERROR
        )


def serve_stdio(
    stdin: Any = sys.stdin, stdout: Any = sys.stdout, stderr: Any = None, *, task_store=None
) -> int:
    # Diagnostics must never touch stdout: it carries the JSON-RPC stream, and
    # a stray line would desynchronise the client.
    warning = read_boundary_warning()
    if warning:
        stream = sys.stderr if stderr is None else stderr
        print(warning, file=stream)
        stream.flush()
    session = ProtocolSession(task_store=task_store)
    for line in stdin:
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            response = _jsonrpc_response(
                None,
                error=f"Parse error: {exc.msg}",
                error_code=JSONRPC_PARSE_ERROR,
            )
        else:
            if not isinstance(payload, Mapping):
                response = _jsonrpc_response(
                    None,
                    error="Invalid request",
                    error_code=JSONRPC_INVALID_REQUEST,
                )
            else:
                response = handle_jsonrpc(payload, session=session)
        if response is not None:
            stdout.write(json.dumps(response, sort_keys=True) + "\n")
            stdout.flush()
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Serve AGILAB evidence; explicitly opt in to locally approved experiment tasks."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve = subparsers.add_parser("serve")
    serve.add_argument("--read-only", action="store_true", default=False)
    serve.add_argument("--task-root", type=Path, help="Opt in to registered experiments with local approval in this operator-owned store")
    serve.add_argument(
        "--json",
        action="store_true",
        help="Print server metadata instead of serving stdio.",
    )
    serve.add_argument(
        "--once", action="store_true", help="Alias for --json for smoke tests."
    )
    tools = subparsers.add_parser("list-tools")
    tools.add_argument("--task-root", type=Path)
    tools.add_argument("--json", action="store_true")
    call = subparsers.add_parser("call-tool")
    call.add_argument("--task-root", type=Path)
    call.add_argument("name")
    call.add_argument("--arguments", default="{}")
    call.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    task_store = None
    if getattr(args, "task_root", None) is not None:
        if getattr(args, "read_only", False):
            raise ValueError("--read-only cannot be combined with --task-root")
        from agilab.agent_runtime.tasks import TaskStore
        task_store = TaskStore(args.task_root)
    if args.command == "serve":
        if args.json or args.once:
            print(json.dumps(server_manifest(task_store), indent=2, sort_keys=True))
            return 0
        return serve_stdio() if task_store is None else serve_stdio(task_store=task_store)
    if args.command == "list-tools":
        payload = {"tools": tool_descriptors(task_store)}
        print(json.dumps(payload, indent=2 if args.json else None, sort_keys=True))
        return 0
    if args.command == "call-tool":
        payload = call_tool(args.name, json.loads(args.arguments), task_store=task_store)
        if isinstance(payload, ArtifactPreview):
            payload = _tool_content(payload)
        print(json.dumps(payload, indent=2 if args.json else None, sort_keys=True))
        return 0
    raise SystemExit(f"Unsupported command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
