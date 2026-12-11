"""SQLAlchemy ORM models — import all to ensure Alembic discovers them."""

from tce.models.audit_log import AuditLog
from tce.models.brand_profile import BrandProfile
from tce.models.competitor_post_snapshot import CompetitorPostSnapshot
from tce.models.content_calendar import ContentCalendarEntry
from tce.models.content_run import (
    ContentRun,
    ContentRunStage,
    EditorialSchedule,
    EditorialScheduleOccurrence,
    StageResultCache,
    WorkerGroupState,
)
from tce.models.cost_event import CostEvent
from tce.models.creator_profile import CreatorProfile
from tce.models.dm_fulfillment import DMFulfillmentLog
from tce.models.editorial import (
    EditorialFeedback,
    EvidenceCollectionRun,
    EvidenceMoment,
    EvidenceSource,
    ExportIntent,
    PublicationReceipt,
    RecordingPacket,
    RecordingUpload,
    TopicCandidate,
)
from tce.models.editorial_workspace import (
    CandidateBriefVersion,
    EditingRequest,
    EditSession,
    EditorialChangeOperation,
    EditorialChangeSet,
    EditorialMessage,
    EditorialThread,
    TopicDecision,
    WeeklyLineup,
    WeeklyLineupItem,
)
from tce.models.founder_voice_profile import FounderVoiceProfile
from tce.models.hootsuite import HootsuiteApp, HootsuiteConnection
from tce.models.image_asset import ImageAsset
from tce.models.jennifer import EditorRule, RenderCheck
from tce.models.learning_event import LearningEvent
from tce.models.llm_job import LLMJob
from tce.models.narration_script import NarrationScript
from tce.models.news import (
    NewsAnchor,
    NewsAppraisal,
    NewsFeed,
    NewsItem,
    NewsMatch,
    NewsWatchlist,
)
from tce.models.notification import Notification
from tce.models.operator_feedback import OperatorFeedback
from tce.models.pattern_template import PatternTemplate
from tce.models.post_example import PostExample
from tce.models.post_package import PostPackage
from tce.models.prompt_version import PromptVersion
from tce.models.qa_scorecard import QAScorecard
from tce.models.recording_session import (
    AgentTalk,
    RecordingChunk,
    RecordingClip,
    RecordingSession,
)
from tce.models.render_queue import RenderQueueJob
from tce.models.repo_brief import RepoBrief
from tce.models.research_brief import ResearchBrief
from tce.models.source_document import SourceDocument
from tce.models.story_brief import StoryBrief
from tce.models.system_version import SystemVersion
from tce.models.tracked_repo import TrackedRepo
from tce.models.trend_brief import TrendBrief
from tce.models.video_asset import VideoAsset
from tce.models.voice_sample import VoiceSample
from tce.models.video_lead_script import VideoLeadScript
from tce.models.walking_video_script import WalkingVideoScript
from tce.models.weekly_guide import WeeklyGuide
from tce.models.workspace_context import (
    WorkspacePortfolio,
    WorkspaceStrategy,
    WorkspaceTrendFocus,
)

__all__ = [
    "AgentTalk",
    "AuditLog",
    "BrandProfile",
    "CompetitorPostSnapshot",
    "ContentRun",
    "ContentRunStage",
    "ContentCalendarEntry",
    "CostEvent",
    "CreatorProfile",
    "CandidateBriefVersion",
    "EditingRequest",
    "EditSession",
    "EditorialChangeOperation",
    "EditorialChangeSet",
    "EditorialMessage",
    "EditorialThread",
    "EditorRule",
    "DMFulfillmentLog",
    "EditorialFeedback",
    "ExportIntent",
    "EditorialSchedule",
    "EditorialScheduleOccurrence",
    "EvidenceCollectionRun",
    "EvidenceMoment",
    "EvidenceSource",
    "FounderVoiceProfile",
    "HootsuiteApp",
    "HootsuiteConnection",
    "ImageAsset",
    "LearningEvent",
    "LLMJob",
    "Notification",
    "OperatorFeedback",
    "PatternTemplate",
    "PostExample",
    "PostPackage",
    "PromptVersion",
    "PublicationReceipt",
    "QAScorecard",
    "RecordingPacket",
    "RecordingChunk",
    "RecordingClip",
    "RecordingSession",
    "RecordingUpload",
    "NarrationScript",
    "NewsAnchor",
    "NewsAppraisal",
    "NewsFeed",
    "NewsItem",
    "NewsMatch",
    "NewsWatchlist",
    "RenderCheck",
    "RenderQueueJob",
    "RepoBrief",
    "ResearchBrief",
    "SourceDocument",
    "StoryBrief",
    "StageResultCache",
    "SystemVersion",
    "TopicCandidate",
    "TopicDecision",
    "TrackedRepo",
    "TrendBrief",
    "VideoAsset",
    "VoiceSample",
    "VideoLeadScript",
    "WalkingVideoScript",
    "WeeklyGuide",
    "WeeklyLineup",
    "WeeklyLineupItem",
    "WorkerGroupState",
    "WorkspacePortfolio",
    "WorkspaceStrategy",
    "WorkspaceTrendFocus",
]
