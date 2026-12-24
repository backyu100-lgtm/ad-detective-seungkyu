"""드라이브에 이미 저장된 큰 영상(9.5MB 초과)에 '보기용 저용량 사본(_small.mp4)'을 한 번에 만들어 둔다.

Claude가 드라이브에서 영상을 직접 열어 분석할 때 10MB 다운로드 한도에 걸리지 않게 하려는 용도.
원본은 그대로 두고, 같은 폴더에 <원본이름>_small.mp4 를 추가한다. 이미 사본이 있으면 건너뛴다.
"""
from __future__ import annotations

import io
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload  # noqa: E402

from drive import Drive  # noqa: E402
from media import SMALL_LIMIT, shrink_video  # noqa: E402


def list_videos(svc):
    out, token = [], None
    while True:
        r = svc.files().list(q="mimeType contains 'video/' and trashed = false", pageSize=1000, pageToken=token,
                             fields="nextPageToken, files(id,name,size,parents)").execute()
        out += r.get("files", [])
        token = r.get("nextPageToken")
        if not token:
            return out


def main():
    d = Drive()
    svc = d.svc
    vids = list_videos(svc)
    names = {(f["parents"][0] if f.get("parents") else "", f["name"]) for f in vids}
    todo = [f for f in vids if int(f.get("size", 0)) > SMALL_LIMIT and not f["name"].endswith("_small.mp4")
            and ((f["parents"][0] if f.get("parents") else ""), f["name"].rsplit(".", 1)[0] + "_small.mp4") not in names]
    first = Path(__file__).parent / ".github" / "shrink-first.txt"   # 먼저 처리할 파일 ID (분석이 급한 것)
    if first.exists():
        pri = [x.strip() for x in first.read_text().split() if x.strip()]
        rank = {fid: i for i, fid in enumerate(pri)}
        todo.sort(key=lambda f: rank.get(f["id"], len(pri)))
    print(f"🎞 영상 {len(vids)}개 중 큰 영상 {len(todo)}개 → 저용량 사본 만들기", flush=True)
    t0, ok = time.time(), 0
    for i, f in enumerate(todo, 1):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                src, small = Path(tmp) / "src.mp4", Path(tmp) / "small.mp4"
                with io.FileIO(src, "wb") as fh:
                    dl = MediaIoBaseDownload(fh, svc.files().get_media(fileId=f["id"]), chunksize=8 * 1024 * 1024)
                    done = False
                    while not done:
                        _, done = dl.next_chunk()
                if not shrink_video(src, small):
                    print(f"  ! 줄이기 실패 {f['name']}", flush=True)
                    continue
                body = {"name": f["name"].rsplit(".", 1)[0] + "_small.mp4"}
                if f.get("parents"):
                    body["parents"] = [f["parents"][0]]
                svc.files().create(body=body, media_body=MediaFileUpload(str(small), resumable=True), fields="id").execute()
                ok += 1
                print(f"  ✓ {i}/{len(todo)} {f['name']} {int(f['size'])/1e6:.1f}MB → {small.stat().st_size/1e6:.1f}MB", flush=True)
        except Exception as e:
            print(f"  ! {f['name']}: {e}", flush=True)
    print(f"✅ 사본 {ok}개 완료 · {time.time()-t0:.0f}초", flush=True)


if __name__ == "__main__":
    main()
