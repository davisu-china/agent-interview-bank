"""把 answers.json 转成网站用的 interviews.json：加 URL slug，Markdown 预渲染成 HTML。
用法：python3 build_site_data.py answers.json out.json"""
import json, sys, re
from markdown_it import MarkdownIt
md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")
MOD = {"m01": ("agent-core", "ReAct、规划、反思、多 Agent：Agent 是怎么想、怎么干活的"),
       "m02": ("tools-protocols", "Function Calling、MCP、Skill 与结构化输出"),
       "m03": ("memory-context", "记忆系统、上下文管理与 Prompt 设计"),
       "m04": ("rag", "从切分、Embedding 到重排、GraphRAG 的完整检索链路"),
       "m05": ("eval-safety", "怎么评估效果，怎么防注入、管权限"),
       "m06": ("engineering", "LangChain / LangGraph 等框架，以及流式、并发、成本、缓存、可观测"),
       "m07": ("llm-basics", "Transformer、位置编码、分词、采样、推理模型与多模态"),
       "m08": ("finetune-deploy", "LoRA 微调、训练数据、强化学习对齐与推理加速"),
       "m09": ("practice", "系统设计、手写代码、项目深挖与开放题")}
PT = {"m01_p01": "react", "m01_p02": "planning", "m01_p03": "reflection", "m01_p04": "agent-vs-workflow", "m01_p05": "multi-agent", "m01_p06": "concepts",
      "m02_p01": "function-calling", "m02_p02": "mcp", "m02_p03": "skills", "m02_p04": "structured-output",
      "m03_p01": "memory", "m03_p02": "context", "m03_p03": "prompt",
      "m04_p01": "pipeline", "m04_p02": "chunking", "m04_p03": "embedding", "m04_p04": "vector-db", "m04_p05": "hybrid-search", "m04_p06": "rerank", "m04_p07": "query-rewrite", "m04_p08": "graphrag", "m04_p09": "hallucination",
      "m05_p01": "evaluation", "m05_p02": "prompt-injection", "m05_p03": "permissions-sandbox",
      "m06_p01": "langchain", "m06_p02": "langgraph", "m06_p03": "frameworks", "m06_p04": "streaming", "m06_p05": "concurrency", "m06_p06": "latency-cost", "m06_p07": "caching", "m06_p08": "observability", "m06_p09": "coding-agents",
      "m07_p01": "transformer", "m07_p02": "positional-encoding", "m07_p03": "tokenizer", "m07_p04": "decoding", "m07_p05": "reasoning", "m07_p06": "multimodal", "m07_p07": "model-selection",
      "m08_p01": "finetuning", "m08_p02": "training-data", "m08_p03": "rl-alignment", "m08_p04": "inference",
      "m09_p01": "system-design", "m09_p02": "coding", "m09_p03": "project-deep-dive", "m09_p04": "open-questions"}
def block(s): return md.render(s.strip()).strip()
def inline(s):
    h = block(s)
    return h[3:-4] if h.startswith("<p>") and h.endswith("</p>") and h.count("<p>") == 1 else h
def plain(s): return re.sub(r"\s+", " ", re.sub(r"[`*]", "", s)).strip()
src = json.load(open(sys.argv[1], encoding="utf-8"))
out, nq = [], 0
for m in src:
    mid = m["points"][0]["id"][:3]
    slug, desc = MOD[mid]
    pts = []
    for p in m["points"]:
        qs = []
        for q in p["questions"]:
            qs.append({"question": q["question"].strip(), "tldr": plain(q["tldr"]), "tldrHtml": inline(q["tldr"]),
                       "detailHtml": block(q["detail"]), "followupsHtml": block(q["followups"]) if q["followups"].strip() else "",
                       "pitfallsHtml": inline(q["pitfalls"]) if q["pitfalls"].strip() else "",
                       "companies": [c for c in q.get("companies", []) if c and c not in ("未知", "mb")][:5]})
        nq += len(qs)
        pts.append({"slug": PT[p["id"]], "name": p["point"], "intro": plain(p["intro"]), "questions": qs})
    out.append({"slug": slug, "name": m["module"], "description": desc, "points": pts})
assert len({p["slug"] for m in out for p in m["points"]}) == 49
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("modules", len(out), "points", sum(len(m["points"]) for m in out), "questions", nq)
