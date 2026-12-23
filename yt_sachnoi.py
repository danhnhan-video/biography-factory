"""BƯỚC 8 — tự đăng tập sách nói lên YouTube, kênh @SachNoiTheHeMoi, chế độ RIÊNG TƯ (private).

Dựng xong một tập, audiobook.py bỏ một phiếu `<slug>.youtube.json` vào My Drive/SachNoi/_cho_youtube.
Module này (chạy ngay sau bước dựng, và lặp lại ở mỗi lần quét 30 phút) xử lý từng phiếu:
  kiểm tra đúng kênh → đăng video chính + thumbnail → đăng Shorts → ghi youtube_video_id.txt vào thư mục kết quả
  → chuyển phiếu sang _done → báo ntfy.
Lỗi thì phiếu ở lại hàng chờ để thử lại; hỏng 3 lần thì sang _loi kèm .loi.txt. Video trên Drive không bị ảnh hưởng.
ID video được ghi vào phiếu ngay khi đăng xong, nên thử lại KHÔNG đăng trùng.

Biến môi trường:
  YT_REFRESH_TOKEN_SACHNOI  (secret) token của kênh, lấy bằng tools/Lay_YouTube_Token_SachNoi.ipynb
  YT_CLIENT_JSON            (secret, không bắt buộc) OAuth client; không có thì dùng GDRIVE_CLIENT_JSON
  YT_SACHNOI_PRIVACY        (variable, không bắt buộc) private (mặc định) | unlisted | public
"""
from __future__ import annotations
import json, os, sys, time, traceback
from pathlib import Path

from .yt_upload import SCOPES, TOKEN_URI, build_body

HANDLE = "@SachNoiTheHeMoi"
ROOT_NAME, QUEUE = "SachNoi", "_cho_youtube"
WORK = Path(os.environ.get("FACTORY_WORK", "/tmp/sachnoi"))
MAX_TRIES, PER_RUN = 3, 3
RECORD = "youtube_video_id.txt"
TEXTS = ("youtube_title.txt", "youtube_description.txt", "tags.txt", "short_title.txt", "short_description.txt")
WAIT_REASONS = ("quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded", "dailyLimitExceeded")


class SetupError(Exception):
    """Lỗi cấu hình (token, sai kênh…): thử lại ngay cũng vô ích, chờ người dùng sửa."""


def privacy() -> str:
    p = (os.environ.get("YT_SACHNOI_PRIVACY") or "private").strip().lower()
    return p if p in ("private", "unlisted", "public") else "private"


# ----------------------------------------------------------------------------- phiếu chờ
def enqueue(d, pkg: dict):
    """audiobook.py gọi sau khi kết quả đã nằm trên Drive."""
    job = {"slug": pkg["slug"], "book": pkg.get("book"), "episode": pkg.get("episode"),
           "output_folder_id": pkg["output_folder_id"]}
    d.write_text(f"{pkg['slug']}.youtube.json", json.dumps(job, ensure_ascii=False, indent=1),
                 d.folder(QUEUE, d.ids["root"]))


# ----------------------------------------------------------------------------- YouTube
def connect():
    rt = os.environ.get("YT_REFRESH_TOKEN_SACHNOI", "").strip()
    if not rt:
        raise SetupError("Chưa có GitHub Secret YT_REFRESH_TOKEN_SACHNOI")
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    raw = json.loads(os.environ.get("YT_CLIENT_JSON") or os.environ["GDRIVE_CLIENT_JSON"])
    c = raw.get("installed") or raw.get("web") or raw
    yt = build("youtube", "v3", cache_discovery=False, credentials=Credentials(
        None, refresh_token=rt, token_uri=TOKEN_URI, client_id=c["client_id"],
        client_secret=c["client_secret"], scopes=SCOPES))
    try:
        check_channel(yt)
    except RefreshError as e:
        raise SetupError(f"Token YouTube hết hiệu lực hoặc không khớp OAuth client ({str(e)[:120]}). Lấy lại token.")
    return yt


