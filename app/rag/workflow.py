import logging
from pathlib import Path
from typing import Literal
from langchain_openai import ChatOpenAI
from langchain_tavily import TavilySearch
from langgraph.graph import StateGraph, START, END
from app.core.config import get_settings
from app.core.deps import CurrentUser
from app.rag.state import AgentState, EvidenceGrade, KBAnswer
from app.rag.personal import fetch_my_data
from app.rag import guardrails as gr
from app.rag.vectorstore import get_retriever, get_vectorstore

logger = logging.getLogger(__name__)
settings = get_settings()

_llm = None
_web_search = None

def llm():
    global _llm
    if _llm is None:
        if settings.groq_api_key:
            from langchain_groq import ChatGroq
            # reasoning_effort=low: gpt-oss "thinks" before answering, which costs seconds we don't need here
            _llm = ChatGroq(
                model=settings.groq_model,
                temperature=0,
                api_key=settings.groq_api_key,
                reasoning_effort="low",
                timeout=20,
                max_retries=1,
            )
        else:
            if not settings.openai_api_key:
                raise RuntimeError("Set GROQ_API_KEY or OPENAI_API_KEY")
            _llm = ChatOpenAI(
                model=settings.openai_model,
                temperature=0,
                api_key=settings.openai_api_key,
                timeout=20,
                max_retries=1,
            )
    return _llm

def web_search_tool():
    global _web_search
    if _web_search is None:
        if not settings.tavily_api_key:
            raise RuntimeError("TAVILY_API_KEY is missing")
        _web_search = TavilySearch(
            tavily_api_key=settings.tavily_api_key,
            max_results=5,
            topic="general",
            include_answer=True,
            include_raw_content=False,
        )
    return _web_search

def add_trace(state: AgentState, message: str):
    return [*state.get("trace", []), message]

def input_guardrail(state: AgentState):
    user = CurrentUser(**state["user"])
    result = gr.check_input_deterministic(state["question"], user)
    if result.allowed:
        result = gr.classify_request(state["question"], result.weak_names, llm())
    if not result.allowed:
        return {
            "guardrail": {"action": "block", "reason": result.reason, "message": result.message},
            "trace": add_trace(state, f"Input guardrail → BLOCKED ({result.reason})"),
        }
    return {
        "guardrail": {"action": "allow", "reason": "", "message": ""},
        "source_used": result.route,
        "personal_needs": result.needs,
        "trace": [*state.get("trace", []), "Input guardrail → PASSED", f"Router → {result.route.upper()}"],
    }

def route_after_guardrail(state: AgentState) -> Literal["retrieve_kb", "direct_answer", "fetch_personal", "guardrail_blocked"]:
    if state["guardrail"]["action"] == "block":
        return "guardrail_blocked"
    return {"kb": "retrieve_kb", "personal": "fetch_personal"}.get(state["source_used"], "direct_answer")

def guardrail_blocked(state: AgentState):
    # Fixed text only: no LLM, no retrieval, no web search ever sees a blocked question.
    return {"answer": state["guardrail"]["message"], "source_used": "blocked", "citations": []}

def output_guardrail(state: AgentState):
    result = gr.check_output(state["answer"], CurrentUser(**state["user"]), state["source_used"])
    if result.allowed:
        return {"trace": add_trace(state, "Output guardrail → PASSED")}
    return {
        "answer": result.message,
        "source_used": "blocked",
        "citations": [],
        "guardrail": {"action": "block", "reason": result.reason, "message": result.message},
        "trace": add_trace(state, f"Output guardrail → REPLACED ({result.reason})"),
    }

_reranker = None
def reranker():
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder  # lazy: avoids loading torch at startup
        _reranker = CrossEncoder(settings.rerank_model)
    return _reranker

def fetch_personal(state: AgentState):
    # The triage call already chose WHICH categories of the asker's own data; the id always comes from the login.
    needs = state.get("personal_needs") or ["profile"]
    user = CurrentUser(**state["user"])
    data = fetch_my_data(user, needs)
    return {
        "personal_data": data,
        "trace": add_trace(state, f"Personal data lookup → {', '.join(data)} (your own record only)"),
    }

def generate_personal(state: AgentState):
    answer = llm().invoke(f"""
You are an enterprise HR/IT assistant. Answer using ONLY the HR data below, which belongs to the person asking.
Be concise and clear. If the question is about any other person, do not answer it: say you can only
share the asker's own information. Never invent numbers. If something is missing from the data, say so.
Question: {state['question']}

The asker's own HR data:
{state['personal_data']}
""").content
    return {
        "answer": answer,
        "source_used": "personal_data",
        "citations": [{"title": "Your HR record", "url": "", "type": "hr"}],
        "trace": add_trace(state, "Answer generation → YOUR HR DATA"),
    }

def retrieve_kb(state: AgentState):
    docs = get_retriever(state["user"]["role"], k=settings.retrieve_k).invoke(state["current_query"])
    return {"kb_docs": docs, "trace": add_trace(state, f"Private KB retrieval → {len(docs)} chunks")}

