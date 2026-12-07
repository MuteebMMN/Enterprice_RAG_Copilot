"""Import this BEFORE ragas.

shortcut: ragas 0.4.3 imports Vertex AI classes that langchain-community 0.4 no longer ships; we never use
Vertex, so stub them. Drop this file when a ragas release stops importing them.
"""
import sys
import types


def _stub(name: str, **attrs):
    if name not in sys.modules:
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
    return sys.modules[name]


class _Unused:  # stands in for ChatVertexAI / VertexAI; never instantiated
    pass


try:
    from langchain_community.chat_models.vertexai import ChatVertexAI  # noqa: F401
except ImportError:
    _stub("langchain_community.chat_models.vertexai", ChatVertexAI=_Unused)
    import langchain_community.llms as _llms
    if not hasattr(_llms, "VertexAI"):
        _llms.VertexAI = _Unused
