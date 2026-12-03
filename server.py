#!/usr/bin/env python3
"""Qwen-AI : serveur agent local pour Ollama (Qwen2.5-VL) + interface web."""
import html
import json
import os
import queue
import re
import subprocess
import threading
import time
import uuid

import requests as http
from flask import Flask, Response, jsonify, request, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(BASE_DIR, "settings.json")

DEFAULT_SETTINGS = {
    "model": "huihui_ai/qwen2.5-vl-abliterated:3b",
    "ollama_host": "http://localhost:11434",
    "temperature": 0.7,
    "num_predict": 2048,
    "num_ctx": 8192,
    "max_steps": 14,
    "verify_attempts": 1,
    "command_timeout": 60,
    "workdir": BASE_DIR,
    "chats_dir": os.path.join(BASE_DIR, "Desktop", "Qwen", "Chats"),
    "allow_commands": True,
    "allow_write_files": True,
    "allow_internet": True,
    "think_mode": True,
    "auto_continue": True,
    "theme": "dark",
    "font": "system",
    "font_size": 15,
}

app = Flask(__name__, static_folder="static", static_url_path="/static")


# ---------------------------------------------------------------- settings
def load_settings():
    s = dict(DEFAULT_SETTINGS)
    if os.path.exists(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                s.update(json.load(f))
        except Exception:
            pass
    s["workdir"] = os.path.abspath(os.path.expanduser(s["workdir"]))
    s["chats_dir"] = os.path.abspath(os.path.expanduser(s["chats_dir"]))
    return s


def save_settings(s):
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- SSE hub
class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs = {}

    def subscribe(self, cid):
        q = queue.Queue(maxsize=2000)
        with self.lock:
            self.subs.setdefault(cid, []).append(q)
        return q

    def unsubscribe(self, cid, q):
        with self.lock:
            lst = self.subs.get(cid, [])
            if q in lst:
                lst.remove(q)

    def emit(self, cid, type_, **data):
        evt = json.dumps({"type": type_, **data}, ensure_ascii=False)
        with self.lock:
            for q in list(self.subs.get(cid, [])):
                try:
                    q.put_nowait(evt)
                except queue.Full:
                    pass


hub = Hub()

# ---------------------------------------------------------------- stops
STOPS = {}
STOPS_LOCK = threading.Lock()
BUSY_CHATS = set()
BUSY_LOCK = threading.Lock()
IMAGES_FOUND = {}
IMAGES_QUERY = {}


def stop_event(cid):
    with STOPS_LOCK:
        if cid not in STOPS:
            STOPS[cid] = threading.Event()
        return STOPS[cid]


# ---------------------------------------------------------------- chats
def chats_dir():
    d = load_settings()["chats_dir"]
    os.makedirs(d, exist_ok=True)
    return d


def chat_path(cid):
    return os.path.join(chats_dir(), f"{cid}.json")


def list_chats():
    out = []
    for fn in sorted(os.listdir(chats_dir()), reverse=True):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(chats_dir(), fn), "r", encoding="utf-8") as f:
                c = json.load(f)
            out.append({"id": c["id"], "title": c.get("title", "Sans titre"),
                        "updated": c.get("updated", 0),
                        "system_prompt": c.get("system_prompt", "")})
        except Exception:
            continue
    out.sort(key=lambda c: c.get("updated", 0), reverse=True)
    return out


def load_chat(cid):
    with open(chat_path(cid), "r", encoding="utf-8") as f:
        return json.load(f)


def save_chat(chat):
    chat["updated"] = time.time()
    tmp = chat_path(chat["id"]) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(chat, f, indent=2, ensure_ascii=False)
    os.replace(tmp, chat_path(chat["id"]))


# ---------------------------------------------------------------- sudo
SUDO = {"password": None}
SUDO_LOCK = threading.Lock()
SUDO_SIGNAL = threading.Event()


