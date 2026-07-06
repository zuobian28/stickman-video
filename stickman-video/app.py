import os
import asyncio
import json
import logging
import tempfile
import shutil
import subprocess
from flask import Flask, request, render_template_string, send_file
from openai import OpenAI
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import edge_tts

# ---------- 配置 ----------
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
# -----------------------

client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url=DEEPSEEK_BASE_URL)
app = Flask(__name__)

# ---------- 绘图函数（同前）----------
def draw_stickman(action, filename):
    fig, ax = plt.subplots(figsize=(9, 16), facecolor='white')
    ax.set_xlim(0, 10); ax.set_ylim(0, 16); ax.axis('off')
    cx, cy, head_r, body_len = 5, 8, 0.5, 3
    head = patches.Circle((cx, cy + body_len/2 + head_r), head_r,
                          fill=False, edgecolor='black', linewidth=2)
    ax.add_patch(head)
    body = plt.Line2D([cx, cx], [cy + body_len/2, cy - body_len/2], color='black', linewidth=2)
    ax.add_line(body)
    arm_left_end = (cx - 1.5, cy + 0.5)
    arm_right_end = (cx + 1.5, cy + 0.5)
    leg_left_end = (cx - 1, cy - body_len/2 - 2)
    leg_right_end = (cx + 1, cy - body_len/2 - 2)
    if "hugging knees" in action:
        arm_left_end = (cx - 1.5, cy - 0.5)
        arm_right_end = (cx + 1.5, cy - 0.5)
        leg_left_end = (cx - 1, cy - body_len/2 - 1.5)
        leg_right_end = (cx + 1, cy - body_len/2 - 1.5)
    elif "spreading arms" in action:
        arm_left_end = (cx - 3, cy + 1)
        arm_right_end = (cx + 3, cy + 1)
    elif "pointing" in action:
        arm_left_end = (cx - 1, cy + 1)
        arm_right_end = (cx + 3, cy + 2)
    ax.add_line(plt.Line2D([cx, arm_left_end[0]], [cy + body_len/2 - 0.5, arm_left_end[1]], color='black', linewidth=2))
    ax.add_line(plt.Line2D([cx, arm_right_end[0]], [cy + body_len/2 - 0.5, arm_right_end[1]], color='black', linewidth=2))
    ax.add_line(plt.Line2D([cx, leg_left_end[0]], [cy - body_len/2, leg_left_end[1]], color='black', linewidth=2))
    ax.add_line(plt.Line2D([cx, leg_right_end[0]], [cy - body_len/2, leg_right_end[1]], color='black', linewidth=2))
    if "内耗" in action or "conflict" in action:
        ax.add_patch(patches.Circle((cx + 1, cy + 2), 0.8, fill=False, edgecolor='red', linewidth=2, linestyle='--'))
    plt.tight_layout(pad=0)
    plt.savefig(filename, dpi=120, facecolor='white')
    plt.close()

async def generate_audio(text, filename):
    comm = edge_tts.Communicate(text, "zh-CN-XiaoxiaoNeural", rate="-10%")
    await comm.save(filename)

def generate_simple_srt(scenes, total_duration, srt_path):
    scene_duration = 5.0
    with open(srt_path, 'w', encoding='utf-8') as f:
        start = 0.0
        for i, scene in enumerate(scenes):
            end = start + scene_duration
            f.write(f"{i+1}\n")
            f.write(f"{format_time(start)} --> {format_time(end)}\n")
            f.write(f"{scene['narration']}\n\n")
            start = end

def format_time(seconds):
    ms = int((seconds - int(seconds)) * 1000)
    s = int(seconds)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def compose_video(image_pattern, audio_path, subtitle_path, output_path):
    cmd = [
        "ffmpeg", "-y",
        "-framerate", "1/5",
        "-i", image_pattern,
        "-i", audio_path,
        "-vf", f"subtitles={subtitle_path}:force_style='FontName=WenQuanYi Zen Hei,FontSize=24,PrimaryColour=&H00FFFFFF,Outline=1,Alignment=2,MarginV=50'",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-shortest",
        output_path
    ]
    subprocess.run(cmd, check=True)

