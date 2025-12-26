"""
Streamlit Web界面 
自动读取配置文件中的API密钥，提供友好的Web界面；
通过 HTTP 接口调用 Flask 后端服务
"""
import os
import sys
import json
import uuid
import time
import requests
import pandas as pd

# 将项目根目录加入 sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

import streamlit as st
from src.utils.config import load_config
from dotenv import load_dotenv
from src.llms.dashscope_llm import DashScopeLLM
from typing import Dict, Any, Optional
from src.db.user_manager import UserManager
from src.utils.report_storage import get_report_from_db

# 加载 .env 环境变量
load_dotenv()

def generate_category_insights(query: str, api_key: str, model_name: str) -> Dict[str, Any]:
    """
    对用户输入的品类进行初步洞察，提供细分方向和排除建议。
    """
    try:
        llm = DashScopeLLM(api_key=api_key, model_name=model_name)
        
        schema = {
            "type": "object",
            "properties": {
                "is_broad": {"type": "boolean", "description": "用户的输入是否属于宽泛的大类目"},
                "market_analysis": {"type": "string", "description": "简短的市场背景分析 (50字以内)"},
                "sub_categories": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "细分方向名称"},
                            "reason": {"type": "string", "description": "推荐理由"}
                        },
                        "required": ["name", "reason"]
                    },
                    "description": "推荐的3-5个细分切入方向"
                },
                "potential_exclusions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "建议排除的3-5个常见干扰项或低价值方向"
                },
                "recommended_marketplace": {"type": "string", "description": "推荐的目标市场代码，如 US"}
            },
            "required": ["is_broad", "market_analysis", "sub_categories", "potential_exclusions", "recommended_marketplace"]
        }
        
        system_prompt = """你是一位资深电商产品战略专家。
        用户的输入可能是一个模糊的产品构想。你需要基于市场现状（如亚马逊全球市场）进行初步洞察。
        
        任务：
        1. 判断用户输入是否宽泛（例如 "做耳机" 是宽泛，"做骨传导游泳耳机" 是具体）。
        2. 如果宽泛，提供 3-5 个有市场潜力的具体细分方向（Niche）。
        3. 提供 3-5 个通常需要排除的干扰项（例如配件、廉价品、红海过度竞争品）。
        4. 给出简短的市场分析。
        
        请以 JSON 格式输出。
        """
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": query}
        ]
        
        result = llm.chat(messages, json_schema=schema)
        
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except:
                st.error("洞察分析返回格式错误")
                return None
        return result
    except Exception as e:
        st.error(f"品类洞察失败: {str(e)}")
        return None

def extract_user_intent(query: str, insight_context: Optional[Dict], api_key: str, model_name: str) -> Dict[str, Any]:
    """使用 LLM 提取用户意图，支持结合洞察上下文"""
    try:
        llm = DashScopeLLM(api_key=api_key, model_name=model_name)
        
        schema = {
            "type": "object",
            "properties": {
                "cat": {"type": "string", "description": "产品品类 (英文 translation)"},
                "marketplace": {"type": "string", "description": "目标市场代码, e.g., 'US', 'UK'"},
                "exclude_cat": {"type": "string", "description": "需要排除的内容/过滤规则. 综合用户输入和选择的排除项. 如果没有明确排除, 返回空字符串."}
            },
            "required": ["cat", "marketplace", "exclude_cat"]
        }
        
        system_prompt = """你是一个电商意图识别专家。
        综合用户的原始输入和后续的选择反馈，提取最终的产品意图。
        
        1. cat: 将最终确定的细分品类翻译为英文。确保准确对应亚马逊类目。
        2. marketplace: 优先使用用户指定的，如果未指定则使用上下文中的建议或默认为 'US'。
        3. exclude_cat: 综合用户明确表示不需要的内容，以及用户勾选的排除项。如果没有，返回空字符串。
        """
        
        # 构造包含上下文的输入
        final_input = f"用户原始查询: {query}\n"
        if insight_context:
            if insight_context.get('selected_sub'):
                final_input += f"用户选择的细分方向: {insight_context.get('selected_sub')}\n"
            if insight_context.get('selected_exclusions'):
                exclusions_str = ", ".join(insight_context.get('selected_exclusions'))
                final_input += f"用户确认要排除的方向: {exclusions_str}\n"
            if insight_context.get('custom_feedback'):
                final_input += f"用户额外补充需求: {insight_context.get('custom_feedback')}\n"
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": final_input}
        ]
        
        result = llm.chat(messages, json_schema=schema)
        # 兼容处理
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except:
                st.error("意图识别返回格式错误")
                return None
                
        return {
            "cat_data": {
                "cat": result.get("cat"),
                "marketplace": result.get("marketplace", "US")
            },
            "user_data": {
                "exclude_cat": {"filter_rule": result.get("exclude_cat", "")}
            }
        }
    except Exception as e:
        st.error(f"意图识别失败: {str(e)}")
        return None

