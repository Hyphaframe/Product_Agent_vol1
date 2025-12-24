"""
结构生成节点
负责生成报告大纲和段落结构
"""
from typing import Dict, Any
from ..state import AgentState, ParagraphState
from langgraph.types import RunnableConfig

def generate_structure(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:

    llm_client = config["configurable"]["llm_client"]
    query = state["query"]

    # 导入提示词(需要从原项目复用)
    from ...prompts.prompts import SYSTEM_PROMPT_REPORT_STRUCTURE
    user_content = (
        f"\n\n查询主题: {query}"
        + SYSTEM_PROMPT_REPORT_STRUCTURE)
    
    # 构建提示词
    messages = [
        {"role": "system", "content": "你是一个专业的研究助手,擅长规划研究报告结构。"},
        {"role": "user", "content": user_content}
    ]

    # 定义 JSON Schema
    json_schema = {
        "type": "object",
        "properties": {
            "report_title": {"type": "string"},
            "paragraphs": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "content": {"type": "string"}
                    },
                    "required": ["title", "content"]
                }
            }
        },
        "required": ["report_title", "paragraphs"]
    }

    # 调用 LLM
    result = llm_client.chat(messages, json_schema=json_schema)

    # 容错处理
    report_title = f"Report on {query}"
    paragraphs_data = []

    if isinstance(result, dict):
        report_title = result.get("report_title", report_title)
        paragraphs_data = result.get("paragraphs", [])
    
    if not paragraphs_data:
        # 兜底：如果没有段落，创建一个默认段落
        paragraphs_data = [{"title": "Overview", "content": "Initial overview of the topic."}]

    # 构建段落状态列表
    paragraphs = []
    for p in paragraphs_data:
        if isinstance(p, dict):
            paragraphs.append(ParagraphState(
                title=p.get("title", "Section"),
                content=p.get("content", ""),
                search_history=[],
                latest_summary="",
                completed=False,
                reflection_count=0
            ))
    
    if not paragraphs:
         paragraphs.append(ParagraphState(
            title="Overview",
            content="Generated content not available.",
            search_history=[],
            latest_summary="",
            completed=False,
            reflection_count=0
        ))

    return {
        "report_title": report_title,
        "paragraphs": paragraphs,
        "current_paragraph_index": 0,
        "reflection_count": 0,
        "max_reflections": config["configurable"].get("max_reflections", 2)
    }