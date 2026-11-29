"""kling.py — tạo ảnh minh họa bằng Kling AI (text-to-image) cho slide sách nói.

Cấu hình bằng GitHub Secrets (KHÔNG ghi khóa vào code hay JSON):
  KLING_API_KEY                         — khóa API mới (Authorization: Bearer <API Key>), HOẶC
  KLING_ACCESS_KEY + KLING_SECRET_KEY   — cặp khóa kiểu cũ (tự ký JWT HS256, hạn 30 phút)
Tuỳ chọn (Variables/Secrets): KLING_BASE (mặc định https://api-singapore.klingai.com),
  KLING_MODEL (mặc định kling-v2-1 = Kling Image 2.1, ~0,014 USD/ảnh; đổi sang kling-v3 nếu cần đẹp hơn), KLING_RESOLUTION (mặc định 2k).
Tài liệu: https://kling.ai/document-api/api/image/3-0-omni/image-generation.md
Kling Image 4.0 (model "kling-4.0"): POST /image-generation/kling-4.0, ảnh mẫu truyền bằng "refer_image" + @id
  trong prompt, 2K = 16 đơn vị/ảnh + 0,8 đơn vị/ảnh mẫu. Gói có thể chọn model bằng "kling_model".
"""
from __future__ import annotations
import base64, hashlib, hmac, json, os, time
from pathlib import Path

import requests

BASE = os.environ.get("KLING_BASE", "https://api-singapore.klingai.com").rstrip("/")
MODEL = (os.environ.get("KLING_MODEL") or "kling-v2-1").strip()
RES = (os.environ.get("KLING_RESOLUTION") or "2k").strip()

STYLE = ("cinematic film still, historical drama set in 1815–1830 France, muted natural colour palette with warm "
         "amber highlights and cool teal shadows, soft directional light, subtle volumetric haze, 35mm film grain, "
         "shallow depth of field, realistic textures, moderate sharpness, painterly composition")
NEGATIVE = ("text, letters, caption, subtitles, watermark, logo, signature, modern clothing, modern objects, cartoon, "
            "anime, 3d render, cgi, plastic skin, oversaturated, neon, deformed hands, extra fingers, extra limbs, "
            "disfigured face, gore, blood, nudity, celebrity likeness, film actor likeness")


LABELS: dict = {}          # mã ảnh mẫu → tên nhân vật (tiếng Anh), để viết câu tham chiếu @MÃ trong prompt


def set_model(m: str | None):
    global MODEL
    if m:
        MODEL = m.strip()


def is_v4() -> bool:
    return MODEL.startswith("kling-4") or MODEL.startswith("kling-image-4")


def _gen4(prompt: str, out: Path, aspect: str, refs: list, log, timeout_s: int) -> Path:
    """Kling Image 4.0: contents = [prompt, refer_image…]; nhân vật tham chiếu bằng @<id> trong prompt."""
    contents, lines = [], []
    for r in refs[:9]:
        rid = Path(r).stem.replace("ref_", "") or "ref"
        contents.append({"type": "refer_image", "url": ref_b64(r), "id": rid})
        who = LABELS.get(rid, "this character")
        lines.append(f"@{rid} is the exact face, age, hair and build of {who}; keep this same person's identity.")
    text = (("REFERENCE: " + " ".join(lines) + " ") if lines else "") + prompt.strip()
    if "Avoid:" not in text:
        text += " Avoid: " + NEGATIVE + "."
    body = {"contents": [{"type": "prompt", "text": text}] + contents,
            "settings": {"result_type": "single", "n": 1, "resolution": RES if RES in ("2k", "4k", "8k") else "2k",
                         "aspect_ratio": aspect},
            "options": {"watermark_info": {"enabled": False}}}
    delay, last = 2, ""
    for attempt in range(8):
        r = requests.post(f"{BASE}/image-generation/kling-4.0", headers=_hdr(), json=body, timeout=120)
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        last = f"HTTP {r.status_code} code {j.get('code')}: {j.get('message') or r.text[:150]}"
        if r.status_code == 200 and j.get("code") == 0:
            tid = (j.get("data") or {}).get("id"); break
        if j.get("code") in (1302, 1303):
            log(f"    Kling bận ({last}) — chờ {delay}s"); time.sleep(delay); delay = min(delay * 2, 60); continue
        raise RuntimeError(f"Kling 4.0 tạo task lỗi — {last}")
    else:
        raise RuntimeError(f"Kling 4.0: quá tải lâu — {last}")
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        time.sleep(6)
        g = requests.get(f"{BASE}/tasks", params={"task_ids": tid}, headers=_hdr(), timeout=60).json()
        items = g.get("data") or []
        d = items[0] if isinstance(items, list) and items else (items if isinstance(items, dict) else {})
        st = d.get("status")
        if st in ("succeeded", "succeed"):
            outs = [o for o in (d.get("outputs") or []) if o.get("url")]
            if not outs:
                raise RuntimeError("Kling 4.0: task xong nhưng không có ảnh")
            a = requests.get(outs[0]["url"], timeout=120); a.raise_for_status()
            out.write_bytes(a.content)
            return out
        if st == "failed":
            raise RuntimeError(f"Kling 4.0: task thất bại — {str(d.get('message', ''))[:200]}")
    raise RuntimeError("Kling 4.0: quá thời gian chờ")


