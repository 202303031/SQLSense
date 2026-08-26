import sys
import os
import asyncio
import json
import uuid
import argparse
from datetime import datetime

# Add root to pythonpath
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.agent.graph import graph
from backend.db.database import AsyncSessionLocal
from sqlalchemy import text

async def setup_mock_db(problems):
    async with AsyncSessionLocal() as db:
        for p in problems:
            schema_name = f"eval_{p['id']}"
            await db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema_name}"))
            
            # Setup role
            role_name = f"{schema_name}_ro"
            role_exists = await db.execute(text(f"SELECT 1 FROM pg_roles WHERE rolname='{role_name}'"))
            if not role_exists.scalar():
                await db.execute(text(f"CREATE ROLE {role_name} NOLOGIN"))
            await db.execute(text(f"GRANT USAGE ON SCHEMA {schema_name} TO {role_name}"))
            await db.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema_name} TO {role_name}"))
            await db.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema_name} GRANT SELECT ON TABLES TO {role_name}"))

            # Create tables
            ddl_blocks = []
            for t in p["schema"]["tables"]:
                cols = [f"{c['name']} {c['type']}" for c in t["columns"]]
                await db.execute(text(f"CREATE TABLE IF NOT EXISTS {schema_name}.{t['name']} ({', '.join(cols)})"))
                ddl_blocks.append(f"CREATE TABLE {t['name']} ({', '.join(cols)});")
            
            # We skip inserting into table_embeddings and just mock the DDL context in state for now
            # since pgvector embeddings require litellm/sentence-transformers setup per table.
            p["_ddl_context"] = "\n\n".join(ddl_blocks)
            p["_schema_name"] = schema_name
            p["_relevant_tables"] = [t["name"] for t in p["schema"]["tables"]]
            
        await db.commit()

