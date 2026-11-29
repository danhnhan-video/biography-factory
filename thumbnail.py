"""thumbnail.py — thumbnail YouTube 1280×720 cho sách nói: nền do Kling AI vẽ + chữ do máy chủ đặt (Pillow).

Trong gói JSON:
  "thumbnail_kling": {
    "prompt": "Mô tả cảnh bằng tiếng Anh (1 chủ thể rõ, cảm xúc mạnh)…",   # máy chủ tự thêm yêu cầu bố cục + phong cách
    "hook": "Người tù số 27",            # 2–4 chữ, tối đa 2 dòng, chữ trắng lớn
    "series": "Bá tước",                  # dòng nhỏ phía trên tên sách (tuỳ chọn)
    "title": "Monte Cristo",              # tên sách lớn, màu vàng, tối đa 2 dòng
    "badge": "Tập 6 · Chương XIV–XV"      # nhãn vàng góc dưới trái (số La Mã được phép trên màn hình)
  }
Kling không viết chữ (chữ AI hay sai dấu tiếng Việt) — mọi chữ do đoạn mã này đặt.
Không đặt gì ở góc dưới phải (YouTube che bằng thời lượng video).
Kling lỗi / hết credit → dùng `images.thumbnail` có sẵn trong assets.
"""
from __future__ import annotations
import hashlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import kling

TW, TH = 1280, 720
GOLD, CREAM, INK = (222, 178, 92), (243, 233, 210), (22, 16, 10)
COMPOSE = ("composition for a YouTube thumbnail: one clear main subject, large, placed in the right two-thirds of "
           "the frame; the left third of the frame falls into deep dark shadow with empty negative space; strong "
           "contrast, dramatic rim light separating the subject from the background, emotionally intense moment, "
           "readable even at very small size, no text")


def _font(assets: Path, name: str | None, size: int, fallback: str):
    for p in ([assets / name] if name else []) + [Path(fallback)]:
        try:
            return ImageFont.truetype(str(p), size)
        except Exception:
            pass
    return ImageFont.load_default()


def _fit(dr, text, assets, name, start, min_size, max_w, fallback):
    s = start
    while s > min_size:
        f = _font(assets, name, s, fallback)
        if dr.textlength(text, font=f) <= max_w:
            return f
        s -= 4
    return _font(assets, name, min_size, fallback)


def _shadow_text(base: Image.Image, xy, text, font, fill, stroke=0, stroke_fill=INK, blur=6, spacing=0):
    sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((xy[0] + 3, xy[1] + 5), text, font=font, fill=(0, 0, 0, 210),
                            stroke_width=stroke, stroke_fill=(0, 0, 0, 210))
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))
    ImageDraw.Draw(base).text(xy, text, font=font, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)


def _spaced(t: str) -> str:
    return " ".join(t)                                  # giãn chữ cho dòng nhỏ kiểu bìa sách


def compose(bg: Path, spec: dict, pkg: dict, assets: Path, out: Path) -> Path:
    fonts = pkg.get("fonts") or {}
    ft, fl = fonts.get("title"), fonts.get("label")
    SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
    SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    im = Image.open(bg).convert("RGB")
    r = max(TW / im.width, TH / im.height)               # phủ kín khung, giữ phần bên phải (chủ thể)
    im = im.resize((round(im.width * r), round(im.height * r)), Image.LANCZOS)
    x0 = im.width - TW; y0 = (im.height - TH) // 2
    im = im.crop((x0, y0, x0 + TW, y0 + TH))
    im = ImageEnhance.Contrast(im).enhance(1.08); im = ImageEnhance.Color(im).enhance(1.06)
    im = im.convert("RGBA")
    # nền tối bên trái cho chữ + viền tối
    g = Image.new("L", (TW, TH), 0); gd = ImageDraw.Draw(g)
    for x in range(TW):
        a = max(0.0, 1 - x / (TW * 0.66)) ** 1.4
        gd.line([(x, 0), (x, TH)], fill=int(235 * a))
    im.alpha_composite(Image.merge("RGBA", (*[Image.new("L", (TW, TH), 6)] * 3, g)))
    v = Image.new("L", (TW, TH), 0); ImageDraw.Draw(v).ellipse([-260, -200, TW + 260, TH + 200], fill=255)
    v = v.filter(ImageFilter.GaussianBlur(140))
    im.alpha_composite(Image.merge("RGBA", (*[Image.new("L", (TW, TH), 0)] * 3, v.point(lambda p: int((255 - p) * 0.75)))))
    d = ImageDraw.Draw(im)
    # khung vàng (hệ thiết kế của bộ sách)
    d.rectangle([18, 18, TW - 19, TH - 19], outline=GOLD, width=3)
    d.rectangle([28, 28, TW - 29, TH - 29], outline=GOLD + (120,), width=1)
    for cx, cy in ((18, 18), (TW - 19, 18), (18, TH - 19), (TW - 19, TH - 19)):
        d.polygon([(cx, cy - 14), (cx + 14, cy), (cx, cy + 14), (cx - 14, cy)], fill=GOLD, outline=INK)
    X, maxw = 64, int(TW * 0.52)
    y = 52
    if spec.get("series"):
        f = _font(assets, fl, 40, SANS)
        _shadow_text(im, (X, y), _spaced(spec["series"].upper()), f, CREAM, blur=4); y += 62
    words = (spec.get("title") or pkg.get("book", "")).upper().split()
    k = (len(words) + 1) // 2
    tlines = [" ".join(words[:k]), " ".join(words[k:])] if len(words) > 1 else words
    for line in tlines:
        f = _fit(d, line, assets, ft, 150, 80, maxw, SERIF)
        _shadow_text(im, (X - 4, y), line, f, GOLD, stroke=3, blur=8)
        y += int(f.size * 0.92)
    hook = (spec.get("hook") or "").upper().strip()
    if hook:
        words, lines, cur = hook.split(), [], ""
        fh = _font(assets, fl, 70, SANS)
        for w_ in words:                                  # tối đa 2 dòng
            t = (cur + " " + w_).strip()
            if d.textlength(t, font=fh) <= maxw or not cur:
                cur = t
            else:
                lines.append(cur); cur = w_
        lines.append(cur); lines = lines[:2]
        fh = min((_fit(d, ln, assets, fl, 70, 44, maxw, SANS) for ln in lines), key=lambda f: f.size)
        yh = max(y + 18, TH - 118 - len(lines) * int(fh.size * 1.08) - 14)
        for ln in lines:
            _shadow_text(im, (X, yh), ln, fh, (255, 255, 255), stroke=2, blur=6); yh += int(fh.size * 1.08)
    if spec.get("badge"):
        t = spec["badge"].upper(); fb = _fit(d, t, assets, fl, 34, 22, maxw, SANS)
        w = d.textlength(t, font=fb); by = TH - 104
        d.rounded_rectangle([X - 2, by, X + w + 48, by + 64], radius=8, fill=GOLD)
        d.text((X + 23, by + 12), t, font=fb, fill=INK)
    im.convert("RGB").save(out, quality=93)
    return out


