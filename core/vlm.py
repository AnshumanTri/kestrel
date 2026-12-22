"""VLM/LLM client: Gemini (free tier) first, Groq as fallback. Every call is cached on disk, so reruns
(ablations, rebuilding the demo database) cost nothing and give identical answers."""
import base64, hashlib, json, os, sqlite3, time
import requests

GEMINI_FAST = "gemini-3.5-flash-lite"      # captions, verification (~3 s)
GEMINI_SMART = "gemini-3.8-flash"          # rule writing, harder reasoning (slow)
GROQ_VISION = "qwen/qwen3.8-27b"


def _load_env(path=".env"):
    if os.path.exists(path):
        for line in open(path):
            if "=" in line and not line.startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v)


class VLM:
    def __init__(self, cache_path="data/vlm_cache.db", offline=False):
        _load_env()
        os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
        self.cache = sqlite3.connect(cache_path, check_same_thread=False)
        self.cache.execute("CREATE TABLE IF NOT EXISTS vlm_cache (key TEXT PRIMARY KEY, model TEXT, prompt TEXT,"
                           " response TEXT, tokens_in INTEGER, tokens_out INTEGER, ts REAL)")
        self.offline, self.calls, self.cache_hits = offline, 0, 0
        self.tokens_in = self.tokens_out = 0
        self.last_error = None

    # ---------- public helpers ----------
    def ask_json(self, prompt, images=(), model=GEMINI_FAST):
        """Send a prompt (+ JPEG bytes) and parse a JSON reply. Returns dict, or None if every backend failed."""
        key = hashlib.sha256((model + prompt).encode() + b"".join(hashlib.sha256(i).digest() for i in images)).hexdigest()
        row = self.cache.execute("SELECT response FROM vlm_cache WHERE key=?", (key,)).fetchone()
        if row:
            self.cache_hits += 1
            return json.loads(row[0])
        if self.offline:
            return None
        chain = [(self._gemini, model)] + ([(self._gemini, GEMINI_FAST)] if model != GEMINI_FAST else []) + \
                [(self._groq, GROQ_VISION)]                      # overloaded model -> fast Gemini -> Groq
        for backend, m in chain:
            try:
                text, tin, tout, used = backend(prompt, images, m)
                data = json.loads(text[text.find("{"): text.rfind("}") + 1])
            except Exception as e:                     # rate limit, outage, bad JSON -> next backend
                self.last_error = f"{m}: {type(e).__name__}: {str(e)[:300]}"
                continue
            self.calls += 1; self.tokens_in += tin; self.tokens_out += tout
            self.cache.execute("INSERT OR REPLACE INTO vlm_cache VALUES (?,?,?,?,?,?,?)",
                               (key, used, prompt, json.dumps(data), tin, tout, time.time()))
            self.cache.commit()
            return data
        return None

    # ---------- backends ----------
    def _gemini(self, prompt, images, model, retries=2):
        parts = [{"text": prompt}] + [{"inline_data": {"mime_type": "image/jpeg",
                                                       "data": base64.b64encode(i).decode()}} for i in images]
        for attempt in range(retries):
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                              json={"contents": [{"parts": parts}],
                                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0}},
                              timeout=60)
            if r.status_code in (429, 500, 503) and attempt < retries - 1:
                time.sleep(4 * (attempt + 1)); continue
            r.raise_for_status()
            d = r.json(); u = d.get("usageMetadata", {})
            return (d["candidates"][0]["content"]["parts"][0]["text"], u.get("promptTokenCount", 0),
                    u.get("candidatesTokenCount", 0), model)

    def _groq(self, prompt, images, model):
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(i).decode()}}
            for i in images]
        r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                          headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
                          json={"model": GROQ_VISION, "temperature": 0, "response_format": {"type": "json_object"},
                                "messages": [{"role": "user", "content": content}]}, timeout=120)
        r.raise_for_status()
        d = r.json(); u = d.get("usage", {})
        return d["choices"][0]["message"]["content"], u.get("prompt_tokens", 0), u.get("completion_tokens", 0), GROQ_VISION


CAPTION_PROMPT = """You are the perception module of a drone security system. Describe this aerial frame.
Return JSON only:
{"caption": "<one factual sentence: scene, people, vehicles, activity>",
 "people": <int>, "vehicles": <int>,
 "smoke_or_fire": {"present": <bool>, "source": "<chimney/stack exhaust | fire | other | none>"},
 "person_lying_on_ground": <bool>,
 "notable": "<anything a security guard should know, or 'nothing'>"}
Only report what is clearly visible. Do not guess."""

VERIFY_PROMPT = """You are double-checking a drone security alert before a human is notified.
Alert hypothesis: {hypothesis}
Question: {question}
The first image is the full frame; the second (if present) is a zoomed crop of the object (red box in the frame).
Return JSON only: {{"answer": "yes" | "no" | "unsure", "confidence": <0-1>, "reason": "<short, what you see>"}}"""
