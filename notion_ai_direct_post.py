import json
import os
import re
import sys
import time
import uuid
import requests
from pathlib import Path
from typing import Any, Dict, List, Generator, Optional

# Force output encoding to UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_URL = "https://app.notion.com"
DEFAULT_MODEL = "acai-budino-high"  # Fable-5 internal name
FIXED_THREAD_ID = "3a39787c-65b6-80dc-aea6-00a9a8fef704"

# Full models mapping from getAvailableModels API response
MODEL_MAP = {
    "fable-5": "acai-budino-high",
    "sonnet-4.6": "almond-croissant-low",
    "sonnet-5": "angel-cake-high",
    "opus-4.6": "avocado-froyo-medium",
    "opus-4.7": "apricot-sorbet-high",
    "opus-4.8": "ambrosia-tart-high",
    "gemini-3.1-pro": "galette-medium-thinking",
    "gemini-3-flash": "gingerbread",
    "gemini-3.5-flash": "vertex-gemini-3.5-flash",
    "gpt-5.6-sol": "orange-mousse",
    "gpt-5.6-terra": "orchid-muffin",
    "gpt-5.6-luna": "olive-jellyroll",
    "gpt-5.2": "oatmeal-cookie",
    "gpt-5.4": "oval-kumquat-medium",
    "gpt-5.5": "opal-quince-medium",
    "gpt-5.4-mini": "oregon-grape-medium",
    "gpt-5.4-nano": "otaheite-apple-medium",
    "grok-4.3": "xigua-mochi-medium",
    "grok-4.5": "strawberry-whoopiepie",
    "grok-build-0.1": "xinomavro-cake",
    "kimi-k2.6": "fireworks-kimi-k2.6",
    "kimi-k2.7-code": "fireworks-kimi-k2.7",
    "deepseek-v4-pro": "baseten-deepseek-v4-pro",
    "glm-5.2": "baseten-glm-5.2",
    "haiku-4.5": "anthropic-haiku-4.5",
}

class CookieState:
    def __init__(self, cookies_path: Path):
        self.cookies_path = cookies_path
        self.cookies: Dict[str, str] = {}
        self.user_id = None
        self.load()

    def load(self):
        if not self.cookies_path.exists():
            raise FileNotFoundError(f"Cookies file not found at {self.cookies_path}")
        
        content = self.cookies_path.read_text(encoding="utf-8").strip()
        # Parse cookie string
        for part in content.split(";"):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            name = name.strip()
            if name:
                self.cookies[name] = value.strip()
                if name == "notion_user_id":
                    self.user_id = value.strip()
        
        self._last_saved_header = self.cookie_header()

    def cookie_header(self) -> str:
        return ";".join(f"{name}={value}" for name, value in self.cookies.items())

    def apply_set_cookie_headers(self, response_headers: Any) -> bool:
        changed = False
        values = []
        try:
            values = response_headers.get_all("Set-Cookie") or []
        except AttributeError:
            value = response_headers.get("Set-Cookie")
            values = [value] if value else []

        for header in values:
            if not header or "=" not in header:
                continue
            pair = header.split(";", 1)[0]
            name, value = pair.split("=", 1)
            name = name.strip()
            if name and self.cookies.get(name) != value:
                self.cookies[name] = value
                changed = True
        
        if changed:
            self.save()
        return changed

    def save(self):
        header = self.cookie_header()
        if header != self._last_saved_header:
            self.cookies_path.write_text(header, encoding="utf-8")
            self._last_saved_header = header

def get_spaces(cookie_state: CookieState) -> str:
    """Retrieves the spaceId for the current user."""
    url = f"{BASE_URL}/api/v3/getSpaces"
    headers = {
        "content-type": "application/json",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, Gecko) Chrome/150.0.0.0 Safari/537.36",
        "cookie": cookie_state.cookie_header()
    }
    
    resp = requests.post(url, json={}, headers=headers, timeout=10)
    if resp.status_code != 200:
        raise RuntimeError(f"Failed to get spaces: HTTP {resp.status_code} - {resp.text}")
    
    cookie_state.apply_set_cookie_headers(resp.headers)
    data = resp.json()
    
    # Try to find user_id spaces
    user_id = cookie_state.user_id
    if user_id and user_id in data:
        user_spaces = data[user_id].get("space", {})
        if user_spaces:
            return list(user_spaces.keys())[0]
            
    # Fallback to any space ID found
    for uid, udata in data.items():
        if isinstance(udata, dict) and "space" in udata:
            user_spaces = udata.get("space", {})
            if user_spaces:
                return list(user_spaces.keys())[0]
                
    raise RuntimeError("No space ID found in Notion account.")

