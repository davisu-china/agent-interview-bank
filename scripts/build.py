#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并 raw/*.jsonl -> 去重 -> 生成题库仓库内容（out/）。"""
import collections
import glob
import json
import os
import re
import sys
import unicodedata

RAW = "/dev/shm/aiq/raw"
OUT = "/dev/shm/aiq/out"

CATS = [
    ("agent", "Agent 基础与架构", "ReAct、规划、反思、工具调用、多 Agent 协作"),
    ("rag", "RAG 检索增强", "切分、检索、重排、评估、幻觉处理"),
    ("mcp_tools", "MCP 与工具协议", "MCP、Function Calling、工具设计"),
    ("context_prompt", "上下文工程与 Prompt", "提示词设计、上下文压缩、窗口管理"),
    ("memory", "记忆", "长短期记忆、记忆检索与更新"),
    ("llm_basics", "LLM 基础与推理", "Transformer、解码、推理参数、推理优化"),
    ("finetune", "微调与训练", "LoRA、数据构造、训练细节"),
    ("eval", "评估", "Agent / RAG / 模型效果怎么评测"),
    ("safety", "安全", "提示词注入、越狱、权限与合规"),
    ("engineering", "工程落地", "框架选型、并发、成本、延迟、可观测"),
    ("system_design", "系统设计", "开放式方案设计题"),
    ("coding", "手写代码", "与该岗位相关的编码题"),
    ("project", "项目深挖", "围绕简历项目的追问"),
    ("behavioral", "行为与综合", "职业规划、协作、反问"),
    ("other", "其他", "未归类"),
]
CAT_KEYS = [c[0] for c in CATS]
FIELDS = ["question", "category", "kind", "company", "role", "round", "date", "source", "source_path", "source_url"]


ALIAS = {
    "mt": "美团", "pdd": "拼多多", "byd": "比亚迪", "baidu": "百度", "ant": "蚂蚁集团", "liantong": "中国联通",
    "淘天": "阿里巴巴", "淘天集团": "阿里巴巴", "阿里国际": "阿里巴巴", "阿里控股": "阿里巴巴", "高德": "阿里巴巴",
    "蚂蚁国际": "蚂蚁集团", "术锐(上海)科技有限公司": "术锐", "字节": "字节跳动", "阿里": "阿里巴巴", "蚂蚁": "蚂蚁集团",
}


def company_group(c):
    """把公司名归到集团级别：去掉括号里的业务线，套用别名表。"""
    c = c.strip()
    if not c:
        return ""
    if c in ALIAS:
        return ALIAS[c]
    base = re.sub(r"[（(].*?[)）]", "", c).strip()
    return ALIAS.get(base, base or c)


def norm(q):
    s = unicodedata.normalize("NFKC", q).lower()
    s = re.sub(r"^\s*(q\s*\d+|第?\s*\d+\s*[题问.、):：]|[\d]+[.、)）]|[-*•·]+|[（(]\d+[)）])\s*", "", s)
    s = re.sub(r"[\s\W_]+", "", s, flags=re.UNICODE)
    return s


def bigrams(s):
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}


def load():
    rows, bad = [], collections.Counter()
    for fp in sorted(glob.glob(os.path.join(RAW, "*.jsonl"))):
        for ln, line in enumerate(open(fp, encoding="utf-8"), 1):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                bad[os.path.basename(fp) + ":invalid_json"] += 1
                continue
            r = {k: str(d.get(k, "") or "").strip() for k in FIELDS}
            r["question"] = re.sub(r"\s+", " ", r["question"])
            # 脱离上下文看不懂的短追问，补上它所属的主问题
            parent = re.sub(r"\s+", " ", str(d.get("parent_question", "") or "").strip())
            if parent and len(norm(r["question"])) < 14:
                r["question"] = "%s（追问自：%s）" % (r["question"], parent[:80])
            # 产品版本资讯式的条目面试价值低，不收
            if "17-ai-coding-tools" in r["source_path"] and r["category"] == "other":
                bad[os.path.basename(fp) + ":product_news_skipped"] += 1
                continue
            if len(norm(r["question"])) < 4 or len(r["question"]) > 600:
                bad[os.path.basename(fp) + ":too_short_or_long"] += 1
                continue
            if r["category"] not in CAT_KEYS:
                r["category"] = "other"
            if r["kind"] not in ("real_interview", "curated"):
                r["kind"] = "curated"
            if not r["source"]:
                bad[os.path.basename(fp) + ":no_source"] += 1
                continue
            r["_file"] = os.path.basename(fp)
            rows.append(r)
    return rows, bad


