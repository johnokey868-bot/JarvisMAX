import os
import json
import time
import datetime
import subprocess
from pathlib import Path
import requests

# ── Flask (optional) ──────────────────────────────────────────────────────────
try:
    from flask import Flask, request, jsonify, render_template_string
    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False

# ── API Keys ──────────────────────────────────────────────────────────────────
API_KEYS = {
    "GROQ_API_KEY":       "YOUR_GROQ_KEY",
    "OPENROUTER_API_KEY": "YOUR_OPENROUTER_KEY",
    "GEMINI_API_KEY":     "YOUR_GEMINI_KEY",
}

# ── Model Registry ────────────────────────────────────────────────────────────
MODELS = {
    "groq-8b": {
        "label":   "Groq · LLaMA 3.1 8B (fast)",
        "url":     "https://api.groq.com/openai/v1/chat/completions",
        "model":   "llama-3.1-8b-instant",
        "api_env": "GROQ_API_KEY",
        "style":   "openai",
    },
    "groq-70b": {
        "label":   "Groq · LLaMA 3.3 70B (smart)",
        "url":     "https://api.groq.com/openai/v1/chat/completions",
        "model":   "llama-3.3-70b-versatile",
        "api_env": "GROQ_API_KEY",
        "style":   "openai",
    },
    "openrouter": {
        "label":   "OpenRouter · GPT-OSS 120B (free)",
        "url":     "https://openrouter.ai/api/v1/chat/completions",
        "model":   "openai/gpt-oss-120b:free",
        "api_env": "OPENROUTER_API_KEY",
        "style":   "openai",
    },
    "gemini": {
        "label":   "Gemini · 2.5 Flash",
        "url":     "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
        "model":   "gemini-2.5-flash",
        "api_env": "GEMINI_API_KEY",
        "style":   "gemini",
    },
}

FALLBACK_ORDER = ["groq-8b", "openrouter", "gemini"]
DEFAULT_MODEL  = "groq-8b"

