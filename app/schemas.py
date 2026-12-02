from __future__ import annotations

from pydantic import BaseModel, Field


class SessionCreate(BaseModel):
    topic_id: int
    mode: str = Field(default="practice", pattern="^(practice|review)$")


class LearningCheckpointUpdate(BaseModel):
    subchapter_index: int = Field(default=0, ge=0, le=200)
    stage: str = Field(default="learn", pattern="^(learn|practice|complete)$")
    completed_subchapters: list[int] = Field(default_factory=list, max_length=200)


class AttemptCreate(BaseModel):
    question_id: int
    session_id: int | None = None
    answer: str = ""
    source: str = "web"


class HintRequest(BaseModel):
    attempt_id: int


class TeachBackCreate(BaseModel):
    topic_id: int
    explanation: str = Field(min_length=3, max_length=8000)


class QuestionGenerate(BaseModel):
    mode: str = Field(default="fresh", pattern="^(fresh|remix|challenge)$")
    avoid_question_id: int | None = None
    focus: str | None = Field(default=None, max_length=500)
    difficulty: int | None = Field(default=None, ge=1, le=5)


class AssistantMessage(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    topic_id: int | None = None
    question_id: int | None = None
    session_id: int | None = None


class ArtifactCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=100000)
    output_format: str = Field(pattern="^(pptx|docx|pdf|html)$")
    sources: list[dict] = Field(default_factory=list, max_length=30)


class DesktopPlanRequest(BaseModel):
    instruction: str = Field(min_length=3, max_length=50000)
    target_app: str = Field(
        default="desktop",
        pattern="^(desktop|word|excel|powerpoint|autocad|browser|files|terminal|video|other)$",
    )
    workspace_hint: str | None = Field(default=None, max_length=2000)
    quality_mode: str = Field(default="maximum", pattern="^(maximum|balanced|fast)$")


class DesktopExecuteRequest(BaseModel):
    plan_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=500)
    workspace_hint: str | None = Field(default=None, max_length=4000)
    actions: list[dict] = Field(min_length=1, max_length=200)
    approved_action_ids: list[str] = Field(default_factory=list, max_length=200)


class DesktopStopRequest(BaseModel):
    job_id: str | None = Field(default=None, max_length=100)


class ReviewGrade(BaseModel):
    topic_id: int
    score: float = Field(ge=0, le=1)
    attempt_id: int | None = None


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    daily_goal_minutes: int | None = Field(default=None, ge=5, le=240)
    timezone: str | None = Field(default=None, min_length=3, max_length=64)
    avatar_zoom: float | None = Field(default=None, ge=0.5, le=4.0)
    avatar_position_x: float | None = Field(default=None, ge=-100, le=100)
    avatar_position_y: float | None = Field(default=None, ge=-100, le=100)


class TelegramMessage(BaseModel):
    chat_id: str
    text: str = ""
    file_url: str | None = None
    message_type: str = "text"


class QuantityConvert(BaseModel):
    value: float
    from_unit: str = Field(min_length=1, max_length=80)
    to_unit: str = Field(min_length=1, max_length=80)


class ChemicalBalance(BaseModel):
    equation: str = Field(min_length=3, max_length=500)


class MoleculeAnalyze(BaseModel):
    smiles: str = Field(min_length=1, max_length=1000)


class ActivityHeartbeat(BaseModel):
    """Detik belajar aktif sejak heartbeat sebelumnya (dikirim halaman belajar, maksimal 2 menit per kiriman)."""
    seconds: int = Field(ge=1, le=120)
