# 四大名著知识图谱

四部古典小说的原文、人物词典和人物关系图谱项目。

## 目录

- pipeline 原文切段、人物识别、规则抽取和模型抽取
- 词典 人物名称和别名
- 原文 原始章节文本
- 语料 清洗后的章节段落
- 图谱 三元组和导入文件
- 数据 可公开的图谱快照和清洗报告
- serve Docker Compose 部署文件
- 云端首页更新 网页静态资源
- 根目录 Python 文件 网页服务、审查队列和 Neo4j 操作

## 本地运行

需要 Python 3.11 或更高版本、Java 17 和 Neo4j 5.x。

1. 复制 .env.example 为 .env
2. 设置 KG_SOURCE_PATH、Neo4j 密码和端口
3. 运行 python -X utf8 start.py --source .

DeepSeek 抽取只在需要时运行。使用环境变量 LLM_API_KEY 和 LLM_BASE_URL，不要把真实密钥写进文件或提交到 GitHub。

## 协作方式

每个人从 main 创建个人分支，完成后提交 Pull Request。不要直接向 main 推送。涉及人物词典、关系规则和图谱导入的修改，需要附带测试或原文段号。

    git switch -c feature/你的任务
    git add .
    git commit -m "说明本次修改"
    git push -u origin feature/你的任务

## 数据说明

原文来自公版文本。图谱中的关系保留原文段号和引文。人工审查结果、账号数据、运行日志和临时快照不放入仓库。