# ── Token Estimator ───────────────────────────────────────────────────────────
def estimate_tokens(text):
    return max(1, len(text) // 4)

# ── Flask HTML Template ───────────────────────────────────────────────────────
WEB_UI = """
<!DOCTYPE html>
<html>
<head>
  <title>JarvisMAX</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: #0d0d0d; color: #00ff99; font-family: monospace; }
    #header { background: #111; padding: 12px 16px; border-bottom: 1px solid #00ff9933; }
    #header h1 { font-size: 1.1em; letter-spacing: 2px; }
    #chat { padding: 16px; height: calc(100vh - 130px); overflow-y: auto; }
    .msg { margin-bottom: 14px; line-height: 1.5; }
    .msg.user { color: #ffffff; }
    .msg.user::before { content: "John >> "; color: #00ff99; }
    .msg.jarvis { color: #aaffcc; }
    .msg.jarvis::before { content: "Jarvis: "; color: #00ffcc; font-weight: bold; }
    .msg.system { color: #ff9900; font-size: 0.85em; }
    pre { background: #1a1a1a; padding: 10px; border-radius: 4px;
          overflow-x: auto; white-space: pre-wrap; font-size: 0.85em; }
    #inputbar { position: fixed; bottom: 0; width: 100%;
                background: #111; padding: 10px; border-top: 1px solid #00ff9933;
                display: flex; gap: 8px; }
    #inputbar input { flex: 1; background: #1a1a1a; border: 1px solid #00ff9944;
                      color: #00ff99; padding: 10px; border-radius: 6px;
                      font-family: monospace; font-size: 0.95em; }
    #inputbar button { background: #00ff99; color: #000; border: none;
                       padding: 10px 16px; border-radius: 6px;
                       font-weight: bold; cursor: pointer; }
    #tokenbar { font-size: 0.72em; color: #555; padding: 2px 16px; background: #0d0d0d; }
  </style>
</head>
<body>
<div id="header">
  <h1>&#9889; JARVIS MAX</h1>
  <span id="modelLabel">Loading...</span>
</div>
<div id="tokenbar">Tokens used: 0</div>
<div id="chat"></div>
<div id="inputbar">
  <input id="inp" type="text" placeholder="Type a command or message..." autofocus
         onkeydown="if(event.key==='Enter') send()">
  <button onclick="send()">Send</button>
</div>
<script>
  var totalTokens = 0;

  function send() {
    var inp = document.getElementById('inp');
    var text = inp.value.trim();
    if (!text) return;
    inp.value = '';
    addMsg('user', text);
    fetch('/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text})
    }).then(function(r){ return r.json(); }).then(function(data){
      addMsg('jarvis', data.response);
      totalTokens += data.tokens_used || 0;
      document.getElementById('tokenbar').textContent =
        'Tokens this session: ' + totalTokens + ' | Model: ' + data.model;
    });
  }

  function addMsg(role, text) {
    var chat = document.getElementById('chat');
    var div = document.createElement('div');
    div.className = 'msg ' + role;
    div.textContent = text;
    chat.appendChild(div);
    chat.scrollTop = chat.scrollHeight;
  }

  fetch('/status').then(function(r){ return r.json(); }).then(function(d){
    document.getElementById('modelLabel').textContent = d.model;
    addMsg('system', 'JarvisMAX online | ' + d.model + " | Type 'help' for commands");
  });
</script>
</body>
</html>
"""


class JarvisApp:
    MODES = {
        "general": "Be a helpful, friendly, and knowledgeable assistant. Answer any question naturally.",
        "recon":   "Focus on reconnaissance and scanning.",
        "exploit": "Focus on vulnerabilities and exploitation.",
        "coding":  "Focus on programming and debugging.",
    }

    def __init__(self, user_name="John", db_file="jarvis_memory.json"):
        self.user_name      = user_name
        self.db             = Path(db_file)
        self.mode           = "coding"
        self.active_key     = DEFAULT_MODEL
        self.session_tokens = 0
        self.default_memory = {
            "conversation": [], "facts": [], "tools": [],
            "logs": [], "token_usage": []
        }
        self.mem = self.load_memory()

    @staticmethod
    def now():
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ── Memory ────────────────────────────────────────────────────────────────

    def load_memory(self):
        if not self.db.exists():
            return self.default_memory.copy()
        try:
            with self.db.open("r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in self.default_memory.items():
                if k not in data:
                    data[k] = v.copy() if isinstance(v, list) else v
            return data
        except Exception:
            return self.default_memory.copy()

    def save_memory(self):
        tmp = self.db.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(self.mem, f, indent=2)
        tmp.replace(self.db)

    def log_cmd(self, cmd):
        self.mem["logs"].append(f"{self.now()} | {cmd}")
        self.save_memory()

    def track_tokens(self, prompt, response):
        used = estimate_tokens(prompt) + estimate_tokens(response)
        self.session_tokens += used
        self.mem["token_usage"].append({
            "time":   self.now(),
            "model":  self.active_key,
            "tokens": used
        })
        if len(self.mem["token_usage"]) > 100:
            self.mem["token_usage"] = self.mem["token_usage"][-100:]
        self.save_memory()
        return used

    def compress_memory(self):
        if len(self.mem["conversation"]) > 30:
            self.mem["conversation"] = self.mem["conversation"][-20:]
            self.save_memory()

    def detect_fact(self, text):
        keywords = ["target:", "found bug", "vulnerability:", "cve-"]
        if any(k in text.lower() for k in keywords):
            self.mem["facts"].append(f"{self.now()} | {text}")
            self.save_memory()

    def summarize_input(self, text):
        return (text if len(text) <= 1000
                else text[:800] + "\n...[truncated]...\n" + text[-200:])

    # ── Tool Runner ───────────────────────────────────────────────────────────

    def run_tool(self, tool_cmd):
        print(f"  [*] Running: {tool_cmd}")
        try:
            result = subprocess.run(
                tool_cmd, shell=True, capture_output=True,
                text=True, timeout=60
            )
            output = result.stdout or result.stderr or "No output"
            if len(output) > 2000:
                output = output[:1000] + "\n...[truncated]...\n" + output[-500:]
            prompt = (
                "Analyze this security tool output. "
                "Extract key findings, open ports, vulnerabilities, and next steps:\n\n"
                + output
            )
            return self.ask_jarvis(prompt)
        except subprocess.TimeoutExpired:
            return "Error: timed out after 60s", 0
        except Exception as e:
            return f"Error: {e}", 0

    # ── Prompt Builder ────────────────────────────────────────────────────────

    def build_system_prompt(self):
        tools = ", ".join(self.mem["tools"]) if self.mem["tools"] else "None"
        return (
            "You are Jarvis, a smart AI assistant for John.\n"
            f"Current mode: {self.MODES[self.mode]}\n"
            f"Tools installed: {tools}\n"
            "RULES:\n"
            "- Be helpful, direct, and concise.\n"
            "- For greetings or casual messages, respond naturally and briefly.\n"
            "- For technical questions, be precise and give exact commands.\n"
            "- For scan output, extract findings and next steps.\n"
            "- Never make up facts about John's life or location.\n"
            "- No unnecessary filler or padding."
        )

    def build_messages(self, user_input):
        messages = [{"role": "system", "content": self.build_system_prompt()}]
        for m in self.mem["conversation"][-20:]:
            role = "user" if m["role"] == "user" else "assistant"
            messages.append({"role": role, "content": m["content"]})
        messages.append({"role": "user", "content": user_input})
        return messages

    # ── API Call ──────────────────────────────────────────────────────────────

    def call_api(self, model_key, messages):
        cfg     = MODELS[model_key]
        api_key = API_KEYS.get(cfg["api_env"])
        if not api_key:
            return None, f"{cfg['api_env']} not set"

        for attempt in range(3):
            try:
                if cfg["style"] == "gemini":
                    contents = [
                        {"role": "user",  "parts": [{"text": self.build_system_prompt()}]},
                        {"role": "model", "parts": [{"text": "Understood. Ready."}]}
                    ]
                    for m in messages[1:]:
                        role = "user" if m["role"] == "user" else "model"
                        contents.append({"role": role, "parts": [{"text": m["content"]}]})
                    r = requests.post(
                        f"{cfg['url']}?key={api_key}",
                        headers={"Content-Type": "application/json"},
                        json={"contents": contents},
                        timeout=30
                    )
                else:
                    headers = {
                        "Content-Type":  "application/json",
                        "Authorization": f"Bearer {api_key}",
                    }
                    if model_key == "openrouter":
                        headers["HTTP-Referer"] = "https://jarvis.local"
                        headers["X-Title"]      = "JarvisMAX"
                    r = requests.post(
                        cfg["url"], headers=headers,
                        json={"model": cfg["model"], "messages": messages},
                        timeout=30
                    )

                if r.status_code == 429:
                    wait = 15 * (attempt + 1)
                    print(f"  [!] Rate limited on {cfg['label']}. "
                          f"Retrying in {wait}s... ({attempt+1}/3)")
                    time.sleep(wait)
                    continue

                r.raise_for_status()
                data = r.json()

                if cfg["style"] == "gemini":
                    response = data["candidates"][0]["content"]["parts"][0]["text"]
                else:
                    response = data["choices"][0]["message"]["content"]

                return response, None

            except requests.RequestException as e:
                if attempt == 2:
                    return None, f"network failure: {e}"
                time.sleep(5)
            except (KeyError, IndexError, TypeError, ValueError) as e:
                return None, f"unexpected response: {e}"

        return None, "all retries exhausted"

    # ── Ask Jarvis ────────────────────────────────────────────────────────────

    def ask_jarvis(self, user_input):
        user_input = self.summarize_input(user_input)
        self.detect_fact(user_input)
        self.compress_memory()
        self.mem["conversation"].append({"role": "user", "content": user_input})
        messages = self.build_messages(user_input)

        tried         = [self.active_key]
        response, err = self.call_api(self.active_key, messages)

        if response is None:
            for fb in FALLBACK_ORDER:
                if fb not in tried:
                    print(f"  [!] {self.active_key} failed ({err}). "
                          f"Trying {MODELS[fb]['label']}...")
                    response, err = self.call_api(fb, messages)
                    tried.append(fb)
                    if response:
                        break

        if response is None:
            return f"Error: all models failed. Last: {err}", 0

        tokens = self.track_tokens(user_input, response)
        self.mem["conversation"].append({"role": "assistant", "content": response})
        self.save_memory()
        return response, tokens

    # ── Utility Commands ──────────────────────────────────────────────────────

    def add_tool(self, tool):
        tool = tool.strip()
        if not tool:                  return "No tool provided"
        if tool in self.mem["tools"]: return "Already exists"
        self.mem["tools"].append(tool)
        self.save_memory()
        return f"{tool} added"

    def list_tools(self):
        return "\n".join(self.mem["tools"]) if self.mem["tools"] else "No tools added"

    def switch_mode(self, mode_name):
        if mode_name in self.MODES:
            self.mode = mode_name
            return f"Switched to {mode_name} mode"
        return f"Invalid mode. Choose from: {', '.join(self.MODES)}"

    def switch_model(self, model_key):
        if model_key in MODELS:
            self.active_key = model_key
            return f"Switched to {MODELS[model_key]['label']}"
        return f"Invalid. Choose from: {' | '.join(MODELS.keys())}"

    def recon_plan(self, target):
        tools = set(self.mem["tools"])
        steps = [
            f"subfinder -d {target} -o subs.txt"
            if "subfinder" in tools else
            "Install subfinder: go install -v github.com/projectdiscovery/subfinder/v2/cmd/subfinder@latest",
            "cat subs.txt | httpx -o live.txt"
            if "httpx" in tools else
            "Install httpx: go install -v github.com/projectdiscovery/httpx/cmd/httpx@latest",
            f"gau {target} > urls.txt"
            if "gau" in tools else
            "Install gau: go install github.com/lc/gau/v2/cmd/gau@latest",
            "nuclei -l live.txt"
            if "nuclei" in tools else
            "Install nuclei: go install -v github.com/projectdiscovery/nuclei/v3/cmd/nuclei@latest",
        ]
        return (f"Recon Plan for {target}:\n" +
                "\n".join(f"{i+1}. {s}" for i, s in enumerate(steps)))

    def get_logs(self, count=10):
        recent = self.mem["logs"][-count:]
        return "\n".join(recent) if recent else "No logs"

    def token_report(self):
        usage = self.mem.get("token_usage", [])
        if not usage:
            return "No token usage recorded yet"
        total    = sum(u["tokens"] for u in usage)
        by_model = {}
        for u in usage:
            by_model[u["model"]] = by_model.get(u["model"], 0) + u["tokens"]
        lines = [
            f"Total tokens (all time): ~{total}",
            f"This session           : ~{self.session_tokens}",
            "By model:"
        ]
        for m, t in by_model.items():
            lines.append(f"  {m}: ~{t}")
        return "\n".join(lines)

    def get_help_text(self):
        model_list = "\n".join(
            f"  {k:12} {v['label']}" for k, v in MODELS.items()
        )
        return f"""JARVIS MAX COMMANDS
Mode : {self.mode} | Model: {MODELS[self.active_key]['label']}

mode <recon|exploit|coding>        Switch assistant mode.
model <groq-8b|groq-70b|           Switch AI model.
      openrouter|gemini>
addtool <name>                     Add tool to installed list.
tools                              Show installed tools.
recon <target>                     Generate recon plan.
run <command>                      Run shell cmd, pipe output to Jarvis.
tokens                             Show token usage report.
facts                              Show stored facts.
logs                               Show last 10 command logs.
clear chat                         Clear conversation memory.
webui                              Start Flask web UI (port 5000).
help                               Show this help.
exit                               Quit Jarvis.

AVAILABLE MODELS:
{model_list}""".strip()

    # ── Command Router ────────────────────────────────────────────────────────

    def handle_command(self, cmd):
        cmd_lower = cmd.lower().strip()
        self.log_cmd(cmd)

        if cmd_lower in {"help", "?"}:
            return self.get_help_text()

        if cmd_lower == "mode":
            return f"Current mode: {self.mode}\nAvailable: {', '.join(self.MODES.keys())}"

        if cmd_lower.startswith("mode "):
            parts = cmd_lower.split(maxsplit=1)
            return self.switch_mode(parts[1].strip() if len(parts) > 1 else "")

        if cmd_lower.startswith("model "):
            parts = cmd_lower.split(maxsplit=1)
            return self.switch_model(parts[1].strip() if len(parts) > 1 else "")

        if cmd_lower.startswith("addtool "):
            parts = cmd.split(" ", 1)
            return self.add_tool(parts[1] if len(parts) > 1 else "")

        if cmd_lower == "tools":
            return self.list_tools()

        if cmd_lower.startswith("recon "):
            parts = cmd.split(" ", 1)
            return self.recon_plan(parts[1].strip() if len(parts) > 1 else "")

        if cmd_lower.startswith("scan "):
            parts = cmd.split(" ", 1)
            target = parts[1].strip() if len(parts) > 1 else ""
            if not target:
                return "Usage: scan <target>"
            print(f"  [*] Running real scan on {target}...")
            results = []
            import subprocess
            # Headers
            try:
                r = subprocess.run(f"curl -sI {target}", shell=True, capture_output=True, text=True, timeout=15)
                results.append("=== HEADERS ===\n" + (r.stdout or r.stderr)[:500])
            except:
                results.append("Headers: failed")
            # Wayback
            try:
                r = subprocess.run(f"waybackurls {target.replace('https://','').replace('http://','')} 2>/dev/null | head -20", shell=True, capture_output=True, text=True, timeout=20)
                results.append("=== WAYBACK URLS ===\n" + (r.stdout or "none found")[:500])
            except:
                results.append("Wayback: failed")
            raw = "\n\n".join(results)
            prompt = f"Analyze this real recon data for {target}. Give findings and next steps:\n\n{raw}"
            response, tokens = self.ask_jarvis(prompt)
            return f"{response}\n\n[~{tokens} tokens | session: ~{self.session_tokens}]"

        if cmd_lower.startswith("run "):
            parts = cmd.split(" ", 1)
            tool_cmd = parts[1].strip() if len(parts) > 1 else ""
            if not tool_cmd:
                return "Usage: run <command>"
            response, tokens = self.run_tool(tool_cmd)
            return f"{response}\n\n[~{tokens} tokens | session: ~{self.session_tokens}]"

        if cmd_lower == "tokens":
            return self.token_report()

        if cmd_lower == "facts":
            return "\n".join(self.mem["facts"]) or "No facts stored"

        if cmd_lower == "logs":
            return self.get_logs()

        if cmd_lower == "clear chat":
            self.mem["conversation"] = []
            self.save_memory()
            return "Chat cleared"

        if cmd_lower == "webui":
            return self.start_webui()

        if cmd_lower == "exit":
            raise SystemExit("Jarvis shutting down.")

        response, tokens = self.ask_jarvis(cmd)
        return f"{response}\n\n[~{tokens} tokens | session: ~{self.session_tokens}]"

    # ── Flask Web UI ──────────────────────────────────────────────────────────

    def start_webui(self):
        if not FLASK_AVAILABLE:
            return "Flask not installed. Run: pip install flask"

        app    = Flask(__name__)
        jarvis = self

        @app.route("/")
        def index():
            return render_template_string(WEB_UI)

        @app.route("/status")
        def status():
            return jsonify({"model": MODELS[jarvis.active_key]["label"]})

        @app.route("/chat", methods=["POST"])
        def chat():
            data = request.get_json()
            msg  = data.get("message", "").strip()
            if not msg:
                return jsonify({"response": "Empty message", "tokens_used": 0,
                                "model": MODELS[jarvis.active_key]["label"]})
            result = jarvis.handle_command(msg)
            return jsonify({
                "response":    result,
                "tokens_used": jarvis.session_tokens,
                "model":       MODELS[jarvis.active_key]["label"]
            })

        print("\n  [*] JarvisMAX Web UI starting...")
        print("  [*] Open browser: http://127.0.0.1:5000\n")
        app.run(host="0.0.0.0", port=5000, debug=False)
        return "Web UI stopped"

    # ── Main Loop ─────────────────────────────────────────────────────────────

    def run(self):
        print("=" * 44)
        print("         JARVIS MAX ONLINE")
        print("=" * 44)
        print(f"User    : {self.user_name}")
        print(f"Mode    : {self.mode}")
        print(f"Model   : {MODELS[self.active_key]['label']}")
        print(f"Fallback: OpenRouter -> Gemini")
        print("Type 'help' for commands.\n")

        while True:
            try:
                user_input = input(f"{self.user_name} >> ").strip()
                if not user_input:
                    continue
                response = self.handle_command(user_input)
                print(f"Jarvis: {response}\n")
            except (KeyboardInterrupt, EOFError, SystemExit) as e:
                print(f"\n{e}")
                break


if __name__ == "__main__":
    app = JarvisApp()
    app.run()
