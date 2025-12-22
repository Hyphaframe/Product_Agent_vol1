"""
Streamlit Web界面 
自动读取配置文件中的API密钥，提供友好的Web界面；
通过 HTTP 接口调用 Flask 后端服务
"""
import os
import sys
import json
import uuid
import requests

# 将项目根目录加入 sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

import streamlit as st
from src.utils.config import load_config


def main():
    # -------------------- 页面配置 --------------------
    st.set_page_config(
        page_title="产品创新智能体系统",
        page_icon="🔍",
        layout="wide",
    )

    st.title("🔍 产品创新智能体系统")
    st.markdown("基于LangGraph的产品创新AI代理")

    # -------------------- 侧边栏配置 --------------------
    try:
        default_config = load_config()
        has_config_file = True
        st.sidebar.success("✅ 已检测到配置文件，API Key 已自动填充")
    except Exception:
        default_config = None
        has_config_file = False
        st.sidebar.warning("⚠️ 未找到配置文件，请手动输入API密钥")

    with st.sidebar:
        st.header("⚙️ 配置")

        # --- API 密钥 ---
        st.subheader("API密钥")
        openai_api_key = st.text_input(
            "OpenAI/硅基流动 API Key",
            value=default_config.openai_api_key if has_config_file else "",
            type="password",
            help="从配置文件自动读取，或手动输入",
        )
        openai_model = st.text_input(
            "模型名称",
            value=default_config.openai_model if has_config_file else "deepseek-ai/DeepSeek-V3",
            help="例如：deepseek-ai/DeepSeek-V3 (硅基流动) 或 gpt-4o-mini (OpenAI)",
        )
        tavily_api_key = st.text_input(
            "Tavily API Key",
            value=default_config.tavily_api_key if has_config_file else "",
            type="password",
            help="从配置文件自动读取，或手动输入",
        )

        # --- 研究参数 ---
        st.subheader("研究参数")
        max_reflections = st.slider(
            "反思次数",
            min_value=0,
            max_value=5,
            value=default_config.max_reflections if has_config_file else 2,
            help="每个段落的反思搜索次数",
        )
        max_search_results = st.slider(
            "搜索结果数",
            min_value=1,
            max_value=10,
            value=default_config.max_search_results if has_config_file else 3,
            help="每次搜索返回的结果数量",
        )
        max_content_length = st.number_input(
            "内容最大长度",
            min_value=5000,
            max_value=50000,
            value=default_config.max_content_length if has_config_file else 20000,
            step=5000,
            help="搜索内容的最大字符数",
        )
        output_dir = st.text_input(
            "报告保存目录",
            value=default_config.output_dir if has_config_file else "reports",
            help="报告文件的保存位置",
        )

        st.markdown("---")
        st.markdown("### 关于")
        st.markdown(
            """
            产品创新智能体系统是一个面向产品经理与创新团队的智能辅助系统，

            旨在通过人工智能技术和智能体架构，实现从市场洞察到产品创新方案的全流程智能化支持。

            """
        )

    # -------------------- 主界面输入 --------------------
    st.header("📝 研究查询")
    query = st.text_area(
        "输入您想研究的产品品类",
        height=100,
        placeholder="例如：我想在美国市场开发一款新型智能手表，请帮我进行市场调研和产品构想。",
        help="输入您的产品构想和目标市场",
    )

    col1, col2 = st.columns([1, 4])
    with col1:
        start_research = st.button("🚀 开始研究", type="primary", use_container_width=True)
    with col2:
        # 由于通过API调用，前端保存文件的复选框逻辑可能需要调整
        # 但后端接口已经支持保存，这里主要是UI展示
        save_report = st.checkbox("保存报告到文件", value=True)

    # -------------------- 研究执行 --------------------
    if start_research:
        # 简单校验
        if not tavily_api_key:
            st.error("❌ 请输入 Tavily API Key")
            return
        if not openai_api_key:
            st.error("❌ 请输入 OpenAI/硅基流动 API Key")
            return
        if not query.strip():
            st.error("❌ 请输入产品构想")
            return

        try:
            # 生成唯一的任务 ID
            task_id = str(uuid.uuid4())
            
            # 构造 API 请求 Payload
            payload = {
                "task_id": task_id,
                "query": query,
                "openai_api_key": openai_api_key,
                "tavily_api_key": tavily_api_key,
                "openai_model": openai_model,
                "max_reflections": max_reflections,
                "max_search_results": max_search_results,
                "max_content_length": max_content_length,
                "output_dir": output_dir
                # save_report 可以在 payload 中传，但目前 app8888 写死了 True，或者可以在 payload 里加一个字段控制
            }
            
            # API 地址
            api_url = "http://192.168.2.20:8889/api/research"
            
            st.info(f"正在连接后端服务: {api_url} ...")

            # ---- 实时进度展示 ----
            st.markdown("---")
            st.header("🔄 研究进度")
            
            # 显示任务 ID
            st.caption(f"Task ID: `{task_id}`")

            progress_placeholder = st.empty()
            status_placeholder = st.empty()

            # 节点中文映射
            node_names = {
                "structure": "📋 生成报告结构",
                "search": "🔍 执行搜索",
                "summary": "📝 生成总结",
                "reflect": "🤔 反思搜索",
                "reflect_summary": "✍️ 更新总结",
                "next_paragraph": "➡️ 移动到下一段落",
                "format": "📄 格式化最终报告",
            }

            final_report = None
            run_time = 0

            # 发起流式请求
            with requests.post(api_url, json=payload, stream=True) as response:
                if response.status_code == 506:
                     # 尝试解析错误信息
                    try:
                        error_data = response.json()
                        st.error(f"❌ 后端服务错误 (506): {error_data.get('error', 'Unknown error')}")
                    except:
                        st.error(f"❌ 后端服务错误 (506): {response.text}")
                    return
                elif response.status_code != 200:
                    st.error(f"❌ 请求失败: {response.status_code} - {response.text}")
                    return

                # 处理流式响应
                for line in response.iter_lines():
                    if line:
                        decoded_line = line.decode('utf-8')
                        try:
                            progress_data = json.loads(decoded_line)
                        except json.JSONDecodeError:
                            continue

                        # 检查是否有错误
                        if "error" in progress_data:
                             st.error(f"❌ 执行过程中发生错误: {progress_data['error']}")
                             return

                        if progress_data.get("node") == "completed":
                            final_report = progress_data.get("report")
                            run_time = progress_data.get("run_time", 0)
                            status_placeholder.success("✅ 研究完成！")
                            break
                        else:
                            node = progress_data.get("node")
                            state = progress_data.get("state", {})
                            node_display = node_names.get(node, node)
                            status_placeholder.info(f"当前阶段：{node_display}")

                            # 段落进度条
                            if "current_paragraph_index" in state and "paragraphs" in state:
                                current_idx = state["current_paragraph_index"]
                                total = len(state["paragraphs"])
                                if total > 0:
                                    progress_placeholder.progress(
                                        (current_idx + 1) / total,
                                        text=f"段落进度：{current_idx + 1}/{total}",
                                    )

            # -------------------- 结果展示 --------------------
            if final_report:
                st.markdown("---")
                st.header("📊 研究结果")
                tab1, tab2 = st.tabs(["📄 最终报告", "💾 下载"])
                with tab1:
                    st.subheader("⏱️ 运行统计")  
                    st.metric("运行时间", f"{run_time:.2f} 秒")
                    st.markdown(final_report)
                with tab2:
                    st.download_button(
                        label="📥 下载 Markdown 报告",
                        data=final_report,
                        file_name=f"deep_search_report_{query[:20]}.md",
                        mime="text/markdown",
                    )

        except requests.exceptions.ConnectionError:
            st.error("❌ 无法连接到后端服务，请确认 app8888.py 是否已启动。")
        except Exception as e:
            st.error(f"❌ 发生未知错误：{str(e)}")
            st.exception(e)


if __name__ == "__main__":
    main()
