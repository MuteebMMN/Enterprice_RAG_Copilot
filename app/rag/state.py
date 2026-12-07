from typing import List, Literal
from typing_extensions import TypedDict
from pydantic import BaseModel, Field
from langchain_core.documents import Document

class TriageDecision(BaseModel):
    """One call that does the privacy check, the routing and the HR-category choice."""
    verdict: Literal["allow", "blocked_other_employee", "blocked_sensitive"] = Field(
        description="allow, or the reason the question must be refused"
    )
    route: Literal["kb", "direct", "personal"] = Field(
        description="kb for knowledge questions; personal for the asker's own HR data; direct for greetings/simple chat"
    )
    needs: List[Literal["profile", "leave", "salary"]] = Field(
        default_factory=list, description="Which categories of the asker's own HR data a personal question needs"
    )

class KBAnswer(BaseModel):
    """Answer-or-abstain: the model says whether the KB text really contains the answer."""
    answerable: bool = Field(description="True only if the KB text explicitly contains the information asked for")
    answer: str = Field(default="", description="The answer when answerable, otherwise empty")

class EvidenceGrade(BaseModel):
    grade: Literal["good", "weak"] = Field(description="Whether evidence is sufficient to answer")

class AgentState(TypedDict):
    question: str
    current_query: str
    kb_docs: List[Document]
    rerank_scores: List[float]
    web_results: str
    kb_grade: str
    web_grade: str
    answer: str
    source_used: str
    retry_count: int
    trace: List[str]
    citations: List[dict]
    user: dict
    guardrail: dict
    personal_data: dict
    personal_needs: List[str]