def get_representative_examples(cat_data: Dict[str, Any], user_data_partial: Dict[str, Any], status_container) -> Dict[str, Any]:
    """调用接口获取示例数据"""
    url = "http://10.65.209.217:8888/asin/example"
    
    # 补全 user_data
    user_data = {
        "task_id": user_data_partial.get("task_id"),
        "size": 5, # 写死为 5
        "exclude_cat": user_data_partial.get("exclude_cat"),
        "intent_alignment": None
    }
    
    payload = {
        "cat_data": cat_data,
        "user_data": user_data
    }
    
    final_result = None
    
    try:
        with requests.post(url, json=payload, stream=True, timeout=1800, headers={'Accept': 'text/event-stream'}) as response:
            response.raise_for_status()
            
            for line in response.iter_lines(decode_unicode=True):
                if line.strip():
                    if line.startswith('data: '):
                        json_str = line[6:]
                        try:
                            data = json.loads(json_str)
                            
                            if data.get('code') == 506:
                                st.error(f"示例获取错误: {data.get('error_msg', '')}")
                                return None
                                
                            content = data.get('content', '')
                            if content:
                                status_container.info(f"正在获取符合您要求的示例商品")
                            
                            if content == "示例产品详情采集完成":
                                final_result = data
                        except json.JSONDecodeError:
                            continue
                            
        return final_result
    except Exception as e:
        st.error(f"请求示例接口失败: {str(e)}")
        return None

def login_page(user_manager):
    st.subheader("🔐 用户登录")
    
    tab1, tab2 = st.tabs(["登录", "注册"])
    
    with tab1:
        with st.form("login_form"):
            username = st.text_input("用户名")
            password = st.text_input("密码", type="password")
            submitted = st.form_submit_button("登录")
            if submitted:
                if not username or not password:
                    st.error("请输入用户名和密码")
                else:
                    res = user_manager.login_user(username, password)
                    if res["success"]:
                        st.session_state.user_info = res["user"]
                        if res["user"]["is_admin"]:
                            st.session_state.page_selection = "后台管理"
                        else:
                            st.session_state.page_selection = "产品研究"
                        st.success("登录成功！")
                        st.rerun()
                    else:
                        st.error(res["message"])

    with tab2:
        with st.form("register_form"):
            new_username = st.text_input("用户名")
            new_password = st.text_input("密码", type="password")
            confirm_password = st.text_input("确认密码", type="password")
            submitted = st.form_submit_button("注册")
            if submitted:
                if not new_username or not new_password:
                    st.error("请输入用户名和密码")
                elif new_password != confirm_password:
                    st.error("两次密码输入不一致")
                else:
                    res = user_manager.register_user(new_username, new_password)
                    if res["success"]:
                        st.success("注册成功！获得300积分。请前往登录页面登录。")
                    else:
                        st.error(res["message"])