def is_followup(q):
    return "（追问自：" in q or q.startswith("【")


def dedupe(rows):
    """先按规范化文本精确合并，再跨类别按字符二元组 Jaccard>=0.6 合并近似问法（追问不参与近似合并）。"""
    groups = collections.OrderedDict()
    for r in rows:
        groups.setdefault(norm(r["question"]), []).append(r)
    items = [{"key": k, "rows": rs, "bg": bigrams(k), "fu": is_followup(rs[0]["question"])} for k, rs in groups.items()]
    items.sort(key=lambda x: -len(x["rows"]))
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    inv = collections.defaultdict(list)
    for i, it in enumerate(items):
        if it["fu"] or len(it["key"]) < 8:
            continue
        for g in it["bg"]:
            inv[g].append(i)
    merged_total = 0
    for i, it in enumerate(items):
        if it["fu"] or len(it["key"]) < 8:
            continue
        cand = collections.Counter()
        for g in it["bg"]:
            bucket = inv[g]
            if len(bucket) > 300:          # 太常见的二元组只用于算相似度，不用于找候选
                continue
            for j in bucket:
                if j < i:
                    cand[j] += 1
        for j, c in cand.items():
            if c < 3:
                continue
            other = items[j]
            inter = len(it["bg"] & other["bg"])
            if inter / (len(it["bg"]) + len(other["bg"]) - inter) >= 0.6:
                x, y = find(i), find(j)
                if x != y:
                    parent[max(x, y)] = min(x, y)
                    merged_total += 1
    clusters = collections.OrderedDict()
    for i, it in enumerate(items):
        clusters.setdefault(find(i), []).append(it)
    out = []
    for cluster in clusters.values():
        rs = [r for it in cluster for r in it["rows"]]
        cat = collections.Counter(r["category"] for r in rs if r["category"] != "other").most_common(1)
        cat = cat[0][0] if cat else "other"
        texts = collections.Counter(r["question"] for r in rs)
        rep = sorted(texts.items(), key=lambda kv: (-kv[1], len(kv[0])))[0][0]
        srcs = collections.OrderedDict()
        for r in rs:
            srcs.setdefault(r["source"], r)
        companies = sorted({company_group(c) for r in rs for c in re.split(r"[/、,，]", r["company"]) if c.strip()})
        out.append({
            "question": rep,
            "category": cat,
            "source_count": len(srcs),
            "mention_count": len(rs),
            "real_interview_count": sum(1 for r in rs if r["kind"] == "real_interview"),
            "companies": companies,
            "sources": [{"source": sname, "url": r["source_url"], "path": r["source_path"]} for sname, r in srcs.items()],
            "variants": [t for t, _ in texts.most_common() if t != rep][:5],
        })
    order = {k: i for i, k in enumerate(CAT_KEYS)}
    out.sort(key=lambda q: order[q["category"]])
    return out, merged_total


