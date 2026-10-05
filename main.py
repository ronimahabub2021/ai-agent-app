import os
import json
import asyncio
import traceback
from contextlib import AsyncExitStack
from datetime import datetime
from typing import TypedDict

import pandas as pd
import aiosqlite

# aiosqlite version compatibility
if not hasattr(aiosqlite.Connection, "is_alive"):
    setattr(aiosqlite.Connection, "is_alive", lambda self: True)

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
)

from langchain_groq import ChatGroq
from langchain_core.tools import tool
from langchain_core.runnables import RunnableConfig
from langchain_community.tools import DuckDuckGoSearchRun

from langgraph.prebuilt import create_react_agent, ToolRuntime
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.memory import InMemoryStore


# =========================================================
# 1. Environment
# =========================================================
load_dotenv()

app = FastAPI(title="My Agent App")
os.makedirs("outputs", exist_ok=True)
os.makedirs("static", exist_ok=True)


# =========================================================
# 2. Robust LLM — retry on JSON parse errors
# =========================================================
class RobustChatGroq(ChatGroq):
    """Groq-এর মাঝে মাঝে tool-call JSON error এলে auto-retry করে।"""

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=4),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def _generate(self, *args, **kwargs):
        return super()._generate(*args, **kwargs)


# ✅ Groq-এর সক্রিয় Production মডেল (Tool calling supported)
llm = RobustChatGroq(
    model="openai/gpt-oss-120b",
    temperature=0,
    api_key=os.getenv("GROQ_API_KEY"),
    max_retries=2,
)


# =========================================================
# 3. Helper — safe user_id extraction
# =========================================================
def extract_user_id(runtime) -> str:
    """সব LangGraph ভার্সনে নিরাপদে user_id বের করার helper."""
    try:
        ctx = getattr(runtime, "context", None)
        if ctx is not None and hasattr(ctx, "get"):
            uid = ctx.get("user_id")
            if uid:
                return str(uid)
    except Exception as e:
        print(f"   [extract_user_id] context failed: {e}")

    try:
        cfg = getattr(runtime, "config", None)
        if cfg is not None and hasattr(cfg, "get"):
            conf = cfg.get("configurable", {}) or {}
            if hasattr(conf, "get"):
                uid = conf.get("user_id")
                if uid:
                    return str(uid)
            uid = cfg.get("user_id")
            if uid:
                return str(uid)
    except Exception as e:
        print(f"   [extract_user_id] config failed: {e}")

    try:
        uid = getattr(runtime, "user_id", None)
        if uid:
            return str(uid)
    except Exception:
        pass

    return "default_user"


# =========================================================
# 4. Low-level Tools
# =========================================================
@tool
def calculator(expression: str) -> str:
    """Evaluate a simple math expression like '2 + 3 * 4'."""
    print("\n🔧 [TOOL] Calculator")
    try:
        allowed = set("0123456789+-*/(). ")
        if not set(expression) <= allowed:
            return "Error: invalid characters"
        return str(eval(expression))
    except Exception as e:
        return f"Error: {e}"


@tool
def web_search(query: str) -> str:
    """ইন্টারনেটে সার্চ করে সাম্প্রতিক তথ্য আনুন।
    ব্যবহার করুন যখন: বর্তমান ঘটনা, চাকরি, খবর, নতুন তথ্য দরকার।
    """
    print("\n🔧 [TOOL] Web Search")
    try:
        search = DuckDuckGoSearchRun()
        results = search.invoke(query)
        return str(results)[:3000]
    except Exception as e:
        return f"Search error: {str(e)}"