def generate_step_ids_for_thread(thread_id: str) -> Dict[str, str]:
    """Generates dynamically prefix-matched Step IDs for a given thread_id."""
    if thread_id == FIXED_THREAD_ID:
        return {
            "config": "3a39787c-65b6-807f-a38d-00aae8d3a715",
            "context_ai": "3a39787c-65b6-800a-91f6-00aa90646231",
            "context_chat": "3a39787c-65b6-801a-ad12-00aa0156e177",
            "updated_config_model": "3a39787c-65b6-8031-aed5-00aa300ae558",
            "agent_records": "3a39787c-65b6-8084-b364-00aadb52c9ef",
            "config_step": "3a39787c-65b6-8097-8803-00aa189372b8",
            "user_step": "3a39787c-65b6-80c1-80b6-00aaab0f40f1"
        }
    
    prefix = thread_id[:14] # e.g. "f0ca6006-7104-"
    def gen_id():
        u = str(uuid.uuid4())
        return prefix + u[14:]
        
    return {
        "config": gen_id(),
        "context_ai": gen_id(),
        "context_chat": gen_id(),
        "updated_config_model": gen_id(),
        "agent_records": None, # None means we exclude it
        "config_step": gen_id(),
        "user_step": gen_id()
    }

def create_notion_thread(cookie_state: CookieState, space_id: str, thread_id: str, prompt: str, step_ids: Dict[str, str], model: str = DEFAULT_MODEL) -> bool:
    """Sends saveTransactions request to Notion to initialize a new thread block and initial messages."""
    url = f"{BASE_URL}/api/v3/saveTransactionsFanout"
    user_id = cookie_state.user_id
    now_ms = int(time.time() * 1000)
    
    config_step_id = step_ids["config_step"]
    user_step_id = step_ids["user_step"]
    
    payload = {
        "requestId": str(uuid.uuid4()),
        "transactions": [
            {
                "id": str(uuid.uuid4()),
                "spaceId": space_id,
                "debug": {
                    "userAction": "WorkflowActions.createThread"
                },
                "operations": [
                    # A. Create the thread block
                    {
                        "pointer": {
                            "table": "thread",
                            "id": thread_id,
                            "spaceId": space_id
                        },
                        "path": [],
                        "command": "set",
                        "args": {
                            "id": thread_id,
                            "version": 1,
                            "type": "workflow",
                            "parent_id": space_id,
                            "parent_table": "space",
                            "space_id": space_id,
                            "created_time": now_ms,
                            "created_by_id": user_id,
                            "created_by_table": "notion_user",
                            "messages": []
                        }
                    },
                    # B. Create the config message block
                    {
                        "pointer": {
                            "table": "thread_message",
                            "id": config_step_id,
                            "spaceId": space_id
                        },
                        "path": [],
                        "command": "set",
                        "args": {
                            "id": config_step_id,
                            "version": 1,
                            "step": {
                                "id": config_step_id,
                                "type": "updated-config",
                                "value": {
                                    "availableConnectors": [],
                                    "model": model, # Use selected model name here
                                    "modelFromUser": True
                                }
                            },
                            "parent_id": thread_id,
                            "parent_table": "thread",
                            "space_id": space_id,
                            "created_time": now_ms,
                            "created_by_id": user_id,
                            "created_by_table": "notion_user"
                        }
                    },
                    # C. Create the user message block
                    {
                        "pointer": {
                            "table": "thread_message",
                            "id": user_step_id,
                            "spaceId": space_id
                        },
                        "path": [],
                        "command": "set",
                        "args": {
                            "id": user_step_id,
                            "version": 1,
                            "step": {
                                "id": user_step_id,
                                "type": "user",
                                "userId": user_id,
                                "value": [[prompt]],
                                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
                            },
                            "parent_id": thread_id,
                            "parent_table": "thread",
                            "space_id": space_id,
                            "created_time": now_ms,
                            "created_by_id": user_id,
                            "created_by_table": "notion_user"
                        }
                    },
                    # D. Update thread messages list
                    {
                        "pointer": {
                            "table": "thread",
                            "id": thread_id,
                            "spaceId": space_id
                        },
                        "path": ["messages"],
                        "command": "listAfterMulti",
                        "args": {
                            "ids": [config_step_id, user_step_id]
                        }
                    }
                ]
            }
        ]
    }
    
    headers = {
        "content-type": "application/json",
        "x-notion-active-user-header": user_id,
        "x-notion-space-id": space_id,
        "cookie": cookie_state.cookie_header()
    }
    
    resp = requests.post(url, json=payload, headers=headers, timeout=15)
    if resp.status_code != 200:
        raise RuntimeError(f"Failed to create Notion thread block: HTTP {resp.status_code} - {resp.text}")
    return True

