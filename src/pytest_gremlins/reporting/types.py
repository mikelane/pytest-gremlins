"""TypedDict hierarchies for reporting export formats.

Defines typed dictionaries matching the exact JSON schemas produced by
each export format: Stryker Dashboard, internal JSON, and SonarQube.
"""

from __future__ import annotations

from typing import (
    NotRequired,
    TypedDict,
)

# ── Stryker Dashboard format ──────────────────────────────────────────


class StrykerPosition(TypedDict):
    """A 1-based line and column in a source file, as the report schema calls a Position."""

    line: int
    column: int


class StrykerLocation(TypedDict):
    """Start and end positions for a mutant; both are required by the schema."""

    start: StrykerPosition
    end: StrykerPosition


class StrykerMutant(TypedDict):
    """A single mutant entry in the Stryker report.

    Required keys: id, mutatorName, location, status, description.
    Optional keys: killedBy, duration.
    """

    id: str
    mutatorName: str
    location: StrykerLocation
    status: str
    description: str
    killedBy: NotRequired[list[str]]
    duration: NotRequired[int]
    statusReason: NotRequired[str]


class StrykerFileResult(TypedDict):
    """Per-file results in the Stryker report."""

    language: str
    source: str
    mutants: list[StrykerMutant]


class StrykerFramework(TypedDict):
    """Framework metadata in the Stryker report."""

    name: str
    version: str


class StrykerScoreCounts(TypedDict):
    """Per-status gremlin counts behind the embedded pytest-gremlins score."""

    total: int
    zapped: int
    survived: int
    timeout: int
    error: int
    pardoned: int


class StrykerEvaluation(TypedDict):
    """How many of the eligible gremlins reached a verdict, beside the embedded pytest-gremlins score."""

    status: str
    eligible: int
    evaluated: int
    completeness: float | None


class StrykerScoreSummary(TypedDict):
    """pytest-gremlins' own score, stored under the schema's free-form ``config`` object.

    ``mutationScore`` is ``None`` for a failed run, which has no score.
    """

    mutationScore: float | None
    evaluation: StrykerEvaluation
    counts: StrykerScoreCounts
    note: str


class StrykerConfig(TypedDict):
    """Free-form ``config`` section of the Stryker report."""

    pytestGremlins: StrykerScoreSummary


class StrykerReport(TypedDict):
    """Top-level Stryker mutation-testing-report-schema structure."""

    schemaVersion: str
    thresholds: dict[str, int]
    files: dict[str, StrykerFileResult]
    framework: StrykerFramework
    config: StrykerConfig


# ── Internal JSON report format ───────────────────────────────────────


class JsonEvaluation(TypedDict):
    """How many of the eligible gremlins reached a verdict; shared by the summary and each file entry."""

    eligible: int
    evaluated: int
    completeness: float | None
    evaluated_score: float | None
    evaluation_status: str


class JsonSummary(JsonEvaluation):
    """Summary section of the internal JSON report."""

    total: int
    zapped: int
    survived: int
    timeout: int
    error: int
    pardoned: int
    percentage: float


class JsonFileStats(JsonEvaluation):
    """Per-file statistics in the internal JSON report."""

    total: int
    zapped: int
    survived: int
    timeout: int
    error: int
    pardoned: int
    percentage: float


class JsonResultEntry(TypedDict):
    """A single gremlin result in the internal JSON report."""

    gremlin_id: str
    file_path: str
    line_number: int
    status: str
    operator: str
    description: str
    killing_test: NotRequired[str]
    error_output: NotRequired[str]
    execution_time_ms: NotRequired[float]
    selected_tests: NotRequired[list[str]]


class JsonTimeoutWarning(TypedDict):
    """Present when timeouts were downgraded to errors: the unmutated tests did not finish well inside the limit."""

    downgraded: int
    mutant_timeout: int | None
    message: str


class JsonReport(TypedDict):
    """Top-level internal JSON report structure."""

    schema_version: int
    summary: JsonSummary
    files: dict[str, JsonFileStats]
    results: list[JsonResultEntry]
    skipped_files: NotRequired[dict[str, str]]
    timeout_warning: NotRequired[JsonTimeoutWarning]


# ── SonarQube generic issue format ────────────────────────────────────


class SonarTextRange(TypedDict):
    """Text range for a SonarQube issue location."""

    startLine: int


class SonarPrimaryLocation(TypedDict):
    """Primary location of a SonarQube issue."""

    filePath: str
    textRange: SonarTextRange
    message: str


class SonarIssue(TypedDict):
    """A single external issue in SonarQube generic format."""

    engineId: str
    ruleId: str
    severity: str
    type: str
    effortMinutes: int
    primaryLocation: SonarPrimaryLocation


class SonarReport(TypedDict):
    """Top-level SonarQube generic issue report."""

    issues: list[SonarIssue]
