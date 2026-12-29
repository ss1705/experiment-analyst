"""Guardrail G7: the exact shapes the web API accepts. Anything else never reaches the agent."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Label = Literal["srm", "logging_bug", "simpson", "novelty", "genuine"]
RUN_ID_PATTERN = r"^[0-9a-f]{32}$"
# An address reviewers may be sent to: https anywhere, plain http only on this machine.
BASE_URL_PATTERN = r"(https://[A-Za-z0-9.-]+|http://(localhost|127\.0\.0\.1))(:[0-9]{1,5})?"


class Investigate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    experiment_id: str = Field(pattern=r"^exp_[0-9]{4}$")


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject", "correct"]
    report_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")  # the report the reviewer saw
    labels: list[Label] = Field(default_factory=list, max_length=5)
    note: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def labels_and_note_only_with_correct(self) -> "Decision":
        if self.decision != "correct":
            if self.model_fields_set & {"labels", "note"}:  # even an empty one
                raise ValueError("labels and a note are only accepted with 'correct'")
        elif not self.labels or len(set(self.labels)) != len(self.labels) or (
                "genuine" in self.labels and len(self.labels) > 1):
            raise ValueError("'correct' needs distinct labels, and 'genuine' stands alone")
        return self
