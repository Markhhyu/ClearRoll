"""Accept the deliberate #12 failure only, never the other errors in its stream."""

import re

BAD = re.compile(
    r"\b(errors?|fail(ed|ures?)?|warn(ings?)?|exceptions?|lost|fatal|abort(ed)?)\b", re.IGNORECASE
)


def inspect(arm, rpc, err, inputs):
    """Requires ALL requests already matched to the plan and health already checked on original stream."""
    allowed = None
    if arm == "R":
        path = str(inputs / "missing.dcp")
        row = rpc[11]
        request = row["request"]
        reply = row["reply"]
        msg = "camera profile not found: " + path
        if (
            request["method"] != "redecode"
            or type(request["id"]) is not int
            or request["id"] != 12
            or request["params"]["decode"]["camera_profile"]["path"] != path
            or type(reply["id"]) is not int
            or reply["ok"] is not False
            or reply != {"ok": False, "id": 12, "error": {"code": "not_found", "message": msg}}
        ):
            raise ValueError("unregistered error")
        allowed = "clearroll-host error: request #12 failed: not_found: " + msg
    # The frozen Windows host writes CRLF on stderr. Never normalize a raw CR.
    if not err.endswith("\r\n"):
        raise ValueError("unterminated diagnostic")
    lines = err[:-2].split("\r\n")
    if any("\r" in line or "\n" in line for line in lines):
        raise ValueError("mixed diagnostic EOL")
    if allowed and lines.count(allowed) != 1:
        raise ValueError("missing or repeated sentinel")
    if any(not line or BAD.search(line) for line in lines if line != allowed):
        raise ValueError("diagnostic error")