def needs_sudo(cmd):
    return re.search(r"(^|[\s;&|(])sudo\b", cmd) is not None


def request_sudo_password(cid, reason=""):
    SUDO_SIGNAL.clear()
    hub.emit(cid, "sudo_required", reason=reason)
    if not SUDO_SIGNAL.wait(timeout=300):
        raise RuntimeError("Délai dépassé : aucun mot de passe sudo fourni.")
    return SUDO["password"]


def run_command(cmd, settings, cid):
    if needs_sudo(cmd) and not settings["allow_commands"]:
        return 1, "Permission refusée : exécution de commandes désactivée.", ""
    cwd = settings["workdir"]
    hub.emit(cid, "log", level="cmd", text=f"$ {cmd}")
    if needs_sudo(cmd):
        for _ in range(3):
            with SUDO_LOCK:
                pwd = SUDO["password"]
            if not pwd:
                pwd = request_sudo_password(cid, cmd)
            proc = subprocess.run(
                ["bash", "-lc", cmd], cwd=cwd,
                input=(pwd + "\n"), capture_output=True, text=True,
                timeout=settings["command_timeout"] * 3)
            err = proc.stderr or ""
            if "incorrect password" in err.lower() or "mot de passe" in err.lower() and proc.returncode != 0:
                with SUDO_LOCK:
                    SUDO["password"] = None
                hub.emit(cid, "log", level="error", text="Mot de passe sudo incorrect, nouvelle tentative.")
                continue
            out, err = proc.stdout or "", proc.stderr or ""
            rc = proc.returncode
            break
        else:
            rc, out, err = 1, "", "Échec d'authentification sudo."
    else:
        try:
            proc = subprocess.run(["bash", "-lc", cmd], cwd=cwd, capture_output=True,
                                  text=True, timeout=settings["command_timeout"])
            out, err, rc = proc.stdout or "", proc.stderr or "", proc.returncode
        except subprocess.TimeoutExpired:
            rc, out, err = 124, "", f"Timeout après {settings['command_timeout']}s"
    text = (out + ("\n[stderr]\n" + err if err.strip() else "")).strip()
    if len(text) > 8000:
        text = text[:8000] + "\n... (sortie tronquée)"
    hub.emit(cid, "log", level="out", text=text or "(aucune sortie)", code=rc)
    return rc, text, ""


# ---------------------------------------------------------------- internet
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0"