def append_notion_message(cookie_state: CookieState, space_id: str, thread_id: str, prompt: str, new_user_step_id: str) -> bool:
    """Sends saveTransactions request to append a new user message block to an existing thread on Notion DB."""
    url = f"{BASE_URL}/api/v3/saveTransactionsFanout"
    user_id = cookie_state.user_id
    now_ms = int(time.time() * 1000)
    
    payload = {
        "requestId": str(uuid.uuid4()),
        "transactions": [
            {
                "id": str(uuid.uuid4()),
                "spaceId": space_id,
                "debug": {
                    "userAction": "WorkflowActions.addUserMessage"
                },
                "operations": [
                    # A. Create the user message block
                    {
                        "pointer": {
                            "table": "thread_message",
                            "id": new_user_step_id,
                            "spaceId": space_id
                        },
                        "path": [],
                        "command": "set",
                        "args": {
                            "id": new_user_step_id,
                            "version": 1,
                            "step": {
                                "id": new_user_step_id,
                                "type": "user",
                                "userId": user_id,
                                "value": [[prompt]],
                                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
                            },
                            "parent_id": thread_id,
                            "parent_table": "thread",
                            "space_id": space_id,
                            "created_time": now_ms,
                            "created_by_id": user_id,
                            "created_by_table": "notion_user"
                        }
                    },
                    # B. Append it to thread messages list
                    {
                        "pointer": {
                            "table": "thread",
                            "id": thread_id,
                            "spaceId": space_id
                        },
                        "path": ["messages"],
                        "command": "listAfter",
                        "args": {
                            "id": new_user_step_id
                        }
                    }
                ]
            }
        ]
    }
    
    headers = {
        "content-type": "application/json",
        "x-notion-active-user-header": user_id,
        "x-notion-space-id": space_id,
        "cookie": cookie_state.cookie_header()
    }
    
    resp = requests.post(url, json=payload, headers=headers, timeout=15)
    if resp.status_code != 200:
        raise RuntimeError(f"Failed to append message to Notion thread: HTTP {resp.status_code} - {resp.text}")
    return True

def build_prompt_from_messages(messages: List[Dict[str, Any]]) -> str:
    """Builds a combined prompt string compatible with transcript formatting."""
    if not messages:
        return ""
    elif len(messages) == 1:
        return messages[0].get("content", "")
    else:
        history_parts = []
        for msg in messages[:-1]:
            role = "User" if msg.get("role") == "user" else "Assistant"
            content = msg.get("content", "")
            history_parts.append(f"{role}: {content}")
        
        history_str = "\n".join(history_parts)
        current_question = messages[-1].get("content", "")
        return f"Lịch sử trò chuyện trước đó:\n{history_str}\n\nCâu hỏi hiện tại của người dùng:\n{current_question}"

