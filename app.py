#!/usr/bin/env python3
"""FrameForge 畫鍛 — AI 圖片生成器後端"""
import os, uuid, json, hashlib, subprocess
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import Flask, request, jsonify, send_file, abort
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
CORS(app)

BASE_DIR = Path(__file__).parent
UPLOAD_DIR = BASE_DIR / "output"
UPLOAD_DIR.mkdir(exist_ok=True)
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{BASE_DIR / "frameforge.db"}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

db = SQLAlchemy(app)

# ── RTX 5070 Ti 引擎配置 ─────────────────────────────
RTX_ENGINE_URL = os.getenv("RTX_ENGINE_URL", "http://192.168.1.100:8188")  # ComfyUI on RTX 5070 Ti

# ── Models ──────────────────────────────────────────
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password_hash = db.Column(db.String(64), nullable=False)
    plan = db.Column(db.String(20), default='free')
    usage_today = db.Column(db.Integer, default=0)
    usage_total = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Image(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    prompt = db.Column(db.Text)
    style = db.Column(db.String(50))
    size = db.Column(db.String(20))
    filename = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# ── Auth ────────────────────────────────────────────
def get_current_user():
    token = request.headers.get('Authorization', '').replace('Bearer ', '')
    if not token:
        return None
    try:
        uid = int(token.split('_')[-1])
        return User.query.get(uid)
    except:
        return None

def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "請先登入"}), 401
        return f(user, *args, **kwargs)
    return decorated

# ── Routes ──────────────────────────────────────────
@app.route("/")
def index():
    return jsonify({"service": "FrameForge 畫鍛", "version": "1.0.0", "status": "running"})

@app.route("/health")
def health():
    return jsonify({"ok": True, "service": "frameforge"})

@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.json
    email = data.get('email', '').strip().lower()
    password = data.get('password', '')
    if not email or not password:
        return jsonify({"error": "請填寫所有欄位"}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"error": "此信箱已註冊"}), 400
    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    user = User(email=email, password_hash=pw_hash)
    db.session.add(user)
    db.session.commit()
    return jsonify({"success": True, "token": f"ff_{user.id}", "user": {"id": user.id, "email": user.email, "plan": user.plan}})

@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.json
    email = data.get('email', '').strip().lower()
    password = data.get('password', '')
    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    user = User.query.filter_by(email=email, password_hash=pw_hash).first()
    if not user:
        return jsonify({"error": "帳號或密碼錯誤"}), 401
    return jsonify({"success": True, "token": f"ff_{user.id}", "user": {"id": user.id, "email": user.email, "plan": user.plan}})

@app.route("/api/me")
@require_auth
def me(user):
    limits = {"free": 20, "pro": 200, "studio": 1000}
    limit = limits.get(user.plan, 20)
    return jsonify({
        "id": user.id, "email": user.email, "plan": user.plan,
        "usage_today": user.usage_today, "limit": limit,
        "remaining": max(0, limit - user.usage_today)
    })

@app.route("/api/styles")
def get_styles():
    return jsonify([
        {"id": "realistic", "name": "寫實", "emoji": "📸"},
        {"id": "anime", "name": "動畫", "emoji": "🎌"},
        {"id": "oil", "name": "油畫", "emoji": "🎨"},
        {"id": "sketch", "name": "素描", "emoji": "✏️"},
        {"id": "cyberpunk", "name": "賽博龐克", "emoji": "🌆"},
        {"id": "fantasy", "name": "奇幻", "emoji": "🏰"},
        {"id": "ink", "name": "水墨", "emoji": "🎴"},
        {"id": "watercolor", "name": "水彩", "emoji": "🌈"},
        {"id": "pixel", "name": "像素", "emoji": "🎭"},
        {"id": "3d", "name": "3D 渲染", "emoji": "💎"},
    ])