def history_page(user_manager, user_id):
    st.header("📜 历史任务记录")
    history = user_manager.get_user_history(user_id)
    if not history:
        st.info("暂无历史任务")
    else:
        for item in history:
            task_id = item['task_id']
            with st.expander(f"{item['created_at']} - {item['task_name']}"):
                st.write(f"Task ID: `{task_id}`")
                
                # 获取详细报告
                report_data = get_report_from_db(task_id)
                if report_data:
                    st.markdown("### 📊 研究报告")
                    st.markdown(report_data['report'])
                    
                    st.markdown("---")
                    st.markdown("### 📚 参考数据源")
                    research_data = report_data.get('research_data')
                    
                    if research_data and isinstance(research_data, list):
                        for idx, source in enumerate(research_data):
                            with st.container():
                                st.markdown(f"**[{idx+1}] {source.get('title', 'Untitled')}**")
                                st.caption(f"Source: {source.get('url', 'N/A')} | Score: {source.get('score', 0):.4f}")
                                st.text(source.get('content', '') + "...")
                                st.markdown("---")
                    else:
                        st.info("无详细参考数据")
                else:
                    st.warning("暂无该任务的详细报告数据")

def admin_page(user_manager):
    st.header("👑 后台管理")
    
    col1, col2 = st.columns([4, 1])
    with col1:
        st.subheader("用户列表")
    with col2:
        if st.button("🔄 刷新列表"):
            st.rerun()

    users = user_manager.get_all_users()
    if users:
        df = pd.DataFrame(users)
        # 调整列顺序
        df = df[["id", "username", "points", "is_admin", "created_at"]]
        st.dataframe(df, use_container_width=True)
    else:
        st.info("暂无用户")
    
    st.markdown("---")
    st.subheader("💰 积分管理")
    
    # 获取用户选项列表
    user_options = {f"{u['id']} - {u['username']} (当前: {u['points']})": u['id'] for u in users}
    
    with st.form("update_points_form"):
        selected_user_label = st.selectbox("选择用户", options=list(user_options.keys()))
        new_points = st.number_input("设置新积分", min_value=0, step=10, value=300)
        
        submitted = st.form_submit_button("更新积分")
        if submitted and selected_user_label:
            user_id = user_options[selected_user_label]
            res = user_manager.update_user_points(user_id, new_points)
            if res["success"]:
                st.success(f"用户 {selected_user_label.split(' - ')[1]} 积分已更新为 {new_points}")
                time.sleep(1) # 给一点时间看提示
                st.rerun()
            else:
                st.error(f"更新失败: {res.get('message', '未知错误')}")

