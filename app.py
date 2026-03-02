import os
import re
import html as html_lib
import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List, Optional
from google import genai

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEPARATOR = "---PARAGRAPH_BREAK---"

app = FastAPI()


def get_gemini_client(api_key: Optional[str] = None):
    key = api_key or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise HTTPException(
            status_code=500,
            detail="Gemini APIキーが未入力です。画面上のAPIキー欄に入力してください。",
        )
    return genai.Client(api_key=key)


class FetchRequest(BaseModel):
    url: str


class TranslateRequest(BaseModel):
    paragraphs: List[str]
    title: str
    api_key: Optional[str] = None


class ParagraphData(BaseModel):
    original: str
    translation: str
    feedback: Optional[str] = ""


class ReviseRequest(BaseModel):
    paragraphs: List[ParagraphData]
    title: str
    api_key: Optional[str] = None


@app.get("/")
async def root():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


@app.post("/api/fetch")
async def fetch_article(req: FetchRequest):
    url = req.url.strip()

    zenn_pattern = r"https://zenn\.dev/([^/]+)/articles/([^/?#\s]+)"
    match = re.search(zenn_pattern, url)

    if not match:
        raise HTTPException(
            status_code=400,
            detail="ZennのURL形式ではありません。https://zenn.dev/{ユーザー}/articles/{スラッグ} 形式のURLを入力してください。",
        )

    slug = match.group(2)
    api_url = f"https://zenn.dev/api/articles/{slug}"

    try:
        resp = requests.get(
            api_url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
    except requests.RequestException as e:
        raise HTTPException(status_code=500, detail=f"記事の取得に失敗しました: {str(e)}")

    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="記事が見つかりませんでした。URLを確認してください。")
    if resp.status_code != 200:
        raise HTTPException(
            status_code=400,
            detail=f"記事の取得に失敗しました（ステータス: {resp.status_code}）",
        )

    try:
        data = resp.json()
    except ValueError:
        raise HTTPException(
            status_code=500,
            detail="Zenn APIから予期しないレスポンスが返されました。しばらく待ってから再試行してください。",
        )
    article = data.get("article", data)
    title = article.get("title", "（タイトル不明）")

    # Zenn API は body_html を返す（body_markdown は廃止）
    body_html = article.get("body_html", "")
    if not body_html:
        raise HTTPException(status_code=400, detail="記事の本文を取得できませんでした。")

    paragraphs = parse_html_to_sections(body_html)
    if not paragraphs:
        raise HTTPException(status_code=400, detail="記事のセクションを分割できませんでした。")

    return {"title": title, "paragraphs": paragraphs}


def parse_html_to_sections(body_html: str) -> List[str]:
    """Zenn の body_html をセクション（見出し単位）のリストに変換する"""
    text = body_html

    # --- コードブロック <pre>...</pre> を先に退避 ---
    code_store: List[str] = []

    def extract_pre(m: re.Match) -> str:
        raw = m.group(0)
        # タグを除去してエンティティ復元
        inner = html_lib.unescape(re.sub(r"<[^>]+>", "", raw))
        idx = len(code_store)
        code_store.append(f"```\n{inner.strip()}\n```")
        return f"\x00PRE{idx}\x00"

    text = re.sub(r"<pre[^>]*>.*?</pre>", extract_pre, text, flags=re.DOTALL)

    # --- インラインコード <code>...</code> ---
    def inline_code(m: re.Match) -> str:
        inner = html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1)))
        return f"`{inner}`"

    text = re.sub(r"<code[^>]*>(.*?)</code>", inline_code, text, flags=re.DOTALL)

    # --- 見出し <h1>〜<h6> を ## 形式に変換 ---
    for level in range(1, 7):
        def heading_replace(m: re.Match, lv: int = level) -> str:
            inner = html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
            return f"\n{'#' * lv} {inner}\n"

        text = re.sub(f"<h{level}[^>]*>(.*?)</h{level}>", heading_replace, text, flags=re.DOTALL)

    # --- 段落・改行タグを改行に ---
    text = re.sub(r"<p[^>]*>", "\n", text)
    text = re.sub(r"</p>", "\n", text)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<li[^>]*>", "\n- ", text)
    text = re.sub(r"</li>", "", text)

    # --- 残りのタグを除去 ---
    text = re.sub(r"<[^>]+>", "", text)

    # --- エンティティ復元・コードブロック復元 ---
    text = html_lib.unescape(text)
    for i, block in enumerate(code_store):
        text = text.replace(f"\x00PRE{i}\x00", f"\n\n{block}\n\n")

    # --- 余分な空行を整理 ---
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # --- 見出し行でセクション分割 ---
    sections = re.split(r"(?=^#{1,6} )", text, flags=re.MULTILINE)
    return [s.strip() for s in sections if s.strip()]


