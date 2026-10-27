#!/usr/bin/env python3
"""OpenAI-compatible API wrapper for Notion AI with detailed print logging.
"""

import argparse
import asyncio
import json
import os
import queue
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

# Force UTF-8 logging
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.stderr.reconfigure(encoding='utf-8', errors='replace')

import notion_ai_direct_post as ndp

# Paths
NOTION_AI_DIR = Path(os.path.dirname(os.path.abspath(__file__)))
COOKIES_PATH = NOTION_AI_DIR / "cookies.txt"

# Default API Key (Optional)
API_KEY = os.getenv("NOTION_AI_API_KEY", "")

app = FastAPI(title="NotionAI2API", version="0.1.0")

# Cache for space_id and session management
cached_space_id = None
SESSION_CACHE = {}      # Map client_host -> active thread_id
ACTIVE_THREADS = set()   # Set of created/active thread_ids in DB
THREAD_STEP_IDS = {}    # Map thread_id -> step_ids dict

def get_or_resolve_space_id(cookie_state: ndp.CookieState) -> str:
    global cached_space_id
    if cached_space_id is None:
        cached_space_id = ndp.get_spaces(cookie_state)
    return cached_space_id

def require_auth(authorization: Optional[str]) -> None:
    if not API_KEY:
        return
    expected = f"Bearer {API_KEY}"
    if authorization != expected:
        raise HTTPException(401, {"error": "unauthorized"})

class ChatMessage(BaseModel):
    role: str
    content: Any

class ChatCompletionRequest(BaseModel):
    model: str = "fable-5"
    messages: List[ChatMessage]
    stream: bool = False
    temperature: Optional[float] = None
    tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None

@app.get("/health")
def health():
    try:
        cookie_state = ndp.CookieState(COOKIES_PATH)
        space_id = get_or_resolve_space_id(cookie_state)
        return {
            "status": "ok",
            "user_id": cookie_state.user_id,
            "space_id": space_id,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e)
        }

@app.get("/healthz")
def healthz():
    return health()

@app.get("/v1/models")
def models(authorization: Optional[str] = Header(default=None)):
    require_auth(authorization)
    model_list = sorted(list(ndp.MODEL_MAP.keys()))
    return {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "notion"} for m in model_list]}

@app.get("/v1/models/{model_id}")
def retrieve_model(model_id: str, authorization: Optional[str] = Header(default=None)):
    require_auth(authorization)
    return {
        "id": model_id,
        "object": "model",
        "created": 1677610158,
        "owned_by": "notion"
    }