def research_page(dashscope_api_key, dashscope_model, tavily_api_key, max_reflections, max_search_results, max_content_length, output_dir, user_manager):
    # -------------------- Session State 初始化 (Research) --------------------
    if "step" not in st.session_state:
        st.session_state.step = "input"
    if "examples" not in st.session_state:
        st.session_state.examples = None
    if "intent_data" not in st.session_state:
        st.session_state.intent_data = None
    if "task_id" not in st.session_state:
        st.session_state.task_id = None
    if "insight_data" not in st.session_state:
        st.session_state.insight_data = None
    if "user_selections" not in st.session_state:
        st.session_state.user_selections = {}
    if "confirmed_query" not in st.session_state:
        st.session_state.confirmed_query = ""

    # -------------------- 主界面输入 --------------------
    st.header("📝 研究查询")
    query = st.text_area(
        "输入您想研究的产品品类",
        height=100,
        placeholder="例如：我想在美国市场开发一款新型智能手表，请帮我进行市场调研和产品构想。",
        help="输入您的产品构想和目标市场",
        key="query_input"
    )

    col1, col2 = st.columns([1, 4])
    with col1:
        # 改为 "分析品类 & 获取示例"
        start_analysis_btn = st.button("🚀 分析品类", type="primary", use_container_width=True)
    with col2:
        save_report = st.checkbox("保存报告到文件", value=True)

    # -------------------- Step 1: 品类洞察 --------------------
    if start_analysis_btn:
        if not dashscope_api_key:
            st.error("❌ 请输入 DashScope API Key")
        elif not query.strip():
            st.error("❌ 请输入产品构想")
        else:
            with st.spinner("🔍 正在进行品类洞察与发散分析..."):
                insights = generate_category_insights(query, dashscope_api_key, dashscope_model)
                if insights:
                    st.session_state.insight_data = insights
                    st.session_state.step = "insight"
                    # 清除旧的意图和示例数据，因为这是新的开始
                    st.session_state.intent_data = None
                    st.session_state.examples = None
                    st.session_state.user_selections = {}
                    st.session_state.confirmed_query = ""

    if st.session_state.step == "insight" and st.session_state.insight_data:
        st.markdown("---")
        st.header("💡 品类洞察与方向选择")
        
        insight = st.session_state.insight_data
        
        st.info(f"📈 市场背景: {insight.get('market_analysis', '暂无')}")
        
        if insight.get('is_broad'):
            st.warning("检测到您的输入较为宽泛，建议从以下细分方向中选择一个切入点：")
        
        # 细分方向选择 (单选)
        sub_cats = insight.get('sub_categories', [])
        sub_options = [item['name'] for item in sub_cats]
        selected_sub = None
        
        if sub_options:
            st.subheader("🎯 推荐细分方向 (建议选一个)")
            # 展示详细理由
            cols = st.columns(len(sub_cats))
            for idx, col in enumerate(cols):
                with col:
                    st.markdown(f"**{sub_cats[idx]['name']}**")
                    st.caption(sub_cats[idx]['reason'])
            
            selected_sub = st.radio("请选择一个方向:", ["如果不选，将使用默认宽泛搜索"] + sub_options, index=0)
            if selected_sub == "如果不选，将使用默认宽泛搜索":
                selected_sub = None
        
        # 排除项选择 (多选)
        exclusions = insight.get('potential_exclusions', [])
        selected_exclusions = []
        if exclusions:
            st.subheader("🚫 建议排除 (可多选)")
            # 使用 multiselect 替代 pills (兼容旧版本)
            selected_exclusions = st.multiselect(
                "选择您不希望包含的内容:",
                options=exclusions,
                default=[]
            )
            
        # 额外补充
        st.subheader("💬 补充需求")
        custom_feedback = st.text_input("还有其他具体要求吗？(自然语言输入)", placeholder="例如：但我希望价格在50美元以上，或者是针对女性用户的设计")
        
        if st.button("下一步：确认方向并获取示例 (将扣除10积分) ➡️", type="primary"):
            # 扣费检查
            user_id = st.session_state.user_info['id']
            res = user_manager.deduct_points(user_id, 10)
            if not res['success']:
                st.error(f"❌ 操作失败: {res['message']}。请联系管理员充值。")
                return # 终止
            
            # 更新 Session 中的积分
            st.session_state.user_info['points'] = res['new_points']
            st.success("✅ 积分扣除成功！开始执行任务...")
            
            # 保存用户选择
            st.session_state.user_selections = {
                "selected_sub": selected_sub,
                "selected_exclusions": selected_exclusions,
                "custom_feedback": custom_feedback
            }
            
            # 构造并保存 confirmed_query (用于后续深度研究)
            base_query = st.session_state.get("query_input", "")
            if not base_query:
                base_query = query
                
            refined_query = base_query
            if selected_sub:
                refined_query += f", 聚焦于细分方向: {selected_sub}"
            if selected_exclusions:
                excl_str = ", ".join(selected_exclusions)
                refined_query += f", 排除: {excl_str}"
            if custom_feedback:
                refined_query += f", 额外要求: {custom_feedback}"
            
            st.session_state.confirmed_query = refined_query
            
            # 生成 task_id 并记录
            new_task_id = str(uuid.uuid4())
            st.session_state.task_id = new_task_id
            user_manager.record_task(user_id, new_task_id, refined_query[:100] + "..." if len(refined_query)>100 else refined_query)

            st.session_state.step = "fetching_examples"
            st.rerun()

    # -------------------- Step 2: 获取示例 (自动触发) --------------------
    if st.session_state.step == "fetching_examples":
        # task_id 已在上面生成
        
        with st.status("正在综合意图并获取示例...", expanded=True) as status:
            st.write("🧠 正在综合您的选择与意图...")
            
            # 构造上下文传给 extract_user_intent
            insight_context = st.session_state.user_selections
            
            intent_res = extract_user_intent(
                st.session_state.get("query_input", query), 
                insight_context, 
                dashscope_api_key, 
                dashscope_model
            )
            
            if intent_res:
                st.session_state.intent_data = intent_res
                cat = intent_res['cat_data']['cat']
                mkt = intent_res['cat_data']['marketplace']
                exclude = intent_res['user_data']['exclude_cat']['filter_rule']
                st.write(f"✅ 意图确认: 品类=`{cat}`, 市场=`{mkt}`" + (f", 排除=`{exclude}`" if exclude else ""))
                
                st.write("📡 正在调用示例接口 (可能需要几分钟)...")
                user_data_partial = {
                    "task_id": st.session_state.task_id,
                    "exclude_cat": intent_res['user_data']['exclude_cat']
                }
                examples_res = get_representative_examples(intent_res['cat_data'], user_data_partial, status)
                
                if examples_res and 'example_asin_data' in examples_res:
                    st.session_state.examples = examples_res['example_asin_data']
                    st.session_state.step = "review"
                    status.update(label="✅ 示例获取完成", state="complete", expanded=False)
                    st.rerun()
                else:
                    st.error("❌ 未能获取到示例数据")
                    if st.button("重试"):
                        st.rerun()
            else:
                st.error("意图识别失败，请重试")
                st.stop()

    # -------------------- Step 3: 示例展示与确认 --------------------
    start_research = False
    
    if st.session_state.step == "review" and st.session_state.examples:
        st.markdown("---")
        st.subheader("🎯 意图确认 & 示例展示")
        
        # 展示意图详情
        intent = st.session_state.intent_data
        i_col1, i_col2, i_col3 = st.columns(3)
        i_col1.metric("品类 (Category)", intent['cat_data']['cat'])
        i_col2.metric("市场 (Marketplace)", intent['cat_data']['marketplace'])
        exclude_rule = intent['user_data']['exclude_cat']['filter_rule']
        i_col3.metric("排除规则 (Exclude)", exclude_rule if exclude_rule else "无")
        
        st.markdown("#### 🛍️ 示例产品")
        
        # 使用列展示示例
        # 假设最多展示 5 个
        examples_to_show = st.session_state.examples[:5]
        cols = st.columns(len(examples_to_show))
        for i, example in enumerate(examples_to_show):
            with cols[i]:
                img_url = example.get('imageUrl')
                # 处理可能无效的图片链接
                if img_url and img_url.startswith('http'):
                    st.image(img_url, use_column_width=True)
                else:
                    st.text("No Image")
                
                title = example.get('title', 'No Title')
                if len(title) > 60:
                    title = title[:60] + "..."
                
                st.markdown(f"**[{title}]({example.get('asinUrl', '#')})**")
                st.caption(f"ASIN: {example.get('asin')}")
        
        st.info("👆 请确认以上示例产品是否符合您的预期。如果符合，请点击下方按钮开始深度研究。如果不符合，请重新输入产品构想。")
 
        if st.button("🚀 确认并开始深度研究", type="primary", use_container_width=True):
            start_research = True

    # -------------------- 研究执行 (原有逻辑) --------------------
    if start_research:
        # 校验
        if not tavily_api_key:
            st.error("❌ 请输入 Tavily API Key")
            return
        if not dashscope_api_key:
            st.error("❌ 请输入 DashScope API Key")
            return
        
        # 优先使用确认过的详细 Query，否则回退到输入框内容
        current_query = st.session_state.get("confirmed_query", "")
        if not current_query:
            current_query = st.session_state.get("query_input", query)

        if not current_query or not current_query.strip():
            st.error("❌ 请输入产品构想")
            return

        try:
            # 使用已生成的 task_id，如果没有则生成新的（兼容直接运行的情况，虽然现在的流强制先获取示例）
            task_id = st.session_state.get("task_id")
            if not task_id:
                task_id = str(uuid.uuid4())
            
            # 构造 API 请求 Payload
            payload = {
                "task_id": task_id,
                "query": current_query,
                "dashscope_api_key": dashscope_api_key,
                "tavily_api_key": tavily_api_key,
                "dashscope_model": dashscope_model,
                "max_reflections": max_reflections,
                "max_search_results": max_search_results,
                "max_content_length": max_content_length,
                "output_dir": output_dir
            }
            
            # API 地址
            api_url = "http://10.65.209.217:7777/api/research"
            
            # st.info(f"正在连接后端服务: {api_url} ...")
            st.info(f"正在启动深度研究服务")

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
                        file_name=f"deep_search_report_{current_query[:20]}.md",
                        mime="text/markdown",
                    )

        except requests.exceptions.ConnectionError:
            st.error("❌ 无法连接到后端服务，请确认 app8888.py 是否已启动。")
        except Exception as e:
            st.error(f"❌ 发生未知错误：{str(e)}")
            st.exception(e)