TOPICS = [
    ("ReAct / 推理-行动循环", r"\breact\b|推理.{0,4}行动|thought.{0,10}action"),
    ("任务规划与拆解（Plan-and-Execute 等）", r"plan.{0,6}execut|任务(规划|拆解|分解)|规划(能力|模块|器)|planner|replan"),
    ("反思与自我纠错", r"反思|reflexion|reflection|自我(纠错|修正|反省)|self.?refine"),
    ("多 Agent 协作", r"多\s*agent|多智能体|multi.?agent|supervisor|agent\s*之间|a2a\b"),
    ("Function Calling / 工具调用", r"function\s*call|tool\s*(call|use)|工具调用|调用工具|函数调用"),
    ("MCP 协议", r"\bmcp\b|model context protocol"),
    ("Skill / 插件机制", r"\bskills?\b|插件"),
    ("记忆（长短期）", r"记忆|\bmemory\b|长期记|短期记"),
    ("上下文管理与压缩", r"上下文(窗口|长度|管理|压缩|工程|爆|溢出|超)|context\s*(window|engineering|compress)|token\s*(超|限制|上限)"),
    ("Prompt 设计与优化", r"prompt|提示词"),
    ("RAG 整体流程", r"\brag\b|检索增强"),
    ("文档切分（Chunking）", r"chunk|切分|分块|切片"),
    ("Embedding 与向量模型", r"embedding|向量模型|向量化|嵌入模型|\bbge\b"),
    ("向量数据库与索引（HNSW 等）", r"向量(数据)?库|milvus|faiss|hnsw|\bivf\b|pgvector|chroma|qdrant"),
    ("混合检索 / BM25", r"混合检索|hybrid\s*search|\bbm25\b|关键词检索|稀疏检索|多路召回"),
    ("重排（Rerank）", r"rerank|重排|精排|cross.?encoder"),
    ("Query 改写 / HyDE", r"query\s*(改写|rewrite|扩展)|查询改写|问题改写|\bhyde\b|query\s*重写"),
    ("GraphRAG / 知识图谱", r"graphrag|知识图谱|图谱"),
    ("幻觉及其缓解", r"幻觉|hallucinat"),
    ("RAG / Agent 评估", r"评估|评测|\beval|ragas|benchmark|指标|准确率"),
    ("LangChain", r"langchain"),
    ("LangGraph / 状态机编排", r"langgraph|状态机|state\s*graph|checkpoint"),
    ("其他框架（LlamaIndex、AutoGen、CrewAI、Dify 等）", r"llamaindex|autogen|crewai|dify|coze|扣子|semantic kernel|spring\s*ai|eino"),
    ("Agent 与 Workflow 的取舍", r"workflow|工作流"),
    ("流式输出 / SSE", r"流式|\bsse\b|stream"),
    ("并发、异步与限流", r"并发|异步|限流|队列|qps|高可用|熔断|降级"),
    ("延迟与成本优化", r"延迟|时延|耗时|响应(时间|速度)|成本|省\s*token|token\s*(消耗|成本)|首字|ttft"),
    ("缓存（语义缓存、Prompt Cache、KV Cache）", r"缓存|\bcache\b"),
    ("可观测性与调试", r"可观测|trace|链路追踪|日志|监控|langsmith|langfuse|排查|定位问题"),
    ("安全：提示词注入与越狱", r"注入|injection|越狱|jailbreak|护栏|guardrail"),
    ("权限、沙箱与人在回路", r"权限|沙箱|sandbox|human.?in.?the.?loop|人工(审核|确认|介入)|审批"),
    ("结构化输出 / JSON 稳定性", r"结构化输出|json|schema|格式(不稳定|错误|约束)|structured output"),
    ("Transformer 结构与注意力", r"transformer|注意力|attention|self.?attention|多头"),
    ("位置编码（RoPE 等）", r"位置编码|rope\b|positional"),
    ("分词（BPE 等）", r"分词|tokeniz|\bbpe\b|wordpiece|sentencepiece"),
    ("解码与采样（temperature、top-p）", r"temperature|温度|top.?p|top.?k|采样|beam\s*search|解码策略"),
    ("微调（LoRA / QLoRA / PEFT）", r"lora|微调|fine.?tun|peft|p.?tuning|adapter"),
    ("训练数据构造与标注", r"数据(集|构造|清洗|标注|合成|增强)|训练数据|样本"),
    ("推理加速与部署（vLLM、量化）", r"vllm|量化|quantiz|推理(加速|优化|框架|部署)|tensorrt|\btgi\b|ollama|部署"),
    ("模型选型与对比", r"模型选型|选(哪个|什么)模型|为什么(选|用)|对比.{0,8}模型|开源模型|闭源"),
    ("强化学习 / 对齐（RLHF、DPO、PPO）", r"强化学习|rlhf|\bdpo\b|\bppo\b|奖励|对齐|alignment"),
    ("多模态", r"多模态|vlm|视觉|图文|multimodal|\bclip\b"),
    ("推理模型与思维链（CoT）", r"思维链|\bcot\b|chain.?of.?thought|推理模型|thinking|deepseek.?r1|o1\b"),
    ("AI 编程工具与 Coding Agent", r"cursor|claude\s*code|copilot|codex|ai\s*(编程|coding|写代码)|vibe\s*coding|coding\s*agent"),
    ("项目深挖：难点、亮点与取舍", r"项目|难点|亮点|最大的(挑战|困难)|遇到(的|过)?.{0,6}(问题|困难|坑)"),
    ("系统设计题", r"设计一个|如何设计|怎么设计|系统设计|架构设计|design\s+a"),
    ("手写代码 / 算法题", r"手撕|手写|leetcode|算法题|代码题|写一个|实现一个"),
    ("后端基础（数据库、Redis、MQ）", r"mysql|redis|kafka|消息队列|数据库|索引|事务|\bmq\b"),
    ("开放题：对 Agent 未来和行业的看法", r"怎么看|如何看待|你觉得|未来|趋势|职业规划|为什么(想)?(做|来|选择)"),
]


