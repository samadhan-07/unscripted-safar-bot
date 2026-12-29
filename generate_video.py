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
    channel_mode: str
    youtube_title: str
    youtube_description: str
    youtube_tags: list[str]
    made_for_kids: bool
    cardboard_edit_prompt: str
    scenes: list[Scene]

def peek_next_topic(topics_file: str = "topics.txt") -> tuple[str, str]:
    path = Path(topics_file)
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        raise ValueError("No topics left in topics.txt!")
    first_line = lines[0]
    if "|" in first_line:
        mode, topic = [part.strip() for part in first_line.split("|", 1)]
        return mode.lower(), topic
    return "travel", first_line

def remove_completed_topic(topics_file: str = "topics.txt"):
    path = Path(topics_file)
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if lines:
        path.write_text("\n".join(lines[1:]) + ("\n" if len(lines) > 1 else ""), encoding="utf-8")

def generate_structured_plan(client: genai.Client, system_prompt: str, user_prompt: str) -> ShortPlan:
    candidate_models = ["gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-2.5-flash-lite"]
    last_err = None
    for attempt in range(3):
        for model_name in candidate_models:
            try:
                print(f"Trying text model: {model_name} (attempt {attempt + 1})...")
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        response_mime_type="application/json",
                        response_schema=ShortPlan,
                        temperature=0.7,
                    ),
                )
                return ShortPlan.model_validate_json(response.text)
            except Exception as e:
                print(f"{model_name} failed ({e}), switching model...")
                last_err = e
                time.sleep(5)
    raise RuntimeError(f"All text models unavailable after retries: {last_err}")

def generate_scene_image(client: genai.Client, prompt: str, img_path: Path):
    for img_model in ["imagen-4.0-generate-001", "imagen-3.0-generate-002"]:
        try:
            img_result = client.models.generate_images(
                model=img_model,
                prompt=prompt,
                config=types.GenerateImagesConfig(
                    number_of_images=1,
                    aspect_ratio="9:16",
                    output_mime_type="image/jpeg",
                ),
            )
            img_path.write_bytes(img_result.generated_images[0].image.image_bytes)
            return
        except Exception as e:
            print(f"Image model {img_model} unavailable ({e}), trying next...")

    for fallback_model in ["gemini-3.5-flash-lite", "gemini-2.5-flash-image"]:
        try:
            resp = client.models.generate_content(
                model=fallback_model,
                contents=prompt,
                config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
            )
            for part in resp.candidates[0].content.parts:
                if part.inline_data:
                    img_path.write_bytes(part.inline_data.data)
                    return
        except Exception as e:
            print(f"Fallback {fallback_model} unavailable ({e})...")

    raise RuntimeError("No image returned from image models.")

def generate_plan_and_assets(mode: str, topic: str, out_dir: Path):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    if mode == "kids":
        system_prompt = (
            "You are a producer for a bright 3D Pixar/NuNu TV-style kids nursery rhyme YouTube Shorts channel. "
            "Feature a cute 3D animated toddler boy in a blue striped onesie and a fluffy orange cartoon kitten "
            "in a sunny pastel playroom. Break the song/topic into 5 sequential 10-second joyful scenes (50s total). "
            "Set made_for_kids to true and format the title with pipe separators (e.g. Song Name | Theme | Nursery Rhymes & Kids Songs #shorts)."
        )
        style_prefix = "9:16 vertical bright colorful 3D Pixar-style kids cartoon animation, soft studio lighting, no text: "
    else:
        system_prompt = (
            "You are an expert producer for 'Unscripted Safar', a peaceful 9:16 travel YouTube Shorts channel "
            "featuring raw, non-talking solo travel moments with a young Indian male traveler wearing an olive "
            "windbreaker jacket, dark cargo pants, and backpack. Break the destination into 5 sequential 10-second "
            "photorealistic scenes (50s total). Set made_for_kids to false and include #shorts in the title."
        )
        style_prefix = "9:16 vertical raw photorealistic handheld travel photo, 4K documentary realism, no text: "

    plan = generate_structured_plan(
        client,
        system_prompt,
        f"Create a 5-scene 9:16 vertical YouTube Short plan for: {topic}"
    )
    plan.channel_mode = mode
    plan.made_for_kids = (mode == "kids")
    (out_dir / "metadata.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    clip_paths = []
    for scene in plan.scenes:
        img_path = out_dir / f"scene_{scene.scene_number}.jpg"
        generate_scene_image(client, f"{style_prefix}{scene.visual_prompt}", img_path)

        clip_path = out_dir / f"clip_{scene.scene_number}.mp4"
        ffmpeg_cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", str(img_path),
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,zoompan=z='min(zoom+0.0008,1.12)':d=300:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30",
            "-t", "10", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_path)
        ]
        subprocess.run(ffmpeg_cmd, check=True)
        clip_paths.append(clip_path)
        time.sleep(2)

    final_mp4 = out_dir / "final_short.mp4"
    cardboard_token = os.environ.get("CARDBOARD_API_KEY")
    if cardboard_token and subprocess.run(["which", "cb"], capture_output=True).returncode == 0:
        subprocess.run([
            "cb", "edit", *[str(p) for p in clip_paths],
            "--prompt", plan.cardboard_edit_prompt,
            "--aspect-ratio", "9:16", "--output", str(final_mp4)
        ], check=True)
    else:
        concat_file = out_dir / "concat.txt"
        concat_file.write_text("\n".join([f"file '{p.name}'" for p in clip_paths]), encoding="utf-8")
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", str(final_mp4)], check=True)

if __name__ == "__main__":
    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    mode, topic = peek_next_topic()
    print(f"[{mode.upper()}] Generating Short for: {topic}")
    generate_plan_and_assets(mode, topic, out_dir)
    remove_completed_topic()
    print("Successfully generated video and updated topics.txt!")