def background(pkg: dict, assets: Path, work: Path, refmap: dict | None = None, log=print) -> tuple[Path, Path | None]:
    """Nền thumbnail do Kling vẽ (có thể kèm ảnh mẫu nhân vật "refs"). Trả về (ảnh nền, file mới hoặc None)."""
    spec = pkg.get("thumbnail_kling") or {}
    prompt = (spec.get("prompt") or "").strip()
    rcodes = list(spec.get("refs") or [])
    h = hashlib.sha1((prompt + "|thumb|" + kling.MODEL + "|" + ",".join(rcodes)).encode()).hexdigest()[:8]
    name = f"kling_thumb_{h}.jpg"
    for c in (assets / name, work / name):
        if c.exists():
            return c, None
    if not kling.available():
        raise RuntimeError("chưa cấu hình khóa Kling")
    log("  thumbnail: Kling đang vẽ nền…")
    raw = work / "thumb.kling.raw"
    full = prompt if "COMPOSITION:" in prompt else f"{prompt.rstrip('.')}. {COMPOSE}"
    rp = [(refmap or {}).get(c) for c in rcodes]
    rp = [] if any(x is None for x in rp) else rp
    kling.generate(full, raw, aspect="16:9", log=log, refs=rp, ref_mode=spec.get("ref_mode", "subject"),
                   human_fidelity=float(spec.get("human_fidelity", 0.75)))
    new = work / name
    from PIL import Image as _I
    _I.open(raw).convert("RGB").save(new, quality=93); raw.unlink()
    return new, new


def series_background(pkg: dict, assets: Path, work: Path, refmap: dict | None = None, log=print):
    """Nền thumbnail CHUNG của cả cuốn (pkg["series_thumbnail"] = {prompt, refs, file}). Có sẵn trong thư mục
    ảnh mẫu (assets/_refs) thì dùng lại; chưa có thì Kling vẽ 1 lần. Trả về (ảnh nền, file mới hoặc None)."""
    spec = pkg.get("series_thumbnail") or {}
    name = spec.get("file") or "series_thumb_bg.jpg"
    for c in (assets / "_refs" / name, assets / name, work / name):
        if c.exists():
            return c, None
    if not (spec.get("prompt") and kling.available()):
        raise RuntimeError("chưa có nền thumbnail chung và không tạo được")
    log("  nền thumbnail CHUNG của cả cuốn: Kling đang vẽ (chỉ 1 lần)…")
    raw = work / "series_thumb.raw"
    rp = [(refmap or {}).get(c) for c in (spec.get("refs") or [])]
    rp = [] if any(x is None for x in rp) else rp
    kling.generate(spec["prompt"], raw, aspect="16:9", log=log, refs=rp)
    new = work / name
    from PIL import Image as _I
    _I.open(raw).convert("RGB").save(new, quality=94); raw.unlink()
    return new, new


def make_series(pkg: dict, assets: Path, work: Path, out: Path, log=print):
    """Thumbnail của tập = nền chung + chữ của tập (series_thumbnail.series/title + "Tập N" + "Từ chương … đến chương …")."""
    spec = dict(pkg.get("series_thumbnail") or {})
    bg = Path(pkg["_series_bg"]) if pkg.get("_series_bg") else series_background(pkg, assets, work, None, log)[0]
    spec.setdefault("hook", f"Tập {pkg.get('episode', '')}")
    spec["hook"] = pkg.get("thumb_episode") or spec["hook"]
    spec["badge"] = pkg.get("thumb_chapters") or spec.get("badge", "")
    return compose(bg, spec, pkg, assets, out)


def make(pkg: dict, assets: Path, work: Path, out: Path, log=print) -> tuple[Path, Path | None]:
    """Trả về (đường dẫn thumbnail, ảnh Kling mới cần lưu vào assets hoặc None)."""
    spec = pkg.get("thumbnail_kling") or {}
    if pkg.get("_thumb_bg") and Path(pkg["_thumb_bg"]).exists():
        return compose(Path(pkg["_thumb_bg"]), spec, pkg, assets, out), None
    bg, new = background(pkg, assets, work, None, log)
    return compose(bg, spec, pkg, assets, out), new