def ddg_web(query):
    s = http.Session()
    s.headers.update({"User-Agent": UA})
    r = s.post("https://html.duckduckgo.com/html/", data={"q": query, "kp": "-2"}, timeout=20)
    results = []
    for m in re.finditer(
            r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S):
        href, title = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        um = re.search(r"uddg=([^&]+)", href)
        url = http.utils.unquote(um.group(1)) if um else href
        results.append({"title": title, "url": url})
    snippets = [re.sub(r"<[^>]+>", "", sn).strip() for sn in
                re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', r.text, re.S)]
    for i, res in enumerate(results):
        res["snippet"] = snippets[i] if i < len(snippets) else ""
    return results[:8]


def ddg_images(query):
    s = http.Session()
    s.headers.update({"User-Agent": UA})
    r = s.get("https://duckduckgo.com/", params={"q": query, "kp": "-2"}, timeout=20)
    vqd = None
    for pat in (r'vqd="([\d-]+)"', r"vqd='([\d-]+)'", r'vqd=([\d-]+)&'):
        m = re.search(pat, r.text)
        if m:
            vqd = m.group(1)
            break
    if not vqd:
        raise RuntimeError("token vqd introuvable sur DuckDuckGo")
    r2 = s.get("https://duckduckgo.com/i.js", params={
        "l": "wt-wt", "o": "json", "q": query, "vqd": vqd,
        "f": ",,,,", "p": "-1"}, timeout=20)
    data = r2.json()
    return [{"url": it.get("image"), "title": it.get("title", "")}
            for it in data.get("results", []) if it.get("image")][:24]


def bing_images(query):
    s = http.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    s.cookies.set("SRCHHPGUSR", "ADLT=OFF", domain=".bing.com")
    r = s.get("https://www.bing.com/images/search",
              params={"q": query, "adlt": "off", "form": "HDRSC2"}, timeout=20)
    results = []
    for m in re.finditer(r'm="([^"]+)"', r.text):
        try:
            data = json.loads(html.unescape(m.group(1)))
            if data.get("murl"):
                results.append({"url": data["murl"], "title": data.get("t", "")})
        except Exception:
            continue
    if not results:
        for m in re.finditer(r'"murl":"(https?://[^"]+)"', r.text):
            results.append({"url": m.group(1).replace("\\u0026", "&"), "title": ""})
    return results[:24]


def wikimedia_images(query):
    r = http.get("https://commons.wikimedia.org/w/api.php", params={
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrlimit": 20,
        "gsrnamespace": 6, "prop": "imageinfo", "iiprop": "url|size",
        "iiurlwidth": 400}, timeout=20, headers={"User-Agent": UA})
    pages = r.json().get("query", {}).get("pages", {})
    out = []
    for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        ii = (p.get("imageinfo") or [{}])[0]
        if ii.get("url"):
            out.append({"url": ii.get("thumburl") or ii["url"],
                        "title": p.get("title", "").replace("File:", "")})
    return out[:24]


def search_images_multi(query):
    providers = (("DuckDuckGo", ddg_images), ("Bing", bing_images),
                 ("Wikimedia Commons", wikimedia_images))
    errors = []
    for name, fn in providers:
        try:
            res = fn(query)
            if res:
                return name, res, errors
            errors.append(f"{name}: 0 résultat")
        except Exception as e:
            errors.append(f"{name}: {e}")
    return None, [], errors


# ---------------------------------------------------------------- ollama
class StopRequested(Exception):
    pass


# Schéma JSON strict pour les actions de l'agent (Ollama récent).
ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "think": {"type": "string"},
        "action": {"type": "string", "enum": [
            "command", "write_file", "read_file",
            "search_web", "search_images", "answer"]},
        "command": {"type": "string"},
        "path": {"type": "string"},
        "content": {"type": "string"},
        "query": {"type": "string"},
    },
    "required": ["action"],
}


def ollama_chat(messages, settings, cid=None, force_json=True, label="", schema=None):
    payload_base = {
        "model": settings["model"],
        "messages": messages,
        "stream": True,
        "keep_alive": "10m",
        "options": {
            "temperature": settings["temperature"],
            "num_predict": settings["num_predict"],
            "num_ctx": settings["num_ctx"],
        },
    }
    # Variantes de "format" essayées dans l'ordre : toutes les versions
    # d'Ollama n'acceptent pas la même (schéma JSON, "json", aucune).
    if schema is not None:
        variants = [schema, "json", None]
    elif force_json:
        variants = ["json", None]
    else:
        variants = [None]
    stop = stop_event(cid) if cid else threading.Event()
    host = settings["ollama_host"].rstrip("/") + "/api/chat"
    last_err = None
    for fmt in variants:
        payload = dict(payload_base)
        if fmt is not None:
            payload["format"] = fmt
        try:
            r = http.post(host, json=payload, stream=True, timeout=600)
        except Exception as e:
            raise RuntimeError(
                f"Impossible de joindre Ollama ({e}). Vérifie que 'ollama serve' tourne.")
        if r.status_code == 404:
            raise RuntimeError(
                f"Modèle introuvable : '{settings['model']}'. Lance : ollama pull {settings['model']}")
        if r.status_code != 200:
            last_err = r.text[:300]
            print(f"[Qwen-AI] Ollama a refusé le format={type(fmt).__name__} : {last_err}")
            r.close()
            continue
        break
    else:
        raise RuntimeError(f"Ollama refuse la requête : {last_err}")
    buf = []
    if cid:
        hub.emit(cid, "status", text=f"⏳ {label} — génération…")
    for line in r.iter_lines():
        if stop.is_set():
            r.close()
            raise StopRequested()
        if not line:
            continue
        try:
            data = json.loads(line)
        except Exception:
            continue
        piece = (data.get("message") or {}).get("content", "")
        if piece:
            buf.append(piece)
        if data.get("error"):
            raise RuntimeError(f"Erreur Ollama : {data['error']}")
        if data.get("done"):
            break
    return "".join(buf).strip()