def topic_stats(rows):
    comp = [(n, re.compile(p, re.I)) for n, p in TOPICS]
    real = [r for r in rows if r["kind"] == "real_interview"]
    sess_all = {(r["source_url"] or r["source"] + r["source_path"], r["company"], r["role"], r["round"], r["date"]) for r in real}
    res = []
    for name, rx in comp:
        sess, cos, ex, n_real, n_all = set(), set(), collections.OrderedDict(), 0, 0
        for r in rows:
            if not rx.search(r["question"]):
                continue
            n_all += 1
            if r["kind"] != "real_interview":
                continue
            n_real += 1
            sess.add((r["source_url"] or r["source"] + r["source_path"], r["company"], r["role"], r["round"], r["date"]))
            for c in re.split(r"[/、,，]", r["company"]):
                if c.strip():
                    cos.add(company_group(c))
            if len(r["question"]) <= 70 and not is_followup(r["question"]):
                ex.setdefault(r["question"], r)
        res.append({"topic": name, "sessions": len(sess), "companies": len(cos), "real_questions": n_real, "all_questions": n_all,
                    "examples": [(q, r["company"], r["source_url"]) for q, r in list(ex.items())[:4]]})
    res.sort(key=lambda t: (-t["sessions"], -t["real_questions"]))
    return res, len(sess_all)


def md_escape(s):
    return s.replace("|", "\\|").replace("\n", " ")


def src_links(q, limit=4):
    parts = []
    for s in q["sources"][:limit]:
        name = s["source"].split("/")[-1] if "/" in s["source"] else s["source"]
        parts.append("[%s](%s)" % (name, s["url"]) if s["url"] else name)
    more = len(q["sources"]) - limit
    return "、".join(parts) + (" 等 %d 处" % len(q["sources"]) if more > 0 else "")