async def evaluate(model: str):
    problems_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "practice", "problems.json")
    with open(problems_path, "r") as f:
        problems = json.load(f)
        
    await setup_mock_db(problems)
    
    
    state_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_state.json")
    if os.path.exists(state_file):
        with open(state_file, "r") as f:
            state_data = json.load(f)
            if state_data.get("model") == model:
                processed_ids = set(state_data.get("processed_ids", []))
                passed = state_data.get("passed", 0)
                recovered = state_data.get("recovered", 0)
                latencies = state_data.get("latencies", [])
                total_tokens = state_data.get("total_tokens", 0)
                total_cost = state_data.get("total_cost", 0.0)
                total = state_data.get("total", 0)
                print(f"Resuming evaluation for {model}. Already processed {len(processed_ids)} problems.")
            else:
                processed_ids, passed, recovered, latencies, total_tokens, total_cost, total = set(), 0, 0, [], 0, 0.0, 0
    else:
        processed_ids, passed, recovered, latencies, total_tokens, total_cost, total = set(), 0, 0, [], 0, 0.0, 0
    
    for p in problems:
        if p["id"] in processed_ids:
            continue
            
        print(f"Evaluating: {p['title']}")
        # For evaluation, we bypass 'understand' and inject relevant_tables directly
        # Wait, if we use graph.invoke, it starts at entry point 'understand'.
        # We can just let 'understand' run if we mock the embedding, OR we can just test the whole graph.
        # But 'understand' relies on `TableEmbedding`. Let's just override the entry point logic or 
        # monkeypatch get_table_ddl. Actually, easier: we pass DDL in state and check it in generate.
        
        # To avoid monkeypatching, let's just let it run. But wait, `understand` will find 0 tables.
        # So we'll skip `understand` and start at `generate` using `stream()`
        
        initial_state = {
            "question": p["prompt"],
            "datasource_id": "eval",
            "schema_name": p["_schema_name"],
            "relevant_tables": p["_relevant_tables"],
            "ddl_context": p["_ddl_context"],
            "trace_id": str(uuid.uuid4())
        }
        
        # We can't start graph midway easily without redefining it, but wait, `graph` starts at `understand`.
        # Let's just monkeypatch understand for the eval.
        from backend.agent import nodes
        async def mock_understand(state):
            return {"relevant_tables": p["_relevant_tables"], "ddl_context": p["_ddl_context"]}
        
        # Replace the function temporarily in the compiled graph? No, langgraph compiles the node functions.
        # We will just patch `nodes.understand` before compiling, but it's already compiled.
        # The easiest way is to just let generate use the state if `relevant_tables` is already set, 
        # but `understand` overwrites it.
        # We'll redefine a quick eval graph.
        
        from langgraph.graph import StateGraph, END
        from backend.agent.state import AgentState
        builder = StateGraph(AgentState)
        builder.add_node("generate", nodes.generate)
        builder.add_node("validate", nodes.validate)
        builder.add_node("execute", nodes.execute)
        builder.add_node("repair", nodes.repair)
        builder.add_node("answer", nodes.answer)
        builder.add_node("fail", nodes.fail)
        builder.set_entry_point("generate")
        builder.add_edge("generate", "validate")
        from backend.agent.graph import route_after_validate, route_after_execute, route_after_repair
        builder.add_conditional_edges("validate", route_after_validate, {"execute": "execute", "repair": "repair"})
        builder.add_conditional_edges("execute", route_after_execute, {"answer": "answer", "repair": "repair"})
        builder.add_conditional_edges("repair", route_after_repair, {"generate": "generate", "fail": "fail"})
        builder.add_edge("answer", END)
        builder.add_edge("fail", END)
        eval_graph = builder.compile()
        
        import litellm
        try:
            result = await eval_graph.ainvoke(initial_state)
            
            # Calculate stats
            ms = sum(result.get("timings_ms", {}).values())
            latencies.append(ms)
            tokens = sum(result.get("tokens", {}).values())
            total_tokens += tokens
            total_cost += result.get("cost_usd", 0)
            
            total += 1
            if result.get("failure_stage") is None and not result.get("db_error"):
                passed += 1
                if result.get("repair_attempts", 0) > 0:
                    recovered += 1
                    
            print(f"  SQL: {result.get('validated_sql') or result.get('sql')}")
            print(f"  Status: {'PASS' if result.get('failure_stage') is None else 'FAIL'}")
            
        except Exception as e:
            error_str = str(e).lower()
            type_str = str(type(e)).lower()
            if "litellm" in type_str or "litellm" in error_str or "503" in error_str or "404" in error_str:
                print(f"  SKIPPED due to LLM provider error: {str(e)}")
            else:
                print(f"  ERROR: {str(e)}")
                total += 1
        
        processed_ids.add(p["id"])
        
        # Save progress
        with open(state_file, "w") as f:
            json.dump({
                "model": model,
                "processed_ids": list(processed_ids),
                "passed": passed,
                "recovered": recovered,
                "latencies": latencies,
                "total_tokens": total_tokens,
                "total_cost": total_cost,
                "total": total
            }, f)
            
    latencies.sort()
    p50 = latencies[len(latencies)//2] if latencies else 0
    p95 = latencies[int(len(latencies)*0.95)] if latencies else 0
    avg_tokens = total_tokens / total if total > 0 else 0
    avg_cost = total_cost / total if total > 0 else 0
    
    res_dict = {
        "model": model,
        "date": datetime.utcnow().isoformat(),
        "total": total,
        "accuracy": passed / total if total > 0 else 0,
        "recovery_rate": recovered / total if total > 0 else 0, # Note: true recovery rate is recovered / (initially failed)
        "p50_ms": p50,
        "p95_ms": p95,
        "avg_tokens": avg_tokens,
        "avg_cost": avg_cost
    }
    
    safe_model = model.replace("/", "-")
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "results"), exist_ok=True)
    res_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", f"{safe_model}-{datetime.utcnow().strftime('%Y%m%d')}.json")
    with open(res_file, "w") as f:
        json.dump(res_dict, f, indent=2)
        
    print(f"\nResults saved to {res_file}")
    
    # Append to README
    readme_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
    with open(readme_path, "r") as f:
        content = f.read()
        
    # Check if table exists
    table_header = "| Model | Accuracy | Recovery Rate | p50 (ms) | p95 (ms) | Avg Tokens | Avg Cost |\n|---|---|---|---|---|---|---|\n"
    if "| Model | Accuracy" not in content:
        content += f"\n## Evaluation Results\n\n{table_header}"
        
    row = f"| {model} | {res_dict['accuracy']:.1%} | {res_dict['recovery_rate']:.1%} | {p50} | {p95} | {avg_tokens:.0f} | ${avg_cost:.4f} |\n"
    content += row
    
    with open(readme_path, "w") as f:
        f.write(content)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gemini/gemini-2.5-flash", help="Model name for evaluation")
    args = parser.parse_args()
    
    # Monkeypatch the config model if provided
    import backend.core.llm as llm_module
    llm_module.MODEL_CHAIN = [args.model]
    
    asyncio.run(evaluate(args.model))