def check_channel(yt):
    """Chặn đăng nhầm kênh: token phải thuộc đúng @SachNoiTheHeMoi."""
    items = yt.channels().list(part="snippet,status", mine=True).execute().get("items", [])
    got = [i["snippet"].get("customUrl", "") for i in items]
    ch = next((i for i in items if i["snippet"].get("customUrl", "").lower().lstrip("@") == HANDLE.lower().lstrip("@")), None)
    if not ch:
        raise SetupError(f"Token thuộc kênh {', '.join(got) or '(không có kênh)'}, không phải {HANDLE}. "
                         "Lấy lại token và chọn đúng kênh.")
    if ch.get("status", {}).get("longUploadsStatus") in ("disallowed", "eligible"):
        raise SetupError("Kênh chưa được đăng video dài hơn 15 phút. Vào youtube.com/verify xác minh số điện thoại.")
    print(f"✓ đúng kênh {HANDLE}")


def insert(yt, video: Path, body: dict) -> str:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=32 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp, bad = None, 0
    while resp is None:
        try:
            st, resp = req.next_chunk()
            bad = 0
            if st:
                print(f"  đang đăng {video.name}… {int(st.progress() * 100)}%")
        except (HttpError, OSError) as e:               # OSError gồm cả lỗi mạng/SSL/timeout
            if isinstance(e, HttpError) and e.resp.status not in (500, 502, 503, 504):
                raise
            bad += 1
            if bad > 5:
                raise
            time.sleep(5 * bad)                           # đăng tiếp từ chỗ dở, không đăng lại từ đầu
    return resp["id"]


def clean(t: str) -> str:
    return t.replace("<", "‹").replace(">", "›").strip()  # YouTube từ chối dấu < >


def set_thumbnail(yt, vid: str, img: Path) -> str | None:
    """Trả về câu cảnh báo nếu không đặt được (không làm hỏng cả bước)."""
    from googleapiclient.http import MediaFileUpload
    try:
        if img.stat().st_size > 2_000_000:                # YouTube giới hạn 2 MB
            from PIL import Image
            small = img.with_name("thumbnail_yt.jpg")
            Image.open(img).convert("RGB").save(small, quality=85)
            img = small
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(img), mimetype="image/jpeg")).execute()
    except Exception as e:
        print("⚠ thumbnail:", str(e)[:200])
        return "Chưa đặt được thumbnail, hãy đặt tay trong YouTube Studio."


# ----------------------------------------------------------------------------- xử lý một phiếu
def fetch(d, job: dict) -> Path:
    """Dùng file vừa dựng nếu còn trên máy, nếu không thì tải từ Drive."""
    slug = job["slug"]
    out = WORK / "out" / slug
    out.mkdir(parents=True, exist_ok=True)
    want = {f"{slug}.mp4", f"{slug}_short.mp4", "thumbnail.jpg", *TEXTS}
    for f in d.ls(job["output_folder_id"], folder=False):
        if f["name"] in want and not (out / f["name"]).exists():
            tmp = out / (f["name"] + ".part")
            d.download(f["id"], str(tmp)); tmp.rename(out / f["name"])
    for need in (f"{slug}.mp4", "youtube_title.txt", "youtube_description.txt"):
        if not (out / need).exists():
            raise FileNotFoundError(f"Thư mục kết quả thiếu {need}")
    return out