@app.post("/api/translate")
async def translate_article(req: TranslateRequest):
    client = get_gemini_client(req.api_key)

    # 番号付きラベルで各セクションを識別可能にする
    labeled = "\n\n".join(
        f"[SECTION_{i + 1}]\n{para}" for i, para in enumerate(req.paragraphs)
    )

    prompt = f"""You are a professional technical translator. Translate the following Japanese technical article into natural, fluent English.

Rules:
- Technical terms already in English (e.g., "API", "GPU", "model names") stay as-is
- Maintain the exact same Markdown formatting (headings with #, code blocks with ```, bold with **, etc.)
- Each section starts with a label [SECTION_N] — output the same labels in your response
- Do NOT translate the labels themselves
- Output ONLY the translated content — no commentary, no explanations

Article title: {req.title}

--- Article content (Japanese) ---

{labeled}

--- Translated content (English), with [SECTION_N] labels preserved: ---"""

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
        )
        translated_text = response.text.strip()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gemini APIエラー: {str(e)}")

    # 番号ラベルで抽出（順番に依存しないため確実）
    sections: dict[int, str] = {}
    for m in re.finditer(r"\[SECTION_(\d+)\]\s*(.*?)(?=\[SECTION_\d+\]|$)", translated_text, re.DOTALL):
        idx = int(m.group(1)) - 1
        sections[idx] = m.group(2).strip()

    n = len(req.paragraphs)
    translations = [sections.get(i, "") for i in range(n)]

    return {"translations": translations}


@app.post("/api/revise")
async def revise_translation(req: ReviseRequest):
    client = get_gemini_client(req.api_key)

    sections_text = ""
    for i, para in enumerate(req.paragraphs):
        sections_text += f"\n[SECTION_{i + 1}]\n"
        sections_text += f"[Original Japanese]\n{para.original}\n\n"
        sections_text += f"[Current English Translation]\n{para.translation}\n"
        if para.feedback and para.feedback.strip():
            sections_text += f"\n[Feedback to apply]\n{para.feedback}\n"
        else:
            sections_text += "\n[No feedback — keep translation as-is]\n"

    prompt = f"""You are a professional technical translator revising an English translation of a Japanese technical article.

Article title: {req.title}

Below are all sections with their original Japanese, current English translation, and optional feedback.
- For sections WITH feedback: revise the English translation to incorporate that feedback
- For sections WITHOUT feedback: output the current translation unchanged
- Each section is labeled [SECTION_N] — output the same labels in your response
- Preserve all Markdown formatting
- Output ONLY the revised English translations — no extra text, no commentary

{sections_text}

--- Revised English translations, with [SECTION_N] labels: ---"""

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
        )
        revised_text = response.text.strip()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gemini APIエラー: {str(e)}")

    # 番号ラベルで抽出
    sections: dict[int, str] = {}
    for m in re.finditer(r"\[SECTION_(\d+)\]\s*(.*?)(?=\[SECTION_\d+\]|$)", revised_text, re.DOTALL):
        idx = int(m.group(1)) - 1
        sections[idx] = m.group(2).strip()

    n = len(req.paragraphs)
    revisions = [sections.get(i, "") for i in range(n)]

    return {"revisions": revisions}
