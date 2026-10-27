import sys
import os
import uuid
from pathlib import Path

# Append the target directory
sys.path.append("/home/ubuntu/notion_ai")
import notion_ai_direct_post as ndp

cookie_state = ndp.CookieState(Path("/home/ubuntu/notion_ai/cookies.txt"))
space_id = ndp.get_spaces(cookie_state)
print("Space ID:", space_id)

messages = [{"role": "user", "content": "Hi, please reply with a short greeting."}]
thread_id = str(uuid.uuid4())
step_ids = ndp.generate_step_ids_for_thread(thread_id)

print("Created Thread UUID:", thread_id)
print("Creating thread...")
ndp.create_notion_thread(cookie_state, space_id, thread_id, "Hi, please reply with a short greeting.", step_ids)

print("Streaming from Notion AI...")
try:
    for chunk in ndp.stream_notion_ai(cookie_state, space_id, messages, thread_id, step_ids=step_ids):
        print("CHUNK:", chunk)
except Exception as e:
    print("Error during stream:", e)