def main():
    rows, bad = load()
    if not rows:
        sys.exit("no rows")
    qs, merged = dedupe(rows)
    os.makedirs(OUT + "/questions", exist_ok=True)
    os.makedirs(OUT + "/interviews", exist_ok=True)
    os.makedirs(OUT + "/data", exist_ok=True)

    # ---- data ----
    with open(OUT + "/data/questions.jsonl", "w", encoding="utf-8") as f:
        for q in qs:
            f.write(json.dumps(q, ensure_ascii=False) + "\n")
    with open(OUT + "/data/raw.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({k: r[k] for k in FIELDS}, ensure_ascii=False) + "\n")

    # ---- questions/<cat>.md ----
    cat_stats = {}
    for key, title, desc in CATS:
        lst = [q for q in qs if q["category"] == key]
        if not lst:
            continue
        lst.sort(key=lambda q: (-q["source_count"], -q["real_interview_count"], -q["mention_count"], q["question"]))
        cat_stats[key] = (title, len(lst), sum(1 for q in lst if q["source_count"] >= 2))
        with open("%s/questions/%s.md" % (OUT, key), "w", encoding="utf-8") as f:
            f.write("# %s\n\n%s。共 %d 题，其中 %d 题在 2 个及以上独立来源出现。\n\n" % (title, desc, len(lst), cat_stats[key][2]))
            f.write("「来源数」是出现该题的独立来源个数，越高越值得优先准备；「面经」是它在真实面试记录里出现的次数。\n\n")
            hot = [q for q in lst if q["source_count"] >= 2]
            rest = [q for q in lst if q["source_count"] < 2]
            if hot:
                f.write("## 高频题（2 个及以上来源）\n\n| # | 题目 | 来源数 | 面经 | 公司 | 出处 |\n|---|---|---|---|---|---|\n")
                for i, q in enumerate(hot, 1):
                    f.write("| %d | %s | %d | %d | %s | %s |\n" % (i, md_escape(q["question"]), q["source_count"], q["real_interview_count"], md_escape("、".join(q["companies"][:5])), src_links(q)))
                f.write("\n")
            if rest:
                f.write("## 其余题目（单一来源）\n\n")
                real = [q for q in rest if q["real_interview_count"]]
                cur = [q for q in rest if not q["real_interview_count"]]
                if real:
                    f.write("### 出自真实面经\n\n")
                    for q in real:
                        co = "（%s）" % "、".join(q["companies"][:3]) if q["companies"] else ""
                        f.write("- %s%s — %s\n" % (q["question"], co, src_links(q, 1)))
                    f.write("\n")
                if cur:
                    f.write("### 出自题库整理\n\n")
                    for q in cur:
                        f.write("- %s — %s\n" % (q["question"], src_links(q, 1)))
                    f.write("\n")

    # ---- interviews/by-company.md ----
    real_rows = [r for r in rows if r["kind"] == "real_interview"]
    by_co = collections.defaultdict(lambda: collections.OrderedDict())
    for r in real_rows:
        co = company_group(r["company"]) or "未标明公司"
        unit = r["company"] if r["company"] and r["company"] != co else ""
        key = (r["source_url"] or r["source"] + r["source_path"], unit, r["role"], r["round"], r["date"])
        by_co[co].setdefault(key, []).append(r)
    co_order = sorted(by_co, key=lambda c: (c == "未标明公司", -sum(len(v) for v in by_co[c].values()), c))
    with open(OUT + "/interviews/by-company.md", "w", encoding="utf-8") as f:
        f.write("# 真实面经（按公司）\n\n共 %d 道题，来自 %d 场面试记录，涉及 %d 家公司。公司、岗位、轮次、时间均按原帖填写，原帖没写的留空。\n\n" % (
            len(real_rows), sum(len(v) for v in by_co.values()), len([c for c in by_co if c != "未标明公司"])))
        f.write("## 目录\n\n" + "\n".join("- %s（%d 题）" % (c, sum(len(v) for v in by_co[c].values())) for c in co_order) + "\n\n")
        for co in co_order:
            f.write("## %s\n\n" % co)
            for (url, unit, role, rnd, date), rs in by_co[co].items():
                meta = " · ".join(x for x in (unit, role, rnd, date) if x) or "未标明岗位与轮次"
                src = rs[0]
                link = "[%s](%s)" % (md_escape(src["source_path"] or src["source"]), src["source_url"]) if src["source_url"] else src["source"]
                f.write("### %s\n\n来源：%s\n\n" % (meta, link))
                for r in rs:
                    f.write("- %s\n" % r["question"])
                f.write("\n")

    # ---- 重点考点 ----
    topics, n_sess = topic_stats(rows)
    with open(OUT + "/重点考点.md", "w", encoding="utf-8") as f:
        f.write("# 重点考点（按真实面经里的出现频次）\n\n")
        f.write("统计口径：只看标为真实面经的题目，共 %d 场面试记录。一场面试里只要有一道题命中某考点的关键词，就算这场面试考了它。\n\n" % n_sess)
        f.write("这是关键词匹配的结果，不是人工判定：一道题可以命中多个考点，表述特殊的题会漏掉。它适合用来排复习优先级，不适合当作精确统计。\n\n")
        f.write("| 排名 | 考点 | 出现场次 | 占比 | 涉及公司数 | 面经题数 | 全库题数 |\n|---|---|---|---|---|---|---|\n")
        for i, t in enumerate(topics, 1):
            f.write("| %d | %s | %d | %.0f%% | %d | %d | %d |\n" % (i, t["topic"], t["sessions"], 100.0 * t["sessions"] / max(n_sess, 1), t["companies"], t["real_questions"], t["all_questions"]))
        f.write("\n## 各考点的面经原题示例\n\n")
        for t in topics:
            if not t["examples"]:
                continue
            f.write("### %s\n\n" % t["topic"])
            for q, co, url in t["examples"]:
                tail = "（%s）" % co if co else ""
                f.write("- %s%s%s\n" % (q, tail, " — [来源](%s)" % url if url else ""))
            f.write("\n")

    # ---- stats for README ----
    src_stats = collections.OrderedDict()
    for r in rows:
        s = src_stats.setdefault(r["source"], {"n": 0, "real": 0})
        s["n"] += 1
        s["real"] += r["kind"] == "real_interview"
    stats = {
        "raw_rows": len(rows), "unique_questions": len(qs), "fuzzy_merged": merged,
        "real_rows": len(real_rows), "companies": len([c for c in by_co if c != "未标明公司"]),
        "interview_sessions": sum(len(v) for v in by_co.values()),
        "hot_questions": sum(1 for q in qs if q["source_count"] >= 2),
        "cat_stats": cat_stats, "src_stats": src_stats, "rejected": dict(bad),
        "top": [(q["question"], q["category"], q["source_count"], q["real_interview_count"]) for q in sorted(qs, key=lambda q: (-q["source_count"], -q["real_interview_count"]))[:40]],
        "top_companies": [(c, sum(len(v) for v in by_co[c].values())) for c in co_order[:25]],
        "topics": [(t["topic"], t["sessions"], t["companies"]) for t in topics[:25]], "n_sessions": n_sess,
    }
    json.dump(stats, open("/dev/shm/aiq/stats.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k not in ("top", "src_stats", "cat_stats", "top_companies", "topics")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