def process(d, get_yt, job: dict, save) -> list[str]:
    """Đăng video chính rồi Shorts. `save(job)` ghi phiếu ngay sau mỗi video. Trả về danh sách cảnh báo."""
    slug, warn, mode = job["slug"], [], privacy()
    if d.ls(job["output_folder_id"], RECORD, folder=False):
        print(f"{slug}: đã đăng trước đó ({RECORD} có sẵn) → bỏ qua")
        job["skipped"] = True
        return warn
    yt = get_yt()
    out = fetch(d, job)
    read = lambda n: (out / n).read_text(encoding="utf-8") if (out / n).exists() else ""
    tags = [t.strip() for t in read("tags.txt").split(",") if t.strip()]
    if not job.get("video_id"):
        body = build_body(clean(read("youtube_title.txt").splitlines()[0]), clean(read("youtube_description.txt")),
                          tags, mode)
        job["video_id"] = insert(yt, out / f"{slug}.mp4", body); save(job)
        print(f"✓ video chính: https://youtu.be/{job['video_id']} ({mode})")
    if (out / "thumbnail.jpg").exists() and not job.get("thumb"):
        w = set_thumbnail(yt, job["video_id"], out / "thumbnail.jpg")
        job["thumb"] = True
        if w: warn.append(w)
    short = out / f"{slug}_short.mp4"
    if short.exists() and not job.get("short_id"):
        title = clean(read("short_title.txt")) or clean(read("youtube_title.txt").splitlines()[0])[:90]
        if "#shorts" not in title.lower() and len(title) <= 90:
            title += " #Shorts"
        desc = clean(read("short_description.txt")).replace("{MAIN_URL}", f"https://youtu.be/{job['video_id']}")
        job["short_id"] = insert(yt, short, build_body(title, desc, tags[:15], mode)); save(job)
        print(f"✓ Shorts: https://youtu.be/{job['short_id']} ({mode})")
    lines = [f"Video chính: https://youtu.be/{job['video_id']}"]
    if job.get("short_id"):
        lines.append(f"Shorts: https://youtu.be/{job['short_id']}")
    d.write_text(RECORD, "\n".join(lines + [f"Chế độ khi đăng: {mode}"]) + "\n", job["output_folder_id"])
    return warn


def main() -> int:
    from .drive import Drive
    from . import notify
    d = Drive(); ids = d.init_root(ROOT_NAME)
    q = d.folder(QUEUE, ids["root"])
    todo = [f for f in d.ls(q, folder=False) if f["name"].endswith(".youtube.json")]
    print(f"SachNoi/{QUEUE} có {len(todo)} phiếu")
    cache, failed = {}, 0

    def get_yt():
        if "yt" not in cache:
            cache["yt"] = connect()
        return cache["yt"]

    for f in todo[:PER_RUN]:
        p = WORK / "yt" / f["name"]; p.parent.mkdir(parents=True, exist_ok=True)
        d.download(f["id"], str(p))
        job = json.loads(p.read_text(encoding="utf-8"))
        save = lambda j: d.write_text(f["name"], json.dumps(j, ensure_ascii=False, indent=1), q)
        name = f"{job.get('book')} – Tập {job.get('episode')}"
        try:
            warn = process(d, get_yt, job, save)
            d.move(f["id"], q, ids["_done"])
            if job.get("skipped"):
                notify.send(f"ℹ️ Không đăng lại YouTube: {name}", f"Tập này đã đăng trước đó. Muốn đăng bản mới: xoá {RECORD} "
                            f"trong thư mục kết quả rồi kéo phiếu từ _done về {QUEUE}.")
            else:
                notify.send(f"📺 Đã đăng YouTube ({privacy()}): {name}",
                            "\n".join(["Video chính" + (" + Shorts" if job.get("short_id") else "")
                                       + " đã lên kênh. Bấm để mở YouTube Studio."] + warn),
                            link=f"https://studio.youtube.com/video/{job['video_id']}/edit")
        except Exception as e:
            failed += 1
            msg = f"{type(e).__name__}: {e}"
            print("❌", msg); traceback.print_exc()
            wait = isinstance(e, SetupError) or any(r in msg for r in WAIT_REASONS)
            first = job.get("error") != msg
            job["error"] = msg
            if not wait:
                job["tries"] = job.get("tries", 0) + 1
            if job.get("tries", 0) >= MAX_TRIES:
                job["tries"] = 0; save(job)                # kéo phiếu về _cho_youtube là chạy lại được
                d.move(f["id"], q, ids["_loi"])
                d.write_text(f["name"] + ".loi.txt", msg + "\n\n" + traceback.format_exc(), ids["_loi"])
                notify.send(f"❌ Không đăng được YouTube: {name}", f"{msg[:300]}\nVideo vẫn có trên Drive.",
                            tags=("warning",), priority=4)
            else:
                save(job)
                if first:                                  # cùng một lỗi chỉ báo một lần
                    notify.send(f"⚠ Chưa đăng được YouTube: {name}",
                                f"{msg[:300]}\nMáy chủ sẽ tự thử lại. Video vẫn có trên Drive.", tags=("warning",))
            if wait:
                break                                      # các phiếu sau cũng sẽ vướng đúng lỗi này
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