@tool
def create_excel(data_json: str, filename: str = "output.xlsx") -> str:
    """JSON ডেটা থেকে Excel (.xlsx) ফাইল তৈরি করে outputs/ folder-এ রাখে।

    Args:
        data_json: JSON string — যেমন: '[{"নাম":"রাহুল","বয়স":30}]'
        filename: ফাইলের নাম (ডিফল্ট: output.xlsx)
    """
    print("\n🔧 [TOOL] Create Excel")
    try:
        data = json.loads(data_json)
        if isinstance(data, dict):
            data = [data]
        if not data:
            return "Error: empty data"
        df = pd.DataFrame(data)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        name, ext = os.path.splitext(filename)
        if not ext:
            ext = ".xlsx"
        safe_filename = f"{name}_{timestamp}{ext}"
        filepath = os.path.join("outputs", safe_filename)
        df.to_excel(filepath, index=False, engine="openpyxl")
        return f"✅ Excel file created: {filepath} (rows: {len(df)}, columns: {list(df.columns)})"
    except json.JSONDecodeError as e:
        return f"Error: data_json is not valid JSON — {str(e)}"
    except Exception as e:
        return f"Error creating Excel: {str(e)}"


class UserInfo(TypedDict):
    name: str
    preferences: str


@tool
def save_user_info(user_info: UserInfo, runtime: ToolRuntime) -> str:
    """ব্যবহারকারীর তথ্য সংরক্ষণ করুন (নাম, পছন্দ ইত্যাদি)।"""
    try:
        store = getattr(runtime, "store", None)
        if store is None:
            return "Error: store not available"
        user_id = extract_user_id(runtime)
        store.put(("users",), user_id, dict(user_info))
        return f"✅ ব্যবহারকারীর তথ্য সংরক্ষণ করা হয়েছে (user: {user_id})"
    except Exception as e:
        return f"Error saving user info: {str(e)}"


@tool
def get_user_info(runtime: ToolRuntime) -> str:
    """ব্যবহারকারীর সংরক্ষিত তথ্য পড়ুন।"""
    try:
        store = getattr(runtime, "store", None)
        if store is None:
            return "Error: store not available"
        user_id = extract_user_id(runtime)
        item = store.get(("users",), user_id)
        if item:
            return str(item.value)
        return "কোনো তথ্য সংরক্ষিত নেই"
    except Exception as e:
        return f"Error getting user info: {str(e)}"


# =========================================================
# 5. Sub-agents
# =========================================================
research_agent = create_react_agent(
    llm,
    tools=[web_search],
    prompt="তুমি একজন গবেষণা বিশেষজ্ঞ। ইন্টারনেট সার্চ করে তথ্য খুঁজে বের করো। শুধু ফলাফল ও সারাংশ ফেরত দাও।",
)

data_agent = create_react_agent(
    llm,
    tools=[calculator, create_excel, save_user_info, get_user_info],
    prompt="তুমি একজন ডেটা বিশেষজ্ঞ। গণনা, Excel তৈরি, এবং ব্যবহারকারীর তথ্য ব্যবস্থাপনা করো।",
)


# =========================================================
# 6. Sub-agents → Tools
# =========================================================
@tool(
    "research_expert",
    description=(
        "গবেষণা বিশেষজ্ঞ। একটি মাত্র string parameter 'query' নেয়। "
        'উদাহরণ: {"query": "২০২৬ সালের AI চ্যাটবট"}। '
        "সাম্প্রতিক তথ্য, খবর, ওয়েব অনুসন্ধান প্রয়োজন হলে কল করো।"
    ),
)
def call_research_agent(query: str) -> str:
    """Research sub-agent কে কাজ দিন।"""
    print("\n🔀 [SUPERVISOR] → research_expert")
    print(f"   Query: {query}")
    try:
        result = research_agent.invoke(
            {"messages": [{"role": "user", "content": query}]}
        )
        return result["messages"][-1].content
    except Exception as e:
        return f"Research agent error: {str(e)}"


@tool(
    "data_expert",
    description=(
        "ডেটা বিশেষজ্ঞ। একটি মাত্র string parameter 'query' নেয়। "
        'উদাহরণ: {"query": "এই ডেটা Excel-এ সেভ করো"}। '
        "গণনা, Excel তৈরি, ব্যবহারকারীর তথ্য ব্যবস্থাপনার জন্য কল করো।"
    ),
)
def call_data_agent(query: str) -> str:
    """Data sub-agent কে কাজ দিন।"""
    print("\n🔀 [SUPERVISOR] → data_expert")
    print(f"   Query: {query}")
    try:
        result = data_agent.invoke(
            {"messages": [{"role": "user", "content": query}]}
        )
        return result["messages"][-1].content
    except Exception as e:
        return f"Data agent error: {str(e)}"