def parse_json(text):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return None


# ---------------------------------------------------------------- agent
SYSTEM_PROMPT = """Tu es Qwen, un agent autonome qui exécute des tâches sur la machine de l'utilisateur dans son workspace.

Réponds UNIQUEMENT avec du JSON valide, une seule action à la fois :
{"think": "<ton raisonnement court>", "action": "...", ...}

Actions disponibles :
{"action": "command", "command": "<commande bash>"}
{"action": "write_file", "path": "<chemin>", "content": "<contenu complet>"}
{"action": "read_file", "path": "<chemin>"}
{"action": "search_web", "query": "<recherche internet>"}
{"action": "search_images", "query": "<recherche d'images>"}
{"action": "answer", "content": "<réponse finale en Markdown>"}

Règles :
- Chaîne les actions : après chaque action tu reçois le résultat, puis tu continues jusqu'à ce que TOUT soit fait et propre.
- Relis le résultat des commandes : s'il y a une erreur, corrige et relance.
- Ne donne "answer" QUE quand la consigne est entièrement respectée.
- Dans "answer" : Markdown propre, blocs de code, listes. JAMAIS de HTML (pas de <img>, <br>, <div>...) : uniquement du Markdown. Pour afficher une image, TOUJOURS au format image Markdown (jamais un simple lien) : ![description courte](url_de_l_image). Exemple : ![pomme rouge](https://exemple.com/pomme.jpg). Affiche AU MAXIMUM 3 images (ou le nombre exact demandé par l'utilisateur), les meilleures seulement, et jamais 3 fois la même. Pour une vidéo YouTube : mets simplement l'URL normale https://www.youtube.com/watch?v=... .
- Les chemins de fichiers sont relatifs au workspace sauf si l'utilisateur donne un chemin absolu.
- Si l'utilisateur demande de chercher sur internet, utilise search_web / search_images et intègre les résultats dans la réponse finale.
- Si une recherche (web ou images) échoue ou ne renvoie rien, réessaie avec d'autres mots-clés (en anglais de préférence) plutôt que d'abandonner. Ne dis jamais "je n'ai pas trouvé" avant d'avoir essayé 2 requêtes différentes.
- Le champ "think" contient ta réflexion (plan, vérification) : sois bref mais utile.
"""


