"""Closed JSON contracts for the R3A offline benchmark."""

from dataclasses import dataclass
import json
import re

PROTOCOL = "matched-incident-v1"
EPISODES_VERSION = "r3a.episodes.v1"
ORACLE_VERSION = "r3a.oracle.v1"
CANDIDATES_VERSION = "r3a.candidates.v1"
OUTCOME_VERSION = "r3a.outcome.v1"
LEDGER_VERSION = "r3a.ledger.v1"
TELEMETRY_VERSION = "r3a.telemetry.v1"
WINDOW_START_US = -2_000_000
WINDOW_END_US = 6_000_000
ATTEMPTED = frozenset({"completed", "interrupted", "capture_failed"})
EXECUTION = ATTEMPTED | {"not_attempted", "preflight_failed"}
STATUSES = frozenset({"observed", "zero", "missing", "invalid", "masked"})
KINDS = frozenset({
    "request_status", "dependency_result", "backend_state", "backend_health",
    "backend_probe_status", "policy_drop_delta",
})


@dataclass(frozen=True)
class Candidate:
    id: str
    category: str
    target: str | None


CANDIDATES = (
    Candidate("backend_unavailable", "component_failure", "backend"),
    Candidate("upstream_unavailable", "component_failure", "upstream"),
    Candidate("network_policy_denial", "policy_denial", "upstream:backend:8080"),
    Candidate("non_policy_path_failure", "non_policy_path_failure", "upstream:backend:8080"),
    Candidate("no_fault", "healthy", None),
)
BY_ID = {item.id: item for item in CANDIDATES}


@dataclass(frozen=True)
class Telemetry:
    slot: str
    kind: str
    status: str
    value: int | bool | str | None
    scope: str
    port: int | None
    start_us: int | None
    end_us: int | None
    collected_us: int | None


@dataclass(frozen=True)
class Episode:
    episode_id: str
    block_id: str
    position: int
    execution: str
    telemetry: tuple[Telemetry, ...]


@dataclass(frozen=True)
class Oracle:
    episode_id: str
    condition: str
    validity: str
    impact: str
    cause: str | None
    policy_activity: str
    recovery: str
    cleanup: str


@dataclass(frozen=True)
class Outcome:
    status: str
    ranked: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(row, expected, name):
    require(isinstance(row, dict) and set(row) == set(expected.split()),
            f"{name} has missing or unexpected fields")


def token(value, prefix):
    require(isinstance(value, str) and re.fullmatch(prefix + r"[0-9]+", value),
            f"Expected opaque {prefix} identifier")


def choice(value, choices, name):
    require(isinstance(value, str) and value in choices, f"Invalid {name}")


def parse_telemetry(row):
    fields(row, "slot kind status value scope port start_us end_us collected_us", "telemetry")
    token(row["slot"], "t")
    kind, status, value = row["kind"], row["status"], row["value"]
    choice(kind, KINDS, "telemetry kind")
    choice(status, STATUSES, "telemetry status")
    scope, port = row["scope"], row["port"]
    if kind == "policy_drop_delta":
        choice(scope, ("target", "shared", "other"), "policy scope")
        require(type(port) is int and 1 <= port <= 65535, "Policy port required")
    elif kind in {"request_status", "dependency_result"}:
        choice(scope, ("target", "other"), "request scope")
        require(port is None, "Unexpected request port")
    else:
        require(scope == "service" and port is None, "Invalid component scope")
    start, end, collected = (row[key] for key in ("start_us", "end_us", "collected_us"))
    if status in {"missing", "invalid", "masked"}:
        require(all(item is None for item in (value, start, end, collected)),
                "Unavailable telemetry must have null measurement fields")
    else:
        require(all(type(item) is int for item in (start, end, collected)),
                "Observed telemetry requires integer time offsets")
        require(start <= end <= collected, "Invalid observation or collection order")
        if kind == "policy_drop_delta":
            require(type(value) is int and value >= 0 and start < end,
                    "Policy observations require a nonnegative count and bounded interval")
            require((status == "zero") == (value == 0), "Use zero for an observed zero counter")
        else:
            require(status == "observed", "Zero status is reserved for policy counters")
            if kind in {"request_status", "backend_probe_status"}:
                require(type(value) is int and (value == 0 or 100 <= value <= 599),
                        "Invalid HTTP status")
            elif kind == "backend_state":
                choice(value, ("running", "exited"), "container state")
            else:
                require(type(value) is bool, "Expected Boolean observation")
    return Telemetry(**row)


def records(document, version):
    fields(document, "schema_version protocol records", "document")
    require(document["schema_version"] == version, f"Expected {version}")
    require(document["protocol"] == PROTOCOL, "Unsupported benchmark protocol")
    require(isinstance(document["records"], list), "Expected records array")
    return document["records"]


def parse_episodes(document):
    episodes = []
    for row in records(document, EPISODES_VERSION):
        fields(row, "episode_id block_id position execution telemetry", "episode")
        token(row["episode_id"], "e")
        token(row["block_id"], "b")
        require(type(row["position"]) is int and 1 <= row["position"] <= 5,
                "Expected position from 1 through 5")
        choice(row["execution"], EXECUTION, "execution status")
        require(isinstance(row["telemetry"], list), "Expected telemetry array")
        telemetry = tuple(parse_telemetry(item) for item in row["telemetry"])
        require(len({item.slot for item in telemetry}) == len(telemetry), "Duplicate telemetry slot")
        require(row["execution"] in ATTEMPTED or not telemetry,
                "Unattempted episode cannot contain telemetry")
        episodes.append(Episode(row["episode_id"], row["block_id"], row["position"],
                                row["execution"], telemetry))
    require(len({item.episode_id for item in episodes}) == len(episodes), "Duplicate episode ID")
    require(len({(item.block_id, item.position) for item in episodes}) == len(episodes),
            "Duplicate scheduled position")
    return tuple(sorted(episodes, key=lambda item: (item.block_id, item.position)))


def parse_oracles(document):
    result = {}
    for row in records(document, ORACLE_VERSION):
        fields(row, "episode_id condition validity impact cause policy_activity recovery cleanup", "oracle")
        token(row["episode_id"], "e")
        choice(row["condition"], ("B", "P", "T", "H", "I"), "condition")
        choice(row["validity"], ("valid", "invalid", "unverified"), "validity")
        choice(row["impact"], ("http_502", "healthy", "off_signature", "unobserved"), "impact")
        choice(row["policy_activity"], ("none", "target", "unrelated", "mixed", "unknown"),
               "policy activity")
        for key in ("recovery", "cleanup"):
            choice(row[key], ("passed", "failed", "unknown", "not_applicable"), key)
        if row["cause"] is not None:
            choice(row["cause"], BY_ID, "oracle cause")
        require(row["episode_id"] not in result, "Duplicate oracle episode ID")
        result[row["episode_id"]] = Oracle(**row)
    return result


def read_json(path):
    def unique_object(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "Duplicate JSON key")
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