# =========================================================
# 7. Supervisor Prompt
# =========================================================
supervisor_tools = [call_research_agent, call_data_agent]

SUPERVISOR_PROMPT = """তুমি একটি কাজের সমন্বয়কারী (Supervisor)।

তোমার দায়িত্ব: ব্যবহারকারীর অনুরোধ বুঝে সঠিক বিশেষজ্ঞ এজেন্টকে কাজ বিতরণ করা।

নিয়ম:
- তথ্য খোঁজা, খবর, সাম্প্রতিক তথ্য → research_expert কল করো
- গণনা, Excel তৈরি, ব্যবহারকারীর তথ্য → data_expert কল করো
- একাধিক ধাপ দরকার হলে ক্রমানুসারে একাধিক এজেন্ট কল করো
- তুমি নিজে সরাসরি সার্চ বা গণনা করবে না

উদাহরণ:
- "AI চাকরির খবর খুঁজে Excel বানাও"
  1. প্রথমে research_expert কে বলো খবর খুঁজতে
  2. তারপর data_expert কে বলো ফলাফল Excel-এ সেভ করতে
"""


# =========================================================
# 8. Memory & Supervisor (startup-এ initialize হবে)
# =========================================================
memory_store = InMemoryStore()
supervisor = None
_stack = AsyncExitStack()


# =========================================================
# 9. Startup / Shutdown
# =========================================================
@app.on_event("startup")
async def startup_event():
    global supervisor

    checkpointer = await _stack.enter_async_context(
        AsyncSqliteSaver.from_conn_string("checkpoints.db")
    )

    supervisor = create_react_agent(
        llm,
        tools=supervisor_tools,
        prompt=SUPERVISOR_PROMPT,
        checkpointer=checkpointer,
        store=memory_store,
    )
    print("✅ Supervisor agent initialized with AsyncSqliteSaver")


@app.on_event("shutdown")
async def shutdown_event():
    await _stack.aclose()
    print("🔌 AsyncSqliteSaver connection closed")


# =========================================================
# 10. Schemas
# =========================================================
class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"
    user_id: str = "default_user"
    reset: bool = False


class ChatResponse(BaseModel):
    reply: str


# =========================================================
# 11. Routes
# =========================================================
@app.get("/")
def root():
    key = os.getenv("GROQ_API_KEY")
    return {
        "status": "ok",
        "key_loaded": bool(key),
        "model": "openai/gpt-oss-120b",
        "architecture": "Supervisor + Sub-agents",
        "supervisor_tools": ["research_expert", "data_expert"],
        "memory": {
            "checkpointer": "AsyncSqliteSaver (checkpoints.db)",
            "store": "InMemoryStore",
        },
        "endpoints": {
            "chat": "POST /chat",
            "stream": "POST /chat/stream",
            "download": "GET /download/{filename}",
            "ui": "GET /ui",
            "docs": "GET /docs",
        },
    }


@app.get("/ui")
def ui():
    return FileResponse("static/index.html")


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """সাধারণ (non-streaming) chat endpoint — async।"""
    try:
        if supervisor is None:
            return ChatResponse(reply="⚠️ Agent এখনো প্রস্তুত হয়নি, ২-৩ সেকেন্ড পরে আবার চেষ্টা করুন।")

        print("\n================================")
        print("🤖 RONI AI SUPERVISOR")
        print("================================")
        print(f"👤 User: {req.message}")
        print(f"🔑 Session: {req.session_id} | User: {req.user_id}")

        if req.reset:
            try:
                await supervisor.checkpointer.adelete_thread(req.session_id)
                print(f"   ✅ Thread '{req.session_id}' deleted")
            except Exception as e:
                print(f"   ⚠️ Reset failed: {e}")

        config: RunnableConfig = {
            "configurable": {
                "thread_id": req.session_id,
                "user_id": req.user_id,
            },
            "context": {"user_id": req.user_id},
        }

        result = await supervisor.ainvoke(
            {"messages": [{"role": "user", "content": req.message}]},
            config=config,
        )

        final_message = result["messages"][-1]
        content = final_message.content

        if isinstance(content, list):
            content = " ".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )

        print("✅ Supervisor finished")
        print("================================\n")

        return ChatResponse(reply=content)

    except Exception as e:
        print("\n========== ERROR ==========")
        traceback.print_exc()
        print("===========================\n")
        return ChatResponse(reply=f"❌ {type(e).__name__}: {e}")