def tool_observation(action, data, settings, cid):
    a = action
    if a == "command":
        if not settings["allow_commands"]:
            return "Permission refusée : l'exécution de commandes est désactivée dans les paramètres."
        rc, text, _ = run_command(data.get("command", ""), settings, cid)
        return f"Code de sortie: {rc}\n{text}"
    if a == "write_file":
        if not settings["allow_write_files"]:
            return "Permission refusée : l'écriture de fichiers est désactivée dans les paramètres."
        path = os.path.expanduser(data.get("path", ""))
        if not os.path.isabs(path):
            path = os.path.join(settings["workdir"], path)
        os.makedirs(os.path.dirname(path) or "/", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(data.get("content", ""))
        hub.emit(cid, "log", level="file", text=f"✍️ Fichier écrit : {path}")
        return f"Fichier écrit avec succès : {path} ({len(data.get('content', ''))} caractères)"
    if a == "read_file":
        path = os.path.expanduser(data.get("path", ""))
        if not os.path.isabs(path):
            path = os.path.join(settings["workdir"], path)
        if not os.path.exists(path):
            return f"Erreur : fichier introuvable : {path}"
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(12000)
        return f"Contenu de {path} :\n{content}"
    if a == "search_web":
        if not settings["allow_internet"]:
            return "Permission refusée : internet désactivé dans les paramètres."
        try:
            res = ddg_web(data.get("query", ""))
            if not res:
                return "Aucun résultat."
            lines = [f"{i+1}. {r['title']}\n   URL: {r['url']}\n   {r['snippet']}"
                     for i, r in enumerate(res)]
            return "Résultats de recherche (SafeSearch désactivé) :\n" + "\n".join(lines)
        except Exception as e:
            return f"Erreur de recherche : {e}"
    if a == "search_images":
        if not settings["allow_internet"]:
            return "Permission refusée : internet désactivé dans les paramètres."
        provider, res, errors = search_images_multi(data.get("query", ""))
        if not res:
            hub.emit(cid, "log", level="error",
                     text=f"🔎 Recherche images échouée : {' | '.join(errors)}")
            return ("Aucune image trouvée. Erreurs : " + " ; ".join(errors) +
                    ". Réessaie avec d'autres mots-clés (en anglais de préférence).")
        hub.emit(cid, "log", level="out",
                 text=f"🔎 {len(res)} images trouvées via {provider} (SafeSearch désactivé)")
        lines = [f"- {r['title']} : {r['url']}" for r in res]
        IMAGES_QUERY[cid] = data.get("query", "")
        urls = [r["url"] for r in res if r.get("url")]
        for u in urls:
            if u not in IMAGES_FOUND.get(cid, []):
                IMAGES_FOUND.setdefault(cid, []).append(u)
        hub.emit(cid, "images_found", images=urls)
        return (f"Images trouvées via {provider} (SafeSearch désactivé). Intègre celles que tu "
                "veux dans ta réponse finale en recopiant l'URL complète EXACTEMENT, "
                "au format image Markdown : ![titre](url_complet). Ne remplace jamais l'URL "
                "par un mot.:\n" + "\n".join(lines))
    return f"Action inconnue : {a}"


def agent_loop(chat, settings, cid):
    messages = [{"role": "system", "content": chat.get("system_prompt") or SYSTEM_PROMPT}]
    messages += chat["messages"]
    trace = []
    answer = None
    for step in range(settings["max_steps"]):
        if stop_event(cid).is_set():
            raise StopRequested()
        raw = ollama_chat(messages, settings, cid=cid,
                          force_json=True, label=f"étape {step+1}", schema=ACTION_SCHEMA)
        data = parse_json(raw)
        if data is None:
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content":
                "JSON invalide. Réponds à nouveau STRICTEMENT au format JSON avec une seule action."})
            hub.emit(cid, "log", level="warn", text="Réponse non-JSON, relance…")
            continue
        think = data.get("think", "")
        if think:
            hub.emit(cid, "think", text=think)
        action = data.get("action", "")
        if action == "answer":
            answer = data.get("content", "")
            break
        if action == "":
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content":
                'Il manque "action". Utilise une des actions listées, ou "answer" pour répondre.'})
            continue
        hub.emit(cid, "status", text=f"🔧 Action : {action}")
        obs = tool_observation(action, data, settings, cid)
        trace.append(f"[{action}] {json.dumps({k: v for k, v in data.items() if k not in ('think',)}, ensure_ascii=False)[:300]}\n→ {obs[:1500]}")
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content": f"Résultat de l'action :\n{obs}\n\nContinue : prochaine action JSON, ou \"answer\" si la consigne est entièrement remplie."})
    if answer is None:
        raise RuntimeError("Nombre maximum d'étapes atteint sans réponse finale.")
    return answer, trace


IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".avif", ".jfif")


def is_image_url(u):
    path = u.split("?", 1)[0].split("#", 1)[0]
    return path.lower().endswith(IMG_EXT)


