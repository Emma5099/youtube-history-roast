"""
app.py — Flask app for YouTube Watch History analyser.
Upload watch-history.html → get a beautiful HTML report instantly.
"""

import io
import os
import traceback

from flask import Flask, request, Response, render_template_string
from bs4 import BeautifulSoup

from youtube_wrap import parse_watch_history_from_string, compute_stats, generate_html

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # 64 MB max upload


# ── UPLOAD PAGE ────────────────────────────────────────────────────────────

UPLOAD_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>YouTube Wrap — Upload your history</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;900&display=swap');
  :root {
    --bg: #0a0a0a; --surface: #111; --border: #222;
    --text: #f0f0f0; --muted: #666;
    --yellow: #FFE500; --red: #FF4040;
  }
  * { margin:0; padding:0; box-sizing:border-box; }
  body {
    font-family: 'Inter', sans-serif;
    background: var(--bg); color: var(--text);
    min-height: 100vh;
    display: flex; flex-direction: column;
    align-items: center; justify-content: center;
    padding: 40px 20px;
  }

  .glow {
    position: fixed; width: 600px; height: 600px; border-radius: 50%;
    background: radial-gradient(circle, rgba(255,229,0,.06) 0%, transparent 70%);
    top: 50%; left: 50%; transform: translate(-50%,-50%);
    pointer-events: none;
  }

  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 24px;
    padding: 56px 48px;
    max-width: 560px; width: 100%;
    position: relative; z-index: 1;
    text-align: center;
  }

  .eyebrow {
    font-size: 10px; letter-spacing: 4px; text-transform: uppercase;
    color: var(--yellow); margin-bottom: 24px; font-weight: 600;
  }

  h1 {
    font-size: clamp(32px, 6vw, 52px); font-weight: 900;
    letter-spacing: -2px; line-height: 1; margin-bottom: 16px;
  }
  h1 span { color: var(--yellow); }

  .sub {
    font-size: 14px; color: var(--muted); line-height: 1.7;
    margin-bottom: 40px;
  }

  /* Drop zone */
  .drop-zone {
    border: 2px dashed var(--border);
    border-radius: 16px;
    padding: 48px 32px;
    cursor: pointer;
    transition: border-color .2s, background .2s;
    position: relative;
    margin-bottom: 24px;
  }
  .drop-zone:hover, .drop-zone.dragover {
    border-color: var(--yellow);
    background: rgba(255,229,0,.04);
  }
  .drop-zone input[type=file] {
    position: absolute; inset: 0; opacity: 0; cursor: pointer; width: 100%;
  }
  .drop-icon { font-size: 40px; margin-bottom: 16px; }
  .drop-label { font-size: 15px; font-weight: 600; margin-bottom: 8px; }
  .drop-hint { font-size: 12px; color: var(--muted); }

  .file-chosen {
    display: none;
    align-items: center; gap: 12px;
    background: rgba(255,229,0,.08);
    border: 1px solid rgba(255,229,0,.2);
    border-radius: 10px; padding: 12px 16px;
    margin-bottom: 24px; font-size: 13px;
    text-align: left;
  }
  .file-chosen.show { display: flex; }
  .file-chosen .name { font-weight: 700; color: var(--yellow); flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .file-chosen .size { color: var(--muted); font-size: 11px; white-space:nowrap; }

  .btn {
    width: 100%; padding: 16px;
    background: var(--yellow); color: #000;
    font-weight: 900; font-size: 15px; letter-spacing: .5px;
    border: none; border-radius: 12px; cursor: pointer;
    transition: transform .1s, opacity .2s;
    font-family: inherit;
  }
  .btn:hover { opacity: .9; }
  .btn:active { transform: scale(.98); }
  .btn:disabled { opacity: .4; cursor: not-allowed; }

  /* Loading state */
  .loading {
    display: none; flex-direction: column; align-items: center;
    gap: 20px; padding: 20px 0;
  }
  .loading.show { display: flex; }
  .spinner {
    width: 48px; height: 48px; border: 3px solid var(--border);
    border-top-color: var(--yellow); border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  .loading-text { font-size: 14px; color: var(--muted); }
  .loading-steps { font-size: 12px; color: var(--muted); opacity: .7; }

  /* Error */
  .error-box {
    display: none; background: rgba(255,64,64,.08);
    border: 1px solid rgba(255,64,64,.2);
    border-radius: 10px; padding: 16px;
    font-size: 13px; color: var(--red);
    margin-bottom: 16px; text-align: left;
  }
  .error-box.show { display: block; }

  .how-to {
    margin-top: 40px; padding-top: 32px;
    border-top: 1px solid var(--border);
    text-align: left;
  }
  .how-to h3 {
    font-size: 11px; letter-spacing: 3px; text-transform: uppercase;
    color: var(--muted); margin-bottom: 16px;
  }
  .how-to ol {
    list-style: none; display: flex; flex-direction: column; gap: 10px;
  }
  .how-to li {
    display: flex; gap: 12px; align-items: flex-start;
    font-size: 13px; color: var(--muted); line-height: 1.5;
  }
  .how-to li .num {
    min-width: 22px; height: 22px; border-radius: 50%;
    background: var(--border); display: flex; align-items: center;
    justify-content: center; font-size: 11px; font-weight: 700;
    color: var(--text); flex-shrink: 0; margin-top: 1px;
  }
  .how-to a { color: var(--yellow); text-decoration: none; }
  .how-to a:hover { text-decoration: underline; }
</style>
</head>
<body>
<div class="glow"></div>

<div class="card">
  <p class="eyebrow">YouTube Watch History Analyser</p>
  <h1>Drop your<br><span>history.</span><br>Get roasted.</h1>
  <p class="sub">
    Upload your Google Takeout <code style="background:#1a1a1a;padding:2px 6px;border-radius:4px;font-size:12px">watch-history.html</code>
    and get a beautiful, funny visual breakdown of your YouTube habits.
    Nothing is stored. It all runs in memory.
  </p>

  <form id="uploadForm" method="POST" action="/analyze" enctype="multipart/form-data">
    <div class="drop-zone" id="dropZone">
      <input type="file" name="file" id="fileInput" accept=".html,.htm">
      <div class="drop-icon">📂</div>
      <div class="drop-label">Drop watch-history.html here</div>
      <div class="drop-hint">or click to browse · HTML files only · up to 64 MB</div>
    </div>

    <div class="file-chosen" id="fileChosen">
      <span>📄</span>
      <span class="name" id="fileName"></span>
      <span class="size" id="fileSize"></span>
    </div>

    <div class="error-box" id="errorBox"></div>

    <div class="loading" id="loading">
      <div class="spinner"></div>
      <div>
        <div class="loading-text">Analysing your viewing habits…</div>
        <div class="loading-steps" id="loadingStep">Parsing entries…</div>
      </div>
    </div>

    <button class="btn" id="submitBtn" type="submit" disabled>
      Analyse my history →
    </button>
  </form>

  <div class="how-to">
    <h3>How to get your watch history</h3>
    <ol>
      <li>
        <span class="num">1</span>
        Go to <a href="https://takeout.google.com" target="_blank">takeout.google.com</a>
        and sign in
      </li>
      <li>
        <span class="num">2</span>
        Deselect all, then select <strong style="color:var(--text)">YouTube and YouTube Music</strong> only
      </li>
      <li>
        <span class="num">3</span>
        Under "All YouTube data included" → select <strong style="color:var(--text)">History</strong> only
      </li>
      <li>
        <span class="num">4</span>
        Export and download · unzip · find <code style="background:#1a1a1a;padding:2px 5px;border-radius:4px">watch-history.html</code> inside
      </li>
      <li>
        <span class="num">5</span>
        Drop it above ↑
      </li>
    </ol>
  </div>
</div>

<script>
const dropZone   = document.getElementById('dropZone');
const fileInput  = document.getElementById('fileInput');
const fileChosen = document.getElementById('fileChosen');
const fileName   = document.getElementById('fileName');
const fileSize   = document.getElementById('fileSize');
const submitBtn  = document.getElementById('submitBtn');
const errorBox   = document.getElementById('errorBox');
const loading    = document.getElementById('loading');
const form       = document.getElementById('uploadForm');
const loadingStep = document.getElementById('loadingStep');

function formatBytes(b) {
  if (b < 1024) return b + ' B';
  if (b < 1048576) return (b/1024).toFixed(1) + ' KB';
  return (b/1048576).toFixed(1) + ' MB';
}

function setFile(file) {
  if (!file) return;
  if (!file.name.match(/\\.html?$/i)) {
    showError('Please upload an HTML file (watch-history.html from Google Takeout).');
    return;
  }
  errorBox.classList.remove('show');
  fileName.textContent = file.name;
  fileSize.textContent = formatBytes(file.size);
  fileChosen.classList.add('show');
  submitBtn.disabled = false;
}

function showError(msg) {
  errorBox.textContent = msg;
  errorBox.classList.add('show');
  submitBtn.disabled = true;
  fileChosen.classList.remove('show');
}

fileInput.addEventListener('change', () => setFile(fileInput.files[0]));

dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('dragover'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
dropZone.addEventListener('drop', e => {
  e.preventDefault();
  dropZone.classList.remove('dragover');
  const file = e.dataTransfer.files[0];
  // Manually assign to input so form submits it
  const dt = new DataTransfer();
  dt.items.add(file);
  fileInput.files = dt.files;
  setFile(file);
});

// Loading animation steps
const steps = [
  'Parsing entries…',
  'Counting your binge sessions…',
  'Identifying your parasocial relationships…',
  'Calculating how many hours you spent on YouTube…',
  'Judging your watch history (kindly)…',
  'Assembling your portrait…',
];

form.addEventListener('submit', (e) => {
  if (!fileInput.files.length) { e.preventDefault(); return; }
  submitBtn.style.display = 'none';
  loading.classList.add('show');
  let i = 0;
  setInterval(() => {
    loadingStep.textContent = steps[i % steps.length];
    i++;
  }, 900);
});
</script>
</body>
</html>
"""


# ── ERROR PAGE ────────────────────────────────────────────────────────────

def error_page(message: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><title>Error</title>
<style>
  body {{font-family:Inter,sans-serif;background:#0a0a0a;color:#f0f0f0;
    display:flex;align-items:center;justify-content:center;min-height:100vh;
    flex-direction:column;gap:24px;padding:40px}}
  .card {{background:#111;border:1px solid #222;border-radius:20px;padding:48px;
    max-width:520px;text-align:center}}
  h2 {{font-size:32px;font-weight:900;letter-spacing:-1px;margin-bottom:16px;color:#FF4040}}
  p {{color:#666;font-size:14px;line-height:1.7;margin-bottom:24px}}
  pre {{background:#1a1a1a;padding:16px;border-radius:10px;font-size:12px;
    color:#aaa;text-align:left;overflow-x:auto;white-space:pre-wrap}}
  a {{color:#FFE500;text-decoration:none;font-weight:700}}
</style></head>
<body>
<div class="card">
  <h2>😬 Something went wrong</h2>
  <p>{message}</p>
  <a href="/">← Try again</a>
</div>
</body></html>"""


# ── ROUTES ────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return UPLOAD_PAGE


@app.post("/analyze")
def analyze():
    if "file" not in request.files:
        return error_page("No file was uploaded."), 400

    f = request.files["file"]
    if not f.filename:
        return error_page("No file was selected."), 400

    try:
        raw_bytes = f.read()
        # Detect encoding
        for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
            try:
                html_content = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            return error_page("Could not decode the file. Make sure it's a valid HTML file."), 400

        records = parse_watch_history_from_string(html_content)
        if not records:
            return error_page(
                "No watch history entries were found. "
                "Make sure you uploaded <strong>watch-history.html</strong> "
                "from your Google Takeout (YouTube &amp; YouTube Music → History)."
            ), 400

        stats   = compute_stats(records)
        report  = generate_html(stats)

        return Response(report, mimetype="text/html")

    except Exception as exc:
        tb = traceback.format_exc()
        app.logger.error("Analysis failed:\n%s", tb)
        return error_page(
            f"Analysis failed: <code>{exc}</code><br><br>"
            "Make sure you uploaded the correct <strong>watch-history.html</strong> file."
        ), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