@app.route("/api/generate", methods=["POST"])
@require_auth
def generate(user):
    data = request.json
    prompt = data.get('prompt', '').strip()
    style = data.get('style', 'realistic')
    size = data.get('size', '512x512')
    count = min(int(data.get('count', 1)), 4)

    if not prompt:
        return jsonify({"error": "請輸入圖片描述"}), 400

    limits = {"free": 20, "pro": 200, "studio": 1000}
    limit = limits.get(user.plan, 20)
    if user.usage_today + count > limit:
        return jsonify({"error": f"額度不足（剩餘 {limit - user.usage_today} 張）"}), 429

    # Enhance prompt with style
    style_prompts = {
        "realistic": "photorealistic, 8k, detailed",
        "anime": "anime style, cel shading, vibrant",
        "oil": "oil painting, thick brushstrokes, classical",
        "sketch": "pencil sketch, grayscale, detailed linework",
        "cyberpunk": "cyberpunk, neon lights, futuristic city",
        "fantasy": "fantasy art, magical, epic landscape",
        "ink": "chinese ink wash painting, minimalist",
        "watercolor": "watercolor painting, soft colors, dreamy",
        "pixel": "pixel art, 16-bit, retro game style",
        "3d": "3D render, octane, realistic lighting",
    }
    enhanced_prompt = f"{prompt}, {style_prompts.get(style, '')}"

    w, h = map(int, size.split('x'))

    # Call RTX engine or fallback
    images = []
    try:
        images = _generate_via_rtx(enhanced_prompt, w, h, count)
    except Exception as e:
        print(f"RTX engine error: {e}, using placeholder")
        images = _generate_placeholder(w, h, count)

    user.usage_today += count
    user.usage_total += count
    db.session.commit()

    result_images = []
    for img_path in images:
        img = Image(user_id=user.id, prompt=prompt, style=style, size=size, filename=img_path.name)
        db.session.add(img)
        result_images.append({"url": f"/api/image/{img_path.name}"})
    db.session.commit()

    return jsonify({
        "success": True,
        "images": result_images,
        "style": style, "size": size,
        "remaining": limit - user.usage_today
    })

def _generate_via_rtx(prompt, w, h, count):
    """Call ComfyUI on RTX 5070 Ti for actual SD inference."""
    import requests
    results = []
    for _ in range(count):
        filename = f"ff_{uuid.uuid4().hex[:12]}.png"
        output_path = UPLOAD_DIR / filename

        # ComfyUI API workflow
        workflow = {
            "3": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": int(uuid.uuid4().int % (2**32)),
                    "steps": 25,
                    "cfg": 7.0,
                    "sampler_name": "euler",
                    "scheduler": "normal",
                    "denoise": 1.0,
                    "model": ["4", 0],
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "latent_image": ["5", 0],
                }
            },
            "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
            "5": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "worst quality, blurry", "clip": ["4", 1]}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "frameforge", "images": ["8", 0]}},
        }

        # Queue prompt
        resp = requests.post(f"{RTX_ENGINE_URL}/prompt", json={"prompt": workflow}, timeout=10)
        prompt_id = resp.json().get("prompt_id")

        # Poll for result (simplified)
        import time
        for _ in range(60):
            time.sleep(2)
            hist = requests.get(f"{RTX_ENGINE_URL}/history/{prompt_id}", timeout=5).json()
            if prompt_id in hist and hist[prompt_id].get("outputs"):
                outputs = hist[prompt_id]["outputs"]
                for node_out in outputs.values():
                    for img_data in node_out.get("images", []):
                        img_url = f"{RTX_ENGINE_URL}/view?filename={img_data['filename']}&subfolder={img_data.get('subfolder','')}&type={img_data.get('type','output')}"
                        img_resp = requests.get(img_url, timeout=30)
                        output_path.write_bytes(img_resp.content)
                        results.append(output_path)
                break

        if not results:
            raise Exception("RTX engine timeout")

    return results

def _generate_placeholder(w, h, count):
    """Placeholder when RTX engine unavailable."""
    results = []
    for _ in range(count):
        filename = f"ff_{uuid.uuid4().hex[:12]}.png"
        output_path = UPLOAD_DIR / filename
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=#1a1a2e:s={w}x{h}:d=1",
            "-frames:v", "1", str(output_path)
        ], capture_output=True, check=True)
        results.append(output_path)
    return results

@app.route("/api/image/<filename>")
def serve_image(filename):
    path = UPLOAD_DIR / filename
    if not path.exists():
        abort(404)
    return send_file(str(path), mimetype='image/png')

@app.route("/api/history")
@require_auth
def history(user):
    imgs = Image.query.filter_by(user_id=user.id).order_by(Image.created_at.desc()).limit(20).all()
    return jsonify([{
        "id": i.id, "prompt": i.prompt, "style": i.style,
        "size": i.size, "url": f"/api/image/{i.filename}",
        "created_at": i.created_at.isoformat()
    } for i in imgs])

with app.app_context():
    db.create_all()

if __name__ == "__main__":
    print("🖼️ FrameForge 後端啟動 → http://localhost:5005")
    app.run(host="0.0.0.0", port=5005, debug=True)