def map_messages_to_transcript(messages: List[Dict[str, Any]], user_id: str, space_id: str, thread_id: str, step_ids: Dict[str, str], model: str = DEFAULT_MODEL) -> List[Dict[str, Any]]:
    """Maps OpenAI messages format to Notion transcript format using prefix-matched step IDs."""
    prompt = build_prompt_from_messages(messages)

    # Build transcript
    transcript = [
        {
            "id": step_ids["config"],
            "type": "config",
            "value": {
                "type": "workflow",
                "model": "oatmeal-cookie",
                "isHipaa": False,
                "isMobile": False,
                "writerMode": False,
                "searchScopes": [{"type": "everything"}],
                "useWebSearch": True,
                "isCustomAgent": False,
                "manageWorkers": False,
                "modelFromUser": False,
                "enableComputer": True,
                "internetAccess": False,
                "enableQueryMail": False,
                "useReadOnlyMode": False,
                "enableAgentDiffs": True,
                "enableScriptAgent": True,
                "enableWebResearch": False,
                "isOnboardingAgent": False,
                "enableCustomAgents": True,
                "enableAgentSkillsV2": False,
                "enableMarkdownVNext": False,
                "enableQueryCalendar": False,
                "isCustomAgentCreate": False,
                "useCustomAgentDraft": False,
                "enableAgentAskSurvey": True,
                "enableCrdtOperations": False,
                "enableScriptAgentGtm": False,
                "isCustomAgentBuilder": False,
                "useRulePrioritization": True,
                "enableAgentAutomations": True,
                "enableAgentThreadTools": False,
                "enableScriptAgentSlack": True,
                "isAgentResearchRequest": True,
                "isThreadStartedByAdmin": True,
                "databaseAgentConfigMode": False,
                "enableAgentIntegrations": True,
                "enableAgentGenerateImage": True,
                "enableCreateAndRunThread": True,
                "enableSystemPromptAsPage": False,
                "enableUserSessionContext": False,
                "enableScriptAgentAdvanced": False,
                "enableSoftwareFactoryPage": False,
                "enableCsvAttachmentSupport": True,
                "enableNotionMailDeprecated": False,
                "enablePitCrewTableViewTool": False,
                "enableMailExplicitToolCalls": True,
                "enableScriptAgentMcpServers": False,
                "enableAgentCardCustomization": True,
                "enableUpdatePageOrderUpdates": True,
                "useContextualCoreDocsAutoLoad": False,
                "useDocPreviewsForCoreAutoLoad": True,
                "enableExperimentalIntegrations": False,
                "updatePageStaleViewGuardEnabled": False,
                "enableAgentSupportPropertyReorder": True,
                "enableCustomAgentCreateGuidanceV2": False,
                "enableMailNotificationPreferences": False,
                "showDatabaseAgentsDiscoverability": True,
                "enableMailAgentMultiProviderSupport": True,
                "enableLargeToolResultComputerOffload": False,
                "enableScriptAgentGoogleDriveInCustomAgent": False,
                "enableScriptAgentGoogleDriveOAuthInCustomAgent": False,
                "enableScriptAgentSearchConnectorsInCustomAgent": False
            }
        },
        {
            "id": step_ids["context_ai"],
            "type": "context",
            "value": {
                "timezone": "Asia/Bangkok",
                "userName": "anonymous3724",
                "userId": user_id,
                "userEmail": "anonymous3724@gmail.com",
                "spaceName": "Không gian của anonymous3724",
                "spaceId": space_id,
                "spaceViewId": "3a39787c-65b6-806b-ac1b-00066716c74d",
                "currentDatetime": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
                "surface": "ai_module"
            }
        },
        {
            "id": step_ids["context_chat"],
            "type": "context",
            "value": {
                "timezone": "Asia/Bangkok",
                "userName": "anonymous3724",
                "userId": user_id,
                "userEmail": "anonymous3724@gmail.com",
                "spaceName": "Không gian của anonymous3724",
                "spaceId": space_id,
                "spaceViewId": "3a39787c-65b6-806b-ac1b-00066716c74d",
                "currentDatetime": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
                "surface": "full_page_chat"
            }
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": step_ids["updated_config_model"],
            "type": "updated-config",
            "value": {
                "model": model,
                "modelFromUser": True
            }
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        }
    ]
    
    # Step 11: agent-records-updated (only include if it is FIXED_THREAD_ID)
    if step_ids["agent_records"]:
        transcript.append({
            "id": step_ids["agent_records"],
            "type": "agent-records-updated",
            "pointers": [
                {
                    "table": "block",
                    "id": "d5764e0c-5c5d-4d06-9477-17340e571d97",
                    "spaceId": space_id
                }
            ]
        })
        
    # Steps 12, 13
    transcript.extend([
        {
            "id": generate_step_ids_for_thread(thread_id)["config"],
            "type": "updated-config"
        },
        {
            "id": step_ids["config_step"],
            "type": "updated-config"
        },
        {
            "id": step_ids["user_step"],
            "type": "user",
            "userId": user_id,
            "value": [[prompt]],
            "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        }
    ])
    
    return transcript

def stream_notion_ai(cookie_state: CookieState, space_id: str, messages: List[Dict[str, Any]], thread_id: str = FIXED_THREAD_ID, model: str = DEFAULT_MODEL, step_ids: Optional[Dict[str, str]] = None) -> Generator[Dict[str, Any], None, None]:
    """Sends inference request to Notion AI and yields parsed stream items."""
    url = f"{BASE_URL}/api/v3/runInferenceTranscript"
    user_id = cookie_state.user_id
    
    if not step_ids:
        step_ids = generate_step_ids_for_thread(thread_id)
        
    transcript = map_messages_to_transcript(messages, user_id, space_id, thread_id, step_ids, model)
    
    # Setup request payload with thread_id and randomized traceId to bypass cache
    payload = {
        "traceId": str(uuid.uuid4()),
        "spaceId": space_id,
        "transcript": transcript,
        "threadId": thread_id,
        "createThread": False,
        "debugOverrides": {
            "emitAgentSearchExtractedResults": True,
            "cachedInferences": {},
            "annotationInferences": {},
            "emitInferences": False
        },
        "generateTitle": False,
        "saveAllThreadOperations": True,
        "setUnreadState": True,
        "createdSource": "ai_module",
        "threadType": "workflow",
        "isPartialTranscript": True,
        "asPatchResponse": True,
        "patchResponseVersion": 2,
        "isUserInAnySalesAssistedSpace": False,
        "isSpaceSalesAssisted": False,
        "supportsCustomAgentNudgeTranscriptStep": True
    }
    
    headers = {
        "content-type": "application/json",
        "accept": "application/x-ndjson",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, Gecko) Chrome/150.0.0.0 Safari/537.36",
        "sec-ch-ua-platform": '"Windows"',
        "notion-client-version": "23.13.20260720.0325",
        "sec-ch-ua": '"Not;A=Brand";v="8", "Chromium";v="150", "Google Chrome";v="150"',
        "notion-audit-log-platform": "web",
        "sec-ch-ua-mobile": "?0",
        "x-notion-active-user-header": user_id,
        "x-notion-space-id": space_id,
        "origin": "https://app.notion.com",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
        "referer": "https://app.notion.com/chat",
        "cookie": cookie_state.cookie_header()
    }
    
    resp = requests.post(url, json=payload, headers=headers, stream=True, timeout=60)
    if resp.status_code != 200:
        raise RuntimeError(f"Notion AI API failed: HTTP {resp.status_code} - {resp.text}")
        
    cookie_state.apply_set_cookie_headers(resp.headers)
    
    # Process NDJSON stream safely decoding bytes to string
    buffer = ""
    for chunk in resp.iter_content(chunk_size=4096):
        if chunk:
            buffer += chunk.decode('utf-8', errors='ignore')
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                # Handle bracket/array wrapping
                if line.startswith("["):
                    line = line[1:].strip()
                if line.endswith("]"):
                    line = line[:-1].strip()
                if line.endswith(","):
                    line = line[:-1].strip()
                if not line:
                    continue
                try:
                    parsed_chunk = json.loads(line)
                    yield parsed_chunk
                except Exception:
                    pass
