import json
import os
import subprocess
import time
from pathlib import Path
from google import genai
from google.genai import types
from pydantic import BaseModel

class Scene(BaseModel):
    scene_number: int
    visual_prompt: str
    on_screen_caption: str

class ShortPlan(BaseModel):
    youtube_title: str
    youtube_description: str
    hook_top_line: str
    hook_bottom_line: str
    cardboard_edit_prompt: str
    scenes: list[Scene]

def pop_next_topic(topics_file: str = "topics.txt") -> str:
    path = Path(topics_file)
    if not path.exists():
        raise FileNotFoundError("topics.txt not found.")
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        raise ValueError("No topics left in topics.txt! Add more ideas.")
    current_topic = lines[0]
    path.write_text("\n".join(lines[1:]) + ("\n" if len(lines) > 1 else ""), encoding="utf-8")
    return current_topic

def generate_plan_and_assets(topic: str, out_dir: Path):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    system_prompt = (
        "You are an expert producer for 'Unscripted Safar', a peaceful 9:16 YouTube Shorts channel "
        "featuring raw, non-talking solo travel moments with a young Indian male traveler wearing an "
        "olive windbreaker jacket, dark cargo pants, and backpack. Break the given destination into "
        "5 sequential 10-second photorealistic scenes (50 seconds total). Keep captions minimal and aesthetic."
    )

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=f"Create a 5-scene 9:16 vertical travel Short plan for: {topic}",
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=ShortPlan,
            temperature=0.7,
        ),
    )

    plan = ShortPlan.model_validate_json(response.text)
    (out_dir / "metadata.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    yt_txt = (
        f"TITLE:\n{plan.youtube_title}\n\n"
        f"HOOK OVERLAY:\n{plan.hook_top_line} | {plan.hook_bottom_line}\n\n"
        f"DESCRIPTION:\n{plan.youtube_description}\n\n"
        f"CARDBOARD AI EDITOR PROMPT:\n{plan.cardboard_edit_prompt}\n"
    )
    (out_dir / "youtube_upload_info.txt").write_text(yt_txt, encoding="utf-8")

    # Generate 5 vertical 9:16 scene frames using Imagen 3
    clip_paths = []
    for scene in plan.scenes:
        img_result = client.models.generate_images(
            model="imagen-3.0-generate-002",
            prompt=f"9:16 vertical raw photorealistic handheld travel photo, 4K documentary realism, no text: {scene.visual_prompt}",
            config=types.GenerateImagesConfig(
                number_of_images=1,
                aspect_ratio="9:16",
                output_mime_type="image/jpeg",
            ),
        )
        img_path = out_dir / f"scene_{scene.scene_number}.jpg"
        img_path.write_bytes(img_result.generated_images[0].image.image_bytes)

        # Convert each 9:16 frame into a smooth 10-second slow-zoom MP4 clip via FFmpeg
        clip_path = out_dir / f"clip_{scene.scene_number}.mp4"
        ffmpeg_cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", str(img_path),
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,zoompan=z='min(zoom+0.0008,1.12)':d=300:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30",
            "-t", "10", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_path)
        ]
        subprocess.run(ffmpeg_cmd, check=True)
        clip_paths.append(clip_path)
        time.sleep(2)

    return plan, clip_paths

def assemble_final_video(plan: ShortPlan, clip_paths: list[Path], out_dir: Path):
    final_mp4 = out_dir / "final_short.mp4"

    # If Cardboard CLI ('cb') is installed on a self-hosted runner or Mac/Linux environment, use it first
    cardboard_token = os.environ.get("CARDBOARD_API_KEY")
    if cardboard_token and subprocess.run(["which", "cb"], capture_output=True).returncode == 0:
        cb_cmd = [
            "cb", "edit",
            *[str(p) for p in clip_paths],
            "--prompt", plan.cardboard_edit_prompt,
            "--aspect-ratio", "9:16",
            "--output", str(final_mp4)
        ]
        subprocess.run(cb_cmd, check=True)
        return

    # Cloud-safe fallback: Stitch all 5 clips seamlessly into a 50-second 9:16 MP4 using FFmpeg
    concat_file = out_dir / "concat.txt"
    concat_file.write_text(
        "\n".join([f"file '{p.name}'" for p in clip_paths]),
        encoding="utf-8"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", str(final_mp4)],
        check=True
    )

if __name__ == "__main__":
    output_folder = Path("output")
    output_folder.mkdir(exist_ok=True)
    topic = pop_next_topic()
    print(f"Generating Short for topic: {topic}")
    plan, clips = generate_plan_and_assets(topic, output_folder)
    assemble_final_video(plan, clips, output_folder)
    print("Done! Saved output/final_short.mp4 and output/youtube_upload_info.txt")
