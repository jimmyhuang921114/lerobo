from pathlib import Path
import json
import cv2
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw

import argparse

def load_episode(root, index, camera):
    info = json.loads((root / "meta/info.json").read_text())
    if info["features"].get(camera, {}).get("dtype") != "video":
        raise ValueError(f"找不到影片欄位 {camera}")
    parts = sorted((root / "meta/episodes").glob("chunk-*/file-*.parquet"))
    rows = pd.concat([pd.read_parquet(p, filters=[("episode_index", "==", index)]) for p in parts])
    if len(rows) != 1:
        raise ValueError(f"應找到一筆 episode {index}，實際為 {len(rows)} 筆")
    row = rows.iloc[0]
    prefix = f"videos/{camera}/"
    path = root / info["video_path"].format(
        video_key=camera, chunk_index=int(row[prefix+"chunk_index"]),
        file_index=int(row[prefix+"file_index"]))
    return path, float(row[prefix+"from_timestamp"]), int(row["length"]), float(info["fps"])

def read_samples(indices):
    cap = cv2.VideoCapture(str(video))
    try:
        video_fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or not np.isclose(video_fps, fps, atol=0.05):
            raise ValueError(f"無法讀取影片或幀率不符：影片 {video_fps}，資料集 {fps}")
        base = round(offset * video_fps)
        current = -1
        for i in indices:
            if not 0 <= i < length:
                raise IndexError(i)
            target = base + i
            if current < 0 or target < current or target - current > 60:
                if not cap.set(cv2.CAP_PROP_POS_FRAMES, target):
                    raise IOError(f"無法定位第 {i} 幀")
            else:
                for _ in range(target - current):
                    if not cap.grab():
                        raise IOError(f"無法跳至第 {i} 幀")
            ok, frame = cap.read()
            if not ok:
                raise IOError(f"無法解碼 episode {EPISODE} 第 {i} 幀")
            current = target + 1
            yield i, frame
    finally:
        cap.release()

def candidates(sample_hz=5, min_gap_s=1, limit=8):
    step = max(1, round(fps / sample_hz))
    previous = None
    scores = []
    for i, frame in read_samples(range(0, length, step)):
        gray = cv2.cvtColor(cv2.resize(frame, (96, 72)), cv2.COLOR_BGR2GRAY)
        if previous is not None:
            score = float(cv2.absdiff(gray, previous).mean())
            if score > 0:
                scores.append((score, i))
        previous = gray
    chosen = []
    for _, i in sorted(scores, reverse=True):
        if all(abs(i - j) >= fps * min_gap_s for j in chosen):
            chosen.append(i)
            if len(chosen) == limit:
                break
    return sorted(chosen)

def contact_sheet(indices):
    indices = list(indices)
    if not indices:
        raise ValueError("需要至少一幀")
    sheet = Image.new("RGB", (4 * 200, ((len(indices) + 3) // 4) * 172))
    draw = ImageDraw.Draw(sheet)
    for n, (i, frame) in enumerate(read_samples(indices)):
        thumb = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        thumb.thumbnail((200, 148))
        x, y = (n % 4) * 200, (n // 4) * 172
        sheet.paste(thumb, (x, y))
        draw.text((x + 3, y + 149), f"frame {i} | {i/fps:.2f}s", fill="white")
    return sheet

def export(boundaries):
    if not boundaries or boundaries[0][0] != 0:
        raise ValueError("請先填寫從第 0 幀開始的標註")
    segments = []
    for n, (start, label, keep) in enumerate(boundaries):
        end = boundaries[n+1][0] if n+1 < len(boundaries) else length
        if type(start) is not int or not 0 <= start < end <= length:
            raise ValueError("幀號必須遞增且位於 episode 範圍內")
        if not isinstance(label, str) or not label.strip() or type(keep) is not bool:
            raise ValueError("每段需要名稱及 True 或 False")
        segments.append(dict(start_frame=start, end_frame_exclusive=end, label=label, keep=keep))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    from datetime import datetime
    target = OUTPUT / f"{ROOT.name}-ep{EPISODE}-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    info = json.loads((ROOT / "meta/info.json").read_text())
    videos = []
    for camera, feature in info["features"].items():
        if feature["dtype"] == "video":
            path, offset, _, _ = load_episode(ROOT, EPISODE, camera)
            videos.append(dict(camera=camera, path=str(path.relative_to(ROOT)), from_timestamp=offset))
    with target.open("x", encoding="utf-8") as f:
        json.dump(dict(dataset=str(ROOT.resolve()), episode_index=EPISODE, camera=CAMERA,
                       fps=fps, videos=videos, segments=segments), f, ensure_ascii=False, indent=2)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="離線檢視 LeRobot 影格與匯出階段標註")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--episode", type=int, default=0)
    parser.add_argument("--camera", default="observation.images.table")
    parser.add_argument("--output", type=Path, default=Path("annotations"))
    parser.add_argument("--center", type=int, help="查看指定幀附近的九張影格")
    parser.add_argument("--labels", type=Path, help='JSON 列表，例如 [[0,"接近",true],[40,"重擺",false]]')
    parser.add_argument("--interface", action="store_true", help="產生可載入後製介面的初始 JSON")
    args = parser.parse_args()
    ROOT, EPISODE, CAMERA, OUTPUT = args.dataset, args.episode, args.camera, args.output
    video, offset, length, fps = load_episode(ROOT, EPISODE, CAMERA)
    if args.interface:
        print(export([(0, "完整示範", True)]))
    elif args.labels:
        print(export(json.loads(args.labels.read_text(encoding="utf-8"))))
    else:
        if args.center is not None and not 0 <= args.center < length:
            parser.error(f"--center 必須介於 0 和 {length-1}")
        indices = (range(max(0,args.center-4), min(length,args.center+5))
                   if args.center is not None else sorted(set([0,*candidates(),length-1])))
        OUTPUT.mkdir(parents=True, exist_ok=True)
        from datetime import datetime
        image = OUTPUT / f"{ROOT.name}-ep{EPISODE}-{datetime.now():%Y%m%d-%H%M%S-%f}.jpg"
        contact_sheet(indices).save(image)
        print(f"影格 {list(indices)}\n{image}")
