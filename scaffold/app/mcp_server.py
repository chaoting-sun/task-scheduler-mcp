"""MCP server for the task scheduler.

Run as a stdio MCP server:
    python -m app.mcp_server

Or test with the inspector:
    npx @modelcontextprotocol/inspector python -m app.mcp_server
"""

import asyncio
import json
import logging
import os
import sys
import threading
from datetime import datetime

# Log to STDERR (never stdout — stdout carries the JSON-RPC protocol).
# Set MCP_LOG_LEVEL=DEBUG for verbose output. The inspector surfaces stderr.
# Set MCP_LOG_FILE=/path/to/log to ALSO capture to a file — useful when a host
# (inspector, Claude, ChatGPT) swallows the child process's stderr.
_handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
_log_file = os.environ.get("MCP_LOG_FILE")
if _log_file:
    _handlers.append(logging.FileHandler(_log_file))
logging.basicConfig(
    level=getattr(logging, os.environ.get("MCP_LOG_LEVEL", "INFO").upper(), logging.INFO),
    handlers=_handlers,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("mcp.task-scheduler")


# Capture *any* uncaught exception (incl. import-time crashes below) so it lands
# in the log file, not just on a stderr stream the host may discard.
def _log_uncaught(exc_type, exc_value, exc_tb):
    log.critical("UNCAUGHT EXCEPTION", exc_info=(exc_type, exc_value, exc_tb))


sys.excepthook = _log_uncaught
threading.excepthook = lambda a: log.critical(
    "UNCAUGHT THREAD EXCEPTION", exc_info=(a.exc_type, a.exc_value, a.exc_traceback)
)

from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from mcp.types import Resource, ResourceTemplate, TextContent, Tool
from sqlalchemy.orm import Session

from .database import Base, SessionLocal, engine
from .models import Job
from .scheduler import get_time_bucket, start_scheduler


# ===================================================================
# Tool handlers — pure business logic, sync, take a DB Session
# ===================================================================


def handle_create_task(db: Session, *, description: str, scheduled_at: str) -> dict:
    """Create a new scheduled job."""
    dt = datetime.fromisoformat(scheduled_at)
    job = Job(
        description=description,
        scheduled_at=dt,
        time_bucket=get_time_bucket(dt),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return {"job_id": job.id, "status": job.status, "scheduled_at": str(job.scheduled_at)}


def handle_get_status(db: Session, *, job_id: int) -> dict:
    """Get the status of a scheduled job."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if job is None:
        return {"error": f"Job {job_id} not found"}
    return {
        "job_id": job.id,
        "description": job.description,
        "status": job.status,
        "scheduled_at": str(job.scheduled_at),
        "result": job.result,
    }


def handle_list_tasks(db: Session) -> dict:
    """List all scheduled jobs."""
    jobs = db.query(Job).order_by(Job.scheduled_at.desc()).all()
    return {
        "jobs": [
            {
                "job_id": j.id,
                "description": j.description,
                "status": j.status,
                "scheduled_at": str(j.scheduled_at),
            }
            for j in jobs
        ]
    }


def handle_cancel_task(db: Session, *, job_id: int) -> dict:
    """Cancel a scheduled job."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if job is None:
        return {"error": f"Job {job_id} not found"}
    if job.status in ("completed", "failed"):
        return {"error": f"Cannot cancel job in '{job.status}' state"}
    job.status = "cancelled"
    db.commit()
    return {"job_id": job.id, "status": "cancelled"}


# ===================================================================
# Resource handlers — read-only views over jobs (GET-like, no side effects)
#
# Two shapes:
#   task://jobs        -> the whole job board (a collection)
#   task://jobs/{id}   -> one job's full detail (a single item)
# Unlike tools, these are application/user-controlled: the host reads them
# and injects the content into context — the LLM doesn't "call" them.
# ===================================================================

JOBS_URI = "task://jobs"

# Valid job statuses (mirrors the comment on Job.status). A URI segment that
# matches one of these is a *filter view*; a segment that's an int is a job id.
JOB_STATUSES = ("pending", "queued", "running", "completed", "failed", "cancelled")


def _job_summary(job: Job) -> dict:
    """Compact view used in the collection listing."""
    return {
        "job_id": job.id,
        "description": job.description,
        "status": job.status,
        "scheduled_at": str(job.scheduled_at),
    }


def _job_detail(job: Job) -> dict:
    """Full view used when reading a single job."""
    return {
        **_job_summary(job),
        "result": job.result,
        "created_at": str(job.created_at),
        "updated_at": str(job.updated_at),
    }


def list_job_resources() -> list[Resource]:
    """Advertise the *fixed, small* set of concrete resources.

    Only collections/filters live here — things there's a known, bounded
    number of. Per-job detail is NOT enumerated (could be millions); it's
    advertised as a template instead (see list_job_resource_templates).
    """
    return [
        Resource(
            uri=JOBS_URI,
            name="All jobs",
            description="The full job board — every scheduled task",
            mimeType="application/json",
        ),
        Resource(
            uri=f"{JOBS_URI}/pending",
            name="Pending jobs",
            description="Jobs not yet executed (status=pending)",
            mimeType="application/json",
        ),
    ]


def list_job_resource_templates() -> list[ResourceTemplate]:
    """Advertise *parameterized* resources as URI patterns (RFC 6570).

    The host shows this as "task://jobs/{job_id}" and lets the user fill in
    job_id, then calls read_resource with the concrete URI. No enumeration —
    one template stands in for every possible job id.
    """
    return [
        ResourceTemplate(
            uriTemplate=f"{JOBS_URI}/{{job_id}}",
            name="Job detail",
            description="Full detail for a single job by id, e.g. task://jobs/1",
            mimeType="application/json",
        )
    ]


def read_job_resource(uri: str, db: Session) -> str:
    """Return the JSON content for a given resource URI.

    Routes on the URI shape:
      task://jobs       -> board
      task://jobs/<id>  -> single job detail
    """
    path = uri.rstrip("/")

    if path == JOBS_URI:
        jobs = db.query(Job).order_by(Job.scheduled_at.desc()).all()
        payload = {"jobs": [_job_summary(j) for j in jobs]}
        return json.dumps(payload, default=str, ensure_ascii=False)

    if path.startswith(JOBS_URI + "/"):
        segment = path[len(JOBS_URI) + 1 :]

        # Filter view: task://jobs/<status>
        if segment in JOB_STATUSES:
            jobs = (
                db.query(Job)
                .filter(Job.status == segment)
                .order_by(Job.scheduled_at.desc())
                .all()
            )
            payload = {"status": segment, "jobs": [_job_summary(j) for j in jobs]}
            return json.dumps(payload, default=str, ensure_ascii=False)

        # Otherwise treat the segment as a job id: task://jobs/<id>
        try:
            job_id = int(segment)
        except ValueError:
            return json.dumps({"error": f"Invalid job id: {segment!r}"})
        job = db.query(Job).filter(Job.id == job_id).first()
        if job is None:
            return json.dumps({"error": f"Job {job_id} not found"})
        return json.dumps(_job_detail(job), default=str, ensure_ascii=False)

    return json.dumps({"error": f"Unknown resource: {uri}"})


# ===================================================================
# Tool definitions — what Claude / MCP client sees
# (pre-filled — boilerplate for MCP discovery, not the focus)
# ===================================================================

TOOL_DEFINITIONS: list[Tool] = [
    Tool(
        name="task.create",
        description="Schedule a new task for future execution",
        inputSchema={
            "type": "object",
            "properties": {
                "description": {
                    "type": "string",
                    "description": "What the task should do",
                },
                "scheduled_at": {
                    "type": "string",
                    "format": "date-time",
                    "description": "When to run, ISO 8601 format (e.g. 2026-05-03T10:00:00)",
                },
            },
            "required": ["description", "scheduled_at"],
        },
    ),
    Tool(
        name="task.list",
        description="List all scheduled tasks",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="task.status",
        description="Get the status of a scheduled task by job_id",
        inputSchema={
            "type": "object",
            "properties": {
                "job_id": {"type": "integer", "description": "The job ID returned by task.create"},
            },
            "required": ["job_id"],
        },
    ),
    Tool(
        name="task.cancel",
        description="Cancel a scheduled task that hasn't completed yet",
        inputSchema={
            "type": "object",
            "properties": {
                "job_id": {"type": "integer", "description": "The job ID to cancel"},
            },
            "required": ["job_id"],
        },
    ),
]


# ===================================================================
# Registry pattern — name to handler dispatch
# ===================================================================

# TODO: Implement the TOOL_REGISTRY dictionary
#
# Design decision: Registry pattern — decouple routing from handlers
#   so adding a new tool is a one-line change (Open/Closed Principle).
#   Beats long if-elif chains: easier to test, extend, and reason about.
#
# Hints:
# 1. Map tool name strings to their handler functions
# 2. Keys should match the tool names from TOOL_DEFINITIONS above
#    (e.g., "task.create")
# 3. Values are the handler functions defined earlier in this file
#    (e.g., handle_create_task)
# 4. There are 4 tools: task.create, task.list, task.status, task.cancel
TOOL_REGISTRY: dict = {
    "task.create": handle_create_task,
    "task.list": handle_list_tasks,
    "task.status": handle_get_status,
    "task.cancel": handle_cancel_task,
}


def route_tool_call(tool_name: str, arguments: dict, db: Session) -> dict:
    """Single dispatch point — look up handler in TOOL_REGISTRY and call it.

    Called by the async @server.call_tool() wrapper below. Kept sync so
    handlers can use plain SQLAlchemy without async ceremony.
    """
    # TODO: Implement this function
    #
    # Design decision: Single dispatch point for all MCP tool calls —
    #   the LLM sends a tool_name + arguments, and this function routes
    #   to the correct handler via the registry.
    #
    # Hints:
    # 1. Look up tool_name in TOOL_REGISTRY using dict.get()
    # 2. If not found, return {"error": f"Unknown tool: {tool_name}"}
    # 3. If found, call the handler with db and **arguments
    # 4. Return the handler's result
    handler = TOOL_REGISTRY.get(tool_name)
    if handler is None:
        return {"error": f"Unknown tool: {tool_name}"}
    return handler(db, **arguments)


# ===================================================================
# MCP server wiring — boilerplate, do not modify
# ===================================================================

server: Server = Server("task-scheduler")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return TOOL_DEFINITIONS


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    """Async wrapper — runs the sync handler in a thread to avoid blocking the event loop."""
    log.info("call_tool name=%s args=%s", name, arguments)
    db = SessionLocal()
    try:
        result = await asyncio.to_thread(route_tool_call, name, arguments or {}, db)
    except Exception:
        # Without this, a handler exception is swallowed by the framework and
        # the client just sees a generic failure. Log the full traceback to stderr.
        log.exception("call_tool failed name=%s args=%s", name, arguments)
        raise
    finally:
        db.close()
    return [TextContent(type="text", text=json.dumps(result, default=str, ensure_ascii=False))]


@server.list_resources()
async def list_resources() -> list[Resource]:
    """Host calls this to discover concrete resources (the picker menu)."""
    return list_job_resources()


@server.list_resource_templates()
async def list_resource_templates() -> list[ResourceTemplate]:
    """Host calls this to discover parameterized resources (URI patterns)."""
    return list_job_resource_templates()


@server.read_resource()
async def read_resource(uri) -> list[ReadResourceContents]:
    """Host calls this when a resource is actually opened/attached."""
    db = SessionLocal()
    try:
        text = await asyncio.to_thread(read_job_resource, str(uri), db)
    finally:
        db.close()
    return [ReadResourceContents(content=text, mime_type="application/json")]


# ===================================================================
# Entry point — `python -m app.mcp_server`
# ===================================================================


async def main() -> None:
    log.info("starting task-scheduler MCP server (pid=%s)", os.getpid())
    try:
        Base.metadata.create_all(bind=engine)
        start_scheduler()
        log.info("startup complete — serving over stdio")
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )
    except Exception:
        log.exception("server crashed during startup/run")
        raise


if __name__ == "__main__":
    asyncio.run(main())
