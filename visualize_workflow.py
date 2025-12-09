import sys
import os

# 将 src 添加到 python 路径，以便可以导入模块
sys.path.append(os.path.join(os.path.dirname(__file__), 'src'))

try:
    from src.graph.graph_builder import create_research_graph
except ImportError as e:
    print(f"Import Error: {e}")
    # 尝试直接从当前目录导入，如果脚本在 src 下（但我们计划放在根目录）
    # 这里主要处理路径问题
    sys.exit(1)

def generate_graph_html():
    try:
        # 创建图
        graph = create_research_graph()
        
        # 获取 mermaid 定义
        # 注意：需要安装 langgraph
        mermaid_code = graph.get_graph().draw_mermaid()
        
        html_content = f"""
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Product Innovation Agent Workflow</title>
    <script type="module">
      import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs';
      mermaid.initialize({{ 
        startOnLoad: true,
        theme: 'default',
        flowchart: {{
            useMaxWidth: false,
            htmlLabels: true
        }}
      }});
    </script>
    <style>
        body {{
            font-family: Arial, sans-serif;
            margin: 20px;
            background-color: #f5f5f5;
        }}
        .container {{
            max-width: 1200px;
            margin: 0 auto;
            background-color: white;
            padding: 20px;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }}
        h1 {{
            text-align: center;
            color: #333;
        }}
        .mermaid {{
            display: flex;
            justify-content: center;
            margin-top: 20px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>Product Innovation Agent 工作流图</h1>
        <div class="mermaid">
        {mermaid_code}
        </div>
        <div style="margin-top: 20px; padding: 10px; background-color: #eef; border-radius: 4px;">
            <h3>图例说明：</h3>
            <ul>
                <li><strong>structure</strong>: 生成报告大纲结构</li>
                <li><strong>search</strong>: 针对段落进行搜索</li>
                <li><strong>summary</strong>: 总结搜索内容</li>
                <li><strong>reflect</strong>: 反思并补充搜索</li>
                <li><strong>reflect_summary</strong>: 总结反思后的内容</li>
                <li><strong>next_paragraph</strong>: 处理下一个段落</li>
                <li><strong>format</strong>: 格式化最终报告</li>
            </ul>
        </div>
    </div>
</body>
</html>
        """
        
        output_file = "workflow_graph.html"
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(html_content)
        
        print(f"成功生成工作流图：{os.path.abspath(output_file)}")
        
    except Exception as e:
        print(f"生成图表时出错: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    generate_graph_html()