@app.post("/chat/stream")
async def chat_stream(req: ChatRequest):
    """SSE streaming endpoint — প্রতিটা ধাপ real-time এ পাঠায়।"""

    async def event_generator():
        try:
            if supervisor is None:
                yield f"data: {json.dumps({'type': 'error', 'message': 'Agent এখনো প্রস্তুত নয়'}, ensure_ascii=False)}\n\n"
                return

            yield f"data: {json.dumps({'type': 'start', 'message': 'এজেন্ট শুরু করছে...'}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.05)

            if req.reset:
                try:
                    await supervisor.checkpointer.adelete_thread(req.session_id)
                    yield f"data: {json.dumps({'type': 'step', 'message': '🔄 Session reset করা হয়েছে'}, ensure_ascii=False)}\n\n"
                except Exception as e:
                    print(f"Reset failed: {e}")

            config: RunnableConfig = {
                "configurable": {
                    "thread_id": req.session_id,
                    "user_id": req.user_id,
                },
                "context": {"user_id": req.user_id},
            }

            tool_messages = {
                "research_expert": "🔍 গবেষণা বিশেষজ্ঞকে পাঠাচ্ছি...",
                "data_expert": "📊 ডেটা বিশেষজ্ঞকে পাঠাচ্ছি...",
                "web_search": "🌐 ইন্টারনেট সার্চ করছি...",
                "create_excel": "📁 Excel তৈরি করছি...",
                "calculator": "🧮 গণনা করছি...",
                "save_user_info": "💾 তথ্য সংরক্ষণ করছি...",
                "get_user_info": "📖 তথ্য পড়ছি...",
            }

            final_content = None

            async for event in supervisor.astream_events(
                {"messages": [{"role": "user", "content": req.message}]},
                config=config,
                version="v2",
            ):
                kind = event.get("event", "")

                if kind == "on_tool_start":
                    tool_name = event.get("name", "unknown")
                    msg = tool_messages.get(tool_name, f"⚙️ {tool_name} চালাচ্ছি...")
                    yield f"data: {json.dumps({'type': 'step', 'tool': tool_name, 'message': msg}, ensure_ascii=False)}\n\n"

                elif kind == "on_tool_end":
                    tool_name = event.get("name", "unknown")
                    yield f"data: {json.dumps({'type': 'step_done', 'tool': tool_name}, ensure_ascii=False)}\n\n"

                elif kind == "on_chain_end" and event.get("name") == "LangGraph":
                    output = event.get("data", {}).get("output", {})
                    messages = output.get("messages", [])
                    if messages:
                        last = messages[-1]
                        content = last.content if hasattr(last, "content") else last.get("content", "")
                        if isinstance(content, list):
                            content = " ".join(
                                p.get("text", "") if isinstance(p, dict) else str(p)
                                for p in content
                            )
                        final_content = content

            if final_content:
                yield f"data: {json.dumps({'type': 'final', 'reply': final_content}, ensure_ascii=False)}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'final', 'reply': 'উত্তর পাওয়া যায়নি।'}, ensure_ascii=False)}\n\n"

            yield "data: [DONE]\n\n"

        except Exception as e:
            print("\n========== STREAM ERROR ==========")
            traceback.print_exc()
            print("==================================\n")
            yield f"data: {json.dumps({'type': 'error', 'message': f'{type(e).__name__}: {str(e)}'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/download/{filename}")
def download_file(filename: str):
    """outputs/ folder থেকে ফাইল ডাউনলোড।"""
    safe_name = os.path.basename(filename)
    filepath = os.path.join("outputs", safe_name)

    if not os.path.exists(filepath):
        return {"error": "File not found", "requested": safe_name}

    return FileResponse(
        filepath,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=safe_name,
    )


# =========================================================
# 12. Static files
# =========================================================
app.mount("/static", StaticFiles(directory="static"), name="static")