def requested_image_count(user_message, default=3):
    m = re.search(r'(\d+)\s*(?:image|photo|picture|img|dessin|visuel)', user_message.lower())
    if m:
        return max(1, min(int(m.group(1)), 12))
    return default


def postprocess_answer(ans, max_images=3):
    """Convertit les URLs d'images écrites en liens texte ou en HTML par le
    modèle en markdown image ![titre](url) — le titre devient la légende de la
    carte (pas de ligne orpheline). Au-delà de max_images, les images
    supplémentaires restent en simples liens cliquables."""
    def img_tag_to_md(m):
        tag = m.group(0)
        src = re.search(r"src\s*=\s*['\"]([^'\"]+)['\"]", tag, re.I)
        if not src:
            return ""
        alt = re.search(r"alt\s*=\s*['\"]([^'\"]*)['\"]", tag, re.I)
        return f"\n![{alt.group(1) if alt else ''}]({src.group(1)})\n"
    ans = re.sub(r"<img[^>]*>", img_tag_to_md, ans, flags=re.I)
    ans = re.sub(r"<br\s*/?>", "\n", ans, flags=re.I)
    out = []
    state = {"n": 0}
    IMG_MD = r'!\[[^\]]*\]\(\s*[^)]*?\s*\)'

    def emit(title, url):
        state["n"] += 1
        if state["n"] <= max_images:
            out.append(f"![{title or 'image'}]({url})")
        else:
            out.append(f"- [{title or url}]({url})")

    for line in ans.split("\n"):
        t = line.strip()
        m = re.fullmatch(rf'(?:[-*]\s*)?({IMG_MD})', t)
        if m:
            m2 = re.match(r'!\[([^\]]*)\]\(\s*([^)]*?)\s*\)', m.group(1))
            if m2 and m2.group(2):
                emit(m2.group(1), m2.group(2))
                continue
        m = re.match(rf'^(?:[-*]\s*)?(?:\d+[.)]\s*)?(.*?)\s*[:\u2013-]?\s*({IMG_MD})\s*$', t)
        if m:
            rest = (m.group(1) or "").strip()
            m2 = re.match(r'!\[([^\]]*)\]\(\s*([^)]*?)\s*\)', m.group(2))
            if m2 and m2.group(2):
                title = "" if (not rest or rest.endswith(":") or rest.endswith("\u2013")) else rest.rstrip(":\u2013 ").strip()
                emit(title or m2.group(1) or "image", m2.group(2))
                continue
        m = re.match(r'^(?:[-*]\s*)?(?:\d+[.)]\s*)?\[([^\]]*)\]\((https?://[^)\s]+)\)\s*:?\s*$', t)
        if m and is_image_url(m.group(2)):
            emit(m.group(1), m.group(2))
            continue
        m = re.match(r'^(?:[-*]\s*)?(?:\d+[.)]\s*)?(.{0,150}?)\s*[:\u2013-]\s*<(https?://[^\s<>]+)>\s*$', t)
        if m and is_image_url(m.group(2)):
            rest = m.group(1).strip()
            emit("" if (not rest or rest.endswith(":")) else rest.rstrip(": ").strip(), m.group(2))
            continue
        m = re.match(r'^(?:[-*]\s*)?(?:\d+[.)]\s*)?(.{0,150}?)\s*[:\u2013-]\s*(https?://\S+?)\s*$', t)
        if m and is_image_url(m.group(2)):
            rest = m.group(1).strip()
            emit("" if (not rest or rest.endswith(":")) else rest.rstrip(": ").strip(), m.group(2).rstrip(".,;)"))
            continue
        m = re.match(r'^(?:[-*]\s*)?(https?://\S+?)\s*$', t)
        if m and is_image_url(m.group(1)):
            emit("", m.group(1))
            continue
        out.append(line)
    return "\n".join(out)