def rerank_kb(state: AgentState):
    docs = state["kb_docs"]
    if not docs:
        return {"rerank_scores": [], "kb_grade": "weak", "trace": add_trace(state, "Reranker → no chunks, going to web")}

    query = state["current_query"]
    scores = reranker().predict([(query, d.page_content) for d in docs])

    ranked = sorted(zip(scores, docs), key=lambda x: x[0], reverse=True)[:settings.rerank_k]
    top_scores = [round(float(s), 4) for s, _ in ranked]
    top_docs = [d for _, d in ranked]
    off_topic = top_scores[0] < settings.rerank_weak_score

    return {
        "kb_docs": top_docs,
        "rerank_scores": top_scores,
        "kb_grade": "weak" if off_topic else "",
        "trace": add_trace(state, f"Reranker → kept top {len(top_docs)} chunks (scores: {top_scores})"
                                  + (" → clearly off-topic, going to web" if off_topic else "")),
    }

def route_after_rerank(state: AgentState) -> Literal["generate_from_kb", "search_web"]:
    return "search_web" if state["kb_grade"] == "weak" else "generate_from_kb"

def after_kb(state: AgentState) -> Literal["output_guardrail", "search_web"]:
    return "output_guardrail" if state["kb_grade"] == "good" else "search_web"

def search_web(state: AgentState):
    result = web_search_tool().invoke({"query": state["current_query"]})
    lines, citations = [], []
    if isinstance(result, dict):
        if result.get("answer"):
            lines.append("Search answer: " + result["answer"])
        for item in result.get("results", []):
            title, url, content = item.get("title", ""), item.get("url", ""), item.get("content", "")
            lines.append(f"Title: {title}\nURL: {url}\nContent: {content}")
            citations.append({"title": title or url, "url": url, "type": "web"})
    else:
        lines.append(str(result))
    return {
        "web_results": "\n\n".join(lines),
        "citations": citations,
        "source_used": "web",
        "trace": add_trace(state, "Web fallback → Tavily search"),
    }

def grade_web(state: AgentState):
    grader = llm().with_structured_output(EvidenceGrade, method="json_mode")
    grade = grader.invoke(f"""
Our company: {settings.company_profile}
Question: {state['question']}
Web evidence:\n{state['web_results']}
Return good if the evidence is sufficient and directly relevant; otherwise weak.
If the question is about OUR company and the evidence is about a different organisation that merely has a
similar or identical name (different industry, country or products), return weak.
Return valid JSON like {{"grade":"good"}}.
""")
    return {"web_grade": grade.grade, "trace": add_trace(state, f"Web evidence grade → {grade.grade.upper()}")}

def after_web(state: AgentState) -> Literal["generate_from_web", "rewrite_query", "insufficient"]:
    if state["web_grade"] == "good":
        return "generate_from_web"
    if state["retry_count"] < settings.max_retries:
        return "rewrite_query"
    return "insufficient"

def rewrite_query(state: AgentState):
    rewritten = llm().invoke(f"""
Rewrite this IT support question for better private knowledge retrieval and vendor web search.
Preserve intent, add useful technical keywords, do not answer, return only the query.
Question: {state['question']}
""").content.strip()
    return {
        "current_query": rewritten,
        "retry_count": state["retry_count"] + 1,
        "trace": add_trace(state, f"Query rewrite → {rewritten}"),
    }

def generate_from_kb(state: AgentState):
    # Answer-or-abstain in ONE call: the model also says whether the KB text really contains the answer.
    # A reranker score only measures topical relevance, so it cannot make this decision.
    context = "\n\n".join(f"[Source: {Path(d.metadata.get('source','unknown')).name}]\n{d.page_content}" for d in state["kb_docs"])
    result = llm().with_structured_output(KBAnswer, method="json_mode").invoke(f"""
You are an enterprise IT support copilot. Answer ONLY from the private company KB below.
Set "answerable" to true ONLY if the KB text explicitly contains the information the question asks for.
If the KB has only related but different information (for example a Q2 figure when Q3 is asked, or a
policy for another topic), or nothing relevant, set "answerable" to false and "answer" to "".
When answerable, "answer" must be concise, actionable and safe: at most about 120 words unless numbered
steps are required; present steps clearly. Do not invent policy details. Do not start with phrases like
"Based on the knowledge base": the sources are shown to the user separately. {gr.PRIVACY_RULE}
Question: {state['question']}

Private KB:
{context}

Return valid JSON like {{"answerable": true, "answer": "..."}} or {{"answerable": false, "answer": ""}}.
""")
    if not result.answerable or not result.answer.strip():
        return {"kb_grade": "weak", "trace": add_trace(state, "KB answerability → ABSTAIN (retrieved text does not contain the answer)")}
    citations = []
    seen = set()
    for d in state["kb_docs"]:
        name = Path(d.metadata.get("source", "Private KB")).name
        if name not in seen:
            seen.add(name)
            citations.append({"title": name, "url": "", "type": "private_kb"})
    return {
        "answer": result.answer, "kb_grade": "good", "source_used": "private_kb", "citations": citations,
        "trace": [*state.get("trace", []), "KB answerability → ANSWERABLE", "Answer generation → PRIVATE KB"],
    }