def budget(minutes: float, override=None) -> int:
    """Số ảnh cảnh Kling tối đa cho 1 tập: 3–5 tuỳ độ dài (chỉ những khoảnh khắc xúc động / mấu chốt).
    < 50 phút → 3, < 62 → 4, còn lại → 5. Gói có thể ghi đè bằng "kling_max".
    Thumbnail dùng nền CHUNG của cả cuốn (series_thumbnail) → không tốn ảnh mỗi tập.
    Ảnh mẫu nhân vật và nền thumbnail chung tạo 1 lần cho cả cuốn, không tính vào hạn mức này."""
    if override:
        return max(0, int(override))
    return 3 if minutes < 50 else 4 if minutes < 62 else 5


def available() -> bool:
    return bool(os.environ.get("KLING_API_KEY") or (os.environ.get("KLING_ACCESS_KEY") and os.environ.get("KLING_SECRET_KEY")))


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _token() -> str:
    if os.environ.get("KLING_API_KEY"):
        return os.environ["KLING_API_KEY"].strip()
    ak, sk = os.environ["KLING_ACCESS_KEY"].strip(), os.environ["KLING_SECRET_KEY"].strip()
    now = int(time.time())
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps({"iss": ak, "exp": now + 1800, "nbf": now - 5}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(sk.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{sig}"


def _hdr():
    return {"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"}


def ref_b64(path: Path, max_side: int = 1536) -> str:
    """Ảnh mẫu → base64 thuần (không có tiền tố data:), jpg ≤ max_side px."""
    from io import BytesIO
    from PIL import Image
    im = Image.open(path).convert("RGB"); im.thumbnail((max_side, max_side))
    buf = BytesIO(); im.save(buf, "JPEG", quality=92)
    return base64.b64encode(buf.getvalue()).decode()


def generate(prompt: str, out: Path, negative: str = "", aspect: str = "16:9", style: bool = True,
             log=print, timeout_s: int = 900, refs: list | None = None, ref_mode: str = "subject",
             human_fidelity: float = 0.75, image_fidelity: float = 0.5) -> Path:
    """Tạo 1 ảnh, tải về `out`. Lỗi thì raise RuntimeError.
    refs = danh sách ảnh mẫu nhân vật (Path):
      • 0 ảnh  → text-to-image (kling-v2-1: 4 đơn vị)
      • 1 ảnh  → image-to-image có tham chiếu nhân vật, `image_reference` subject/face (8 đơn vị)
      • 2–4 ảnh → multi-image-to-image, mỗi ảnh một nhân vật (16 đơn vị)"""
    structured = "LIGHTING:" in prompt and "COMPOSITION:" in prompt   # prompt 10 lớp đã đủ phong cách → không gắn STYLE
    full = f"{prompt.strip().rstrip('.')}. {STYLE}" if style and not structured else prompt.strip()
    refs = [Path(r) for r in (refs or [])]
    if is_v4():
        return _gen4(full, out, aspect, refs, log, timeout_s)
    path = "/v1/images/generations"
    if not refs:
        body = {"model_name": MODEL, "prompt": full[:2500], "negative_prompt": (negative or NEGATIVE)[:2500],
                "n": 1, "aspect_ratio": aspect, "resolution": RES}
    elif len(refs) == 1:                                    # negative_prompt không dùng được khi có ảnh mẫu
        body = {"model_name": "kling-v2-1", "prompt": full[:2500], "image": ref_b64(refs[0]),
                "image_reference": ref_mode, "image_fidelity": image_fidelity, "n": 1,
                "aspect_ratio": aspect, "resolution": RES}
        if ref_mode == "subject":
            body["human_fidelity"] = human_fidelity
    else:
        path = "/v1/images/multi-image2image"
        body = {"model_name": "kling-v2-1", "prompt": full[:2500], "n": 1, "aspect_ratio": aspect,
                "subject_image_list": [{"subject_image": ref_b64(r)} for r in refs[:4]]}
    delay, last = 2, ""
    for attempt in range(8):                               # tạo task (chờ khi vượt giới hạn song song)
        r = requests.post(f"{BASE}{path}", headers=_hdr(), json=body, timeout=90)
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code == 200 and j.get("code") == 0:
            tid = j["data"]["task_id"]; break
        last = f"HTTP {r.status_code} code {j.get('code')}: {j.get('message') or r.text[:150]}"
        if j.get("code") in (1302, 1303):                  # chỉ chờ khi đúng là quá nhanh / quá nhiều task song song
            log(f"    Kling bận ({last}) — chờ {delay}s"); time.sleep(delay); delay = min(delay * 2, 60); continue
        if j.get("code") in (1101, 1102) or "balance" in last.lower() or "resource" in last.lower():
            raise RuntimeError(f"Kling: tài khoản API hết số dư / chưa có gói tài nguyên — {last}")
        if r.status_code == 400 and "resolution" in body:   # model không nhận tham số resolution → bỏ đi, thử lại
            log(f"    Kling từ chối tham số ({str(j or r.text)[:120]}) — thử lại không có resolution")
            body.pop("resolution"); continue
        if r.status_code == 400 and "human_fidelity" in body:
            log(f"    Kling từ chối tham số ({str(j or r.text)[:120]}) — thử lại không có human_fidelity")
            body.pop("human_fidelity"); continue
        raise RuntimeError(f"Kling tạo task lỗi HTTP {r.status_code}: {str(j or r.text)[:200]}")
    else:
        raise RuntimeError(f"Kling: vượt giới hạn song song quá lâu — {last}")
    t0 = time.time()
    while time.time() - t0 < timeout_s:                     # chờ kết quả
        time.sleep(6)
        g = requests.get(f"{BASE}{path}/{tid}", headers=_hdr(), timeout=60).json()
        d = g.get("data") or {}
        st = d.get("task_status")
        if st == "succeed":
            imgs = (d.get("task_result") or {}).get("images") or []
            if not imgs:
                raise RuntimeError("Kling: task xong nhưng không có ảnh")
            a = requests.get(imgs[0]["url"], timeout=120); a.raise_for_status()
            out.write_bytes(a.content)
            return out
        if st == "failed":
            raise RuntimeError(f"Kling: task thất bại — {d.get('task_status_msg', '')[:200]}")
    raise RuntimeError("Kling: quá thời gian chờ")


def ensure_refs(pkg: dict, refdir: Path, log=print) -> tuple[dict, list]:
    """Ảnh mẫu nhân vật (chân dung 'casting') dùng chung cả cuốn: pkg["characters"] = {MÃ: {prompt, from?}}.
    File ref_<MÃ>.jpg đã có trong refdir thì dùng lại; chưa có thì tạo 1 lần (text-to-image 4 đơn vị, hoặc
    từ ảnh mẫu khác bằng tham chiếu khuôn mặt nếu có "from" — 8 đơn vị). Trả về ({mã: path}, [file mới])."""
    refdir.mkdir(parents=True, exist_ok=True)
    chars = pkg.get("characters") or {}
    for code, c in chars.items():
        if c.get("label"):
            LABELS[code] = c["label"]
    got, new = {}, []
    pending = dict(chars)
    for _ in range(len(chars) + 1):                        # xử lý "from" theo thứ tự phụ thuộc
        for code, c in list(pending.items()):
            p = refdir / f"ref_{code}.jpg"
            if p.exists():
                got[code] = p; pending.pop(code); continue
            base = c.get("from")
            if base and base not in got:
                continue
            if not available():
                pending.pop(code); log(f"  ảnh mẫu {code}: chưa có khóa Kling"); continue
            try:
                log(f"  ảnh mẫu nhân vật {code}: Kling đang tạo…")
                raw = refdir / f"ref_{code}.raw"
                generate(c["prompt"], raw, aspect="3:4", log=log,
                         refs=[got[base]] if base else None, ref_mode="face", image_fidelity=0.8)
                from PIL import Image
                Image.open(raw).convert("RGB").save(p, quality=93); raw.unlink()
                got[code] = p; new.append(p)
            except Exception as e:
                log(f"  ảnh mẫu {code} lỗi: {str(e)[:150]}")
            pending.pop(code)
    return got, new