# ---------- 核心生成（同步封装异步）----------
def create_psychology_video(theme):
    system_prompt = """你是一个心理学短视频脚本生成器。根据主题生成5个分镜的JSON数组。每个分镜包含：
- "action": 火柴人的动作关键词（英文）
- "narration": 旁白文案（中文，10字以内，口语化）
只输出JSON数组。"""
    resp = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": theme}],
        temperature=0.8, max_tokens=500
    )
    script_text = resp.choices[0].message.content.strip()
    if script_text.startswith("```"):
        script_text = script_text.split("\n", 1)[1].rsplit("\n", 1)[0]
    script = json.loads(script_text)

    with tempfile.TemporaryDirectory() as tmpdir:
        img_pattern = os.path.join(tmpdir, "scene_%02d.png")
        full_narration = ""
        for i, scene in enumerate(script):
            draw_stickman(scene["action"], img_pattern % i)
            full_narration += scene["narration"] + " "

        audio_path = os.path.join(tmpdir, "audio.mp3")
        asyncio.run(generate_audio(full_narration.strip(), audio_path))

        sub_path = os.path.join(tmpdir, "sub.srt")
        generate_simple_srt(script, len(script) * 5, sub_path)

        out_video = os.path.join(tmpdir, "out.mp4")
        compose_video(img_pattern, audio_path, sub_path, out_video)

        # 复制到持久化目录
        safe_theme = "".join(c for c in theme if c.isalnum() or c in (' ','_')).rstrip()[:20]
        os.makedirs("/data/videos", exist_ok=True)
        final_path = f"/data/videos/{safe_theme}.mp4"
        shutil.copy(out_video, final_path)
        return final_path

# ---------- Web 页面 ----------
HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>火柴人心理学视频生成器</title>
    <style>
        body { font-family: sans-serif; max-width: 600px; margin: 50px auto; text-align: center; }
        input { width: 80%; padding: 10px; font-size: 16px; }
        button { padding: 10px 20px; font-size: 16px; margin-top: 10px; }
        #msg { margin-top: 20px; color: #555; }
    </style>
</head>
<body>
    <h2>🔥 心理学火柴人短视频生成器</h2>
    <p>输入一个主题，立刻生成竖屏视频</p>
    <form id="form">
        <input type="text" name="theme" placeholder="例如：停止精神内耗" required>
        <br>
        <button type="submit">生成视频</button>
    </form>
    <div id="msg"></div>
    <script>
        document.getElementById('form').onsubmit = async function(e) {
            e.preventDefault();
            const theme = this.theme.value;
            const msg = document.getElementById('msg');
            msg.innerText = '生成中，请耐心等待 1-2 分钟...';
            try {
                const res = await fetch('/generate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ theme })
                });
                const data = await res.json();
                if (data.success) {
                    msg.innerHTML = `✅ 生成完成！<br><a href="${data.url}" download>点击下载视频</a>`;
                } else {
                    msg.innerText = '❌ 生成失败：' + data.error;
                }
            } catch(err) {
                msg.innerText = '❌ 请求出错：' + err;
            }
        };
    </script>
</body>
</html>
"""

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/generate', methods=['POST'])
def generate():
    data = request.get_json()
    theme = data.get('theme', '').strip()
    if not theme:
        return {"success": False, "error": "主题不能为空"}
    try:
        video_path = create_psychology_video(theme)
        filename = os.path.basename(video_path)
        return {"success": True, "url": f"/videos/{filename}"}
    except Exception as e:
        logging.error(f"生成失败: {e}")
        return {"success": False, "error": str(e)}

@app.route('/videos/<filename>')
def download_file(filename):
    return send_file(f"/data/videos/{filename}", as_attachment=True)

if __name__ == '__main__':
    os.makedirs("/data/videos", exist_ok=True)
    app.run(host='0.0.0.0', port=8080)