def generate_from_web(state: AgentState):
    answer = llm().bind(max_tokens=400).invoke(f"""
You are an enterprise IT support copilot. The private company KB was insufficient.
Answer ONLY from the web evidence below. Keep it under about 120 words. {gr.PRIVACY_RULE} Clearly say this is external web information and may need IT validation before changing company-managed systems.
Question: {state['question']}\n\nWeb evidence:\n{state['web_results']}
""").content
    return {"answer": answer, "source_used": "web_search", "trace": add_trace(state, "Answer generation → WEB SEARCH")}

def direct_answer(state: AgentState):
    answer = llm().invoke(f"Respond briefly and naturally to: {state['question']} {gr.PRIVACY_RULE}").content
    return {"answer": answer, "source_used": "direct", "trace": add_trace(state, "Direct response → no retrieval")}

def insufficient(state: AgentState):
    return {
        "answer": "I couldn't find enough reliable evidence in the company knowledge base or external search to answer confidently. Please contact the IT help desk or provide more details.",
        "source_used": "insufficient_evidence",
        "citations": [],
        "trace": add_trace(state, "Stopped → insufficient reliable evidence"),
    }

def build_graph():
    graph = StateGraph(AgentState)
    for name, fn in {
        "retrieve_kb": retrieve_kb,
        "search_web": search_web,
        "grade_web": grade_web,
        "rewrite_query": rewrite_query,
        "generate_from_kb": generate_from_kb,
        "generate_from_web": generate_from_web,
        "direct_answer": direct_answer,
        "rerank_kb": rerank_kb,
        "input_guardrail": input_guardrail,
        "guardrail_blocked": guardrail_blocked,
        "output_guardrail": output_guardrail,
        "fetch_personal": fetch_personal,
        "generate_personal": generate_personal,
        "insufficient": insufficient,
    }.items():
        graph.add_node(name, fn)

    graph.add_edge(START, "input_guardrail")
    graph.add_conditional_edges("input_guardrail", route_after_guardrail, {
        "retrieve_kb": "retrieve_kb", "direct_answer": "direct_answer",
        "fetch_personal": "fetch_personal", "guardrail_blocked": "guardrail_blocked",
    })
    graph.add_edge("guardrail_blocked", END)
    graph.add_edge("output_guardrail", END)
    graph.add_edge("fetch_personal", "generate_personal")
    graph.add_edge("generate_personal", "output_guardrail")
    graph.add_edge("retrieve_kb", "rerank_kb")
    graph.add_conditional_edges("rerank_kb", route_after_rerank, {
        "generate_from_kb": "generate_from_kb", "search_web": "search_web"
    })
    graph.add_conditional_edges("generate_from_kb", after_kb, {
        "output_guardrail": "output_guardrail", "search_web": "search_web"
    })
    graph.add_edge("search_web", "grade_web")
    graph.add_conditional_edges("grade_web", after_web, {
        "generate_from_web": "generate_from_web", "rewrite_query": "rewrite_query", "insufficient": "insufficient"
    })
    graph.add_edge("rewrite_query", "retrieve_kb")
    graph.add_edge("generate_from_web", "output_guardrail")
    graph.add_edge("direct_answer", "output_guardrail")
    graph.add_edge("insufficient", END)
    return graph.compile()

agent_graph = build_graph()

def ask(question: str, user: CurrentUser):
    initial: AgentState = {
        "question": question,
        "current_query": question,
        "kb_docs": [],
        "web_results": "",
        "kb_grade": "",
        "rerank_scores": [],
        "web_grade": "",
        "answer": "",
        "source_used": "",
        "retry_count": 0,
        "trace": [],
        "citations": [],
        "user": user.model_dump(),
        "personal_data": {},
        "personal_needs": [],
        "guardrail": {"action": "allow", "reason": "", "message": ""},
    }
    return agent_graph.invoke(initial, config={
        "run_name": "enterprise_rag_chat",
        "tags": [user.role, settings.app_env],
        "metadata": {"user_id": user.id, "role": user.role},
    })


def warm_up():
    """Pay the one-time costs (TLS to OpenAI, Pinecone handshake, reranker load) at boot, not on the first user request."""
    from langsmith import tracing_context
    from app.db.hr import get_hr_repo
    get_hr_repo().list_employee_names()
    gr._employee_index()
    with tracing_context(enabled=False):  # keep warm-up calls out of LangSmith
        llm().invoke("ping")
        get_retriever("employee", k=settings.retrieve_k).invoke("warm up")  # embeddings client + Pinecone connection
        reranker().predict([("warm up", "warm up")])