def main():
    # -------------------- 页面配置 --------------------
    st.set_page_config(
        page_title="产品创新智能体系统",
        page_icon="🔍",
        layout="wide",
    )
    
    # 初始化 UserManager
    user_manager = UserManager()
    # 自动生成 Mock 数据
    user_manager.create_mock_users()

    # -------------------- Session State 初始化 (Global) --------------------
    if "user_info" not in st.session_state:
        st.session_state.user_info = None

    # -------------------- 登录检查 --------------------
    if not st.session_state.user_info:
        login_page(user_manager)
        return # 阻止后续渲染

    # -------------------- 侧边栏配置 --------------------
    try:
        default_config = load_config()
        has_config_file = True
    except Exception as e:
        default_config = None
        has_config_file = False

    with st.sidebar:
        # 用户信息
        st.info(f"👤 欢迎, **{st.session_state.user_info['username']}**")
        st.metric("剩余积分", st.session_state.user_info['points'])
        if st.button("退出登录"):
            st.session_state.user_info = None
            st.rerun()
            
        st.markdown("---")
        
        # 页面导航
        page_options = ["产品研究", "历史记录"]
        if st.session_state.user_info.get("is_admin"):
            page_options.append("后台管理")
        
        # 确保 session_state 中有值且在选项中
        if "page_selection" not in st.session_state:
            st.session_state.page_selection = "产品研究"
        # 如果当前选择不在可选列表中（例如刚注销管理员账号切回普通用户），重置为默认
        if st.session_state.page_selection not in page_options:
            st.session_state.page_selection = "产品研究"
            
        selected_page = st.radio("功能导航", page_options, key="page_selection")
        
        st.markdown("---")
        st.header("⚙️ 配置")

        # --- API 密钥 ---
        st.subheader("API密钥")
        dashscope_api_key = st.text_input(
            "DashScope API Key",
            value=os.getenv("DASHSCOPE_API_KEY", "") or (default_config.dashscope_api_key if has_config_file else ""),
            type="password",
            help="从.env文件自动读取，或手动输入",
        )
        dashscope_model = st.text_input(
            "DashScope 模型名称",
            value=os.getenv("QWEN_PLUS_MODEL", "qwen-plus") or (default_config.dashscope_model if has_config_file else "qwen-plus"),
            help="例如：qwen-plus, qwen-max",
        )
        tavily_api_key = st.text_input(
            "Tavily API Key",
            value=os.getenv("TAVILY_API_KEY", "") or (default_config.tavily_api_key if has_config_file else ""),
            type="password",
            help="从.env文件自动读取，或手动输入",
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

    # -------------------- 页面路由 --------------------
    if selected_page == "产品研究":
        research_page(dashscope_api_key, dashscope_model, tavily_api_key, max_reflections, max_search_results, max_content_length, output_dir, user_manager)
    elif selected_page == "历史记录":
        history_page(user_manager, st.session_state.user_info['id'])
    elif selected_page == "后台管理":
        admin_page(user_manager)

if __name__ == "__main__":
    main()