@app.post("/v1/chat/completions")
async def chat_completions(req: ChatCompletionRequest, request: Request, authorization: Optional[str] = Header(default=None)):
    require_auth(authorization)
    
    # 1. Initialize Cookie State
    try:
        cookie_state = ndp.CookieState(COOKIES_PATH)
    except Exception as e:
        raise HTTPException(500, {"error": f"Failed to load cookies: {e}"})
        
    # 2. Get Space ID
    try:
        space_id = get_or_resolve_space_id(cookie_state)
    except Exception as e:
        raise HTTPException(500, {"error": f"Failed to resolve space ID: {e}"})
        
    messages_dict = [{"role": msg.role, "content": msg.content} for msg in req.messages]
    
    # 3. Resolve Requested Model Name
    requested_model = req.model.lower().strip().replace(" ", "-")
    model_backend = ndp.MODEL_MAP.get(requested_model, ndp.DEFAULT_MODEL)
    
    # 4. Determine Thread ID
    thread_id = None
    custom_thread_header = request.headers.get("x-notion-thread-id") or request.headers.get("x-thread-id")
    
    if custom_thread_header:
        thread_id = custom_thread_header.strip()
    else:
        client_host = request.client.host if request.client else "default_client"
        thread_id = SESSION_CACHE.get(client_host)
        if not thread_id:
            thread_id = str(uuid.uuid4())
            SESSION_CACHE[client_host] = thread_id
            
    print(f"\n>>> REQUEST RECEIVED | Model: {req.model} (Mapped: {model_backend}) | Thread ID: {thread_id} | Messages Count: {len(messages_dict)} | Stream: {req.stream}")
    print(f"Latest user message: {messages_dict[-1] if messages_dict else 'None'}")
    
    # 5. Check and Create/Append Messages on Notion DB
    step_ids = THREAD_STEP_IDS.get(thread_id)
    if not step_ids:
        step_ids = ndp.generate_step_ids_for_thread(thread_id)
        THREAD_STEP_IDS[thread_id] = step_ids
        
    if thread_id != ndp.FIXED_THREAD_ID and thread_id not in ACTIVE_THREADS:
        full_prompt = ndp.build_prompt_from_messages(messages_dict)
        print(f"Creating NEW thread block on Notion DB with prompt (len={len(full_prompt)})...")
        try:
            ndp.create_notion_thread(cookie_state, space_id, thread_id, full_prompt, step_ids, model_backend)
            ACTIVE_THREADS.add(thread_id)
            print("Thread block created. Waiting 1.5s for replication...")
            time.sleep(1.5)
        except Exception as e:
            print(f"ERROR creating thread block: {e}")
            raise HTTPException(500, {"error": f"Failed to create new Notion thread block: {e}"})
    elif thread_id != ndp.FIXED_THREAD_ID:
        new_user_step_id = str(uuid.uuid4())
        step_ids["user_step"] = new_user_step_id
        
        # Get the latest user message
        new_prompt = "Hello"
        for msg in reversed(messages_dict):
            if msg["role"] == "user" and msg["content"] and isinstance(msg["content"], str):
                new_prompt = msg["content"]
                break
                
        print(f"Appending NEW user message to thread on Notion DB | Step ID: {new_user_step_id} | Prompt (len={len(new_prompt)})...")
        try:
            ndp.append_notion_message(cookie_state, space_id, thread_id, new_prompt, new_user_step_id)
            print("Message appended. Waiting 1.5s for replication...")
            time.sleep(1.5)
        except Exception as e:
            print(f"ERROR appending message: {e}")
            raise HTTPException(500, {"error": f"Failed to append message to Notion thread block: {e}"})
            
    # 6. Handle Completions Request
    if req.stream:
        print("Handling streaming completion...")
        q = queue.Queue()
        
        def worker():
            try:
                for chunk in ndp.stream_notion_ai(cookie_state, space_id, messages_dict, thread_id, model_backend, step_ids=step_ids):
                    q.put(chunk)
                q.put(None)
            except Exception as e:
                print(f"ERROR in stream worker: {e}")
                q.put(e)
                q.put(None)
                
        threading.Thread(target=worker, daemon=True).start()
        
        async def gen():
            chunk_id = f"chatcmpl-{uuid.uuid4().hex}"
            created_time = int(time.time())
            current_s_len = 0
            target_inference_idx = -1
            total_yielded_chars = 0
            
            while True:
                item = await asyncio.to_thread(q.get)
                if item is None:
                    break
                if isinstance(item, Exception):
                    yield f"data: {json.dumps({'error': str(item)})}\n\n"
                    yield "data: [DONE]\n\n"
                    return
                    
                chunk_type = item.get("type")
                if chunk_type == "patch-start":
                    data = item.get("data", {})
                    s_list = data.get("s", [])
                    current_s_len = len(s_list)
                elif chunk_type == "patch-sync":
                    data = item.get("data", {})
                    s_list = data.get("s", [])
                    if s_list:
                        current_s_len = len(s_list)
                elif chunk_type == "patch":
                    v_ops = item.get("v", [])
                    for op in v_ops:
                        p = op.get("p", "")
                        v = op.get("v", "")
                        
                        if p == "/s/-":
                            current_s_len += 1
                            if isinstance(v, dict) and v.get("type") == "agent-inference":
                                target_inference_idx = current_s_len - 1
                                val_list = v.get("value", [])
                                if val_list and isinstance(val_list, list):
                                    for val_item in val_list:
                                        if val_item.get("type") == "text":
                                            content = val_item.get("content", "")
                                            if content:
                                                total_yielded_chars += len(content)
                                                payload = {
                                                    "id": chunk_id,
                                                    "object": "chat.completion.chunk",
                                                    "created": created_time,
                                                    "model": req.model,
                                                    "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]
                                                }
                                                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        elif "content" in p:
                            match = re.search(r'/s/(\d+)/', p)
                            if match:
                                idx = int(match.group(1))
                                if idx == target_inference_idx:
                                    v_strip = v.strip()
                                    if v_strip.startswith('{"function"') or v_strip.startswith('{"thought"'):
                                        continue
                                    total_yielded_chars += len(v)
                                    payload = {
                                        "id": chunk_id,
                                        "object": "chat.completion.chunk",
                                        "created": created_time,
                                        "model": req.model,
                                        "choices": [{"index": 0, "delta": {"content": v}, "finish_reason": None}]
                                    }
                                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                                    
            print(f"<<< STREAM COMPLETED | Total Yielded Chars: {total_yielded_chars}")
            final_payload = {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": created_time,
                "model": req.model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]
            }
            yield f"data: {json.dumps(final_payload, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
            
        return StreamingResponse(gen(), media_type="text/event-stream")
        
    else:
        print("Handling non-streaming completion...")
        try:
            full_text_list = []
            current_s_len = 0
            target_inference_idx = -1
            
            for chunk in ndp.stream_notion_ai(cookie_state, space_id, messages_dict, thread_id, model_backend, step_ids=step_ids):
                chunk_type = chunk.get("type")
                if chunk_type == "patch-start":
                    data = chunk.get("data", {})
                    s_list = data.get("s", [])
                    current_s_len = len(s_list)
                elif chunk_type == "patch-sync":
                    data = chunk.get("data", {})
                    s_list = data.get("s", [])
                    if s_list:
                        current_s_len = len(s_list)
                elif chunk_type == "patch":
                    v_ops = chunk.get("v", [])
                    for op in v_ops:
                        p = op.get("p", "")
                        v = op.get("v", "")
                        
                        if p == "/s/-":
                            current_s_len += 1
                            if isinstance(v, dict) and v.get("type") == "agent-inference":
                                target_inference_idx = current_s_len - 1
                                val_list = v.get("value", [])
                                if val_list and isinstance(val_list, list):
                                    for val_item in val_list:
                                        if val_item.get("type") == "text":
                                            content = val_item.get("content", "")
                                            if content:
                                                full_text_list.append(content)
                        elif "content" in p:
                            match = re.search(r'/s/(\d+)/', p)
                            if match:
                                idx = int(match.group(1))
                                if idx == target_inference_idx:
                                    v_strip = v.strip()
                                    if v_strip.startswith('{"function"') or v_strip.startswith('{"thought"'):
                                        continue
                                    full_text_list.append(v)
                                    
            full_text = "".join(full_text_list)
            print(f"<<< NON-STREAM COMPLETED | Chars Count: {len(full_text)}")
            if len(full_text) < 200:
                print(f"Content sample: {full_text}")
            else:
                print(f"Content sample: {full_text[:200]}...")
            
            return JSONResponse({
                "id": f"chatcmpl-{uuid.uuid4().hex}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": req.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": full_text
                        },
                        "finish_reason": "stop"
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            })
        except Exception as e:
            print(f"ERROR in non-stream completion: {e}")
            raise HTTPException(500, {"error": str(e)})

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Notion AI OpenAI Proxy Server")
    parser.add_argument("--port", type=int, default=7485, help="Port to listen on")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host address to bind to")
    args = parser.parse_args()
    
    uvicorn.run(app, host=args.host, port=args.port)