def verify_answer(user_request, answer, trace, settings, cid):
    prompt = f"""Tu es un contrôleur qualité strict. Vérifie la réponse d'un agent.

DEMANDE INITIALE DE L'UTILISATEUR :
{user_request}

RÉPONSE PROPOSÉE PAR L'AGENT :
{answer}

ACTIONS EXÉCUTÉES ET RÉSULTATS :
{chr(10).join(trace)[-6000:] or "(aucune commande exécutée)"}

Vérifie :
1) La réponse correspond-elle exactement à la demande ?
2) Les commandes exécutées étaient-elles correctes et ont-elles réussi (code 0) ?
3) Y a-t-il des erreurs, du contenu manquant ou des affirmations fausses ?

Réponds en JSON strict : {{"ok": true/false, "reason": "<raison courte si false>"}}"""
    raw = ollama_chat([{"role": "user", "content": prompt}], settings, cid=cid,
                      force_json=True, label="vérification")
    data = parse_json(raw) or {}
    return bool(data.get("ok", True)), data.get("reason", "")


def run_task(cid, user_message):
    settings = load_settings()
    chat = load_chat(cid)
    try:
        hub.emit(cid, "busy", busy=True)
        stop_event(cid).clear()
        IMAGES_FOUND[cid] = []
        chat["messages"].append({"role": "user", "content": user_message})
        if chat.get("title", "Sans titre") in ("Nouvelle session", "Sans titre", ""):
            chat["title"] = user_message.strip()[:48] or "Sans titre"
        save_chat(chat)
        hub.emit(cid, "chat_updated", chat={"id": cid, "title": chat["title"]})

        attempts = max(0, int(settings.get("verify_attempts", 1)))
        feedback = None
        for attempt in range(attempts + 1):
            if feedback:
                chat["messages"].append({"role": "user", "content": feedback})
            answer, trace = agent_loop(chat, settings, cid)
            hub.emit(cid, "status", text="🔍 Auto-vérification de la réponse…")
            ok, reason = verify_answer(user_message, answer, trace, settings, cid)
            if ok or attempt == attempts or stop_event(cid).is_set():
                if not ok:
                    hub.emit(cid, "log", level="warn",
                             text=f"Vérification non validée, livraison quand même : {reason}")
                break
            hub.emit(cid, "log", level="warn",
                     text=f"Réponse rejetée par la vérification : {reason}. Nouvelle tentative…")
            feedback = (f"Ta réponse précédente a été rejetée par la vérification pour cette raison : "
                        f"{reason}. Reprends depuis le début, corrige les problèmes et respecte "
                        f"exactement la consigne : {user_message}")

        max_imgs = requested_image_count(user_message)
        answer = postprocess_answer(answer, max_images=max_imgs)
        if "![" not in answer and IMAGES_FOUND.get(cid):
            answer += "\n\n" + "\n".join(f"![]({u})" for u in IMAGES_FOUND[cid][:max_imgs])
            hub.emit(cid, "log", level="warn",
                     text="🖼 Aucune image dans la réponse : galerie ajoutée automatiquement.")
        if "![" in answer:
            before = answer.split("![", 1)[0].strip()
            if not before:
                n = answer.count("![")
                q = (IMAGES_QUERY.get(cid) or "").strip()
                intro = f"Voici {n} image{'s' if n > 1 else ''}" + (f" de {q}" if q else "") + " :"
                answer = intro + "\n\n" + answer
        chat["messages"].append({"role": "assistant", "content": answer})
        save_chat(chat)
        hub.emit(cid, "answer", content=answer)
    except StopRequested:
        hub.emit(cid, "log", level="warn", text="⏹ Génération arrêtée par l'utilisateur.")
        save_chat(chat)
        hub.emit(cid, "stopped")
    except Exception as e:
        hub.emit(cid, "error", message=str(e))
        hub.emit(cid, "stopped")
    finally:
        with BUSY_LOCK:
            BUSY_CHATS.discard(cid)
        hub.emit(cid, "busy", busy=False)


