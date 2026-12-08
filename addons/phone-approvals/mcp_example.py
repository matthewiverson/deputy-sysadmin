"""Example: exposing the relay as tools on an MCP server built with the Python
`mcp` SDK (2.x `MCPServer`; the 1.x equivalent is `FastMCP`). Drop these ~30
lines into your existing server. The server process needs: read access to
PROPOSALS_DIR and the ledger, and WRITE access to APPROVALS_DIR only (on a
hardened systemd unit: a ReadWritePaths= drop-in). It needs no other new
privilege.

`_caller()` must return an identity YOUR server has already verified — for an
OIDC-protected server, the username/subject claim from the validated token.
The relay then checks it against APPROVERS in /etc/deputy-sysadmin/deputy-sysadmin.conf.
"""
import sys

sys.path.insert(0, "/usr/local/lib/deputy-sysadmin")
import relay  # noqa: E402

# server = MCPServer(name=..., token_verifier=..., auth=...)   # your existing server


def _caller() -> str:
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return (tok.claims or {}).get("preferred_username", "") if tok else ""
    except Exception:
        return ""


@server.tool()  # noqa: F821
def pending() -> str:
    """What the box's agents want approval for (approve by token via approve()),
    suggestions they left for a session at the box (not approvable here), and
    recent agent activity. Show the user summary, why, risk and rollback BEFORE
    they approve."""
    return relay.pending()


@server.tool()  # noqa: F821
def approve(token: str) -> str:
    """Approve a pending agent proposal by its token. Confirm the user said the
    token explicitly; never approve on the user's behalf."""
    return relay.approve(token, _caller())


@server.tool()  # noqa: F821
def decline(token: str, reason: str = "") -> str:
    """Decline a pending proposal, or clear a suggestion."""
    return relay.decline(token, _caller(), reason)


@server.tool()  # noqa: F821
def run_agent(name: str = "maintainer") -> str:
    """Start one of the box's agents now instead of waiting for its schedule."""
    return relay.run_agent(name, _caller())
