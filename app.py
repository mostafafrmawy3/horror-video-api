import os
import uuid
import random
import subprocess
import requests
import edge_tts
from fastapi import FastAPI, BackgroundTasks, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List

app = FastAPI()
API_SECRET = "MY_SECRET_KEY_123"
VOICE = "en-US-ChristopherNeural"
JOBS = {}
os.makedirs("renders", exist_ok=True)

class RenderRequest(BaseModel):
    script: str
    image_prompts: List[str]
    format: str = "short"  # "short" (9:16) or "long" (16:9)

def get_audio_duration(audio_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return float(result.stdout.strip())

def download_image(prompt: str, path: str, width: int, height: int):
    seed = random.randint(1, 999999)
    full_prompt = f"{prompt}, dark eerie lighting, analog horror style, cinematic, hyperrealistic, 8k, moody"
    url = f"https://image.pollinations.ai/prompt/{requests.utils.quote(full_prompt)}?width={width}&height={height}&nologo=true&seed={seed}"
    res = requests.get(url, timeout=60)
    if res.status_code == 200:
        with open(path, "wb") as f:
            f.write(res.content)
    else:
        raise Exception("Image generation failed")

async def process_video(job_id: str, req: RenderRequest):
    try:
        JOBS[job_id]["status"] = "processing"
        width, height = (1080, 1920) if req.format == "short" else (1920, 1080)

        audio_path = f"renders/{job_id}.mp3"
        video_path = f"renders/{job_id}.mp4"
        concat_path = f"renders/{job_id}_concat.txt"

        # 1. توليد الصوت المجاني
        communicate = edge_tts.Communicate(req.script, VOICE, rate="-8%", pitch="-5Hz")
        await communicate.save(audio_path)

        total_duration = get_audio_duration(audio_path)
        prompts = req.image_prompts if len(req.image_prompts) > 0 else ["dark misty horror forest"]
        duration_per_img = total_duration / len(prompts)

        # 2. تحميل الصور وتجهيز قائمة الدمج لـ FFmpeg
        img_paths = []
        for idx, p in enumerate(prompts):
            img_path = f"renders/{job_id}_{idx}.jpg"
            download_image(p, img_path, width, height)
            img_paths.append(img_path)

        with open(concat_path, "w") as f:
            for img in img_paths:
                f.write(f"file '{os.path.abspath(img)}'\n")
                f.write(f"duration {duration_per_img:.2f}\n")
            f.write(f"file '{os.path.abspath(img_paths[-1])}'\n")

        # 3. تجميع الفيديو عبر FFmpeg بجودة 1080p وبأقل استهلاك رام
        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_path,
            "-i", audio_path,
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},format=yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage",
            "-r", "24", "-c:a", "aac", "-shortest", video_path
        ]
        subprocess.run(cmd, check=True)

        JOBS[job_id]["status"] = "succeeded"
    except Exception as e:
        JOBS[job_id]["status"] = "failed"
        JOBS[job_id]["error"] = str(e)

@app.get("/")
def health():
    return {"status": "ok"}

@app.post("/render")
async def start_render(req: RenderRequest, background_tasks: BackgroundTasks, x_api_key: str = Header(None)):
    if x_api_key != API_SECRET:
        raise HTTPException(status_code=401, detail="Invalid API Key")
    job_id = str(uuid.uuid4())
    JOBS[job_id] = {"status": "queued"}
    background_tasks.add_task(process_video, job_id, req)
    return {"id": job_id, "status": "queued"}

@app.get("/status/{job_id}")
def get_status(job_id: str, x_api_key: str = Header(None)):
    if x_api_key != API_SECRET:
        raise HTTPException(status_code=401, detail="Invalid API Key")
    return JOBS.get(job_id, {"status": "not_found"})

@app.get("/download/{job_id}")
def download_video(job_id: str, x_api_key: str = Header(None)):
    if x_api_key != API_SECRET:
        raise HTTPException(status_code=401, detail="Invalid API Key")
    path = f"renders/{job_id}.mp4"
    if os.path.exists(path):
        return FileResponse(path, media_type="video/mp4", filename=f"{job_id}.mp4")
    raise HTTPException(status_code=404, detail="Video not ready")