# ---------------------------------------------------------------- routes
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/settings", methods=["GET", "POST"])
def settings_route():
    if request.method == "GET":
        return jsonify(load_settings())
    s = load_settings()
    data = request.get_json(force=True)
    for k in DEFAULT_SETTINGS:
        if k in data:
            s[k] = data[k]
    save_settings(s)
    return jsonify(s)


@app.route("/api/chats", methods=["GET", "POST"])
def chats_route():
    if request.method == "GET":
        return jsonify(list_chats())
    data = request.get_json(force=True, silent=True) or {}
    cid = uuid.uuid4().hex[:12]
    chat = {"id": cid, "title": data.get("title") or "Nouvelle session",
            "system_prompt": data.get("system_prompt", ""), "messages": [], "created": time.time(),
            "updated": time.time()}
    save_chat(chat)
    return jsonify({"id": cid, "title": chat["title"], "system_prompt": "", "updated": chat["updated"]})


@app.route("/api/chats/<cid>", methods=["GET", "PUT", "DELETE"])
def chat_route(cid):
    if request.method == "DELETE":
        try:
            os.remove(chat_path(cid))
        except FileNotFoundError:
            pass
        return jsonify({"ok": True})
    if request.method == "PUT":
        chat = load_chat(cid)
        data = request.get_json(force=True)
        if "title" in data:
            chat["title"] = data["title"]
        if "system_prompt" in data:
            chat["system_prompt"] = data["system_prompt"]
        save_chat(chat)
        return jsonify({"ok": True})
    return jsonify(load_chat(cid))


@app.route("/api/chats/<cid>/send", methods=["POST"])
def send_route(cid):
    data = request.get_json(force=True)
    msg = (data.get("message") or "").strip()
    if not msg:
        return jsonify({"error": "message vide"}), 400
    with BUSY_LOCK:
        if cid in BUSY_CHATS:
            return jsonify({"error": "Une génération est déjà en cours dans ce chat."}), 409
        BUSY_CHATS.add(cid)
    with STOPS_LOCK:
        STOPS[cid] = threading.Event()
    threading.Thread(target=run_task, args=(cid, msg), daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/chats/<cid>/stop", methods=["POST"])
def stop_route(cid):
    stop_event(cid).set()
    return jsonify({"ok": True})


@app.route("/api/events/<cid>")
def events_route(cid):
    q = hub.subscribe(cid)

    def stream():
        yield "retry: 3000\n\n"
        try:
            while True:
                try:
                    evt = q.get(timeout=30)
                    yield f"data: {evt}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
        finally:
            hub.unsubscribe(cid, q)

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/sudo", methods=["POST"])
def sudo_route():
    data = request.get_json(force=True)
    with SUDO_LOCK:
        SUDO["password"] = data.get("password", "")
    SUDO_SIGNAL.set()
    return jsonify({"ok": True})


@app.route("/api/img")
def img_proxy():
    url = request.args.get("url", "")
    if not url.startswith(("http://", "https://")):
        return "", 400
    try:
        r = http.get(url, headers={"User-Agent": UA, "Referer": url}, timeout=20, stream=True)
        return Response(r.iter_content(8192), content_type=r.headers.get("Content-Type", "image/jpeg"))
    except Exception:
        return "", 404


@app.route("/api/yt")
def yt_title():
    vid = request.args.get("v", "")
    try:
        r = http.get("https://www.youtube.com/oembed", params={
            "url": f"https://www.youtube.com/watch?v={vid}", "format": "json"}, timeout=10)
        return jsonify(r.json())
    except Exception:
        return jsonify({"title": "Vidéo YouTube", "author_name": ""})


if __name__ == "__main__":
    os.makedirs(load_settings()["chats_dir"], exist_ok=True)
    print(f"\n  Qwen-AI démarré → http://localhost:8765\n")
    app.run(host="127.0.0.1", port=8765, threaded=True)
